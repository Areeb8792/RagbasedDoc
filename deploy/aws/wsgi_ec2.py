"""Warm the repository's configured encoder before accepting production requests."""
from config.wsgi import application
from django.conf import settings
from rag.services.embeddings import embedding_service

encoder = embedding_service.model
dim_fn = getattr(encoder, "get_embedding_dimension", None) or getattr(
    encoder, "get_sentence_embedding_dimension", None
)
if encoder is None or dim_fn is None or dim_fn() != settings.EMBEDDING_DIMENSION:
    raise RuntimeError("Morpheus requires the configured embedding model before serving requests.")
