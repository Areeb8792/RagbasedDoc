from django.conf import settings
from django.db import migrations
from documents.models import get_embedding_field


def enable_pgvector_and_convert_embedding(apps, schema_editor):
    """Enable pgvector on PostgreSQL and convert DocumentChunk.embedding to vector(N)."""
    if schema_editor.connection.vendor != 'postgresql':
        return
    dim = int(getattr(settings, 'EMBEDDING_DIMENSION', 384))
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('CREATE EXTENSION IF NOT EXISTS vector;')
        cursor.execute(
            """
            SELECT format_type(atttypid, atttypmod)
            FROM pg_attribute
            WHERE attrelid = to_regclass('documents_documentchunk')
              AND attname = 'embedding'
              AND NOT attisdropped
            """
        )
        row = cursor.fetchone()
        expected = f'vector({dim})'
        if row and row[0] == expected:
            return
        cursor.execute('ALTER TABLE documents_documentchunk ALTER COLUMN embedding DROP DEFAULT;')
        cursor.execute('ALTER TABLE documents_documentchunk ALTER COLUMN embedding DROP NOT NULL;')
        cursor.execute(
            f"""
            ALTER TABLE documents_documentchunk
            ALTER COLUMN embedding TYPE vector({dim})
            USING (
                CASE
                    WHEN embedding IS NULL THEN NULL
                    WHEN jsonb_typeof(embedding) = 'array' AND jsonb_array_length(embedding) = {dim}
                        THEN embedding::text::vector({dim})
                    ELSE NULL
                END
            );
            """
        )


def reverse_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0003_knowledgecollection_icon'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(enable_pgvector_and_convert_embedding, reverse_noop),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name='documentchunk',
                    name='embedding',
                    field=get_embedding_field(),
                ),
            ],
        ),
    ]
