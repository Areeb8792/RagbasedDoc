from datetime import timedelta
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.exceptions import InvalidToken

from .models import (
    User, AuthSession,
    is_reserved_admin_username, is_reserved_admin_email,
)
from .services.otp_service import (
    mask_email,
    resend_verification_otp,
    OTPRateLimitError,
    OTPValidationError,
)


def issue_session_tokens(
    user: User,
    mfa_verified: bool = False,
    ip_address: str = '',
    user_agent: str = '',
) -> dict:
    """
    Creates a tracked AuthSession and issues JWT access + refresh tokens bound
    to session ID (sid), token_version (tv), live role, and MFA verification state.
    """
    now = timezone.now()
    if user.is_admin_or_superadmin:
        abs_seconds = getattr(settings, 'ADMIN_SESSION_ABSOLUTE_SECONDS', 28800)
        access_minutes = getattr(settings, 'ADMIN_JWT_ACCESS_MINUTES', 15)
    else:
        abs_seconds = getattr(settings, 'STUDENT_SESSION_ABSOLUTE_SECONDS', 7 * 86400)
        access_minutes = int(settings.SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'].total_seconds() // 60)

    absolute_expires_at = now + timedelta(seconds=abs_seconds)

    session = AuthSession.objects.create(
        user=user,
        token_version=user.token_version,
        current_refresh_jti='pending',
        mfa_verified=bool(mfa_verified),
        mfa_verified_at=now if mfa_verified else None,
        last_refreshed_at=now,
        absolute_expires_at=absolute_expires_at,
        ip_address=ip_address or None,
        user_agent=(user_agent or '')[:255],
    )

    refresh = RefreshToken.for_user(user)
    refresh['sid'] = str(session.id)
    refresh['tv'] = user.token_version
    refresh['role'] = user.role
    refresh['mfa'] = bool(mfa_verified)

    access = refresh.access_token
    access['sid'] = str(session.id)
    access['tv'] = user.token_version
    access['role'] = user.role
    access['mfa'] = bool(mfa_verified)
    access.set_exp(from_time=now, lifetime=timedelta(minutes=access_minutes))

    session.current_refresh_jti = str(refresh['jti'])
    session.save(update_fields=['current_refresh_jti'])

    return {
        'session': session,
        'access': str(access),
        'refresh': str(refresh),
    }


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'department', 'student_id', 'preferred_language',
            'theme_preference', 'interests', 'date_joined', 'is_active',
            'is_email_verified', 'email_verified_at'
        )
        read_only_fields = (
            'id', 'username', 'email', 'role', 'date_joined', 'is_active',
            'is_email_verified', 'email_verified_at'
        )


def _reclaim_abandoned_unverified_account(*, email: str = None, username: str = None) -> None:
    """
    Releases stale unverified student accounts older than UNVERIFIED_ACCOUNT_TTL_HOURS
    that have never logged in and hold zero documents/conversations so abandoned
    registrations cannot permanently squat another user's email address.
    """
    ttl_hours = int(getattr(settings, 'UNVERIFIED_ACCOUNT_TTL_HOURS', 24))
    if ttl_hours <= 0:
        return
    cutoff = timezone.now() - timedelta(hours=ttl_hours)
    qs = User.objects.filter(
        is_email_verified=False,
        role='student',
        is_staff=False,
        is_superuser=False,
        last_login__isnull=True,
        date_joined__lt=cutoff,
    )
    if email:
        qs = qs.filter(email__iexact=email)
    elif username:
        qs = qs.filter(username__iexact=username)
    else:
        return

    with transaction.atomic():
        for candidate in qs.select_for_update():
            if candidate.uploaded_documents.exists() or candidate.conversations.exists():
                continue
            candidate.delete()


