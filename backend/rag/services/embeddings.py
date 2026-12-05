import logging
import threading
import numpy as np
from typing import List, Optional
from django.conf import settings
from .cache_service import cache_service

logger = logging.getLogger(__name__)

class EmbeddingService:
    """
    Singleton embedding service wrapping SentenceTransformer ('all-MiniLM-L6-v2').
    Features:
    - Thread-safe lazy or eager initialization
    - Query embedding caching (MD5 -> normalized vector, 24h TTL)
    - Explicit warm-up probe for zero cold-start latency
    - Clean degraded mode (returns None on failure instead of pseudo-random hallucinated vectors)
    """
    _instance = None
    _model = None
    _lock = threading.Lock()
    _is_initialized = False

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super(EmbeddingService, cls).__new__(cls)
        return cls._instance

    def _initialize_model(self):
        with self._lock:
            if self._model is not None:
                return
            model_name = getattr(settings, 'EMBEDDING_MODEL_NAME', 'sentence-transformers/all-MiniLM-L6-v2')
            logger.info(f"[EMBEDDINGS] Initializing SentenceTransformer model: {model_name}")
            try:
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(model_name)
                self._is_initialized = True
                logger.info("[EMBEDDINGS] SentenceTransformer model loaded successfully.")
            except Exception as e:
                logger.error(
                    f"[EMBEDDINGS] Failed to load SentenceTransformer ({model_name}): {e}. "
                    "Dense vector search will degrade gracefully to keyword search.",
                    exc_info=True
                )
                self._model = None
                self._is_initialized = False

    @property
    def model(self):
        if self._model is None and not self._is_initialized:
            self._initialize_model()
        return self._model

    def warm_up(self):
        """
        Eagerly loads model weights and runs a 1-token test inference.
        Called on worker process start to eliminate cold-start latency for user queries.
        """
        try:
            if self.model is not None:
                _ = self.embed_text("morpheus system warm-up probe", use_cache=False)
                logger.info("[EMBEDDINGS] Embedding service successfully warmed up. Zero cold-start latency ready.")
        except Exception as e:
            logger.warning(f"[EMBEDDINGS] Warm-up probe encountered error: {e}")

    def embed_text(self, text: str, use_cache: bool = True) -> Optional[List[float]]:
        """
        Generates a 384-d normalized embedding vector for a single text string.
        Utilizes query caching for instantaneous repeat retrievals.
        Returns None if model is unavailable so the retriever can degrade to keyword search.
        """
        if not text or not text.strip():
            return [0.0] * getattr(settings, 'EMBEDDING_DIMENSION', 384)

        text = text.strip()

        if use_cache:
            cached_vec = cache_service.get_query_embedding(text)
            if cached_vec is not None:
                return cached_vec

        if self.model is not None:
            try:
                embedding = self.model.encode(text, convert_to_numpy=True, normalize_embeddings=True)
                vec = embedding.tolist()
                if use_cache:
                    cache_service.set_query_embedding(text, vec)
                return vec
            except Exception as e:
                logger.error(f"[EMBEDDINGS] Encoding error for text: {e}")
                return None

        # Model is unavailable: log explicit degraded mode (NO pseudo-random vector hallucination)
        logger.warning("[EMBEDDINGS] Model unavailable. Returning None for clean keyword-only degradation.")
        return None

    def embed_documents(self, texts: List[str], batch_size: int = 32) -> List[List[float]]:
        """
        Batch generates 384-d normalized embedding vectors for ingestion/indexing.
        """
        if not texts:
            return []

        clean_texts = [t.strip() if t and t.strip() else "empty document" for t in texts]

        if self.model is not None:
            try:
                embeddings = self.model.encode(
                    clean_texts,
                    batch_size=batch_size,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                    normalize_embeddings=True
                )
                return [emb.tolist() for emb in embeddings]
            except Exception as e:
                logger.error(f"[EMBEDDINGS] Batch embedding failed: {e}")
                raise

        # If model cannot be loaded during document indexing, raise exception to prevent corrupting DB
        raise RuntimeError("Embedding model is unavailable. Ingestion cannot proceed without valid embeddings.")

embedding_service = EmbeddingService()
