from django.core.management.base import BaseCommand
from django.db import transaction
from analytics.models import KnowledgeGap
from chat.models import Message
from config.rls import rls_context


class Command(BaseCommand):
    help = (
        'Identifies and safely removes KnowledgeGap entries originating solely from '
        'private personal-scope or collection conversations without printing query content.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Delete confirmed personal-scope contaminated KnowledgeGap rows.')

    def handle(self, *args, **options):
        with rls_context(scope='management'):
            self._run(options)

    def _run(self, options):
        contaminated_ids = []
        for gap in KnowledgeGap.objects.all().only('id', 'query_text', 'frequency', 'status'):
            personal_match = Message.objects.filter(
                role='user',
                content__startswith=gap.query_text[:200],
            ).filter(
                conversation__collection__isnull=False
            ) | Message.objects.filter(
                role='user',
                content__startswith=gap.query_text[:200],
                conversation__document__is_personal=True,
            )
            institutional_match = Message.objects.filter(
                role='user',
                content__startswith=gap.query_text[:200],
                conversation__scope='institutional',
                conversation__collection__isnull=True,
                conversation__document__isnull=True,
            )
            if personal_match.exists() and not institutional_match.exists():
                contaminated_ids.append(str(gap.id))

        self.stdout.write(f"Confirmed personal-scope contaminated KnowledgeGap records: {len(contaminated_ids)}")
        for gid in contaminated_ids:
            self.stdout.write(f" - UUID: {gid}")

        if options['apply'] and contaminated_ids:
            with transaction.atomic():
                deleted, _ = KnowledgeGap.objects.filter(id__in=contaminated_ids).delete()
            self.stdout.write(self.style.SUCCESS(f"Removed {deleted} contaminated KnowledgeGap row(s)."))
        elif contaminated_ids:
            self.stdout.write("Dry-run only. Re-run with --apply to remove these UUIDs.")
