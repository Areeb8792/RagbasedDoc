import uuid
from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.conf import settings
from django.utils import timezone

class CustomUserManager(BaseUserManager):
    """Custom user manager supporting email-based or username-based authentication"""
    def create_user(self, email, username, password=None, **extra_fields):
        if not email:
            raise ValueError('The Email field must be set')
        email = self.normalize_email(email)
        user = self.model(email=email, username=username, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, username, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', 'superadmin')
        extra_fields.setdefault('is_email_verified', True)
        extra_fields.setdefault('email_verified_at', timezone.now())

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')

        return self.create_user(email, username, password, **extra_fields)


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

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CustomUserManager()

    REQUIRED_FIELDS = ['email']

    class Meta:
        ordering = ['-date_joined']

    @property
    def is_admin_or_superadmin(self):
        return self.role in ['admin', 'superadmin'] or self.is_staff or self.is_superuser

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class EmailVerificationChallenge(models.Model):
    """
    Dedicated security challenge model for email OTP verification.
    Stores cryptographically keyed HMAC-SHA256 digests bound to user, email, and purpose.
    OTPs are single-use, time-bounded, and rate-limited.
    """
    PURPOSE_CHOICES = (
        ('registration_verification', 'Registration Verification'),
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
        return self.failed_attempts >= max_attempts

    def is_valid(self, max_attempts: int = 5) -> bool:
        return not self.is_expired() and not self.is_consumed() and not self.is_locked_out(max_attempts)

    def __str__(self):
        status_str = "consumed" if self.is_consumed() else ("expired" if self.is_expired() else "active")
        return f"Challenge {self.id} for {self.email} [{self.purpose}] ({status_str})"
