import logging
import json
import time
import uuid
from django.core.serializers.json import DjangoJSONEncoder
from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from django.shortcuts import get_object_or_404
from django.http import HttpResponse, StreamingHttpResponse
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from django.conf import settings
from django.db.models import Q

from config.rls import rls_context

logger = logging.getLogger(__name__)

from .models import Conversation, Message, MessageCitation, SavedAnswer
from .serializers import (
    ConversationSerializer, ConversationDetailSerializer,
    MessageSerializer, SavedAnswerSerializer
)
from rag.services.pipeline import RAGPipeline
from rag.services.gemini_service import (
    gemini_service,
    AIQuotaExceededError,
    AIConcurrentStreamLimitError,
)
from documents.models import Document, DocumentChunk, KnowledgeCollection

ALLOWED_CHAT_SCOPES = {'all', 'institutional', 'personal_all', 'collection', 'document'}


def _parse_optional_uuid(raw_value, field_name):
    if not raw_value:
        return None
    try:
        return uuid.UUID(str(raw_value))
    except (ValueError, TypeError):
        raise ValueError(f'Invalid {field_name} identifier.')


def _resolve_chat_targets(user, conversation, request_data):
    """Centralized ownership & scope validation for AskQuestionView and AskQuestionStreamView."""
    raw_scope = (request_data.get('scope') or conversation.scope or 'all').strip()
    if raw_scope not in ALLOWED_CHAT_SCOPES:
        raw_scope = 'all'

    if 'collection_id' in request_data:
        active_collection = _parse_optional_uuid(request_data.get('collection_id'), 'collection_id')
    else:
        active_collection = conversation.collection_id

    if 'document_id' in request_data:
        active_document = _parse_optional_uuid(request_data.get('document_id'), 'document_id')
    else:
        active_document = conversation.document_id

    if active_collection:
        active_collection = get_object_or_404(KnowledgeCollection, id=active_collection, owner=user).id
    if active_document:
        active_document = get_object_or_404(
            Document.objects.filter(Q(visibility='published', is_personal=False) | Q(uploaded_by=user)),
            id=active_document,
        ).id

    if active_document:
        active_scope = 'document'
    elif active_collection:
        active_scope = 'collection'
    else:
        active_scope = raw_scope

    return active_scope, active_collection, active_document

class ConversationListCreateView(generics.ListCreateAPIView):
    serializer_class = ConversationSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['archived']
    search_fields = ['title']
    ordering_fields = ['updated_at', 'created_at', 'title']

    def get_queryset(self):
        return Conversation.objects.filter(user=self.request.user).order_by('-updated_at')

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

class ConversationDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'id'

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return ConversationDetailSerializer
        return ConversationSerializer

    def get_queryset(self):
        return Conversation.objects.filter(user=self.request.user)

