import logging
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

from config.rls import rls_context
from documents.models import Document
from .services.ingestion import DocumentIngestionPipeline

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    soft_time_limit=210,
    time_limit=240,
    acks_late=True,
    ignore_result=True,
)
def process_document_task(self, document_id: str, expected_owner_id: str = None):
    """
    Asynchronous Celery task for bounded, idempotent document ingestion.
    Validates document ownership when specified, marks explicit failure on timeout
    or retry exhaustion, and delegates atomic ingestion to DocumentIngestionPipeline.
    """
    logger.info(f"[Celery] Processing document={document_id} (attempt={self.request.retries + 1}/{self.max_retries + 1})")
    try:
        with rls_context(scope='celery_worker'):
            doc = Document.objects.filter(id=document_id).only('id', 'uploaded_by_id', 'document_status').first()
            if not doc:
                logger.warning(f"[Celery] Document {document_id} no longer exists; skipping.")
                return {'document_id': str(document_id), 'success': False, 'reason': 'not_found'}

            if expected_owner_id and str(doc.uploaded_by_id) != str(expected_owner_id):
                logger.error(f"[Celery] Ownership mismatch for document {document_id}; aborting.")
                return {'document_id': str(document_id), 'success': False, 'reason': 'ownership_mismatch'}

            success = DocumentIngestionPipeline.process_document(str(document_id))
            return {'document_id': str(document_id), 'success': success}

    except SoftTimeLimitExceeded:
        logger.error(f"[Celery] Soft time limit exceeded while ingesting document {document_id}.")
        with rls_context(scope='celery_worker'):
            Document.objects.filter(id=document_id).update(
                document_status='failed',
                processing_error='Document ingestion timed out. Try splitting large files and reprocessing.',
                updated_at=timezone.now(),
            )
        return {'document_id': str(document_id), 'success': False, 'reason': 'timeout'}

    except Exception as exc:
        logger.error(f"[Celery] Transient error processing document {document_id}: {exc}", exc_info=True)
        if self.request.retries >= self.max_retries:
            with rls_context(scope='celery_worker'):
                Document.objects.filter(id=document_id).update(
                    document_status='failed',
                    processing_error='Background document processing failed after maximum retries.',
                    updated_at=timezone.now(),
                )
            return {'document_id': str(document_id), 'success': False, 'reason': 'max_retries_exceeded'}
        raise self.retry(exc=exc)


@shared_task(ignore_result=True)
def recover_stale_document_ingestions_task():
    """Periodic maintenance task marking abandoned non-terminal jobs as failed."""
    with rls_context(scope='celery_worker'):
        DocumentIngestionPipeline.recover_stale_ingestions()