class RegisterSerializer(serializers.ModelSerializer):
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True, min_length=8)
    password_confirm = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = (
            'id', 'username', 'email', 'password', 'password_confirm',
            'first_name', 'last_name', 'department', 'student_id',
            'preferred_language', 'theme_preference', 'interests'
        )

    def validate_username(self, value):
        normalized = (value or '').strip()
        if not normalized:
            raise serializers.ValidationError("Username is required.")
        if is_reserved_admin_username(normalized):
            raise serializers.ValidationError("This username is unavailable.")
        _reclaim_abandoned_unverified_account(username=normalized)
        if User.objects.filter(username__iexact=normalized).exists():
            # Generic validation message avoids disclosing reserved administrator identity
            raise serializers.ValidationError("This username is unavailable.")
        return normalized

    def validate_email(self, value):
        normalized = (value or '').strip().lower()
        if is_reserved_admin_email(normalized):
            raise serializers.ValidationError("Registration could not be completed with this email address.")
        _reclaim_abandoned_unverified_account(email=normalized)
        if User.objects.filter(email__iexact=normalized).exists():
            # Generic message avoids enumerating or disclosing the canonical admin email
            raise serializers.ValidationError("Registration could not be completed with this email address.")
        return normalized

    def validate(self, attrs):
        if attrs.get('password') != attrs.get('password_confirm'):
            raise serializers.ValidationError({"password": "Passwords do not match."})

        # Enforce Django AUTH_PASSWORD_VALIDATORS
        candidate_user = User(
            username=attrs.get('username', ''),
            email=attrs.get('email', ''),
            first_name=attrs.get('first_name', ''),
            last_name=attrs.get('last_name', ''),
        )
        try:
            validate_password(attrs.get('password'), user=candidate_user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})

        # Strictly force student role; public admin registration is prohibited
        attrs['role'] = 'student'
        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm', None)
        password = validated_data.pop('password')
        validated_data['role'] = 'student'
        validated_data['is_staff'] = False
        validated_data['is_superuser'] = False
        validated_data['is_email_verified'] = False
        user = User.objects.create_user(password=password, **validated_data)
        return user


_DUMMY_PASSWORD_HASH = make_password('morpheus-constant-time-dummy-password-probe')


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username_or_email = attrs.get('username', '').strip()
        password = attrs.get('password', '')

        user = None
        if '@' in username_or_email:
            user_obj = User.objects.filter(email__iexact=username_or_email).first()
        else:
            user_obj = User.objects.filter(username__iexact=username_or_email).first()

        if user_obj:
            user = authenticate(username=user_obj.username, password=password)
        else:
            # Constant-work PBKDF2 verification equalizes timing for nonexistent accounts
            check_password(password, _DUMMY_PASSWORD_HASH)

        if not user:
            raise serializers.ValidationError({"detail": "Invalid credentials provided."})

        if not user.is_active:
            raise serializers.ValidationError({"detail": "This account is inactive. Please contact your administrator."})

        # Privileged administrator accounts MUST complete mandatory login OTP MFA on every login
        if user.is_admin_or_superadmin:
            if not user.is_email_verified:
                raise serializers.ValidationError({"detail": "Administrator email verification is incomplete. Contact system maintenance."})
            return {
                'user': user,
                'mfa_required': True,
            }

        # Non-admin users require prior email verification (once at registration)
        if not user.is_email_verified:
            challenge = user.email_challenges.filter(
                purpose='registration_verification',
                consumed_at__isnull=True
            ).order_by('-created_at').first()

            challenge_id = None
            if challenge and not challenge.is_expired() and not challenge.is_locked_out():
                challenge_id = str(challenge.id)
            else:
                try:
                    new_ch, raw_otp = resend_verification_otp(
                        user=user,
                        purpose='registration_verification',
                    )
                    from .services.email_service import send_otp_verification_email
                    send_otp_verification_email(user, raw_otp, new_ch)
                    challenge_id = str(new_ch.id)
                except OTPRateLimitError as rate_err:
                    raise serializers.ValidationError({
                        "detail": str(rate_err),
                        "code": rate_err.code,
                        "cooldown_remaining": rate_err.cooldown_remaining,
                    })
                except OTPValidationError:
                    challenge_id = str(challenge.id) if challenge else None
                except Exception:
                    challenge_id = str(challenge.id) if challenge else None

            raise serializers.ValidationError({
                "detail": "Please verify your email address before logging in.",
                "code": "EMAIL_NOT_VERIFIED",
                "email_verified": False,
                "challenge_id": challenge_id,
                "email": user.email,
                "masked_email": mask_email(user.email)
            })

        return {
            'user': user,
            'mfa_required': False,
        }


class VerifyEmailSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=False)
    email = serializers.EmailField(required=False)
    otp = serializers.CharField(required=True, min_length=6, max_length=6)

    def validate_otp(self, value):
        val = value.strip()
        if not val.isdigit() or len(val) != 6:
            raise serializers.ValidationError("Verification code must be exactly 6 digits.")
        return val

    def validate(self, attrs):
        if not attrs.get('challenge_id') and not attrs.get('email'):
            raise serializers.ValidationError("Either challenge_id or email must be provided.")
        return attrs


class ResendOtpSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=False)
    email = serializers.EmailField(required=False)

    def validate(self, attrs):
        if not attrs.get('challenge_id') and not attrs.get('email'):
            raise serializers.ValidationError("Either challenge_id or email must be provided.")
        return attrs


class AdminVerifyLoginOtpSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=True)
    otp = serializers.CharField(required=True, min_length=6, max_length=6)

    def validate_otp(self, value):
        val = value.strip()
        if not val.isdigit() or len(val) != 6:
            raise serializers.ValidationError("Verification code must be exactly 6 digits.")
        return val


class AdminResendLoginOtpSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=True)


class CustomTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Hardened JWT Token Refresh Serializer:
    - Accepts refresh token from request body OR HttpOnly refresh cookie.
    - Enforces live DB user status (is_active, is_email_verified, token_version, role).
    - Enforces tracked AuthSession validity, absolute session expiry, MFA state,
      and single-use rotating refresh JTI (detecting & revoking token replay).
    """
    refresh = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        request = self.context.get('request')
        raw_refresh = attrs.get('refresh')
        if not raw_refresh and request is not None:
            cookie_name = getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh')
            raw_refresh = request.COOKIES.get(cookie_name)

        if not raw_refresh:
            raise InvalidToken("Refresh token is required.")

        try:
            old_token = self.token_class(raw_refresh)
        except Exception:
            raise InvalidToken("Invalid or expired refresh token.")

        user_id = old_token.get('user_id')
        sid = old_token.get('sid')
        tv = old_token.get('tv')
        token_role = old_token.get('role')
        jti = str(old_token.get('jti', ''))

        user = User.objects.filter(id=user_id).first()
        if not user or not user.is_active:
            raise InvalidToken("User account is inactive or not found.")
        if not user.is_email_verified:
            raise InvalidToken("User email address has not been verified.")
        if tv != user.token_version or token_role != user.role:
            raise InvalidToken("Session has been invalidated.")
        if not sid:
            raise InvalidToken("Session tracking identifier missing.")

        now = timezone.now()
        with transaction.atomic():
            session = AuthSession.objects.select_for_update().filter(id=sid, user=user).first()
            if not session or session.revoked_at is not None:
                raise InvalidToken("Session has been revoked.")
            if now >= session.absolute_expires_at:
                session.revoked_at = now
                session.revoked_reason = 'absolute_expiry'
                session.save(update_fields=['revoked_at', 'revoked_reason'])
                raise InvalidToken("Session absolute lifetime expired. Please sign in again.")
            if session.token_version != user.token_version:
                raise InvalidToken("Session has been revoked.")

            if user.is_admin_or_superadmin:
                if old_token.get('mfa') is not True or not session.mfa_verified or session.mfa_verified_at is None:
                    raise InvalidToken("Administrator MFA verification is required.")

            # Single-use refresh JTI check: replay revokes entire session immediately
            if session.current_refresh_jti != jti:
                session.revoked_at = now
                session.revoked_reason = 'refresh_replay_detected'
                session.save(update_fields=['revoked_at', 'revoked_reason'])
                raise InvalidToken("Refresh token replay detected; session revoked.")

            if getattr(settings, 'SIMPLE_JWT', {}).get('BLACKLIST_AFTER_ROTATION', True):
                try:
                    old_token.blacklist()
                except Exception:
                    pass

            # Rotate refresh & issue new short-lived access token (preserving absolute_expires_at)
            new_refresh = RefreshToken.for_user(user)
            new_refresh['sid'] = str(session.id)
            new_refresh['tv'] = user.token_version
            new_refresh['role'] = user.role
            new_refresh['mfa'] = bool(session.mfa_verified)

            remaining_abs = session.absolute_expires_at - now
            if remaining_abs < new_refresh.lifetime:
                new_refresh.set_exp(from_time=now, lifetime=remaining_abs)

            new_access = new_refresh.access_token
            new_access['sid'] = str(session.id)
            new_access['tv'] = user.token_version
            new_access['role'] = user.role
            new_access['mfa'] = bool(session.mfa_verified)
            if user.is_admin_or_superadmin:
                admin_mins = getattr(settings, 'ADMIN_JWT_ACCESS_MINUTES', 15)
                access_life = min(timedelta(minutes=admin_mins), remaining_abs)
                new_access.set_exp(from_time=now, lifetime=access_life)

            session.current_refresh_jti = str(new_refresh['jti'])
            session.last_refreshed_at = now
            session.save(update_fields=['current_refresh_jti', 'last_refreshed_at'])

        return {
            'access': str(new_access),
            'refresh': str(new_refresh),
            'is_admin': user.is_admin_or_superadmin,
        }


class ProfileUpdateSerializer(serializers.ModelSerializer):
    """Allows ordinary profile preference updates only; blocks identity and privilege fields."""
    class Meta:
        model = User
        fields = (
            'first_name', 'last_name', 'department', 'student_id',
            'preferred_language', 'theme_preference', 'interests'
        )


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True, write_only=True)
    new_password = serializers.CharField(required=True, min_length=8, write_only=True)

    def validate_old_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is not correct.")
        return value

    def validate_new_password(self, value):
        user = self.context['request'].user
        try:
            validate_password(value, user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value


class ForgotPasswordRequestSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True, max_length=254)

    def validate_email(self, value):
        return (value or '').strip().lower()


class PasswordResetVerifyOtpSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True, max_length=254)
    otp = serializers.CharField(required=True, min_length=6, max_length=6)

    def validate_email(self, value):
        return (value or '').strip().lower()

    def validate_otp(self, value):
        val = (value or '').strip()
        if not val.isdigit() or len(val) != 6:
            raise serializers.ValidationError("Verification code must be exactly 6 digits.")
        return val


class PasswordResetResendOtpSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True, max_length=254)

    def validate_email(self, value):
        return (value or '').strip().lower()


class PasswordResetConfirmSerializer(serializers.Serializer):
    reset_token = serializers.CharField(required=True, write_only=True, max_length=256)
    email = serializers.EmailField(required=False, allow_blank=True, max_length=254)
    new_password = serializers.CharField(required=True, min_length=8, write_only=True)
    new_password_confirm = serializers.CharField(required=True, min_length=8, write_only=True)

    def validate_email(self, value):
        return (value or '').strip().lower()

    def validate(self, attrs):
        if attrs.get('new_password') != attrs.get('new_password_confirm'):
            raise serializers.ValidationError({"new_password_confirm": ["Passwords do not match."]})
        return attrs


class AdminUserManagementSerializer(serializers.ModelSerializer):
    """
    Administrator directory serializer:
    Role, staff, superuser, username, email, and verification flags are strictly read-only
    to eliminate vertical privilege escalation and identity tampering (MOR-002).
    """
    class Meta:
        model = User
        fields = (
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'is_active', 'is_email_verified', 'email_verified_at',
            'department', 'student_id', 'date_joined'
        )
        read_only_fields = (
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'is_email_verified', 'email_verified_at',
            'department', 'student_id', 'date_joined'
        )
