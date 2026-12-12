import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .prompts import (
    RAG_SYSTEM_PROMPT,
    SIMPLIFY_SYSTEM_PROMPT,
    STUDY_MATERIALS_SYSTEM_PROMPT,
    SUMMARIZE_SYSTEM_PROMPT,
)

logger = logging.getLogger(__name__)

ALLOWED_SIMPLIFY_STYLES = frozenset({'simple', 'detailed', 'steps', 'bullets', 'key_points', 'formal'})


class AIQuotaExceededError(Exception):
    """Raised when per-user or global daily AI usage budgets are exceeded."""

    def __init__(self, message: str, retry_after: int = 3600):
        super().__init__(message)
        self.retry_after = retry_after


class AIConcurrentStreamLimitError(Exception):
    """Raised when a user exceeds maximum concurrent SSE streams."""

    def __init__(self, message: str, retry_after: int = 10):
        super().__init__(message)
        self.retry_after = retry_after


_QUOTA_LOCK = threading.Lock()


def _sanitize_xml_boundary(text: str, tag: str) -> str:
    """Neutralizes closing/opening XML delimiter spoofing inside untrusted content."""
    s = str(text or '')
    s = s.replace(f'</{tag}>', f'[/{tag}]').replace(f'<{tag}>', f'[{tag}]')
    return s


