import getpass
from django.conf import settings
from config.rls import rls_context
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import User
from accounts.services.otp_service import invalidate_user_challenges
from audit.services import log_audit_event


class Command(BaseCommand):
    help = (
        "Idempotently consolidates and enforces the exclusive canonical administrator "
        "identity ('admin' / 'sayyedareeb90@gmail.com'), demoting any extra privileged accounts."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--set-password',
            action='store_true',
            help='Prompt interactively (hidden input) to set a new administrator password.',
        )
        parser.add_argument(
            '--require-fresh-verification',
            action='store_true',
            help='Revoke all sessions and clear active OTP challenges for the administrator.',
        )
        parser.add_argument(
            '--lock-demo-student',
            action='store_true',
            help='Set an unusable password and revoke sessions on the seeded demo student account.',
        )

    def handle(self, *args, **options):
        with rls_context(scope='management'):
            self._run_canonical_admin(options)

    def _run_canonical_admin(self, options):
        canonical_username = getattr(settings, 'CANONICAL_ADMIN_USERNAME', 'admin').strip()
        canonical_email = getattr(settings, 'CANONICAL_ADMIN_EMAIL', 'sayyedareeb90@gmail.com').strip().lower()

        raw_password = None
        if options['set_password']:
            p1 = getpass.getpass('Enter new canonical administrator password: ')
            p2 = getpass.getpass('Confirm new canonical administrator password: ')
            if not p1 or p1 != p2:
                raise CommandError('Passwords were empty or did not match.')
            raw_password = p1

        with transaction.atomic():
            # 1. Check for conflicting non-admin account holding the reserved email
            conflicting = (
                User.objects.select_for_update()
                .filter(email__iexact=canonical_email)
                .exclude(username=canonical_username)
                .first()
            )
            if conflicting:
                raise CommandError(
                    f"Conflicting account '{conflicting.username}' ({conflicting.id}) uses {canonical_email}. "
                    "Inspect dependent records and resolve safely before proceeding."
                )

            # 2. Demote all secondary privileged accounts while preserving their ordinary data
            extra_privileged = User.objects.select_for_update().filter(
                Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)
            ).exclude(username=canonical_username)

            demoted_count = 0
            for extra in extra_privileged:
                extra.role = 'student'
                extra.is_staff = False
                extra.is_superuser = False
                extra.save(update_fields=['role', 'is_staff', 'is_superuser'])
                extra.revoke_all_sessions(reason='privileged_consolidation_demotion')
                demoted_count += 1
                self.stdout.write(f"Demoted secondary privileged user '{extra.username}' ({extra.id}) to student.")

            # 3. Locate or provision canonical admin preserving existing PK
            now = timezone.now()
            admin_user = User.objects.select_for_update().filter(username__iexact=canonical_username).first()
            created = False
            if admin_user:
                admin_user.username = canonical_username
                admin_user.email = canonical_email
                admin_user.role = 'admin'
                admin_user.is_staff = True
                admin_user.is_superuser = True
                admin_user.is_active = True
                admin_user.is_email_verified = True
                if not admin_user.email_verified_at:
                    admin_user.email_verified_at = now
                admin_user.save(update_fields=[
                    'username', 'email', 'role', 'is_staff', 'is_superuser',
                    'is_active', 'is_email_verified', 'email_verified_at',
                ])
            else:
                admin_user = User.objects.create_superuser(
                    email=canonical_email,
                    username=canonical_username,
                    password=raw_password,
                    is_email_verified=True,
                    email_verified_at=now,
                )
                created = True

            if raw_password and not created:
                try:
                    validate_password(raw_password, user=admin_user)
                except ValidationError as exc:
                    raise CommandError(' '.join(exc.messages))
                admin_user.set_password(raw_password)
                admin_user.last_password_change_at = now
                admin_user.save(update_fields=['password', 'last_password_change_at'])

            if raw_password or options['require_fresh_verification'] or not created:
                admin_user.revoke_all_sessions(reason='canonical_admin_consolidation')
                invalidate_user_challenges(admin_user)

            # 4. Neutralize seeded demo student password if requested
            if options['lock_demo_student']:
                demo_student = User.objects.select_for_update().filter(
                    username='student', email__iexact='student@college.edu'
                ).first()
                if demo_student:
                    demo_student.set_unusable_password()
                    demo_student.save(update_fields=['password'])
                    demo_student.revoke_all_sessions(reason='demo_password_neutralized')
                    self.stdout.write("Locked password and revoked sessions on seeded 'student' account.")

            log_audit_event(
                actor=admin_user,
                action='canonical_admin_consolidated',
                target_type='User',
                target_id=str(admin_user.id),
                metadata={
                    'created': created,
                    'demoted_privileged_count': demoted_count,
                    'password_updated': bool(raw_password),
                },
            )

        priv_total = User.objects.filter(
            Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)
        ).count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Canonical admin '{admin_user.username}' (PK={admin_user.id}) consolidated. "
                f"Total privileged accounts: {priv_total}."
            )
        )
