import getpass
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from accounts.services.otp_service import invalidate_user_challenges
from audit.services import log_audit_event


class Command(BaseCommand):
    help = (
        "Authorized infrastructure-level recovery for the canonical administrator: "
        "clears MFA lockouts, revokes all active sessions, and optionally updates email or password."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--clear-mfa-lockout',
            action='store_true',
            help='Consume active/locked admin_login_mfa challenges so administrator can request a fresh OTP.',
        )
        parser.add_argument(
            '--reset-password',
            action='store_true',
            help='Prompt interactively (hidden input) to rotate the administrator password.',
        )

    def handle(self, *args, **options):
        canonical_username = getattr(settings, 'CANONICAL_ADMIN_USERNAME', 'admin').strip()
        raw_password = None

        if options['reset_password']:
            p1 = getpass.getpass('Enter new administrator recovery password: ')
            p2 = getpass.getpass('Confirm new administrator recovery password: ')
            if not p1 or p1 != p2:
                raise CommandError('Passwords were empty or did not match.')
            raw_password = p1

        with transaction.atomic():
            admin_user = User.objects.select_for_update().filter(username=canonical_username).first()
            if not admin_user:
                raise CommandError(f"Canonical administrator '{canonical_username}' not found.")

            now = timezone.now()
            if raw_password:
                try:
                    validate_password(raw_password, user=admin_user)
                except ValidationError as exc:
                    raise CommandError(' '.join(exc.messages))
                admin_user.set_password(raw_password)
                admin_user.last_password_change_at = now
                admin_user.save(update_fields=['password', 'last_password_change_at'])

            admin_user.revoke_all_sessions(reason='admin_infrastructure_recovery')
            cleared = invalidate_user_challenges(admin_user)

            log_audit_event(
                actor=admin_user,
                action='admin_recovery_executed',
                target_type='User',
                target_id=str(admin_user.id),
                metadata={
                    'cleared_challenges': cleared,
                    'password_reset': bool(raw_password),
                    'clear_mfa_lockout': bool(options['clear_mfa_lockout']),
                },
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Administrator recovery completed for '{admin_user.username}' (PK={admin_user.id}). "
                "All prior sessions revoked; fresh password + email OTP required at next login."
            )
        )
