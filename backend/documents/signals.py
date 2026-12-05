import logging
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from .models import Document, DocumentChunk
from rag.services.cache_service import cache_service

logger = logging.getLogger(__name__)

@receiver(post_save, sender=Document)
@receiver(post_delete, sender=Document)
@receiver(post_save, sender=DocumentChunk)
@receiver(post_delete, sender=DocumentChunk)
def clear_retrieval_cache(sender, instance, **kwargs):
    """
    Instantly invalidates the RAG retrieval cache in O(1) time
    whenever documents or chunks are created, updated, or removed.
    """
    cache_service.invalidate_retrieval_cache()
    logger.info(f"[CACHE-INVALIDATION] Retrieval cache cleared on {sender.__name__} modification (ID: {getattr(instance, 'id', 'N/A')}).")
