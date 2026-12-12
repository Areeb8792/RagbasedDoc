import sys
from django.apps import AppConfig
from django.db.backends.signals import connection_created
from config.rls import install_rls_wrapper_on_connection


def _apply_postgres_session_guards(sender, connection, **kwargs):
    if connection.vendor != 'postgresql':
        return
    install_rls_wrapper_on_connection(connection)
    # Skip migration, backup, or long-running Celery worker processes
    cmd = ' '.join(sys.argv).lower()
    if any(tok in cmd for tok in ('migrate', 'makemigrations', 'dumpdata', 'celery', 'test', 'backup_database')):
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = 30000")
            cursor.execute("SET lock_timeout = 10000")
            cursor.execute("SET idle_in_transaction_session_timeout = 60000")
    except Exception:
        pass


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        connection_created.connect(_apply_postgres_session_guards, dispatch_uid='morpheus_pg_timeouts')
