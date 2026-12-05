import hashlib
import logging
import time
from typing import Optional, List, Dict, Any
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

VERSION_CACHE_KEY = 'morpheus:retrieval_version'


class RAGCacheService:
    """
    Multi-layer caching service with SHA-256 tenant-scoped cache keys:
    - Layer 1: Query Embedding Cache (model + query digest -> 384-d normalized vector)
    - Layer 2: Retrieval Cache (version + user_id + permission scope -> fused chunks)
    - Layer 3: Grounded Answer Cache (strictly bound to user_id, scope, model, and version)
    """

    @classmethod
    def get_version(cls) -> int:
        version = cache.get(VERSION_CACHE_KEY)
        if version is None:
            version = 1
            cache.set(VERSION_CACHE_KEY, version, timeout=None)
        return version

    @classmethod
    def invalidate_retrieval_cache(cls):
        """
        Bumps the global retrieval version so prior retrieval/answer cache keys
        become immediately unreachable in O(1) time without key scanning.
        """
        try:
            new_version = int(time.time() * 1000)
            cache.set(VERSION_CACHE_KEY, new_version, timeout=None)
            logger.info(f"[RAG-CACHE] Retrieval cache invalidated. New version: {new_version}")
        except Exception as e:
            logger.warning(f"[RAG-CACHE] Invalidation failed: {e}")

    @classmethod
    def make_retrieval_key(
        cls,
        query: str,
        user_id: Optional[str] = None,
        scope: str = 'all',
        collection_id: Optional[str] = None,
        document_id: Optional[str] = None,
        category_filter: Optional[str] = None,
    ) -> str:
        version = cls.get_version()
        raw = (
            f"v={version}|q={query.strip().lower()}|u={user_id or 'anon'}"
            f"|s={scope}|c={collection_id or ''}|d={document_id or ''}|cat={category_filter or ''}"
        )
        hashed = hashlib.sha256(raw.encode('utf-8')).hexdigest()
        return f"rag:retrieval:{hashed}"

    @classmethod
    def make_answer_key(
        cls,
        query: str,
        user_id: Optional[str],
        scope: str,
        collection_id: Optional[str],
        document_id: Optional[str],
        category_filter: Optional[str],
        language: str,
        model_id: str,
    ) -> str:
        version = cls.get_version()
        raw = (
            f"v={version}|u={user_id or 'anon'}|s={scope}|c={collection_id or ''}"
            f"|d={document_id or ''}|cat={category_filter or ''}|lang={language}"
            f"|model={model_id}|q={query.strip().lower()}"
        )
        hashed = hashlib.sha256(raw.encode('utf-8')).hexdigest()
        return f"rag:answer:{hashed}"

    @classmethod
    def get_cached_retrieval(cls, cache_key: str) -> Optional[List[Dict[str, Any]]]:
        try:
            return cache.get(cache_key)
        except Exception as e:
            logger.warning(f"[RAG-CACHE] Retrieval cache get error: {e}")
            return None

    @classmethod
    def set_cached_retrieval(cls, cache_key: str, results: List[Dict[str, Any]], timeout: int = 1800):
        try:
            cache.set(cache_key, results, timeout=timeout)
        except Exception as e:
            logger.warning(f"[RAG-CACHE] Retrieval cache set error: {e}")

    @classmethod
    def make_query_embedding_key(cls, query: str) -> str:
        model_name = getattr(settings, 'EMBEDDING_MODEL_NAME', 'sentence-transformers/all-MiniLM-L6-v2')
        norm = f"{model_name}|{query.strip().lower()}"
        return f"rag:qemb:{hashlib.sha256(norm.encode('utf-8')).hexdigest()}"

    @classmethod
    def get_query_embedding(cls, query: str) -> Optional[List[float]]:
        try:
            return cache.get(cls.make_query_embedding_key(query))
        except Exception as e:
            logger.warning(f"[RAG-CACHE] Query embedding cache get error: {e}")
            return None

    @classmethod
    def set_query_embedding(cls, query: str, embedding: List[float], timeout: int = 86400):
        try:
            cache.set(cls.make_query_embedding_key(query), embedding, timeout=timeout)
        except Exception as e:
            logger.warning(f"[RAG-CACHE] Query embedding cache set error: {e}")


cache_service = RAGCacheService()
