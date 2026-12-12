import uuid
from django.db import models, transaction
from django.db.models import F, Q, Value
from django.db.models.functions import Lower
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone


def get_canonical_admin_username() -> str:
    return getattr(settings, 'CANONICAL_ADMIN_USERNAME', 'admin').strip()


def get_canonical_admin_email() -> str:
    return getattr(settings, 'CANONICAL_ADMIN_EMAIL', 'sayyedareeb90@gmail.com').strip().lower()


def is_reserved_admin_username(username: str) -> bool:
    return (username or '').strip().lower() == get_canonical_admin_username().lower()


def is_reserved_admin_email(email: str) -> bool:
    return (email or '').strip().lower() == get_canonical_admin_email().lower()


class CustomUserManager(BaseUserManager):
    """
    Custom user manager enforcing the exclusive canonical administrator invariant:
    - Public/standard create_user() only creates ordinary 'student' accounts and
      rejects reserved administrator identity or privileged flags.
    - create_superuser() only provisions the single canonical 'admin' identity.
    """

    def create_user(self, email, username, password=None, **extra_fields):
        if not email:
            raise ValueError('The Email field must be set')
        if not username:
            raise ValueError('The Username field must be set')

        allow_canonical_admin = extra_fields.pop('_allow_canonical_admin', False)
        email = self.normalize_email(email).strip().lower()
        username = username.strip()

        if not allow_canonical_admin:
            if is_reserved_admin_username(username) or is_reserved_admin_email(email):
                raise ValidationError('Reserved administrator identity cannot be assigned to a standard user.')
            role = extra_fields.get('role', 'student')
            if role != 'student' or extra_fields.get('is_staff') or extra_fields.get('is_superuser'):
                raise ValidationError('Standard user creation cannot assign administrative privileges.')
            extra_fields['role'] = 'student'
            extra_fields['is_staff'] = False
            extra_fields['is_superuser'] = False

        user = self.model(email=email, username=username, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email=None, username=None, password=None, **extra_fields):
        canonical_username = get_canonical_admin_username()
        canonical_email = get_canonical_admin_email()

        target_username = (username or canonical_username).strip()
        target_email = (email or canonical_email).strip().lower()

        if target_username != canonical_username:
            raise ValidationError(f"Only the canonical '{canonical_username}' administrator username is permitted.")
        if target_email != canonical_email:
            raise ValidationError(f"Canonical administrator email must be '{canonical_email}'.")

        if self.filter(
            Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)
        ).exclude(username=canonical_username).exists():
            raise ValidationError('Another privileged account already exists. Consolidate before provisioning.')

        extra_fields['role'] = 'admin'
        extra_fields['is_staff'] = True
        extra_fields['is_superuser'] = True
        extra_fields['is_active'] = True
        extra_fields.setdefault('is_email_verified', True)
        extra_fields.setdefault('email_verified_at', timezone.now())
        extra_fields['_allow_canonical_admin'] = True

        return self.create_user(target_email, target_username, password, **extra_fields)


