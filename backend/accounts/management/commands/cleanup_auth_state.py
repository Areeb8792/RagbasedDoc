from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from accounts.models import AuthSession, User


class Command(BaseCommand):
    help = 'Prunes expired/revoked AuthSession rows and stale unverified abandoned accounts.'

    def add_arguments(self, parser):
        parser.add_argument('--session-retention-days', type=int, default=30)
        parser.add_argument(
            '--unverified-ttl-hours',
            type=int,
            default=int(getattr(settings, 'UNVERIFIED_ACCOUNT_TTL_HOURS', 24)),
        )
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        now = timezone.now()
        session_cutoff = now - timedelta(days=max(1, options['session_retention_days']))
        unverified_cutoff = now - timedelta(hours=max(1, options['unverified_ttl_hours']))
        dry_run = options['dry_run']

        stale_sessions = AuthSession.objects.filter(
            revoked_at__lt=session_cutoff
        ) | AuthSession.objects.filter(
            absolute_expires_at__lt=session_cutoff
        )
        session_count = stale_sessions.count()

        abandoned_users = (
            User.objects.filter(
                is_email_verified=False,
                role='student',
                is_staff=False,
                is_superuser=False,
                last_login__isnull=True,
                date_joined__lt=unverified_cutoff,
            )
            .annotate(
                doc_count=Count('uploaded_documents', distinct=True),
                conv_count=Count('conversations', distinct=True),
            )
            .filter(doc_count=0, conv_count=0)
        )
        unverified_count = abandoned_users.count()

        if dry_run:
            self.stdout.write(
                f'[DRY-RUN] Would delete {session_count} expired AuthSession rows and '
                f'{unverified_count} abandoned unverified accounts.'
            )
            return

        deleted_sessions, _ = stale_sessions.delete()
        deleted_users = 0
        for u in abandoned_users.iterator():
            u.delete()
            deleted_users += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Auth cleanup complete: removed {deleted_sessions} session records and '
                f'{deleted_users} abandoned unverified accounts.'
            )
        )
