import os
import tempfile
import time
import logging
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.rls import rls_context
from documents.models import Document, DocumentChunk
from .extractor import DocumentExtractor
from .cleaner import TextCleaner
from .chunker import DocumentChunker
from rag.services.embeddings import embedding_service
from audit.services import log_audit_event

logger = logging.getLogger(__name__)

NON_TERMINAL_STATUSES = (
    'uploaded', 'pending', 'extracting', 'chunking', 'generating_embeddings', 'indexing'
)
IN_PROGRESS_STATUSES = ('extracting', 'chunking', 'generating_embeddings', 'indexing')


class DocumentIngestionPipeline:
    """
    Production document ingestion pipeline with atomic state claims, explicit embedding
    failure enforcement (never indexing null vectors), temporary file cleanup, and
    Celery-backed asynchronous dispatch with stale-job recovery.
    """

    @staticmethod
    def _sanitize_processing_error(exc: Exception) -> str:
        msg = str(exc) if isinstance(exc, (ValueError, TimeoutError)) else ''
        if msg and '/' not in msg and '\\' not in msg:
            return msg[:300]
        if isinstance(exc, TimeoutError):
            return 'Document parsing timed out because the file exceeded processing limits.'
        return 'Document ingestion failed due to invalid structure or unavailable indexing service.'

    @classmethod
    def recover_stale_ingestions(cls, timeout_seconds: int = None) -> int:
        cutoff_secs = timeout_seconds or int(getattr(settings, 'STALE_INGESTION_TIMEOUT_SECONDS', 300))
        cutoff = timezone.now() - timedelta(seconds=cutoff_secs)
        with rls_context(scope='celery_worker'):
            stale_qs = Document.objects.filter(
                document_status__in=NON_TERMINAL_STATUSES,
                updated_at__lt=cutoff,
            )
            updated = stale_qs.update(
                document_status='failed',
                processing_error='Document ingestion timed out and was marked failed. Please retry reprocessing.',
                updated_at=timezone.now(),
            )
        if updated:
            logger.warning(f"[INGESTION] Recovered {updated} stale non-terminal ingestion job(s).")
        return updated

    @classmethod
    def process_document(cls, document_id: str) -> bool:
        stale_cutoff = timezone.now() - timedelta(
            seconds=int(getattr(settings, 'STALE_INGESTION_TIMEOUT_SECONDS', 300))
        )

        # Atomic claim prevents duplicate parallel workers processing the same document
        with transaction.atomic():
            document = Document.objects.select_for_update().filter(id=document_id).first()
            if not document:
                logger.error(f"Document {document_id} not found for ingestion.")
                return False

            if document.document_status in IN_PROGRESS_STATUSES and document.updated_at >= stale_cutoff:
                logger.info(f"Skipping duplicate concurrent ingestion for document {document.id} (status={document.document_status}).")
                return False

            document.document_status = 'extracting'
            document.processing_error = ''
            document.save(update_fields=['document_status', 'processing_error', 'updated_at'])

        logger.info(f"Starting ingestion for document: {document.title} (ID: {document.id})")
        start_time = time.time()
        temp_path = None

        try:
            file_path = None
            try:
                if hasattr(document.stored_file, 'path') and os.path.exists(document.stored_file.path):
                    file_path = document.stored_file.path
            except (NotImplementedError, AttributeError, Exception):
                file_path = None

            if not file_path:
                ext_suffix = Path(document.original_filename or 'document').suffix
                with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suffix) as tmp:
                    for chunk in document.stored_file.chunks():
                        tmp.write(chunk)
                    temp_path = tmp.name
                    file_path = temp_path

            ext = Path(document.original_filename or file_path).suffix.lower().replace('.', '')
            if not document.file_type or document.file_type != ext:
                document.file_type = ext or 'pdf'

            # 1. Extraction
            raw_units = DocumentExtractor.extract(file_path, document.original_filename)
            if not raw_units:
                raise ValueError('No extractable content could be retrieved from this document.')

            is_scanned = any(u.get('metadata', {}).get('scanned', False) for u in raw_units)
            total_text_len = sum(len(u.get('content', '')) for u in raw_units)
            if is_scanned or total_text_len < 40:
                document.document_status = 'ocr_required'
                document.processing_error = 'Scanned file detected with no selectable text. OCR engine required for text extraction.'
                document.page_count = len(raw_units)
                document.save(update_fields=['document_status', 'processing_error', 'page_count', 'file_type', 'updated_at'])
                return False

            pages_found = {u.get('page_number') for u in raw_units if u.get('page_number')}
            document.page_count = len(pages_found) or len(raw_units)

            # 2. Cleaning
            cleaned_units = []
            for unit in raw_units:
                cleaned_text = TextCleaner.clean(unit.get('content', ''))
                if cleaned_text:
                    unit_copy = dict(unit)
                    unit_copy['content'] = cleaned_text
                    cleaned_units.append(unit_copy)

            if not cleaned_units:
                raise ValueError('Document contained no readable text after cleaning.')

            # 3. Chunking
            Document.objects.filter(id=document.id).update(document_status='chunking', updated_at=timezone.now())
            chunker = DocumentChunker()
            chunk_dicts = chunker.chunk_extracted_units(cleaned_units)
            if not chunk_dicts:
                raise ValueError('No semantic chunks could be generated from document content.')

            # 4. Generate Embeddings (never mark indexed if embeddings are missing/None)
            Document.objects.filter(id=document.id).update(document_status='generating_embeddings', updated_at=timezone.now())
            chunk_texts = [c['content'] for c in chunk_dicts]
            embeddings = embedding_service.embed_documents(chunk_texts)
            if not embeddings or len(embeddings) != len(chunk_dicts) or any(e is None for e in embeddings):
                raise RuntimeError('Embedding model unavailable during ingestion; cannot index document.')

            # 5. Database Persistence (atomic chunk replacement + indexed status)
            Document.objects.filter(id=document.id).update(document_status='indexing', updated_at=timezone.now())
            with transaction.atomic():
                DocumentChunk.objects.filter(document=document).delete()

                chunk_instances = [
                    DocumentChunk(
                        document=document,
                        collection=document.collection,
                        chunk_index=c['chunk_index'],
                        content=c['content'],
                        embedding=embeddings[idx],
                        page_number=c.get('page_number'),
                        page_start=c.get('page_start'),
                        page_end=c.get('page_end'),
                        section_title=c.get('section_title', '')[:255],
                        token_count=c.get('token_count', 0),
                        extraction_method=c.get('extraction_method', 'direct_text'),
                        metadata=c.get('metadata', {}),
                    )
                    for idx, c in enumerate(chunk_dicts)
                ]
                DocumentChunk.objects.bulk_create(chunk_instances)

                document.document_status = 'indexed'
                document.chunk_count = len(chunk_instances)
                document.indexed_at = timezone.now()
                document.processing_error = ''
                document.save(update_fields=[
                    'document_status', 'chunk_count', 'indexed_at',
                    'processing_error', 'page_count', 'file_type', 'updated_at',
                ])

            duration = round(time.time() - start_time, 2)
            logger.info(f"Successfully indexed document {document.title}: {len(chunk_instances)} chunks in {duration}s")

            log_audit_event(
                actor=document.uploaded_by,
                action='document_indexed',
                target_type='Document',
                target_id=str(document.id),
                metadata={'title': document.title, 'chunk_count': len(chunk_instances), 'duration_seconds': duration},
            )
            return True

        except Exception as exc:
            safe_error = cls._sanitize_processing_error(exc)
            logger.error(f"Failed to ingest document {document.id}: {exc}", exc_info=True)
            Document.objects.filter(id=document.id).update(
                document_status='failed',
                processing_error=safe_error,
                file_type=document.file_type,
                updated_at=timezone.now(),
            )
            log_audit_event(
                actor=document.uploaded_by,
                action='document_indexing_failed',
                target_type='Document',
                target_id=str(document.id),
                metadata={'error': safe_error},
            )
            return False
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

    @classmethod
    def trigger_ingestion(cls, document_id: str, async_mode=None) -> dict:
        """
        Transitions the document to 'pending' and dispatches ingestion asynchronously
        via Celery whenever CELERY_BROKER_URL is configured (unless async_mode=False).
        Returns {'queued': bool, 'async': bool, 'success': bool|None, 'task_id': str|None}.
        """
        broker = getattr(settings, 'CELERY_BROKER_URL', '')
        doc_obj = Document.objects.filter(id=document_id).only('id', 'uploaded_by_id').first()
        if not doc_obj:
            return {'queued': False, 'async': False, 'task_id': None, 'success': False}

        Document.objects.filter(id=document_id).update(
            document_status='pending',
            processing_error='',
            updated_at=timezone.now(),
        )

        if broker and async_mode is not False:
            try:
                from documents.tasks import process_document_task
                expected_owner = str(doc_obj.uploaded_by_id) if doc_obj.uploaded_by_id else None
                task = process_document_task.delay(str(document_id), expected_owner_id=expected_owner)
                doc = Document.objects.filter(id=document_id).only('document_status').first()
                logger.info(f"Dispatched document {document_id} ingestion to Celery task: {task.id}")
                return {
                    'queued': True,
                    'async': True,
                    'task_id': str(task.id),
                    'success': (doc.document_status == 'indexed') if getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False) and doc else None,
                }
            except Exception as exc:
                logger.warning(f"Celery dispatch unavailable ({exc}); marking failed rather than blocking HTTP thread.")
                if async_mode is True:
                    Document.objects.filter(id=document_id).update(
                        document_status='failed',
                        processing_error='Background ingestion queue is currently unavailable. Please retry shortly.',
                        updated_at=timezone.now(),
                    )
                    return {'queued': False, 'async': True, 'task_id': None, 'success': False}

        success = cls.process_document(str(document_id))
        return {'queued': True, 'async': False, 'task_id': None, 'success': success}