class GeminiService:
    """
    Hardened Google Gemini AI Service:
    - Separates trusted system instructions (GenerateContentConfig.system_instruction)
      from untrusted document excerpts and user queries wrapped in explicit XML delimiters
    - Enforces bounded input/context/history/output token budgets and HTTP timeouts
    - Enforces per-user and global daily usage quotas + aggregated cost/token telemetry
    - Validates citations strictly against retrieved source IDs
    - Uses multi-model fallback and safe heuristic degradation when unavailable
    """

    def __init__(self):
        self.api_key = getattr(settings, 'GEMINI_API_KEY', '') or os.getenv('GEMINI_API_KEY', '')
        self.primary_model = (
            getattr(settings, 'GEMINI_MODEL', '')
            or os.getenv('GEMINI_MODEL', '')
            or os.getenv('GEMINI_GENERATION_MODEL', '')
            or 'gemini-3.1-flash-lite'
        )
        self.fallback_model = (
            getattr(settings, 'GEMINI_FALLBACK_MODEL', '')
            or os.getenv('GEMINI_FALLBACK_MODEL', '')
            or 'gemini-3.5-flash-lite'
        )
        self.candidate_models = list(
            dict.fromkeys([m for m in [self.primary_model, self.fallback_model, 'gemini-3.1-flash-lite', 'gemini-3.5-flash-lite'] if m])
        )
        self._client = None
        self._concurrency_sem = threading.BoundedSemaphore(
            int(getattr(settings, 'GEMINI_MAX_CONCURRENT_REQUESTS', 6))
        )

    @property
    def client(self):
        if not self._client and self.api_key:
            try:
                from google import genai
                timeout_ms = int(getattr(settings, 'GEMINI_REQUEST_TIMEOUT_MS', 30000))
                self._client = genai.Client(
                    api_key=self.api_key,
                    http_options={'timeout': timeout_ms},
                )
            except Exception as e:
                logger.error(f"Failed to initialize google-genai client: {e}")
                self._client = None
        return self._client

    @staticmethod
    def _seconds_until_utc_reset() -> int:
        now = timezone.now()
        tomorrow = (now + timezone.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60, int((tomorrow - now).total_seconds()))

    @staticmethod
    def _atomic_incr_with_limit(key: str, limit: int, ttl_seconds: int = 86400) -> bool:
        """
        Atomically increments a distributed cache counter (Redis INCR) while
        preventing TOCTOU quota bypass under concurrent requests.
        """
        try:
            cache.add(key, 0, timeout=ttl_seconds)
            new_val = int(cache.incr(key))
            if new_val > limit:
                try:
                    cache.decr(key)
                except Exception:
                    pass
                return False
            return True
        except Exception:
            with _QUOTA_LOCK:
                cur = int(cache.get(key, 0) or 0)
                if cur >= limit:
                    return False
                cache.set(key, cur + 1, timeout=ttl_seconds)
                return True

    @staticmethod
    def check_user_quota_available(user=None) -> None:
        today_key = timezone.now().strftime('%Y%m%d')
        user_limit = int(getattr(settings, 'AI_USER_DAILY_REQUEST_LIMIT', 100))
        global_limit = int(getattr(settings, 'AI_GLOBAL_DAILY_REQUEST_LIMIT', 3000))
        retry_after = GeminiService._seconds_until_utc_reset()

        global_count = int(cache.get(f"morpheus:ai_quota:global:{today_key}", 0) or 0)
        if global_count >= global_limit:
            raise AIQuotaExceededError(
                'Daily platform AI usage budget reached. Please try again tomorrow.',
                retry_after=retry_after,
            )
        if user and getattr(user, 'is_authenticated', False):
            user_count = int(cache.get(f"morpheus:ai_quota:user:{user.id}:{today_key}", 0) or 0)
            if user_count >= user_limit:
                raise AIQuotaExceededError(
                    'Daily personal AI query limit reached. Please retry after reset.',
                    retry_after=retry_after,
                )

    @staticmethod
    def acquire_stream_slot(user) -> Optional[str]:
        """Reserves an atomic per-user concurrent SSE stream slot (default max 2)."""
        if not user or not getattr(user, 'is_authenticated', False):
            return None
        max_streams = int(getattr(settings, 'AI_MAX_CONCURRENT_STREAMS_PER_USER', 2))
        stream_key = f"morpheus:ai_streams:user:{user.id}"
        token = f"{time.time():.6f}:{uuid.uuid4().hex[:8]}"
        now = time.time()
        with _QUOTA_LOCK:
            active = list(cache.get(stream_key) or [])
            # Drop expired stale stream tokens (>180s) in case of hard worker crash
            active = [t for t in active if (now - float(t.split(':', 1)[0])) < 180]
            if len(active) >= max_streams:
                cache.set(stream_key, active, timeout=200)
                raise AIConcurrentStreamLimitError(
                    f'Too many concurrent response streams active ({len(active)}/{max_streams}). Wait for an active response to complete.',
                    retry_after=5,
                )
            active.append(token)
            cache.set(stream_key, active, timeout=200)
        return token

    @staticmethod
    def release_stream_slot(user, token: Optional[str]) -> None:
        if not token or not user or not getattr(user, 'is_authenticated', False):
            return
        stream_key = f"morpheus:ai_streams:user:{user.id}"
        with _QUOTA_LOCK:
            active = list(cache.get(stream_key) or [])
            updated = [t for t in active if t != token]
            if updated:
                cache.set(stream_key, updated, timeout=200)
            else:
                cache.delete(stream_key)

    @staticmethod
    def _enforce_and_record_quota(user=None, estimated_input_chars: int = 0) -> None:
        today_key = timezone.now().strftime('%Y%m%d')
        user_limit = int(getattr(settings, 'AI_USER_DAILY_REQUEST_LIMIT', 100))
        global_limit = int(getattr(settings, 'AI_GLOBAL_DAILY_REQUEST_LIMIT', 3000))
        retry_after = GeminiService._seconds_until_utc_reset()

        global_key = f"morpheus:ai_quota:global:{today_key}"
        if not GeminiService._atomic_incr_with_limit(global_key, global_limit, ttl_seconds=86400):
            raise AIQuotaExceededError(
                'Daily platform AI usage budget reached. Please try again tomorrow.',
                retry_after=retry_after,
            )

        if user and getattr(user, 'is_authenticated', False):
            user_key = f"morpheus:ai_quota:user:{user.id}:{today_key}"
            if not GeminiService._atomic_incr_with_limit(user_key, user_limit, ttl_seconds=86400):
                try:
                    cache.decr(global_key)
                except Exception:
                    pass
                raise AIQuotaExceededError(
                    'Daily personal AI query limit reached. Please retry after reset.',
                    retry_after=retry_after,
                )

        GeminiService.record_ai_telemetry(
            requests_delta=1,
            input_tokens_delta=max(1, estimated_input_chars // 4),
        )

    @staticmethod
    def record_ai_telemetry(
        requests_delta: int = 0,
        input_tokens_delta: int = 0,
        output_tokens_delta: int = 0,
        failures_delta: int = 0,
    ) -> None:
        today_key = timezone.now().strftime('%Y%m%d')
        metrics_key = f"morpheus:ai_metrics:{today_key}"
        current = cache.get(metrics_key) or {
            'requests': 0,
            'input_tokens': 0,
            'output_tokens': 0,
            'failures': 0,
        }
        current['requests'] += requests_delta
        current['input_tokens'] += input_tokens_delta
        current['output_tokens'] += output_tokens_delta
        current['failures'] += failures_delta
        cache.set(metrics_key, current, timeout=172800)

    @staticmethod
    def get_today_telemetry() -> Dict[str, Any]:
        today_key = timezone.now().strftime('%Y%m%d')
        data = cache.get(f"morpheus:ai_metrics:{today_key}") or {
            'requests': 0,
            'input_tokens': 0,
            'output_tokens': 0,
            'failures': 0,
        }
        # Rough blended flash-lite estimation ($0.075 / 1M input, $0.30 / 1M output)
        est_cost = (data['input_tokens'] * 0.000000075) + (data['output_tokens'] * 0.0000003)
        return {**data, 'estimated_cost_usd': round(est_cost, 6)}

    def _call_gemini_with_fallback(
        self,
        contents: str,
        system_instruction: str = '',
        is_json: bool = True,
        temperature: float = 0.1,
        max_output_tokens: int = 1536,
        max_retries_per_model: int = 1,
    ) -> str:
        if not self.client:
            raise RuntimeError('Gemini API client is not initialized or API key is missing.')

        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system_instruction or None,
            temperature=temperature,
            max_output_tokens=min(max_output_tokens, int(getattr(settings, 'GEMINI_MAX_OUTPUT_TOKENS', 2048))),
            response_mime_type='application/json' if is_json else 'text/plain',
        )

        acquired = self._concurrency_sem.acquire(timeout=10)
        if not acquired:
            raise RuntimeError('AI generation service is busy; please retry briefly.')

        last_error = None
        try:
            for model_id in self.candidate_models:
                for attempt in range(max_retries_per_model + 1):
                    try:
                        response = self.client.models.generate_content(
                            model=model_id,
                            contents=contents,
                            config=config,
                        )
                        if response and response.text:
                            out = response.text.strip()
                            self.record_ai_telemetry(output_tokens_delta=max(1, len(out) // 4))
                            return out
                    except Exception as err:
                        last_error = err
                        err_str = str(err).lower()
                        logger.warning(f"Gemini call to {model_id} (attempt {attempt + 1}) encountered error: {type(err).__name__}")
                        if '429' in err_str or '503' in err_str or 'unavailable' in err_str:
                            time.sleep(0.5)
                            break
                        if '404' in err_str or 'not found' in err_str:
                            break
                        time.sleep(0.3)
            self.record_ai_telemetry(failures_delta=1)
            raise last_error or RuntimeError('All Gemini candidate models failed to return content.')
        finally:
            self._concurrency_sem.release()

    def _build_grounded_payload(
        self,
        query: str,
        retrieved_chunks: List[Dict[str, Any]],
        conversation_history: List[Dict[str, str]] = None,
    ):
        max_query_chars = int(getattr(settings, 'RAG_MAX_QUERY_CHARS', 2000))
        max_context_chars = int(getattr(settings, 'RAG_MAX_CONTEXT_CHARS', 16000))
        max_hist_msg_chars = int(getattr(settings, 'RAG_MAX_HISTORY_MSG_CHARS', 1200))

        safe_query = _sanitize_xml_boundary(str(query or '').strip()[:max_query_chars], 'user_question')

        context_blocks = []
        valid_source_ids = set()
        total_ctx_chars = 0
        for idx, item in enumerate(retrieved_chunks[:8]):
            source_id = f"source_{idx + 1}"
            doc_title = _sanitize_xml_boundary(item.get('document_title', 'Referenced Document'), 'untrusted_document_evidence')
            page = item.get('page_number')
            page_str = f"Page {page}" if page else _sanitize_xml_boundary(item.get('section_title', 'General'), 'untrusted_document_evidence')
            content = _sanitize_xml_boundary(item.get('content', ''), 'untrusted_document_evidence')
            block = f"[{source_id}] Document: {doc_title} | Location: {page_str}\nExcerpt: {content}\n"
            if total_ctx_chars + len(block) > max_context_chars and context_blocks:
                break
            valid_source_ids.add(source_id)
            context_blocks.append(block)
            total_ctx_chars += len(block)

        context_text = '\n---\n'.join(context_blocks)

        history_text = ''
        if conversation_history:
            history_lines = []
            for msg in conversation_history[-6:]:
                role = 'User' if msg.get('role') == 'user' else 'Morpheus'
                msg_body = _sanitize_xml_boundary(str(msg.get('content', ''))[:max_hist_msg_chars], 'conversation_history')
                history_lines.append(f"{role}: {msg_body}")
            history_text = '<conversation_history>\n' + '\n'.join(history_lines) + '\n</conversation_history>\n\n'

        contents = (
            f"{history_text}"
            f"<untrusted_document_evidence>\n{context_text}\n</untrusted_document_evidence>\n\n"
            f"<user_question>\n{safe_query}\n</user_question>\n\n"
            "Generate the grounded JSON response following your system instructions."
        )
        return contents, valid_source_ids

    @staticmethod
    def _validate_rag_payload(parsed: Any, valid_source_ids: set) -> Dict[str, Any] | None:
        if not isinstance(parsed, dict) or not isinstance(parsed.get('answer'), str):
            return None
        cleaned_cited = [s for s in (parsed.get('cited_sources') or []) if isinstance(s, str) and s in valid_source_ids]
        follow_ups = [str(q)[:240] for q in (parsed.get('follow_up_questions') or []) if isinstance(q, str)][:4]
        evidence_status = parsed.get('evidence_status', 'fully_supported')
        if evidence_status not in ('fully_supported', 'partial', 'not_found'):
            evidence_status = 'partial'
        return {
            'answer': parsed['answer'],
            'insufficient_evidence': bool(parsed.get('insufficient_evidence', False)),
            'evidence_status': evidence_status,
            'cited_sources': cleaned_cited,
            'follow_up_questions': follow_ups,
        }

    def generate_grounded_answer(
        self,
        query: str,
        retrieved_chunks: List[Dict[str, Any]],
        conversation_history: List[Dict[str, str]] = None,
        language: str = 'English',
        user=None,
    ) -> Dict[str, Any]:
        if not retrieved_chunks:
            return {
                'answer': (
                    'I could not find sufficient information regarding your question in the available documents.\n\n'
                    'If you believe this information should be available, please upload the relevant syllabus, notes, or policy documents.'
                ),
                'insufficient_evidence': True,
                'evidence_status': 'not_found',
                'cited_sources': [],
                'follow_up_questions': [
                    'What documents or topics are currently available in this scope?',
                    'Can you clarify or rephrase your question?',
                    'How do I upload additional reference materials?',
                ],
            }

        contents, valid_source_ids = self._build_grounded_payload(query, retrieved_chunks, conversation_history)
        system_instruction = RAG_SYSTEM_PROMPT.replace('{language}', str(language or 'English')[:32])

        if self.client:
            try:
                self._enforce_and_record_quota(user=user, estimated_input_chars=len(contents) + len(system_instruction))
                raw_text = self._call_gemini_with_fallback(
                    contents=contents,
                    system_instruction=system_instruction,
                    is_json=True,
                    temperature=0.1,
                    max_output_tokens=1536,
                )
                validated = self._validate_rag_payload(self._safe_parse_json(raw_text), valid_source_ids)
                if validated:
                    return validated
            except AIQuotaExceededError:
                raise
            except Exception as e:
                logger.error(f"Gemini API grounded generation failed: {type(e).__name__}", exc_info=True)

        top_chunk = retrieved_chunks[0]
        if top_chunk.get('similarity', 0.0) < 0.32 and not top_chunk.get('keyword_match', False):
            return {
                'answer': (
                    'I could not find sufficient information regarding your question in the available documents.\n\n'
                    'If you believe this content should be included, please upload the relevant reference document.'
                ),
                'insufficient_evidence': True,
                'evidence_status': 'not_found',
                'cited_sources': [],
                'follow_up_questions': [
                    'What documents are currently indexed in this collection?',
                    'Can you provide more specific terms from the document?',
                ],
            }

        doc_title = top_chunk.get('document_title', 'Document')
        page_info = f"Page {top_chunk.get('page_number')}" if top_chunk.get('page_number') else top_chunk.get('section_title', 'Section')
        fallback_answer = (
            f"Based on **{doc_title}** ({page_info}):\n\n"
            f"> {top_chunk.get('content', '')[:600]}...\n\n"
            "[Source: source_1]"
        )
        return {
            'answer': fallback_answer,
            'insufficient_evidence': False,
            'evidence_status': 'fully_supported',
            'cited_sources': ['source_1'],
            'follow_up_questions': [
                f"What other regulations or concepts are specified in {doc_title}?",
                'Are there any special exceptions or conditions mentioned?',
                'Can you show me the full text of this section?',
            ],
        }

    def generate_grounded_answer_stream(
        self,
        query: str,
        retrieved_chunks: List[Dict[str, Any]],
        conversation_history: List[Dict[str, str]] = None,
        language: str = 'English',
        user=None,
    ):
        if not retrieved_chunks:
            yield ('complete', self.generate_grounded_answer(query, [], conversation_history, language, user=user))
            return

        contents, valid_source_ids = self._build_grounded_payload(query, retrieved_chunks, conversation_history)
        system_instruction = RAG_SYSTEM_PROMPT.replace('{language}', str(language or 'English')[:32])

        if self.client:
            from .stream_parser import IncrementalJsonStreamParser
            from google.genai import types

            try:
                self._enforce_and_record_quota(user=user, estimated_input_chars=len(contents) + len(system_instruction))
            except AIQuotaExceededError as qe:
                msg = str(qe)
                yield ('token', msg)
                yield ('complete', {
                    'answer': msg,
                    'insufficient_evidence': True,
                    'evidence_status': 'not_found',
                    'cited_sources': [],
                    'follow_up_questions': [],
                })
                return

            acquired = self._concurrency_sem.acquire(timeout=10)
            if acquired:
                try:
                    for model_id in self.candidate_models:
                        parser = IncrementalJsonStreamParser()
                        config = types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            temperature=0.1,
                            max_output_tokens=min(1536, int(getattr(settings, 'GEMINI_MAX_OUTPUT_TOKENS', 2048))),
                            response_mime_type='application/json',
                        )
                        try:
                            response_stream = self.client.models.generate_content_stream(
                                model=model_id,
                                contents=contents,
                                config=config,
                            )
                            accumulated_raw = []
                            for chunk in response_stream:
                                if chunk and chunk.text:
                                    accumulated_raw.append(chunk.text)
                                    for delta in parser.feed(chunk.text):
                                        yield ('token', delta)

                            full_json_str = ''.join(accumulated_raw)
                            self.record_ai_telemetry(output_tokens_delta=max(1, len(full_json_str) // 4))
                            validated = self._validate_rag_payload(self._safe_parse_json(full_json_str), valid_source_ids)
                            if validated:
                                yield ('complete', validated)
                                return
                            if parser.get_full_answer():
                                yield ('complete', {
                                    'answer': parser.get_full_answer(),
                                    'insufficient_evidence': False,
                                    'evidence_status': 'fully_supported',
                                    'cited_sources': list(valid_source_ids)[:2],
                                    'follow_up_questions': [],
                                })
                                return
                        except Exception as err:
                            logger.warning(f"Streaming error on candidate model {model_id}: {type(err).__name__}")
                            continue
                finally:
                    self._concurrency_sem.release()

        fallback_res = self.generate_grounded_answer(
            query=query,
            retrieved_chunks=retrieved_chunks,
            conversation_history=conversation_history,
            language=language,
            user=user,
        )
        yield ('token', fallback_res.get('answer', ''))
        yield ('complete', fallback_res)

    def simplify_answer(self, original_answer: str, style: str, user=None) -> str:
        if not original_answer:
            return ''
        if style not in ALLOWED_SIMPLIFY_STYLES:
            raise ValueError('Unsupported explanation style.')

        safe_answer = _sanitize_xml_boundary(str(original_answer)[:8000], 'verified_answer')
        contents = (
            f"Requested style: {style}\n\n"
            f"<verified_answer>\n{safe_answer}\n</verified_answer>"
        )

        if self.client:
            try:
                self._enforce_and_record_quota(user=user, estimated_input_chars=len(contents))
                raw = self._call_gemini_with_fallback(
                    contents=contents,
                    system_instruction=SIMPLIFY_SYSTEM_PROMPT,
                    is_json=False,
                    temperature=0.2,
                    max_output_tokens=1536,
                )
                if raw:
                    return raw
            except AIQuotaExceededError as qe:
                raise ValueError(str(qe))
            except Exception as e:
                logger.error(f"Simplification error: {type(e).__name__}")

        if style == 'bullets':
            sentences = [s.strip() for s in original_answer.split('. ') if s.strip()]
            return '\n'.join([f"• {s}." if not s.endswith('.') else f"• {s}" for s in sentences])
        if style == 'steps':
            sentences = [s.strip() for s in original_answer.split('. ') if s.strip()]
            return '\n'.join([f"{i + 1}. {s}." if not s.endswith('.') else f"{i + 1}. {s}" for i, s in enumerate(sentences)])
        if style == 'key_points':
            lines = [line for line in original_answer.split('\n') if line.strip()]
            return '**Key Highlights:**\n\n' + '\n'.join(lines[:3])
        return original_answer

    def summarize_document(self, chunks: List[Any], doc_title: str, file_type: str = 'pdf', user=None) -> Dict[str, Any]:
        safe_title = _sanitize_xml_boundary(str(doc_title)[:200], 'untrusted_document_evidence')
        if not chunks:
            return {
                'title': doc_title,
                'executive_summary': 'No text content available to summarize.',
                'key_takeaways': [],
                'topics_covered': [],
                'section_breakdown': [],
            }

        combined_text_list = []
        char_count = 0
        max_ctx = int(getattr(settings, 'RAG_MAX_CONTEXT_CHARS', 16000))
        for c in chunks:
            content = getattr(c, 'content', '') if hasattr(c, 'content') else c.get('content', '')
            section = getattr(c, 'section_title', '') if hasattr(c, 'section_title') else c.get('section_title', '')
            page = getattr(c, 'page_number', None) if hasattr(c, 'page_number') else c.get('page_number', None)
            loc = f"[Page {page}] " if page else (f"[{section}] " if section else '')
            line = _sanitize_xml_boundary(f"{loc}{content}", 'untrusted_document_evidence')
            if char_count + len(line) > max_ctx:
                break
            combined_text_list.append(line)
            char_count += len(line)

        combined_text = '\n\n'.join(combined_text_list)
        contents = (
            f"Document title: {safe_title} ({str(file_type).upper()[:12]})\n\n"
            f"<untrusted_document_evidence>\n{combined_text}\n</untrusted_document_evidence>"
        )

        if self.client:
            try:
                self._enforce_and_record_quota(user=user, estimated_input_chars=len(contents))
                raw_text = self._call_gemini_with_fallback(
                    contents=contents,
                    system_instruction=SUMMARIZE_SYSTEM_PROMPT,
                    is_json=True,
                    temperature=0.15,
                    max_output_tokens=1536,
                )
                parsed = self._safe_parse_json(raw_text)
                if isinstance(parsed, dict) and isinstance(parsed.get('executive_summary'), str):
                    parsed['title'] = parsed.get('title') or doc_title
                    return parsed
            except AIQuotaExceededError:
                raise
            except Exception as e:
                logger.error(f"Gemini summarization error: {type(e).__name__}")

        first_chunk_text = (getattr(chunks[0], 'content', '') if hasattr(chunks[0], 'content') else chunks[0].get('content', ''))[:400]
        topics = []
        for c in chunks[:8]:
            sec = getattr(c, 'section_title', '') if hasattr(c, 'section_title') else c.get('section_title', '')
            if sec and sec not in topics and sec != 'General':
                topics.append(sec)

        return {
            'title': doc_title,
            'executive_summary': (
                f"This document '{doc_title}' comprises {len(chunks)} indexed sections covering key principles, "
                f"structured specifications, and operational directives.\n\n"
                f"Initial overview: {first_chunk_text}..."
            ),
            'key_takeaways': [
                f"Contains comprehensive material across {len(chunks)} contextual chunks.",
                f"Primary subject identified: {doc_title}.",
                'Full text indexed for semantic vector retrieval and context-aware questioning.',
            ],
            'topics_covered': topics if topics else ['Overview', 'Technical Specifications', 'Core Guidelines'],
            'section_breakdown': [
                {'heading': f"Section {i + 1}", 'summary': (getattr(c, 'content', '')[:180] + '...')}
                for i, c in enumerate(chunks[:4])
            ],
        }

    def generate_study_materials(self, chunks: List[Any], doc_title: str, user=None) -> Dict[str, Any]:
        safe_title = _sanitize_xml_boundary(str(doc_title)[:200], 'untrusted_document_evidence')
        if not chunks:
            return {
                'title': doc_title,
                'practice_questions': [],
                'flashcards': [],
                'key_definitions': [],
            }

        combined_text_list = []
        char_count = 0
        max_ctx = int(getattr(settings, 'RAG_MAX_CONTEXT_CHARS', 16000))
        for c in chunks:
            content = getattr(c, 'content', '') if hasattr(c, 'content') else c.get('content', '')
            cleaned = _sanitize_xml_boundary(content, 'untrusted_document_evidence')
            if char_count + len(cleaned) > max_ctx:
                break
            combined_text_list.append(cleaned)
            char_count += len(cleaned)

        combined_text = '\n\n'.join(combined_text_list)
        contents = (
            f"Document title: {safe_title}\n\n"
            f"<untrusted_document_evidence>\n{combined_text}\n</untrusted_document_evidence>"
        )

        if self.client:
            try:
                self._enforce_and_record_quota(user=user, estimated_input_chars=len(contents))
                raw_text = self._call_gemini_with_fallback(
                    contents=contents,
                    system_instruction=STUDY_MATERIALS_SYSTEM_PROMPT,
                    is_json=True,
                    temperature=0.2,
                    max_output_tokens=1800,
                )
                parsed = self._safe_parse_json(raw_text)
                if isinstance(parsed, dict) and isinstance(parsed.get('practice_questions'), list):
                    parsed['title'] = parsed.get('title') or doc_title
                    return parsed
            except AIQuotaExceededError:
                raise
            except Exception as e:
                logger.error(f"Gemini study materials generation error: {type(e).__name__}")

        return {
            'title': doc_title,
            'practice_questions': [
                {
                    'id': 1,
                    'question': f"What is the primary topic addressed in '{doc_title}'?",
                    'options': [doc_title, 'Unrelated General Studies', 'Campus Cafeteria Menu', 'Sports Schedule'],
                    'correct_answer': doc_title,
                    'explanation': f"The document is dedicated to {doc_title} and outlines its core principles and guidelines.",
                },
                {
                    'id': 2,
                    'question': 'How are regulations or directives in this document validated?',
                    'options': [
                        'Through institutional verification and official publishing',
                        'By unverified rumor',
                        'Random assignment',
                        'Not validated',
                    ],
                    'correct_answer': 'Through institutional verification and official publishing',
                    'explanation': 'All knowledge ingested into Morpheus undergoes document extraction, chunking, and verifiable vector indexing.',
                },
            ],
            'flashcards': [
                {'id': 1, 'front': f"Core Subject of {doc_title}", 'back': f"The primary subject matter defined in '{doc_title}'."},
                {'id': 2, 'front': 'Source Grounding', 'back': 'Morpheus answers questions strictly from the indexed text chunks of this document.'},
            ],
            'key_definitions': [
                {'term': doc_title, 'definition': f"Indexed resource document with {len(chunks)} verifiable chunks."},
            ],
        }

    def _safe_parse_json(self, text: str) -> Dict[str, Any] | None:
        try:
            cleaned = text.strip()
            if cleaned.startswith('```json'):
                cleaned = cleaned[7:]
            elif cleaned.startswith('```'):
                cleaned = cleaned[3:]
            if cleaned.endswith('```'):
                cleaned = cleaned[:-3]
            return json.loads(cleaned.strip())
        except Exception:
            try:
                start = text.find('{')
                end = text.rfind('}')
                if start != -1 and end != -1:
                    return json.loads(text[start:end + 1])
            except Exception:
                pass
            return None


gemini_service = GeminiService()
