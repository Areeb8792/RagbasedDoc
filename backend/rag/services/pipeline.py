import time
import logging
from typing import Dict, Any, List, Generator, Tuple
from .retriever import retriever
from .gemini_service import gemini_service, AIQuotaExceededError
from analytics.models import KnowledgeGap

logger = logging.getLogger(__name__)

class RAGPipeline:
    """
    Core RAG Engine Orchestrator:
    Query -> Hybrid Retrieval -> Context Building -> Grounded Generation ->
    Citation Resolution -> Knowledge Gap Recording (if unanswerable) -> Result

    Supports both:
    1. execute() -> synchronous execution with detailed latency profiling breakdown
    2. execute_stream() -> generator yielding status updates, tokens in real time, and final result
    """

    @classmethod
    def _resolve_citations(cls, generation_result: Dict[str, Any], retrieved_chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        insufficient_evidence = generation_result.get('insufficient_evidence', False)
        resolved_citations = []
        if not insufficient_evidence and retrieved_chunks:
            cited_keys = generation_result.get('cited_sources', [])
            for idx, chunk_meta in enumerate(retrieved_chunks):
                source_key = f"source_{idx + 1}"
                if source_key in cited_keys or (not cited_keys and idx == 0):
                    resolved_citations.append({
                        'source_id': source_key,
                        'document_id': chunk_meta['document_id'],
                        'document_title': chunk_meta['document_title'],
                        'document_version': chunk_meta['document_version'],
                        'category': chunk_meta['category'],
                        'chunk_id': chunk_meta['chunk_id'],
                        'page_number': chunk_meta['page_number'],
                        'section_title': chunk_meta['section_title'],
                        'excerpt': chunk_meta['content'][:500] + ('...' if len(chunk_meta['content']) > 500 else ''),
                        'similarity': round(chunk_meta.get('similarity', 0.0), 3)
                    })
        return resolved_citations

    @classmethod
    def _record_knowledge_gap(cls, query: str, category_filter: str = None):
        try:
            gap, created = KnowledgeGap.objects.get_or_create(
                query_text=query.strip(),
                defaults={
                    'category': category_filter or 'General Policies',
                    'frequency': 1,
                    'status': 'new'
                }
            )
            if not created:
                gap.frequency += 1
                gap.save(update_fields=['frequency', 'updated_at'])
        except Exception as e:
            logger.error(f"[RAG-PIPELINE] Failed to record knowledge gap: {e}")

    @classmethod
    def execute(
        cls,
        query: str,
        user=None,
        conversation_history: List[Dict[str, str]] = None,
        category_filter: str = None,
        language: str = "English",
        scope: str = "all",
        collection_id: str = None,
        document_id: str = None
    ) -> Dict[str, Any]:
        t_pipeline_start = time.perf_counter()
        username = getattr(user, 'username', 'anonymous') if user else 'anonymous'
        logger.info(f"[RAG-PIPELINE] Execution initiated: query='{query[:60]}' | user='{username}' | scope='{scope}' | col={collection_id} | doc={document_id}")

        # 1. Hybrid Retrieval with Scope Isolation
        t_ret_start = time.perf_counter()
        try:
            retrieved_chunks = retriever.retrieve(
                query=query,
                user=user,
                category_filter=category_filter,
                scope=scope,
                collection_id=collection_id,
                document_id=document_id
            )
        except Exception as e:
            logger.error(f"[RAG-PIPELINE] Retrieval failure for query '{query}': {e}", exc_info=True)
            return {
                'answer': "Retrieval service encountered an error while searching your documents. Please try again.",
                'insufficient_evidence': True,
                'evidence_status': 'retrieval_error',
                'citations': [],
                'follow_up_questions': ["Retry your inquiry"],
                'retrieved_chunks_count': 0,
                'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
                'latency_breakdown': {'retrieval_error': True},
            }

        retrieval_time_ms = round((time.perf_counter() - t_ret_start) * 1000, 2)
        ret_metrics = getattr(retriever, 'last_metrics', {})

        # 2. Grounded Generation
        t_gen_start = time.perf_counter()
        try:
            if not retrieved_chunks:
                pending_titles = retriever.get_pending_document_titles(
                    user=user, collection_id=collection_id, document_id=document_id
                )
                if pending_titles:
                    titles_str = f" ({', '.join(pending_titles)})" if pending_titles else ""
                    generation_result = {
                        'answer': f"Your document{titles_str} is still being processed. Please try again once indexing is complete.",
                        'insufficient_evidence': True,
                        'evidence_status': 'processing',
                        'cited_sources': [],
                        'follow_up_questions': [
                            "Check document status in My Documents",
                            "Retry once indexing is complete"
                        ]
                    }
                else:
                    generation_result = {
                        'answer': "I couldn't find relevant information in your uploaded documents for this question.",
                        'insufficient_evidence': True,
                        'evidence_status': 'not_found',
                        'cited_sources': [],
                        'follow_up_questions': [
                            "Can you clarify or rephrase your question?",
                            "What documents or topics are currently available in this scope?",
                            "How do I upload additional reference materials?"
                        ]
                    }
            else:
                generation_result = gemini_service.generate_grounded_answer(
                    query=query,
                    retrieved_chunks=retrieved_chunks,
                    conversation_history=conversation_history,
                    language=language,
                    user=user,
                )
        except AIQuotaExceededError:
            raise
        except Exception as e:
            logger.error(f"[RAG-PIPELINE] LLM generation failure: {type(e).__name__}", exc_info=True)
            return {
                'answer': "An error occurred while generating the answer. Please click retry to generate again.",
                'insufficient_evidence': True,
                'evidence_status': 'generation_error',
                'citations': [],
                'follow_up_questions': ["Retry generation"],
                'retrieved_chunks_count': len(retrieved_chunks),
                'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
            }

        generation_time_ms = round((time.perf_counter() - t_gen_start) * 1000, 2)

        answer_text = (generation_result.get('answer') or '').strip()
        if not answer_text:
            if generation_result.get('insufficient_evidence'):
                answer_text = "I couldn't find relevant information in your uploaded documents for this question."
            else:
                answer_text = "No response content could be generated for this question. Please try asking again."
            generation_result['answer'] = answer_text

        insufficient_evidence = generation_result.get('insufficient_evidence', False)

        # 3. Citation Resolution
        t_cit_start = time.perf_counter()
        resolved_citations = cls._resolve_citations(generation_result, retrieved_chunks)
        citation_time_ms = round((time.perf_counter() - t_cit_start) * 1000, 2)

        # 4. Knowledge Gap Recording (strictly institutional scope only; never 'all' or personal)
        if (
            insufficient_evidence
            and generation_result.get('evidence_status') == 'not_found'
            and scope == 'institutional'
            and not collection_id
            and not document_id
        ):
            cls._record_knowledge_gap(query, category_filter)

        total_latency_ms = round((time.perf_counter() - t_pipeline_start) * 1000, 2)

        breakdown = {
            'total_pipeline_ms': total_latency_ms,
            'retrieval_ms': retrieval_time_ms,
            'generation_ms': generation_time_ms,
            'citation_resolution_ms': citation_time_ms,
            'dense_search_ms': ret_metrics.get('dense_time_ms', 0.0),
            'sparse_search_ms': ret_metrics.get('sparse_time_ms', 0.0),
            'fusion_ms': ret_metrics.get('fusion_time_ms', 0.0),
            'retrieval_cache_hit': ret_metrics.get('cache_hit', False)
        }

        logger.info(f"[RAG-PIPELINE] Completed in {total_latency_ms}ms (retrieval: {retrieval_time_ms}ms, generation: {generation_time_ms}ms): answer_length={len(answer_text)} chars | citations={len(resolved_citations)}")

        return {
            'answer': answer_text,
            'insufficient_evidence': insufficient_evidence,
            'evidence_status': generation_result.get('evidence_status', 'fully_supported'),
            'citations': resolved_citations,
            'follow_up_questions': generation_result.get('follow_up_questions', []),
            'retrieved_chunks_count': len(retrieved_chunks),
            'response_time_ms': total_latency_ms,
            'latency_breakdown': breakdown,
        }

    @classmethod
    def execute_stream(
        cls,
        query: str,
        user=None,
        conversation_history: List[Dict[str, str]] = None,
        category_filter: str = None,
        language: str = "English",
        scope: str = "all",
        collection_id: str = None,
        document_id: str = None
    ) -> Generator[Tuple[str, Any], None, None]:
        t_pipeline_start = time.perf_counter()
        username = getattr(user, 'username', 'anonymous') if user else 'anonymous'
        logger.info(f"[RAG-PIPELINE-STREAM] Stream started: user='{username}' | scope='{scope}' | query_len={len(query or '')}")

        yield ('status', 'Searching documents...')

        # 1. Retrieval
        t_ret_start = time.perf_counter()
        try:
            retrieved_chunks = retriever.retrieve(
                query=query,
                user=user,
                category_filter=category_filter,
                scope=scope,
                collection_id=collection_id,
                document_id=document_id
            )
        except Exception as e:
            logger.error(f"[RAG-PIPELINE-STREAM] Retrieval failure: {e}", exc_info=True)
            yield ('complete', {
                'answer': "Retrieval service encountered an error while searching your documents. Please try again.",
                'insufficient_evidence': True,
                'evidence_status': 'retrieval_error',
                'citations': [],
                'follow_up_questions': ["Retry your inquiry"],
                'retrieved_chunks_count': 0,
                'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
            })
            return

        retrieval_time_ms = round((time.perf_counter() - t_ret_start) * 1000, 2)
        ret_metrics = getattr(retriever, 'last_metrics', {})

        if not retrieved_chunks:
            pending_titles = retriever.get_pending_document_titles(
                user=user, collection_id=collection_id, document_id=document_id
            )
            if pending_titles:
                titles_str = f" ({', '.join(pending_titles)})" if pending_titles else ""
                ans = f"Your document{titles_str} is still being processed. Please try again once indexing is complete."
                yield ('token', ans)
                yield ('complete', {
                    'answer': ans,
                    'insufficient_evidence': True,
                    'evidence_status': 'processing',
                    'citations': [],
                    'follow_up_questions': ["Check document status in My Documents"],
                    'retrieved_chunks_count': 0,
                    'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
                })
            else:
                ans = "I couldn't find relevant information in your uploaded documents for this question."
                if scope == 'institutional' and not collection_id and not document_id:
                    cls._record_knowledge_gap(query, category_filter)
                yield ('token', ans)
                yield ('complete', {
                    'answer': ans,
                    'insufficient_evidence': True,
                    'evidence_status': 'not_found',
                    'citations': [],
                    'follow_up_questions': [
                        "Can you clarify or rephrase your question?",
                        "What documents or topics are currently available in this scope?",
                        "How do I upload additional reference materials?"
                    ],
                    'retrieved_chunks_count': 0,
                    'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
                })
            return

        yield ('status', f'Found {len(retrieved_chunks)} relevant references. Generating answer...')

        # 2. Grounded Streaming Generation
        t_gen_start = time.perf_counter()
        final_gen_result = None

        try:
            stream_gen = gemini_service.generate_grounded_answer_stream(
                query=query,
                retrieved_chunks=retrieved_chunks,
                conversation_history=conversation_history,
                language=language,
                user=user,
            )

            for event_type, payload in stream_gen:
                if event_type == 'token':
                    yield ('token', payload)
                elif event_type == 'complete':
                    final_gen_result = payload

        except Exception as e:
            logger.error(f"[RAG-PIPELINE-STREAM] Streaming generation error: {e}", exc_info=True)
            yield ('complete', {
                'answer': "An error occurred while generating the answer. Please click retry.",
                'insufficient_evidence': True,
                'evidence_status': 'generation_error',
                'citations': [],
                'follow_up_questions': ["Retry generation"],
                'retrieved_chunks_count': len(retrieved_chunks),
                'response_time_ms': round((time.perf_counter() - t_pipeline_start) * 1000, 2),
            })
            return

        if not final_gen_result:
            final_gen_result = {
                'answer': 'No response content could be generated.',
                'insufficient_evidence': True,
                'evidence_status': 'generation_error',
                'cited_sources': [],
                'follow_up_questions': []
            }

        generation_time_ms = round((time.perf_counter() - t_gen_start) * 1000, 2)

        # 3. Citation Resolution
        t_cit_start = time.perf_counter()
        resolved_citations = cls._resolve_citations(final_gen_result, retrieved_chunks)
        citation_time_ms = round((time.perf_counter() - t_cit_start) * 1000, 2)

        total_latency_ms = round((time.perf_counter() - t_pipeline_start) * 1000, 2)

        breakdown = {
            'total_pipeline_ms': total_latency_ms,
            'retrieval_ms': retrieval_time_ms,
            'generation_ms': generation_time_ms,
            'citation_resolution_ms': citation_time_ms,
            'dense_search_ms': ret_metrics.get('dense_time_ms', 0.0),
            'sparse_search_ms': ret_metrics.get('sparse_time_ms', 0.0),
            'fusion_ms': ret_metrics.get('fusion_time_ms', 0.0),
            'retrieval_cache_hit': ret_metrics.get('cache_hit', False)
        }

        yield ('complete', {
            'answer': final_gen_result.get('answer', ''),
            'insufficient_evidence': final_gen_result.get('insufficient_evidence', False),
            'evidence_status': final_gen_result.get('evidence_status', 'fully_supported'),
            'citations': resolved_citations,
            'follow_up_questions': final_gen_result.get('follow_up_questions', []),
            'retrieved_chunks_count': len(retrieved_chunks),
            'response_time_ms': total_latency_ms,
            'latency_breakdown': breakdown,
        })
