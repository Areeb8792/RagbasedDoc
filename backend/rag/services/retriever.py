import time
import logging
import concurrent.futures
import contextvars
import numpy as np
from datetime import date
from typing import List, Dict, Any, Optional
from django.conf import settings
from django.db import connections
from django.db.models import Q
from config.rls import rls_context
from documents.models import Document, DocumentChunk
from .embeddings import embedding_service
from .cache_service import cache_service

logger = logging.getLogger(__name__)

class HybridRetriever:
    """
    High-Performance Hybrid Retrieval Engine:
    - Dense semantic vector search (pgvector / Cosine similarity)
    - Sparse lexical keyword search (optimized token matching)
    - Reciprocal Rank Fusion (RRF) rank aggregation
    - Concurrent thread-pool execution for dense + sparse retrieval
    - Thread-safe DB connection handling
    - Multilevel retrieval caching with O(1) version invalidation
    - Graceful degraded keyword mode if embedding service is unavailable
    """

    def __init__(self, top_k: int = None, min_similarity: float = None):
        self.top_k = top_k or getattr(settings, 'RAG_TOP_K', 6)
        self.min_similarity = min_similarity or getattr(settings, 'RAG_SIMILARITY_THRESHOLD', 0.25)
        self.last_metrics = {}

    def get_pending_document_titles(
        self,
        user=None,
        collection_id: str = None,
        document_id: str = None
    ) -> List[str]:
        """
        Checks if there are documents currently in a non-terminal processing state
        for this user and active retrieval scope.
        """
        if not user or not user.is_authenticated:
            return []

        pending_statuses = [
            'uploaded', 'pending', 'extracting', 'chunking',
            'generating_embeddings', 'indexing'
        ]
        qs = Document.objects.filter(
            uploaded_by=user,
            document_status__in=pending_statuses
        )
        if document_id:
            qs = qs.filter(id=document_id)
        elif collection_id:
            qs = qs.filter(collection_id=collection_id)

        return list(qs.values_list('title', flat=True)[:5])

    def retrieve(
        self,
        query: str,
        user=None,
        category_filter: str = None,
        scope: str = 'all',
        collection_id: str = None,
        document_id: str = None
    ) -> List[Dict[str, Any]]:
        with rls_context(user=user):
            return self._retrieve_scoped(
                query=query,
                user=user,
                category_filter=category_filter,
                scope=scope,
                collection_id=collection_id,
                document_id=document_id,
            )

    def _retrieve_scoped(
        self,
        query: str,
        user=None,
        category_filter: str = None,
        scope: str = 'all',
        collection_id: str = None,
        document_id: str = None
    ) -> List[Dict[str, Any]]:
        t_start = time.perf_counter()
        if not query or not query.strip():
            return []

        user_id = str(user.id) if (user and user.is_authenticated) else None

        # 1. Retrieval Cache Check (Instant O(1) retrieval for repeated scoped questions)
        cache_key = cache_service.make_retrieval_key(
            query=query,
            user_id=user_id,
            scope=scope,
            collection_id=collection_id,
            document_id=document_id,
            category_filter=category_filter
        )
        cached_results = cache_service.get_cached_retrieval(cache_key)
        if cached_results is not None:
            retrieval_ms = round((time.perf_counter() - t_start) * 1000, 2)
            self.last_metrics = {
                'retrieval_time_ms': retrieval_ms,
                'cache_hit': True,
                'dense_time_ms': 0.0,
                'sparse_time_ms': 0.0,
                'fusion_time_ms': 0.0,
            }
            logger.info(f"[RAG-RETRIEVER] Cache HIT ({retrieval_ms}ms) for query='{query[:40]}' -> {len(cached_results)} chunks")
            return cached_results

        logger.info(f"[RAG-RETRIEVER] Query: '{query[:60]}' | User: {user} | Scope: {scope} | Collection: {collection_id} | Document: {document_id}")

        # 2. Base Document Queryset with strict access and isolation rules
        today = date.today()
        base_qs = Document.objects.filter(
            document_status='indexed'
        ).exclude(document_status='archived').filter(
            Q(effective_until__isnull=True) | Q(effective_until__gte=today)
        )

        if document_id:
            if user and user.is_authenticated:
                doc_qs = base_qs.filter(id=document_id).filter(
                    Q(visibility='published', is_personal=False) | Q(uploaded_by=user)
                )
            else:
                doc_qs = base_qs.filter(id=document_id, visibility='published', is_personal=False)
        elif collection_id:
            if user and user.is_authenticated:
                doc_qs = base_qs.filter(
                    is_personal=True,
                    collection_id=collection_id,
                    uploaded_by=user
                )
            else:
                doc_qs = Document.objects.none()
        elif scope == 'personal_all':
            if user and user.is_authenticated:
                doc_qs = base_qs.filter(
                    is_personal=True,
                    uploaded_by=user
                )
            else:
                doc_qs = Document.objects.none()
        elif scope == 'institutional':
            doc_qs = base_qs.filter(visibility='published', is_personal=False)
        else:
            if user and user.is_authenticated:
                doc_qs = base_qs.filter(
                    Q(visibility='published', is_personal=False) | Q(is_personal=True, uploaded_by=user)
                )
            else:
                doc_qs = base_qs.filter(visibility='published', is_personal=False)

        if category_filter:
            doc_qs = doc_qs.filter(category=category_filter)

        valid_doc_ids = set(doc_qs.values_list('id', flat=True))
        accessible_count = len(valid_doc_ids)
        logger.info(f"[RAG-RETRIEVER] Accessible indexed documents matching scope: {accessible_count}")

        if not valid_doc_ids:
            logger.info("[RAG-RETRIEVER] No active indexed documents found for retrieval.")
            self.last_metrics = {
                'retrieval_time_ms': round((time.perf_counter() - t_start) * 1000, 2),
                'cache_hit': False,
                'dense_time_ms': 0.0,
                'sparse_time_ms': 0.0,
                'fusion_time_ms': 0.0,
            }
            return []

        # 3. Execution: Dense Vector Search & Sparse Keyword Search
        # In SQLite or inside an uncommitted test transaction, run sequentially on the active connection.
        # In PostgreSQL/production outside atomic blocks, run dense + sparse in parallel.
        is_sqlite = 'sqlite' in settings.DATABASES['default']['ENGINE'].lower()
        in_atomic = connections['default'].in_atomic_block
        dense_time_ms = 0.0
        sparse_time_ms = 0.0

        if is_sqlite or in_atomic:
            t0 = time.perf_counter()
            vector_results = self._dense_vector_search(query, valid_doc_ids)
            dense_time_ms = round((time.perf_counter() - t0) * 1000, 2)

            t1 = time.perf_counter()
            keyword_results = self._sparse_keyword_search(query, valid_doc_ids)
            sparse_time_ms = round((time.perf_counter() - t1) * 1000, 2)
        else:
            def _run_dense():
                nonlocal dense_time_ms
                t0 = time.perf_counter()
                try:
                    return self._dense_vector_search(query, valid_doc_ids)
                finally:
                    dense_time_ms = round((time.perf_counter() - t0) * 1000, 2)
                    connections.close_all()

            def _run_sparse():
                nonlocal sparse_time_ms
                t0 = time.perf_counter()
                try:
                    return self._sparse_keyword_search(query, valid_doc_ids)
                finally:
                    sparse_time_ms = round((time.perf_counter() - t0) * 1000, 2)
                    connections.close_all()

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                ctx_dense = contextvars.copy_context()
                ctx_sparse = contextvars.copy_context()
                future_dense = executor.submit(ctx_dense.run, _run_dense)
                future_sparse = executor.submit(ctx_sparse.run, _run_sparse)
                vector_results = future_dense.result()
                keyword_results = future_sparse.result()

        # 4. Reciprocal Rank Fusion (RRF)
        t_fusion = time.perf_counter()
        fused_chunks = self._reciprocal_rank_fusion(vector_results, keyword_results)
        fusion_time_ms = round((time.perf_counter() - t_fusion) * 1000, 2)

        # 5. Filter by minimum similarity and limit to top_k
        final_results = []
        for item in fused_chunks[:self.top_k]:
            if item.get('similarity', 1.0) >= self.min_similarity or item.get('keyword_match', False):
                final_results.append(item)

        top_doc_names = list(dict.fromkeys([item.get('document_title', 'Unknown') for item in final_results]))
        total_retrieval_ms = round((time.perf_counter() - t_start) * 1000, 2)
        logger.info(f"[RAG-RETRIEVER] Retrieved {len(final_results)} chunks across {top_doc_names} in {total_retrieval_ms}ms (dense: {dense_time_ms}ms, sparse: {sparse_time_ms}ms, fusion: {fusion_time_ms}ms)")

        self.last_metrics = {
            'retrieval_time_ms': total_retrieval_ms,
            'cache_hit': False,
            'dense_time_ms': dense_time_ms,
            'sparse_time_ms': sparse_time_ms,
            'fusion_time_ms': fusion_time_ms,
        }

        # Cache retrieval results (1800s TTL)
        cache_service.set_cached_retrieval(cache_key, final_results, timeout=1800)

        return final_results

    def _dense_vector_search(self, query: str, valid_doc_ids: set) -> List[Dict[str, Any]]:
        query_vec = embedding_service.embed_text(query, use_cache=True)
        if not query_vec:
            # Degraded keyword-only mode
            logger.info("[RAG-RETRIEVER] Dense search bypassed; falling back strictly to keyword retrieval.")
            return []

        query_vec_np = np.array(query_vec, dtype=np.float32)

        # If PostgreSQL with pgvector is enabled in database settings:
        if settings.DATABASES['default']['ENGINE'] == 'django.db.backends.postgresql':
            try:
                from pgvector.django import CosineDistance
                chunks = DocumentChunk.objects.filter(
                    document_id__in=valid_doc_ids
                ).annotate(
                    distance=CosineDistance('embedding', query_vec)
                ).order_by('distance')[:self.top_k * 2]

                results = []
                for chunk in chunks:
                    sim = 1.0 - getattr(chunk, 'distance', 1.0)
                    results.append({
                        'chunk': chunk,
                        'similarity': float(sim),
                        'score_type': 'vector'
                    })
                return results
            except Exception as e:
                logger.warning(f"[RAG-RETRIEVER] pgvector query fallback to python similarity: {e}")

        # Python / Numpy Cosine Similarity computation
        chunks = list(DocumentChunk.objects.filter(
            document_id__in=valid_doc_ids
        ).select_related('document'))

        if not chunks:
            return []

        scored_chunks = []
        for chunk in chunks:
            emb = chunk.embedding
            if not emb:
                continue
            emb_np = np.array(emb, dtype=np.float32)
            norm = np.linalg.norm(emb_np)
            if norm > 0:
                emb_norm = emb_np / norm
                sim = float(np.dot(query_vec_np, emb_norm))
                scored_chunks.append({
                    'chunk': chunk,
                    'similarity': sim,
                    'score_type': 'vector'
                })

        scored_chunks.sort(key=lambda x: x['similarity'], reverse=True)
        return scored_chunks[:self.top_k * 2]

    def _sparse_keyword_search(self, query: str, valid_doc_ids: set) -> List[Dict[str, Any]]:
        stop_words = {
            'what', 'when', 'where', 'which', 'who', 'whom', 'how', 'why',
            'this', 'that', 'these', 'those', 'the', 'and', 'but', 'for',
            'with', 'about', 'from', 'into', 'during', 'before', 'after',
            'above', 'below', 'to', 'in', 'out', 'on', 'off', 'over', 'under',
            'can', 'will', 'should', 'would', 'could', 'are', 'is', 'was', 'were'
        }
        keywords = [k.strip().lower() for k in query.split() if len(k.strip()) > 2 and k.strip().lower() not in stop_words]
        if not keywords:
            return []

        query_filter = Q()
        for kw in keywords[:5]:  # limit to top 5 prominent terms
            query_filter |= Q(content__icontains=kw) | Q(document__title__icontains=kw)

        chunks = DocumentChunk.objects.filter(
            document_id__in=valid_doc_ids
        ).filter(query_filter).select_related('document')[:self.top_k * 2]

        results = []
        for chunk in chunks:
            content_lower = chunk.content.lower()
            match_count = sum(content_lower.count(kw) for kw in keywords)
            if match_count > 0:
                results.append({
                    'chunk': chunk,
                    'keyword_score': match_count,
                    'score_type': 'keyword'
                })

        results.sort(key=lambda x: x.get('keyword_score', 0), reverse=True)
        return results

    def _reciprocal_rank_fusion(self, vector_results: List[Dict], keyword_results: List[Dict], k: int = 60) -> List[Dict[str, Any]]:
        rrf_scores = {}
        chunk_map = {}
        sim_map = {}
        keyword_flags = {}

        for rank, item in enumerate(vector_results):
            chunk = item['chunk']
            chunk_id = chunk.id
            chunk_map[chunk_id] = chunk
            sim_map[chunk_id] = item.get('similarity', 0.0)
            rrf_scores[chunk_id] = rrf_scores.get(chunk_id, 0.0) + (1.0 / (k + rank + 1))

        for rank, item in enumerate(keyword_results):
            chunk = item['chunk']
            chunk_id = chunk.id
            chunk_map[chunk_id] = chunk
            keyword_flags[chunk_id] = True
            rrf_scores[chunk_id] = rrf_scores.get(chunk_id, 0.0) + (1.0 / (k + rank + 1))

        ranked_items = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)

        merged = []
        for chunk_id, rrf_score in ranked_items:
            chunk = chunk_map[chunk_id]
            merged.append({
                'chunk_id': str(chunk.id),
                'document_id': str(chunk.document.id),
                'document_title': chunk.document.title,
                'document_version': chunk.document.version,
                'category': chunk.document.category,
                'content': chunk.content,
                'page_number': chunk.page_number,
                'section_title': chunk.section_title,
                'similarity': sim_map.get(chunk_id, 0.0),
                'rrf_score': rrf_score,
                'keyword_match': keyword_flags.get(chunk_id, False)
            })

        return merged

retriever = HybridRetriever()
