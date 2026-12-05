"""Run with manage.py shell on the candidate. Emit only counts and check results."""
from django.conf import settings
from django.db import connection, transaction
from django.contrib.auth import get_user_model
from config.rls import rls_context
from chat.models import Conversation
from documents.models import Document, DocumentChunk
from rag.services.embeddings import embedding_service

def require(check, message):
    if not check:
        raise SystemExit(message)

with transaction.atomic():
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
        server_ssl = cursor.fetchone() == (True,)
        pgconn = getattr(connection.connection, "pgconn", None)
        client_ssl = bool(getattr(pgconn, "ssl_in_use", False))
        require(server_ssl or client_ssl, "Encrypted PostgreSQL session required.")
        cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        require(cursor.fetchone(), "Existing pgvector extension missing.")
        cursor.execute(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = to_regclass(%s) AND attname = 'embedding' AND NOT attisdropped",
            [DocumentChunk._meta.db_table],
        )
        require(cursor.fetchone() == (f"vector({settings.EMBEDDING_DIMENSION})",),
                "Live embedding column differs from the configured vector type. Inspect before migration.")
    with rls_context(scope='management'):
        for model in (get_user_model(), Document, Conversation, DocumentChunk):
            print(model._meta.label, model.objects.count())
        names = list(Document.objects.exclude(stored_file="").exclude(stored_file__isnull=True)
                     .values_list("stored_file", flat=True).order_by("pk"))

storage = Document._meta.get_field("stored_file").storage
require(all(storage.exists(name) for name in names), "Source files missing in configured storage.")
print(f"Storage check passed for {len(names)} references.")
model = embedding_service.model
require(model is not None, "Real embedding model failed to load.")
probe = model.encode("Morpheus deployment verification", normalize_embeddings=True)
require(len(probe) == settings.EMBEDDING_DIMENSION, "Embedding dimension mismatch.")
print("TLS, schema and embedding model checks passed.")