class AskQuestionView(APIView):
    """
    Primary Student Chat Endpoint:
    Receives student question, coordinates hybrid RAG retrieval, runs Gemini generation,
    stores user and assistant messages, and creates verified citations.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'chat'

    def post(self, request):
        question = (request.data.get('question') or request.data.get('query') or '').strip()
        if not question:
            return Response({'error': 'Question cannot be empty.'}, status=status.HTTP_400_BAD_REQUEST)
        max_chars = int(getattr(settings, 'RAG_MAX_QUERY_CHARS', 2000))
        if len(question) > max_chars:
            return Response({'error': f'Question exceeds maximum allowed length ({max_chars} characters).'}, status=status.HTTP_400_BAD_REQUEST)

        conversation_id = request.data.get('conversation_id')
        category_filter = request.data.get('category')
        scope = request.data.get('scope', 'all')
        language = request.data.get('language') or getattr(request.user, 'preferred_language', 'English')
        if language == 'hi':
            language = 'Hindi'
        elif language == 'pa':
            language = 'Punjabi'
        elif language == 'en':
            language = 'English'

        if conversation_id:
            try:
                conv_uuid = _parse_optional_uuid(conversation_id, 'conversation_id')
            except ValueError as err:
                return Response({'error': str(err)}, status=status.HTTP_400_BAD_REQUEST)
            conversation = get_object_or_404(Conversation, id=conv_uuid, user=request.user)
            if conversation.title in ['New Academic Inquiry', 'New Conversation']:
                conversation.title = question[:45] + ('...' if len(question) > 45 else '')
                conversation.save(update_fields=['title', 'updated_at'])
        else:
            derived_title = question[:45] + ('...' if len(question) > 45 else '')
            conversation = Conversation.objects.create(
                user=request.user,
                title=derived_title,
                scope=scope if scope in ALLOWED_CHAT_SCOPES else 'all'
            )

        try:
            active_scope, active_collection, active_document = _resolve_chat_targets(
                request.user, conversation, request.data
            )
        except ValueError as err:
            return Response({'error': str(err)}, status=status.HTTP_400_BAD_REQUEST)

        conversation.scope = active_scope
        conversation.collection_id = active_collection
        conversation.document_id = active_document
        conversation.save(update_fields=['scope', 'collection', 'document', 'updated_at'])

        import time
        start_req_time = time.time()
        username = getattr(request.user, 'username', 'anonymous')
        user_role = getattr(request.user, 'role', 'student')
        logger.info(f"[CHAT-API] Request received: user='{username}' (ID: {request.user.id}, role: {user_role}) | query_len={len(question)} | conv_id={conversation_id}")
        logger.info(f"[CHAT-API] Scope selected: scope='{active_scope}' | collection_id={active_collection} | document_id={active_document}")

        try:
            gemini_service.check_user_quota_available(request.user)
        except AIQuotaExceededError as qe:
            resp = Response({'error': str(qe), 'code': 'ai_quota_exceeded'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(qe.retry_after)
            return resp

        # 2. Persist user message
        user_message = Message.objects.create(
            conversation=conversation,
            role='user',
            content=question
        )

        # 3. Fetch past conversation turns for context (most recent 6 turns in chronological order)
        past_messages = list(conversation.messages.exclude(id=user_message.id).order_by('-created_at')[:6])[::-1]
        history_payload = [{'role': m.role, 'content': m.content} for m in past_messages]

        # 4. Execute Grounded RAG Pipeline with Scope Isolation
        try:
            rag_output = RAGPipeline.execute(
                query=question,
                user=request.user,
                conversation_history=history_payload,
                category_filter=category_filter,
                language=language,
                scope=active_scope,
                collection_id=active_collection,
                document_id=active_document
            )
        except AIQuotaExceededError as qe:
            resp = Response({'error': str(qe), 'code': 'ai_quota_exceeded'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(qe.retry_after)
            return resp

        raw_answer = (rag_output.get('answer') or '').strip()
        if not raw_answer:
            if rag_output.get('insufficient_evidence'):
                raw_answer = "I couldn't find relevant information in your uploaded documents for this question."
            else:
                raw_answer = "No response content could be generated for this question. Please try asking again."

        # 5. Persist assistant message
        assistant_message = Message.objects.create(
            conversation=conversation,
            role='assistant',
            content=raw_answer,
            response_status='insufficient_evidence' if rag_output['insufficient_evidence'] else 'success',
            insufficient_evidence=rag_output['insufficient_evidence'],
            model_identifier=getattr(settings, 'GEMINI_MODEL', 'gemini-3.1-flash-lite'),
            response_time_ms=rag_output['response_time_ms'],
            follow_up_suggestions=rag_output['follow_up_questions']
        )

        # 6. Persist verified source citations using batch in_bulk resolution (eliminates N+1 queries)
        citation_instances = []
        raw_citations = rag_output.get('citations', [])
        if raw_citations:
            doc_ids = [c['document_id'] for c in raw_citations if c.get('document_id')]
            chunk_ids = [c['chunk_id'] for c in raw_citations if c.get('chunk_id')]

            doc_map = {str(k): v for k, v in Document.objects.in_bulk(doc_ids).items()}
            chunk_map = {str(c.id): c for c in DocumentChunk.objects.filter(id__in=chunk_ids)} if chunk_ids else {}

            for idx, citation_data in enumerate(raw_citations):
                try:
                    doc_id = str(citation_data.get('document_id'))
                    doc_instance = doc_map.get(doc_id)
                    if not doc_instance:
                        continue

                    chunk_instance = None
                    if citation_data.get('chunk_id'):
                        chunk_instance = chunk_map.get(str(citation_data['chunk_id']))

                    citation_instances.append(MessageCitation(
                        message=assistant_message,
                        document=doc_instance,
                        document_chunk=chunk_instance,
                        citation_order=idx + 1,
                        page_number=citation_data.get('page_number'),
                        section_title=citation_data.get('section_title', '')[:255],
                        excerpt=citation_data.get('excerpt', ''),
                        similarity_score=citation_data.get('similarity', 0.0)
                    ))
                except Exception as e:
                    logger.warning(f"[CHAT-API] Citation serialization skipped for source {idx+1}: {e}")
                    continue

            if citation_instances:
                MessageCitation.objects.bulk_create(citation_instances)

        # Update conversation timestamp and title if it's the first Q&A turn
        conversation.save()  # triggers updated_at auto_now

        # 7. Serialize and return response with complete dual-contract compatibility
        serialized_assistant_message = MessageSerializer(
            assistant_message,
            context={'request': request}
        ).data

        total_latency_ms = int((time.time() - start_req_time) * 1000)
        logger.info(f"[CHAT-API] Response successfully generated in {total_latency_ms}ms (message_id: {assistant_message.id}, citations: {len(citation_instances)}, length: {len(raw_answer)} chars)")

        return Response({
            'success': True,
            'conversation_id': str(conversation.id),
            'conversation_title': conversation.title,
            'message': serialized_assistant_message,
            'message_id': str(assistant_message.id),
            'answer': raw_answer,
            'content': raw_answer,
            'citations': serialized_assistant_message.get('citations', []),
            'follow_up_suggestions': rag_output.get('follow_up_questions', []),
            'insufficient_evidence': rag_output.get('insufficient_evidence', False),
            'evidence_status': rag_output.get('evidence_status', 'fully_supported'),
            'user_message_id': str(user_message.id),
            'response_time_ms': rag_output.get('response_time_ms', 0),
            'latency_breakdown_ms': rag_output.get('latency_breakdown', {}),
        }, status=status.HTTP_200_OK)

class AskQuestionStreamView(APIView):
    """
    Real-Time Server-Sent Events (SSE) Streaming Chat Endpoint:
    Streams response tokens progressively with minimal Time-To-First-Token (TTFT).
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'chat'

    def post(self, request, *args, **kwargs):
        raw_question = request.data.get('question') or request.data.get('query') or ''
        question = str(raw_question).strip()
        if not question:
            return Response(
                {'error': 'Question cannot be empty.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        max_chars = int(getattr(settings, 'RAG_MAX_QUERY_CHARS', 2000))
        if len(question) > max_chars:
            return Response(
                {'error': f'Question exceeds maximum allowed length ({max_chars} characters).'},
                status=status.HTTP_400_BAD_REQUEST
            )

        conversation_id = request.data.get('conversation_id')
        category_filter = request.data.get('category')
        language = request.data.get('language', 'English')

        try:
            gemini_service.check_user_quota_available(request.user)
        except AIQuotaExceededError as qe:
            resp = Response({'error': str(qe), 'code': 'ai_quota_exceeded'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(qe.retry_after)
            return resp

        try:
            stream_slot = gemini_service.acquire_stream_slot(request.user)
        except AIConcurrentStreamLimitError as cle:
            resp = Response({'error': str(cle), 'code': 'concurrent_stream_limit'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(cle.retry_after)
            return resp

        try:
            if conversation_id:
                try:
                    conv_uuid = _parse_optional_uuid(conversation_id, 'conversation_id')
                except ValueError as err:
                    gemini_service.release_stream_slot(request.user, stream_slot)
                    return Response({'error': str(err)}, status=status.HTTP_400_BAD_REQUEST)
                conversation = get_object_or_404(
                    Conversation,
                    id=conv_uuid,
                    user=request.user
                )
            else:
                title = question[:50].strip() + ("..." if len(question) > 50 else "")
                conversation = Conversation.objects.create(
                    user=request.user,
                    title=title
                )

            try:
                active_scope, active_collection, active_document = _resolve_chat_targets(
                    request.user, conversation, request.data
                )
            except ValueError as err:
                gemini_service.release_stream_slot(request.user, stream_slot)
                return Response({'error': str(err)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            gemini_service.release_stream_slot(request.user, stream_slot)
            raise

        conversation.scope = active_scope
        conversation.collection_id = active_collection
        conversation.document_id = active_document
        conversation.save(update_fields=['scope', 'collection', 'document', 'updated_at'])

        # 2. Persist user message
        user_message = Message.objects.create(
            conversation=conversation,
            role='user',
            content=question
        )

        # 3. Fetch past turns (latest 6 in chronological order)
        past_messages = list(conversation.messages.exclude(id=user_message.id).order_by('-created_at')[:6])[::-1]
        history_payload = [{'role': m.role, 'content': m.content} for m in past_messages]

        stream_user = request.user

        def _sse_body():
            with rls_context(user=stream_user):
                try:
                    # Initial connected event
                    init_data = json.dumps({
                        'event': 'connected',
                        'conversation_id': str(conversation.id),
                        'conversation_title': conversation.title,
                        'user_message_id': str(user_message.id)
                    })
                    yield f"data: {init_data}\n\n"

                    final_rag_output = None
                    for event_type, payload in RAGPipeline.execute_stream(
                        query=question,
                        user=stream_user,
                        conversation_history=history_payload,
                        category_filter=category_filter,
                        language=language,
                        scope=active_scope,
                        collection_id=active_collection,
                        document_id=active_document
                    ):
                        if event_type == 'status':
                            event_payload = json.dumps({'event': 'status', 'stage': payload})
                            yield f"data: {event_payload}\n\n"
                        elif event_type == 'token':
                            event_payload = json.dumps({'event': 'token', 'delta': payload})
                            yield f"data: {event_payload}\n\n"
                        elif event_type == 'complete':
                            final_rag_output = payload

                    if not final_rag_output:
                        final_rag_output = {
                            'answer': 'No response generated.',
                            'insufficient_evidence': True,
                            'evidence_status': 'generation_error',
                            'citations': [],
                            'follow_up_questions': [],
                            'response_time_ms': 0
                        }

                    raw_answer = (final_rag_output.get('answer') or '').strip()
                    if not raw_answer:
                        if final_rag_output.get('insufficient_evidence'):
                            raw_answer = "I couldn't find relevant information in your uploaded documents for this question."
                        else:
                            raw_answer = "No response content could be generated for this question. Please try asking again."

                    # Persist assistant message
                    assistant_message = Message.objects.create(
                        conversation=conversation,
                        role='assistant',
                        content=raw_answer,
                        response_status='insufficient_evidence' if final_rag_output.get('insufficient_evidence') else 'success',
                        insufficient_evidence=final_rag_output.get('insufficient_evidence', False),
                        model_identifier=getattr(settings, 'GEMINI_MODEL', 'gemini-3.1-flash-lite'),
                        response_time_ms=final_rag_output.get('response_time_ms', 0),
                        follow_up_suggestions=final_rag_output.get('follow_up_questions', [])
                    )

                    # Batch persist citations
                    citation_instances = []
                    raw_citations = final_rag_output.get('citations', [])
                    if raw_citations:
                        doc_ids = [c['document_id'] for c in raw_citations if c.get('document_id')]
                        chunk_ids = [c['chunk_id'] for c in raw_citations if c.get('chunk_id')]

                        doc_map = {str(k): v for k, v in Document.objects.in_bulk(doc_ids).items()}
                        chunk_map = {str(c.id): c for c in DocumentChunk.objects.filter(id__in=chunk_ids)} if chunk_ids else {}

                        for idx, citation_data in enumerate(raw_citations):
                            try:
                                doc_id = str(citation_data.get('document_id'))
                                doc_instance = doc_map.get(doc_id)
                                if not doc_instance:
                                    continue

                                chunk_instance = None
                                if citation_data.get('chunk_id'):
                                    chunk_instance = chunk_map.get(str(citation_data['chunk_id']))

                                citation_instances.append(MessageCitation(
                                    message=assistant_message,
                                    document=doc_instance,
                                    document_chunk=chunk_instance,
                                    citation_order=idx + 1,
                                    page_number=citation_data.get('page_number'),
                                    section_title=citation_data.get('section_title', '')[:255],
                                    excerpt=citation_data.get('excerpt', ''),
                                    similarity_score=citation_data.get('similarity', 0.0)
                                ))
                            except Exception as e:
                                logger.warning(f"[SSE-STREAM] Citation serialization skipped: {e}")
                                continue

                        if citation_instances:
                            MessageCitation.objects.bulk_create(citation_instances)

                    conversation.save()

                    serialized_assistant_message = MessageSerializer(
                        assistant_message,
                        context={'request': request}
                    ).data

                    final_event = json.dumps({
                        'event': 'complete',
                        'conversation_id': str(conversation.id),
                        'conversation_title': conversation.title,
                        'message': serialized_assistant_message,
                        'message_id': str(assistant_message.id),
                        'answer': raw_answer,
                        'content': raw_answer,
                        'citations': serialized_assistant_message.get('citations', []),
                        'follow_up_suggestions': final_rag_output.get('follow_up_questions', []),
                        'insufficient_evidence': final_rag_output.get('insufficient_evidence', False),
                        'evidence_status': final_rag_output.get('evidence_status', 'fully_supported'),
                        'user_message_id': str(user_message.id),
                        'response_time_ms': final_rag_output.get('response_time_ms', 0),
                        'latency_breakdown_ms': final_rag_output.get('latency_breakdown', {})
                    }, cls=DjangoJSONEncoder)
                    yield f"data: {final_event}\n\n"

                except Exception as stream_err:
                    logger.error(f"[SSE-STREAM] Exception in stream generation: {type(stream_err).__name__}", exc_info=True)
                    err_data = json.dumps({'event': 'error', 'error': 'An error occurred while generating the response.'})
                    yield f"data: {err_data}\n\n"

        def sse_event_stream():
            try:
                yield from _sse_body()
            finally:
                gemini_service.release_stream_slot(stream_user, stream_slot)

        response = StreamingHttpResponse(sse_event_stream(), content_type='text/event-stream')
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'
        return response

class SimplifyMessageView(APIView):
    """
    Transforms an already verified answer into a requested style
    ('simple', 'detailed', 'steps', 'bullets', 'key_points', 'formal')
    without compromising factual fidelity.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'chat'

    def post(self, request, id):
        message = get_object_or_404(Message, id=id, conversation__user=request.user)
        style = (request.data.get('style') or 'simple').strip()
        allowed_styles = {'simple', 'detailed', 'steps', 'bullets', 'key_points', 'formal'}
        if style not in allowed_styles:
            return Response({'error': 'Invalid explanation style requested.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            simplified_text = gemini_service.simplify_answer(message.content, style, user=request.user)
        except ValueError as err:
            return Response({'error': str(err)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return Response({
            'success': True,
            'style': style,
            'simplified_content': simplified_text,
            'original_id': str(message.id)
        })

class SavedAnswerListCreateView(generics.ListCreateAPIView):
    serializer_class = SavedAnswerSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return SavedAnswer.objects.filter(user=self.request.user).select_related('message', 'message__conversation')

    def create(self, request, *args, **kwargs):
        try:
            message_id = _parse_optional_uuid(request.data.get('message_id'), 'message_id')
        except ValueError as err:
            return Response({'error': str(err)}, status=status.HTTP_400_BAD_REQUEST)
        if not message_id:
            return Response({'error': 'message_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get('note', '') or '')[:500]

        message = get_object_or_404(Message, id=message_id, conversation__user=request.user)
        saved_obj, created = SavedAnswer.objects.get_or_create(
            user=request.user,
            message=message,
            defaults={'note': note}
        )

        return Response({
            'success': True,
            'message': 'Answer bookmarked successfully.' if created else 'Answer was already bookmarked.',
            'saved_answer': SavedAnswerSerializer(saved_obj, context={'request': request}).data
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

class SavedAnswerDeleteView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, message_id):
        SavedAnswer.objects.filter(user=request.user, message_id=message_id).delete()
        return Response({'success': True, 'message': 'Bookmark removed.'}, status=status.HTTP_200_OK)

class ExportConversationView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, id):
        conversation = get_object_or_404(Conversation, id=id, user=request.user)
        messages = conversation.messages.all().order_by('created_at')

        lines = [
            f"# G38 AI College Assistant — Conversation Transcript",
            f"**Title:** {conversation.title}",
            f"**Student:** {request.user.username} ({request.user.email})",
            f"**Export Date:** {conversation.updated_at.strftime('%Y-%m-%d %H:%M UTC')}",
            f"{'='*60}\n"
        ]

        for msg in messages:
            role_label = "STUDENT" if msg.role == 'user' else "G38 AI ASSISTANT"
            lines.append(f"### [{role_label}] — {msg.created_at.strftime('%H:%M:%S')}")
            lines.append(msg.content.strip())

            # Citations
            citations = msg.citations.all()
            if citations.exists():
                lines.append("\n**Verified Sources:**")
                for c in citations:
                    page_str = f"Page {c.page_number}" if c.page_number else c.section_title
                    lines.append(f"- *{c.document.title}* ({page_str}): \"{c.excerpt[:150]}...\"")

            lines.append("\n" + "-"*40 + "\n")

        content = "\n".join(lines)
        response = HttpResponse(content, content_type='text/markdown')
        response['Content-Disposition'] = f'attachment; filename="conversation_{conversation.id}.md"'
        return response