class User(AbstractUser):
    ROLE_CHOICES = (
        ('student', 'Student'),
        ('admin', 'Administrator'),
        ('superadmin', 'Super Administrator'),
    )

    LANGUAGE_CHOICES = (
        ('en', 'English'),
        ('hi', 'Hindi (हिंदी)'),
        ('pa', 'Punjabi (ਪੰਜਾਬੀ)'),
    )

    THEME_CHOICES = (
        ('light', 'Light'),
        ('dark', 'Dark'),
        ('system', 'System Default'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True, db_index=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='student', db_index=True)
    department = models.CharField(max_length=120, blank=True, default='')
    student_id = models.CharField(max_length=60, blank=True, default='')
    preferred_language = models.CharField(max_length=10, choices=LANGUAGE_CHOICES, default='en')
    theme_preference = models.CharField(max_length=10, choices=THEME_CHOICES, default='system')
    interests = models.JSONField(default=list, blank=True)

    # Email verification state (distinct from administrative is_active / account suspension)
    is_email_verified = models.BooleanField(default=False, db_index=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)

    # Server-side session/token epoch for immediate global JWT revocation
    token_version = models.PositiveIntegerField(default=1)
    last_password_change_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CustomUserManager()

    REQUIRED_FIELDS = ['email']

    class Meta:
        ordering = ['-date_joined']
        constraints = [
            models.UniqueConstraint(Lower('email'), name='uniq_user_email_ci'),
            models.UniqueConstraint(Lower('username'), name='uniq_user_username_ci'),
            models.UniqueConstraint(
                Value(1),
                condition=Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True),
                name='uniq_single_privileged_user',
            ),
            models.CheckConstraint(
                condition=(
                    (
                        ~Q(username__iexact='admin')
                        & ~Q(email__iexact='sayyedareeb90@gmail.com')
                        & Q(role='student')
                        & Q(is_staff=False)
                        & Q(is_superuser=False)
                    )
                    | (
                        Q(username='admin')
                        & Q(email__iexact='sayyedareeb90@gmail.com')
                        & Q(role='admin')
                        & Q(is_staff=True)
                        & Q(is_superuser=True)
                    )
                ),
                name='chk_exclusive_canonical_admin',
            ),
        ]

    @property
    def is_admin_or_superadmin(self):
        return self.role in ['admin', 'superadmin'] or self.is_staff or self.is_superuser

    def clean(self):
        super().clean()
        if self.email:
            self.email = self.email.strip().lower()
        if self.username:
            self.username = self.username.strip()

        canonical_username = get_canonical_admin_username()
        canonical_email = get_canonical_admin_email()

        is_priv = self.role in ('admin', 'superadmin') or self.is_staff or self.is_superuser
        if is_priv:
            if self.username != canonical_username or (self.email or '').lower() != canonical_email or self.role != 'admin' or not self.is_staff or not self.is_superuser:
                raise ValidationError('Privileged access is exclusively restricted to the canonical administrator identity.')
        else:
            if is_reserved_admin_username(self.username) or is_reserved_admin_email(self.email):
                raise ValidationError('Reserved administrator username or email cannot be used by non-administrator accounts.')

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        if self.username:
            self.username = self.username.strip()
        # Allow targeted field updates like last_login / token_version without full_clean blocking
        update_fields = kwargs.get('update_fields')
        identity_fields = {'username', 'email', 'role', 'is_staff', 'is_superuser'}
        if update_fields is None or identity_fields.intersection(set(update_fields)):
            self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.is_admin_or_superadmin and not getattr(self, '_allow_admin_delete', False):
            raise ValidationError('The canonical administrator account cannot be deleted.')
        return super().delete(*args, **kwargs)

    def revoke_all_sessions(self, reason: str = 'security_revocation'):
        """
        Immediately revokes all issued JWT access/refresh tokens and active OTP
        challenges for this user by incrementing token_version atomically.
        """
        now = timezone.now()
        with transaction.atomic():
            User.objects.filter(pk=self.pk).update(token_version=F('token_version') + 1)
            self.refresh_from_db(fields=['token_version'])
            AuthSession.objects.filter(user=self, revoked_at__isnull=True).update(
                revoked_at=now,
                revoked_reason=reason[:100],
            )
            EmailVerificationChallenge.objects.filter(user=self, consumed_at__isnull=True).update(
                consumed_at=now
            )
            PasswordResetToken.objects.filter(user=self, consumed_at__isnull=True).update(
                consumed_at=now
            )
            try:
                from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

                for out_tok in OutstandingToken.objects.filter(user=self):
                    BlacklistedToken.objects.get_or_create(token=out_tok)
            except Exception:
                pass

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class AuthSession(models.Model):
    """
    Server-side tracked authentication session backing short-lived access tokens
    and rotating refresh tokens with absolute session lifetime & MFA enforcement.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='auth_sessions'
    )
    token_version = models.PositiveIntegerField(default=1)
    current_refresh_jti = models.CharField(max_length=128, db_index=True)
    mfa_verified = models.BooleanField(default=False)
    mfa_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_refreshed_at = models.DateTimeField(default=timezone.now)
    absolute_expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    revoked_reason = models.CharField(max_length=100, blank=True, default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'revoked_at']),
            models.Index(fields=['current_refresh_jti']),
        ]

    def is_active_session(self) -> bool:
        return (
            self.revoked_at is None
            and timezone.now() < self.absolute_expires_at
            and self.token_version == self.user.token_version
        )

    def revoke(self, reason: str = 'logout'):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.revoked_reason = reason[:100]
            self.save(update_fields=['revoked_at', 'revoked_reason'])

    def __str__(self):
        state = 'revoked' if self.revoked_at else 'active'
        return f"Session {self.id} ({self.user.username}, mfa={self.mfa_verified}, {state})"


class EmailVerificationChallenge(models.Model):
    """
    Dedicated security challenge model for email OTP verification and mandatory
    administrator login MFA. Stores keyed HMAC-SHA256 digests bound to user,
    normalized email, and purpose.
    """
    PURPOSE_CHOICES = (
        ('registration_verification', 'Registration Verification'),
        ('admin_login_mfa', 'Administrator Login MFA'),
        ('email_change', 'Email Change Verification'),
        ('password_reset', 'Password Reset Verification'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='email_challenges'
    )
    email = models.EmailField(db_index=True)
    otp_digest = models.CharField(max_length=128, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(default=timezone.now)
    resend_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    purpose = models.CharField(
        max_length=50,
        choices=PURPOSE_CHOICES,
        default='registration_verification',
        db_index=True
    )

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'purpose', 'consumed_at']),
            models.Index(fields=['email', 'purpose']),
            models.Index(fields=['created_at', 'expires_at']),
        ]

    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    def is_consumed(self) -> bool:
        return self.consumed_at is not None

    def is_locked_out(self, max_attempts: int = 5) -> bool:
        if self.locked_until and timezone.now() < self.locked_until:
            return True
        return self.failed_attempts >= max_attempts

    def is_valid(self, max_attempts: int = 5) -> bool:
        return not self.is_expired() and not self.is_consumed() and not self.is_locked_out(max_attempts)

    def __str__(self):
        status_str = "consumed" if self.is_consumed() else ("expired" if self.is_expired() else "active")
        return f"Challenge {self.id} for {self.email} [{self.purpose}] ({status_str})"


class PasswordResetToken(models.Model):
    """
    Short-lived, single-use authorization credential issued only after atomic
    verification of a 'password_reset' EmailVerificationChallenge.
    Stores a keyed HMAC-SHA256 digest; plaintext secrets are never persisted.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_reset_tokens',
    )
    challenge = models.ForeignKey(
        EmailVerificationChallenge,
        on_delete=models.CASCADE,
        related_name='reset_tokens',
    )
    token_digest = models.CharField(max_length=128, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'consumed_at']),
            models.Index(fields=['expires_at', 'consumed_at']),
        ]

    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    def is_consumed(self) -> bool:
        return self.consumed_at is not None

    def is_valid(self) -> bool:
        return not self.is_expired() and not self.is_consumed()

    def __str__(self):
        state = "consumed" if self.is_consumed() else ("expired" if self.is_expired() else "active")
        return f"PasswordResetToken {self.id} for {self.user.username} ({state})"
