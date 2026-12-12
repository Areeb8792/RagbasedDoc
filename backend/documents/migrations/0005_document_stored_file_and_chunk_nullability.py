import documents.services.validators
import documents.models
from django.db import migrations, models


def ensure_sqlite_chunk_embedding_nullable(apps, schema_editor):
    """
    Ensure DocumentChunk.embedding allows NULL on SQLite test/dev databases where
    migration 0004 only altered PostgreSQL directly via SeparateDatabaseAndState.
    """
    if schema_editor.connection.vendor != 'sqlite':
        return
    DocumentChunk = apps.get_model('documents', 'DocumentChunk')
    old_field = models.JSONField(blank=True, default=list, null=False)
    old_field.set_attributes_from_name('embedding')
    new_field = models.JSONField(blank=True, default=list, null=True)
    new_field.set_attributes_from_name('embedding')
    schema_editor.alter_field(DocumentChunk, old_field, new_field)


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0004_pgvector_embedding'),
    ]

    operations = [
        migrations.AlterField(
            model_name='document',
            name='stored_file',
            field=models.FileField(upload_to=documents.services.validators.secure_document_upload_path),
        ),
        migrations.AlterField(
            model_name='documentchunk',
            name='embedding',
            field=documents.models.get_embedding_field(),
        ),
        migrations.RunPython(ensure_sqlite_chunk_embedding_nullable, migrations.RunPython.noop),
    ]
