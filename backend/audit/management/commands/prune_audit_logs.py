from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from audit.models import AuditLog

PRESERVED_SECURITY_ACTIONS = (
    'canonical_admin_consolidated',
    'admin_recovery_executed',
)


class Command(BaseCommand):
    help = 'Prunes aged non-critical AuditLog rows beyond retention threshold to bound DB growth.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=int(getattr(settings, 'AUDIT_LOG_RETENTION_DAYS', 180)),
            help='Retain logs newer than N days (default: AUDIT_LOG_RETENTION_DAYS=180).',
        )
        parser.add_argument('--dry-run', action='store_true', help='Report count without deleting.')

    def handle(self, *args, **options):
        days = max(30, int(options['days']))
        cutoff = timezone.now() - timedelta(days=days)
        qs = AuditLog.objects.filter(timestamp__lt=cutoff).exclude(action__in=PRESERVED_SECURITY_ACTIONS)
        count = qs.count()
        if options['dry_run']:
            self.stdout.write(f"[DRY-RUN] Would prune {count} AuditLog row(s) older than {days} days.")
            return
        deleted, _ = qs.delete()
        self.stdout.write(self.style.SUCCESS(f"Pruned {deleted} AuditLog row(s) older than {days} days."))
