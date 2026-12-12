import os
import uuid
import hashlib
from datetime import timedelta
from django.utils import timezone
from django.db import models, transaction
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.parsers import MultiPartParser, FormParser
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from django.shortcuts import get_object_or_404
from django.http import FileResponse, Http404

from django.core.exceptions import ValidationError as DjangoValidationError
from .models import Document, DocumentChunk, KnowledgeCollection
from .serializers import (
    DocumentSerializer, DocumentUploadSerializer, DocumentChunkSerializer,
    KnowledgeCollectionSerializer
)
from .services.ingestion import DocumentIngestionPipeline, NON_TERMINAL_STATUSES
from config.rls import rls_context
from .services.validators import sanitize_upload_filename, validate_uploaded_document_file
from .services.conflict_detector import PolicyConflictDetector
from rag.services.gemini_service import gemini_service, AIQuotaExceededError
from accounts.permissions import IsAdminRole
from accounts.throttles import ResilientScopedRateThrottle, UploadHourlyRateThrottle
from audit.services import log_audit_event

User = get_user_model()


def _enforce_personal_storage_quota(user, incoming_count: int = 1, incoming_bytes: int = 0):
    """
    Transactional enforcement of personal document count (100), per-user storage
    (300 MB), and platform global storage safeguards. Caller must run inside
    `transaction.atomic()` after acquiring a row lock on `user`.
    """
    max_docs = int(getattr(settings, 'MAX_PERSONAL_DOCUMENTS_PER_USER', 100))
    max_bytes = int(getattr(settings, 'MAX_PERSONAL_STORAGE_BYTES', 300 * 1024 * 1024))
    max_global_bytes = int(getattr(settings, 'MAX_GLOBAL_STORAGE_BYTES', 2 * 1024 * 1024 * 1024))

    user_docs = Document.objects.filter(uploaded_by=user, is_personal=True)
    agg = user_docs.aggregate(
        total_count=models.Count('id'),
        total_bytes=models.Sum('file_size'),
    )
    cur_count = int(agg.get('total_count') or 0)
    cur_bytes = int(agg.get('total_bytes') or 0)

    if cur_count + incoming_count > max_docs:
        return Response(
            {
                'success': False,
                'error': {
                    'code': 'personal_document_limit_exceeded',
                    'message': f'Personal document quota reached ({cur_count}/{max_docs} documents). Delete older documents before uploading more.',
                },
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if cur_bytes + incoming_bytes > max_bytes:
        return Response(
            {
                'success': False,
                'error': {
                    'code': 'personal_storage_quota_exceeded',
                    'message': f'Personal storage limit ({max_bytes // (1024 * 1024)} MB) would be exceeded.',
                },
            },
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

    with rls_context(scope='admin_analytics'):
        global_bytes = int(Document.objects.aggregate(total=models.Sum('file_size')).get('total') or 0)
    if global_bytes + incoming_bytes > max_global_bytes:
        return Response(
            {
                'success': False,
                'error': {
                    'code': 'global_storage_capacity_reached',
                    'message': 'Platform document storage capacity reached. Please contact support.',
                },
            },
            status=status.HTTP_507_INSUFFICIENT_STORAGE,
        )
    return None


def _cleanup_document_file(doc_or_file) -> None:
    try:
        storage_field = getattr(doc_or_file, 'stored_file', doc_or_file)
        if storage_field and getattr(storage_field, 'name', None):
            storage_field.delete(save=False)
    except Exception:
        pass


def _enforce_ingestion_quota(user, incoming_count: int = 1):
    """
    Enforces per-user active ingestion limits and global queue depth controls.
    Returns a 429 Response if overloaded, else None.
    """
    max_per_user = int(getattr(settings, 'MAX_ACTIVE_INGESTIONS_PER_USER', 5))
    max_queue_depth = int(getattr(settings, 'MAX_INGESTION_QUEUE_DEPTH', 50))

    user_active = Document.objects.filter(
        uploaded_by=user,
        document_status__in=NON_TERMINAL_STATUSES,
    ).count()
    if user_active + incoming_count > max_per_user:
        DocumentIngestionPipeline.recover_stale_ingestions()
        user_active = Document.objects.filter(
            uploaded_by=user,
            document_status__in=NON_TERMINAL_STATUSES,
        ).count()
    if user_active + incoming_count > max_per_user:
        resp = Response(
            {
                'success': False,
                'error': {
                    'code': 'ingestion_quota_exceeded',
                    'message': f'Too many documents currently processing ({user_active}/{max_per_user}). Wait for current jobs to finish.',
                },
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp['Retry-After'] = '30'
        return resp

    with rls_context(scope='admin_analytics'):
        total_queue = Document.objects.filter(document_status__in=NON_TERMINAL_STATUSES).count()
    if total_queue + incoming_count > max_queue_depth:
        resp = Response(
            {
                'success': False,
                'error': {
                    'code': 'queue_capacity_reached',
                    'message': 'Document processing queue is currently at capacity. Please retry shortly.',
                },
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        resp['Retry-After'] = '45'
        return resp
    return None

class DocumentListCreateView(generics.ListCreateAPIView):
    serializer_class = DocumentSerializer
    parser_classes = [MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['category', 'document_status', 'visibility', 'language']
    search_fields = ['title', 'description', 'original_filename']
    ordering_fields = ['created_at', 'title', 'version', 'file_size', 'indexed_at']

    def get_throttles(self):
        if self.request.method == 'POST':
            self.throttle_scope = 'upload'
            return [ResilientScopedRateThrottle(), UploadHourlyRateThrottle()]
        return super().get_throttles()

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        if user.is_authenticated and user.is_admin_or_superadmin:
            return Document.objects.filter(is_personal=False).order_by('-created_at')
        # Students only see published, non-archived documents
        return Document.objects.filter(is_personal=False, visibility='published').exclude(document_status='archived').order_by('-created_at')

    def create(self, request, *args, **kwargs):
        quota_resp = _enforce_ingestion_quota(request.user, incoming_count=1)
        if quota_resp is not None:
            return quota_resp

        upload_serializer = DocumentUploadSerializer(data=request.data, context={'request': request})
        upload_serializer.is_valid(raise_exception=True)
        document = upload_serializer.save(is_personal=False)

        log_audit_event(
            actor=request.user,
            action='document_uploaded',
            target_type='Document',
            target_id=str(document.id),
            metadata={'title': document.title, 'category': document.category, 'file_size': document.file_size}
        )

        dispatch = DocumentIngestionPipeline.trigger_ingestion(str(document.id))
        document.refresh_from_db()
        if dispatch['async'] and document.document_status != 'indexed':
            msg = 'Document uploaded and queued for background indexing.'
        elif document.document_status == 'indexed':
            msg = 'Document uploaded and indexed successfully.'
        else:
            msg = 'Document uploaded but processing encountered an issue.'

        return Response({
            'success': True,
            'async_queued': dispatch['async'],
            'task_id': dispatch.get('task_id'),
            'message': msg,
            'document': DocumentSerializer(document).data
        }, status=status.HTTP_202_ACCEPTED if (dispatch['async'] and document.document_status != 'indexed') else status.HTTP_201_CREATED)

class DocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Document.objects.all()
    serializer_class = DocumentSerializer
    lookup_field = 'id'

    def get_permissions(self):
        if self.request.method in ['PUT', 'PATCH', 'DELETE']:
            return [IsAdminRole()]
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        if user.is_admin_or_superadmin:
            return Document.objects.filter(
                models.Q(is_personal=False) | models.Q(is_personal=True, uploaded_by=user)
            )
        published = models.Q(is_personal=False, visibility='published') & ~models.Q(document_status='archived')
        return Document.objects.filter(published | models.Q(is_personal=True, uploaded_by=user))

    def perform_destroy(self, instance):
        doc_id = str(instance.id)
        doc_title = instance.title

        # Clean file from storage (works across local disk, persistent disk, and S3/R2)
        if instance.stored_file:
            try:
                instance.stored_file.delete(save=False)
            except Exception:
                pass

        instance.delete()

        log_audit_event(
            actor=self.request.user,
            action='document_deleted',
            target_type='Document',
            target_id=doc_id,
            metadata={'title': doc_title}
        )

class DocumentReprocessView(APIView):
    permission_classes = [IsAdminRole]
    throttle_scope = 'upload'

    def get_throttles(self):
        if self.request.method == 'POST':
            return [ResilientScopedRateThrottle(), UploadHourlyRateThrottle()]
        return super().get_throttles()

    def post(self, request, id):
        doc = get_object_or_404(Document, id=id, is_personal=False)
        quota_resp = _enforce_ingestion_quota(request.user, incoming_count=1)
        if quota_resp is not None:
            return quota_resp

        dispatch = DocumentIngestionPipeline.trigger_ingestion(str(doc.id))
        doc.refresh_from_db()

        log_audit_event(
            actor=request.user,
            action='document_reprocessed',
            target_type='Document',
            target_id=str(doc.id),
            metadata={'title': doc.title, 'async_queued': dispatch['async'], 'status': doc.document_status}
        )

        if dispatch['async'] and doc.document_status not in ('indexed', 'failed', 'ocr_required'):
            return Response({
                'success': True,
                'async_queued': True,
                'task_id': dispatch.get('task_id'),
                'message': 'Document queued for background reprocessing.',
                'document': DocumentSerializer(doc).data
            }, status=status.HTTP_202_ACCEPTED)

        success = doc.document_status == 'indexed'
        return Response({
            'success': success,
            'async_queued': dispatch['async'],
            'message': 'Document reprocessed successfully.' if success else f"Reprocessing failed: {doc.processing_error}",
            'document': DocumentSerializer(doc).data
        }, status=status.HTTP_200_OK if success else status.HTTP_400_BAD_REQUEST)

class DocumentChunksListView(generics.ListAPIView):
    serializer_class = DocumentChunkSerializer
    permission_classes = [IsAdminRole]

    def get_queryset(self):
        doc_id = self.kwargs.get('id')
        return DocumentChunk.objects.filter(document_id=doc_id, document__is_personal=False).order_by('chunk_index')

class DocumentVersionsView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, id):
        doc = get_object_or_404(Document, id=id, is_personal=False)
        # Find root document in version chain
        root = doc
        while root.previous_version:
            root = root.previous_version

        # Traverse versions down
        versions = [root]
        current = root
        while True:
            children = current.next_versions.all().order_by('version')
            if not children.exists():
                break
            current = children.first()
            versions.append(current)

        return Response({
            'success': True,
            'current_id': str(doc.id),
            'versions': DocumentSerializer(versions, many=True).data
        })

class DocumentCompareVersionView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, id, other_id):
        doc1 = get_object_or_404(Document, id=id, is_personal=False)
        doc2 = get_object_or_404(Document, id=other_id, is_personal=False)
        comparison = PolicyConflictDetector.compare_versions(doc1, doc2)
        return Response({
            'success': True,
            'comparison': comparison
        })

# --- Personal Document Intelligence & Collections Views ---

class KnowledgeCollectionListCreateView(generics.ListCreateAPIView):
    """
    CRUD for personal Knowledge Collections (e.g. "Machine Learning", "Biology", "Economics").
    """
    serializer_class = KnowledgeCollectionSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'created_at']

    def get_queryset(self):
        return KnowledgeCollection.objects.filter(owner=self.request.user).order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class KnowledgeCollectionDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = KnowledgeCollectionSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'id'

    def get_queryset(self):
        return KnowledgeCollection.objects.filter(owner=self.request.user)

    def perform_destroy(self, instance):
        delete_docs = self.request.query_params.get('delete_documents', 'false').lower() == 'true'
        if delete_docs:
            docs = instance.documents.all()
            for doc in docs:
                if doc.stored_file:
                    try:
                        doc.stored_file.delete(save=False)
                    except Exception:
                        pass
                doc.delete()
        else:
            # Safely unorganize documents before deleting collection
            instance.documents.update(collection=None, category='Unorganized')
            instance.chunks.update(collection=None)
        instance.delete()


class PersonalDocumentStatsView(APIView):
    """
    Returns real-time dynamic statistics for the authenticated user's documents and folders.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        user_docs = Document.objects.filter(uploaded_by=user, is_personal=True)
        total_documents = user_docs.count()
        total_folders = KnowledgeCollection.objects.filter(owner=user).count()

        storage_bytes = user_docs.aggregate(total_size=models.Sum('file_size'))['total_size'] or 0

        # Formatted storage
        if storage_bytes < 1024:
            storage_formatted = f"{storage_bytes} B"
        elif storage_bytes < 1024 * 1024:
            storage_formatted = f"{storage_bytes / 1024:.1f} KB"
        elif storage_bytes < 1024 * 1024 * 1024:
            storage_formatted = f"{storage_bytes / (1024 * 1024):.1f} MB"
        else:
            storage_formatted = f"{storage_bytes / (1024 * 1024 * 1024):.2f} GB"

        one_week_ago = timezone.now() - timedelta(days=7)
        recently_uploaded = user_docs.filter(created_at__gte=one_week_ago).count()

        indexed_documents = user_docs.filter(document_status='indexed').count()
        failed_documents = user_docs.filter(document_status='failed').count()
        processing_documents = user_docs.filter(
            document_status__in=['uploaded', 'pending', 'extracting', 'chunking', 'generating_embeddings', 'indexing']
        ).count()

        return Response({
            'total_documents': total_documents,
            'total_folders': total_folders,
            'total_storage_bytes': storage_bytes,
            'storage_used_formatted': storage_formatted,
            'recently_uploaded': recently_uploaded,
            'recent_days': 7,
            'indexed_documents': indexed_documents,
            'failed_documents': failed_documents,
            'processing_documents': processing_documents,
        })


class PersonalDocumentBulkUploadView(APIView):
    """
    Upload and queue multiple files at once into an optional collection/folder.
    Enforces strict file count, per-file size, aggregate request size, magic bytes,
    personal storage quotas, and per-user background ingestion quotas.
    """
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'upload'

    def get_throttles(self):
        if self.request.method == 'POST':
            return [ResilientScopedRateThrottle(), UploadHourlyRateThrottle()]
        return super().get_throttles()

    def post(self, request):
        files = request.FILES.getlist('files') or request.FILES.getlist('file')
        max_files = int(getattr(settings, 'MAX_BULK_UPLOAD_FILES', 5))
        max_total_bytes = int(getattr(settings, 'MAX_BULK_UPLOAD_TOTAL_BYTES', 28 * 1024 * 1024))

        if not files:
            return Response({'error': 'No files provided for upload.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(files) > max_files:
            return Response({'error': f'Maximum {max_files} files may be uploaded per bulk request.'}, status=status.HTTP_400_BAD_REQUEST)

        total_bytes = sum(max(0, getattr(f, 'size', 0)) for f in files)
        if total_bytes > max_total_bytes:
            return Response(
                {'error': f'Total bulk upload size exceeds maximum allowed payload ({max_total_bytes // (1024 * 1024)}MB).'},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        quota_resp = _enforce_ingestion_quota(request.user, incoming_count=len(files))
        if quota_resp is not None:
            return quota_resp

        collection_id = request.data.get('collection_id')
        collection = None
        if collection_id:
            try:
                uuid.UUID(str(collection_id))
                collection = KnowledgeCollection.objects.get(id=collection_id, owner=request.user)
            except (ValueError, KnowledgeCollection.DoesNotExist):
                return Response({'error': 'Specified folder does not exist or access denied.'}, status=status.HTTP_404_NOT_FOUND)

        created_docs = []
        valid_files = []
        errors = []

        for f in files:
            try:
                safe_name, file_ext = validate_uploaded_document_file(f)
                valid_files.append((f, safe_name, file_ext))
            except DjangoValidationError as exc:
                safe_display, _ = sanitize_upload_filename(getattr(f, 'name', 'file'))
                err_msg = exc.messages[0] if exc.messages else str(exc)
                errors.append(f"{safe_display}: {err_msg}")

        if not valid_files:
            return Response({
                'success': False,
                'uploaded_count': 0,
                'documents': [],
                'errors': errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        valid_total_bytes = sum(max(0, getattr(vf[0], 'size', 0)) for vf in valid_files)
        created_doc_objs = []
        with transaction.atomic():
            User.objects.select_for_update().filter(pk=request.user.pk).first()
            storage_resp = _enforce_personal_storage_quota(
                request.user,
                incoming_count=len(valid_files),
                incoming_bytes=valid_total_bytes,
            )
            if storage_resp is not None:
                return storage_resp

            try:
                for f, safe_name, file_ext in valid_files:
                    hasher = hashlib.sha256()
                    for chunk in f.chunks():
                        hasher.update(chunk)
                    checksum = hasher.hexdigest()
                    title = safe_name.rsplit('.', 1)[0].replace('_', ' ').replace('-', ' ').title()
                    doc = Document.objects.create(
                        title=title[:255],
                        original_filename=safe_name,
                        stored_file=f,
                        file_type=file_ext or 'pdf',
                        is_personal=True,
                        collection=collection,
                        category=collection.name if collection else 'Personal Research',
                        uploaded_by=request.user,
                        visibility='private',
                        checksum=checksum,
                        file_size=f.size,
                        document_status='uploaded',
                    )
                    created_doc_objs.append(doc)
            except Exception:
                for doc in created_doc_objs:
                    _cleanup_document_file(doc)
                raise

        any_async = False
        for doc in created_doc_objs:
            dispatch = DocumentIngestionPipeline.trigger_ingestion(str(doc.id))
            doc.refresh_from_db()
            if dispatch['async'] and doc.document_status != 'indexed':
                any_async = True
            created_docs.append(DocumentSerializer(doc).data)

        return Response({
            'success': len(created_docs) > 0,
            'uploaded_count': len(created_docs),
            'documents': created_docs,
            'errors': errors
        }, status=status.HTTP_202_ACCEPTED if any_async else status.HTTP_201_CREATED)


class PersonalDocumentListCreateView(generics.ListCreateAPIView):
    """
    List and upload domain-agnostic personal documents for the authenticated user.
    """
    serializer_class = DocumentSerializer
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['collection', 'document_status', 'file_type']
    search_fields = ['title', 'description', 'original_filename']
    ordering_fields = ['created_at', 'title', 'file_size', 'indexed_at']

    def get_throttles(self):
        if self.request.method == 'POST':
            self.throttle_scope = 'upload'
            return [ResilientScopedRateThrottle(), UploadHourlyRateThrottle()]
        return super().get_throttles()

    def get_queryset(self):
        qs = Document.objects.filter(uploaded_by=self.request.user, is_personal=True)
        collection_id = self.request.query_params.get('collection_id')
        unorganized = self.request.query_params.get('unorganized')
        if unorganized == 'true':
            qs = qs.filter(collection__isnull=True)
        elif collection_id:
            try:
                uuid.UUID(str(collection_id))
            except ValueError:
                return qs.none()
            qs = qs.filter(collection_id=collection_id)
        return qs.order_by('-created_at')

    def create(self, request, *args, **kwargs):
        quota_resp = _enforce_ingestion_quota(request.user, incoming_count=1)
        if quota_resp is not None:
            return quota_resp

        upload_serializer = DocumentUploadSerializer(data=request.data, context={'request': request})
        upload_serializer.is_valid(raise_exception=True)
        validated_file = upload_serializer.validated_data.get('file') or upload_serializer.validated_data.get('stored_file')
        incoming_bytes = int(getattr(validated_file, 'size', 0) or 0)

        document = None
        with transaction.atomic():
            User.objects.select_for_update().filter(pk=request.user.pk).first()
            storage_resp = _enforce_personal_storage_quota(
                request.user,
                incoming_count=1,
                incoming_bytes=incoming_bytes,
            )
            if storage_resp is not None:
                return storage_resp
            try:
                document = upload_serializer.save(is_personal=True, visibility='private')
            except Exception:
                if document is not None:
                    _cleanup_document_file(document)
                raise

        dispatch = DocumentIngestionPipeline.trigger_ingestion(str(document.id))
        document.refresh_from_db()
        if dispatch['async'] and document.document_status != 'indexed':
            msg = 'Personal document uploaded and queued for background indexing.'
        elif document.document_status == 'indexed':
            msg = 'Personal document uploaded and indexed successfully.'
        else:
            msg = 'Document uploaded but processing encountered an issue.'

        return Response({
            'success': True,
            'async_queued': dispatch['async'],
            'task_id': dispatch.get('task_id'),
            'message': msg,
            'document': DocumentSerializer(document).data
        }, status=status.HTTP_202_ACCEPTED if (dispatch['async'] and document.document_status != 'indexed') else status.HTTP_201_CREATED)

class PersonalDocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'id'

    def get_queryset(self):
        return Document.objects.filter(uploaded_by=self.request.user, is_personal=True)

    def perform_update(self, serializer):
        if 'collection' in serializer.validated_data:
            collection = serializer.validated_data.pop('collection')
            serializer.validated_data.setdefault('collection_id', collection.pk if collection else None)
        serializer.save(is_personal=True, visibility='private')

    def perform_destroy(self, instance):
        if instance.stored_file:
            try:
                instance.stored_file.delete(save=False)
            except Exception:
                pass
        instance.delete()


class PersonalDocumentReprocessView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'upload'

    def get_throttles(self):
        if self.request.method == 'POST':
            return [ResilientScopedRateThrottle(), UploadHourlyRateThrottle()]
        return super().get_throttles()

    def post(self, request, id):
        doc = get_object_or_404(Document, id=id, uploaded_by=request.user, is_personal=True)
        quota_resp = _enforce_ingestion_quota(request.user, incoming_count=1)
        if quota_resp is not None:
            return quota_resp

        dispatch = DocumentIngestionPipeline.trigger_ingestion(str(doc.id))
        doc.refresh_from_db()
        if dispatch['async'] and doc.document_status not in ('indexed', 'failed', 'ocr_required'):
            return Response({
                'success': True,
                'async_queued': True,
                'task_id': dispatch.get('task_id'),
                'message': 'Document queued for background reprocessing.',
                'document': DocumentSerializer(doc).data
            }, status=status.HTTP_202_ACCEPTED)

        success = doc.document_status == 'indexed'
        return Response({
            'success': success,
            'async_queued': dispatch['async'],
            'message': 'Document reprocessed successfully.' if success else f"Reprocessing failed: {doc.processing_error}",
            'document': DocumentSerializer(doc).data
        }, status=status.HTTP_200_OK if success else status.HTTP_400_BAD_REQUEST)


class DocumentSummarizeView(APIView):
    """
    Generate an executive summary, core takeaways, and section breakdown for a document.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'chat'

    def post(self, request, id):
        user = request.user
        doc = get_object_or_404(Document, id=id)
        if doc.is_personal and doc.uploaded_by != user:
            return Response({'error': 'Unauthorized access to private document'}, status=status.HTTP_403_FORBIDDEN)
        if not doc.is_personal and doc.visibility != 'published' and not user.is_admin_or_superadmin:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        chunks = list(doc.chunks.all().order_by('chunk_index'))
        try:
            summary_data = gemini_service.summarize_document(chunks, doc.title, doc.file_type, user=request.user)
        except AIQuotaExceededError as qe:
            resp = Response({'error': str(qe), 'code': 'ai_quota_exceeded'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(qe.retry_after)
            return resp
        return Response({
            'success': True,
            'document_id': str(doc.id),
            'title': doc.title,
            'summary': summary_data
        })


class DocumentStudyMaterialView(APIView):
    """
    Generate multiple-choice practice questions, flashcards, and key definitions from document chunks.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'chat'

    def post(self, request, id):
        user = request.user
        doc = get_object_or_404(Document, id=id)
        if doc.is_personal and doc.uploaded_by != user:
            return Response({'error': 'Unauthorized access to private document'}, status=status.HTTP_403_FORBIDDEN)
        if not doc.is_personal and doc.visibility != 'published' and not user.is_admin_or_superadmin:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        chunks = list(doc.chunks.all().order_by('chunk_index'))
        try:
            materials = gemini_service.generate_study_materials(chunks, doc.title, user=request.user)
        except AIQuotaExceededError as qe:
            resp = Response({'error': str(qe), 'code': 'ai_quota_exceeded'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(qe.retry_after)
            return resp
        return Response({
            'success': True,
            'document_id': str(doc.id),
            'title': doc.title,
            'study_materials': materials
        })


class PersonalDocumentPreviewView(APIView):
    """
    Structured preview of chunks, page counts, metadata, and token counts.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, id):
        user = request.user
        doc = get_object_or_404(Document, id=id)
        if doc.is_personal and doc.uploaded_by != user:
            return Response({'error': 'Unauthorized access to private document'}, status=status.HTTP_403_FORBIDDEN)
        if not doc.is_personal and doc.visibility != 'published' and not user.is_admin_or_superadmin:
            return Response({'error': 'Unauthorized access'}, status=status.HTTP_403_FORBIDDEN)

        chunks = doc.chunks.all().order_by('chunk_index')[:25]
        return Response({
            'id': str(doc.id),
            'title': doc.title,
            'file_type': doc.file_type,
            'page_count': doc.page_count,
            'file_size': doc.file_size,
            'collection': doc.collection.name if doc.collection else None,
            'collection_id': str(doc.collection.id) if doc.collection else None,
            'document_status': doc.document_status,
            'chunks_count': doc.chunks.count(),
            'description': doc.description,
            'created_at': doc.created_at,
            'sample_chunks': DocumentChunkSerializer(chunks, many=True).data
        })


class DocumentDownloadView(APIView):
    """
    Secure file streaming for institutional documents.
    Administrators cannot download another user's private personal documents.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, id):
        doc = get_object_or_404(Document, id=id)
        if doc.is_personal:
            if doc.uploaded_by != request.user:
                return Response({'error': 'Unauthorized access to private document'}, status=status.HTTP_403_FORBIDDEN)
        elif (doc.visibility != 'published' or doc.document_status == 'archived') and not request.user.is_admin_or_superadmin:
            return Response({'error': 'Unauthorized file access'}, status=status.HTTP_403_FORBIDDEN)
        if not doc.stored_file:
            raise Http404("No file attached to this document.")
        try:
            return FileResponse(doc.stored_file.open('rb'), as_attachment=True, filename=os.path.basename(doc.original_filename or 'document'))
        except Exception:
            return Response({'error': 'Requested document file could not be accessed.'}, status=status.HTTP_404_NOT_FOUND)


class PersonalDocumentDownloadView(APIView):
    """
    Secure file streaming for personal documents.
    Strictly restricted to the document owner only.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, id):
        doc = get_object_or_404(Document, id=id, is_personal=True)
        if doc.uploaded_by != request.user:
            return Response({'error': 'Unauthorized access to private document'}, status=status.HTTP_403_FORBIDDEN)
        if not doc.stored_file:
            raise Http404("No file attached to this document.")
        try:
            return FileResponse(doc.stored_file.open('rb'), as_attachment=True, filename=os.path.basename(doc.original_filename or 'document'))
        except Exception:
            return Response({'error': 'Requested document file could not be accessed.'}, status=status.HTTP_404_NOT_FOUND)

