import os
import sys
import threading
from django.apps import AppConfig


class RagConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'rag'

    def ready(self):
        # Eagerly warm up only in server processes (Gunicorn/WSGI/ASGI or manage.py runserver),
        # never during administrative management commands (changepassword, migrate, check, etc.) or tests.
        prog = os.path.basename(sys.argv[0]) if sys.argv else ''
        is_gunicorn = 'gunicorn' in prog
        is_runserver = prog == 'manage.py' and 'runserver' in sys.argv
        if not (is_gunicorn or is_runserver):
            return

        def _async_warmup():
            try:
                from .services.embeddings import embedding_service
                embedding_service.warm_up()
            except Exception:
                pass

        # Warm up asynchronously so server boots without blocking
        warmup_thread = threading.Thread(target=_async_warmup, daemon=True)
        warmup_thread.start()
