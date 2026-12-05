import hmac
import hashlib
import secrets
import logging
from datetime import timedelta
from typing import Tuple, Optional
from django.conf import settings
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum
from ..models import User, EmailVerificationChallenge

logger = logging.getLogger(__name__)


class OTPError(Exception):
    """Base exception for OTP service operations."""
    pass


class OTPRateLimitError(OTPError):
    """Raised when cooldown, lockout, or hourly resend limits are violated."""
    def __init__(self, message: str, cooldown_remaining: int = 0, code: str = 'rate_limited'):
        super().__init__(message)
        self.cooldown_remaining = cooldown_remaining
        self.code = code


class OTPValidationError(OTPError):
    """Raised when OTP is invalid, expired, or challenge is exhausted."""
    def __init__(self, message: str, code: str = 'invalid_otp', attempts_remaining: int = 0):
        super().__init__(message)
        self.code = code
        self.attempts_remaining = attempts_remaining


def generate_secure_otp() -> str:
    """
    Generates a cryptographically secure 6-digit decimal string using secrets.
    Values range from '000000' to '999999'.
    """
    return f"{secrets.randbelow(1_000_000):06d}"


def get_otp_hmac_secret() -> bytes:
    """Returns the dedicated HMAC secret key as bytes."""
    secret = getattr(settings, 'OTP_HMAC_SECRET', '') or settings.SECRET_KEY
    return secret.encode('utf-8')


def compute_otp_digest(otp: str, user_id: str, email: str, purpose: str = 'registration_verification') -> str:
    """
    Computes a keyed HMAC-SHA256 digest binding the OTP to the challenge's
    user_id, normalized email address, and purpose.
    """
    secret = get_otp_hmac_secret()
    payload = f"{user_id}:{email.strip().lower()}:{purpose}:{otp}".encode('utf-8')
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def verify_otp_digest(otp: str, challenge: EmailVerificationChallenge) -> bool:
    """
    Performs constant-time HMAC comparison to prevent timing side-channel attacks.
    """
    expected_digest = compute_otp_digest(
        otp=otp,
        user_id=str(challenge.user_id),
        email=challenge.email,
        purpose=challenge.purpose
    )
    return hmac.compare_digest(challenge.otp_digest, expected_digest)


def mask_email(email: str) -> str:
    """
    Returns an obfuscated email string for safe frontend display without
    disclosing unnecessary sensitive account details.
    """
    if not email:
        return ''
    if '@' not in email:
        return '***'
    local_part, domain = email.split('@', 1)
    if len(local_part) <= 1:
        masked_local = f"{local_part}***"
    elif len(local_part) == 2:
        masked_local = f"{local_part[0]}***{local_part[1]}"
    else:
        masked_local = f"{local_part[0]}***{local_part[-1]}"
    return f"{masked_local}@{domain}"


def check_ip_rate_limit(ip_address: Optional[str], limit: int = 40, window_minutes: int = 15) -> None:
    """
    Enforces active rate limiting per client IP address.
    Blocks abusive IPs exceeding threshold within the sliding time window.
    """
    if not ip_address:
        return
    if ip_address in ('127.0.0.1', 'localhost', '::1', 'testserver'):
        return

    now = timezone.now()
    window_start = now - timedelta(minutes=window_minutes)
    recent_challenges = EmailVerificationChallenge.objects.filter(
        ip_address=ip_address,
        created_at__gte=window_start
    ).count()

    max_allowed = getattr(settings, 'OTP_IP_RATE_LIMIT', limit)
    if recent_challenges >= max_allowed:
        raise OTPRateLimitError(
            "Too many verification requests from your network address. Please wait before retrying.",
            cooldown_remaining=window_minutes * 60
        )


def _get_lockout_window_seconds(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_LOCKOUT_SECONDS', 1800)
    return getattr(settings, 'OTP_LOCKOUT_SECONDS', 1800)


def _get_max_attempts(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_MAX_ATTEMPTS', 5)
    return getattr(settings, 'OTP_MAX_ATTEMPTS', 5)


def _get_aggregate_max_attempts(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_AGGREGATE_MAX_ATTEMPTS', 10)
    return getattr(settings, 'OTP_AGGREGATE_MAX_ATTEMPTS', 10)


def _get_cooldown_seconds(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_RESEND_COOLDOWN_SECONDS', 60)
    return getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60)


def _get_expiry_seconds(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_EXPIRY_SECONDS', 300)
    return getattr(settings, 'OTP_EXPIRY_SECONDS', 300)


def _get_max_resends_per_hour(purpose: str) -> int:
    if purpose == 'admin_login_mfa':
        return getattr(settings, 'ADMIN_OTP_MAX_RESENDS_PER_HOUR', 5)
    return getattr(settings, 'OTP_MAX_RESENDS_PER_HOUR', 5)


def _check_account_mfa_lockout(user: User, purpose: str, now) -> None:
    """
    Enforces aggregate failed-attempt lockout across replacement challenges
    within the rolling lockout window. Must be called inside a locked transaction.
    """
    max_attempts = _get_max_attempts(purpose)
    agg_max = _get_aggregate_max_attempts(purpose)
    lockout_seconds = _get_lockout_window_seconds(purpose)
    window_start = now - timedelta(seconds=lockout_seconds)

    recent_qs = EmailVerificationChallenge.objects.filter(
        user=user,
        purpose=purpose,
        created_at__gte=window_start,
    )
    latest = recent_qs.order_by('-created_at').first()
    if latest and ((latest.locked_until and now < latest.locked_until) or latest.failed_attempts >= max_attempts):
        rem = int((latest.locked_until - now).total_seconds()) if (latest.locked_until and now < latest.locked_until) else lockout_seconds
        raise OTPRateLimitError(
            "Too many failed verification attempts. Verification is temporarily locked. Please try again later.",
            cooldown_remaining=max(1, rem),
            code='mfa_locked',
        )

    total_failures = recent_qs.aggregate(total=Sum('failed_attempts'))['total'] or 0
    if total_failures >= agg_max:
        raise OTPRateLimitError(
            "Too many failed verification attempts across recent codes. Verification is temporarily locked.",
            cooldown_remaining=lockout_seconds,
            code='mfa_locked',
        )


def invalidate_user_challenges(user: User, purpose: Optional[str] = None) -> int:
    """Consumes all active unconsumed OTP challenges for the user."""
    qs = EmailVerificationChallenge.objects.filter(user=user, consumed_at__isnull=True)
    if purpose:
        qs = qs.filter(purpose=purpose)
    return qs.update(consumed_at=timezone.now())


def create_verification_challenge(
    user: User,
    email: Optional[str] = None,
    purpose: str = 'registration_verification',
    ip_address: Optional[str] = None
) -> Tuple[EmailVerificationChallenge, str]:
    """
    Creates a new verification challenge with a fresh 6-digit OTP.
    Invalidates any pre-existing unconsumed challenges for this user and purpose.
    Returns: (challenge_instance, raw_otp)
    """
    check_ip_rate_limit(ip_address)

    target_email = (email or user.email).strip().lower()
    expiry_seconds = _get_expiry_seconds(purpose)
    now = timezone.now()

    raw_otp = generate_secure_otp()
    digest = compute_otp_digest(
        otp=raw_otp,
        user_id=str(user.id),
        email=target_email,
        purpose=purpose
    )

    with transaction.atomic():
        EmailVerificationChallenge.objects.filter(
            user=user,
            purpose=purpose,
            consumed_at__isnull=True
        ).update(consumed_at=now)

        challenge = EmailVerificationChallenge.objects.create(
            user=user,
            email=target_email,
            otp_digest=digest,
            expires_at=now + timedelta(seconds=expiry_seconds),
            last_sent_at=now,
            ip_address=ip_address,
            purpose=purpose,
            resend_count=0,
            failed_attempts=0
        )

    logger.info(f"[OTP-SERVICE] Verification challenge created: challenge_id={challenge.id} for user_id={user.id} [{purpose}]")
    return challenge, raw_otp


def resend_verification_otp(
    challenge_id: Optional[str] = None,
    email: Optional[str] = None,
    user: Optional[User] = None,
    ip_address: Optional[str] = None,
    purpose: str = 'registration_verification'
) -> Tuple[EmailVerificationChallenge, str]:
    """
    Issues a replacement OTP while strictly enforcing cooldown (60s),
    lockout state, and rolling hourly frequency limits (max 5 resends/hour).
    """
    now = timezone.now()
    cooldown_seconds = _get_cooldown_seconds(purpose)
    max_resends_per_hour = _get_max_resends_per_hour(purpose)

    with transaction.atomic():
        target_user = user
        existing_challenge = None

        if challenge_id:
            existing_challenge = EmailVerificationChallenge.objects.select_for_update().filter(
                id=challenge_id,
                purpose=purpose
            ).first()
            if existing_challenge:
                target_user = existing_challenge.user

        if not target_user and email:
            target_user = User.objects.filter(email__iexact=email.strip().lower()).first()

        if not target_user:
            raise OTPValidationError("Verification challenge or account not found.", code='not_found')

        # Lock user row to serialize concurrent resend/login challenge provisioning
        target_user = User.objects.select_for_update().get(pk=target_user.pk)

        if purpose == 'registration_verification' and target_user.is_email_verified:
            raise OTPValidationError("This email address is already verified.", code='already_verified')

        if purpose == 'admin_login_mfa' and (not target_user.is_active or not target_user.is_admin_or_superadmin):
            raise OTPValidationError("Invalid administrator verification session.", code='invalid_challenge')

        # Enforce active lockout & aggregate failure limits within lockout window
        _check_account_mfa_lockout(target_user, purpose, now)

        latest_challenge = EmailVerificationChallenge.objects.filter(
            user=target_user,
            purpose=purpose
        ).order_by('-created_at').first()

        if latest_challenge:
            time_since_last_sent = (now - latest_challenge.last_sent_at).total_seconds()
            if time_since_last_sent < cooldown_seconds:
                remaining = max(1, int(cooldown_seconds - time_since_last_sent))
                raise OTPRateLimitError(
                    f"Please wait {remaining} seconds before requesting another verification code.",
                    cooldown_remaining=remaining,
                    code='cooldown_active',
                )

        # Rolling 1-hour window (1 initial challenge + max_resends_per_hour resends)
        one_hour_ago = now - timedelta(hours=1)
        recent_challenges_qs = EmailVerificationChallenge.objects.filter(
            user=target_user,
            purpose=purpose,
            created_at__gte=one_hour_ago
        )
        recent_count = recent_challenges_qs.count()
        # Resend requests are challenges beyond the initial one in the rolling hour
        if recent_count > max_resends_per_hour or (
            latest_challenge
            and latest_challenge.created_at >= one_hour_ago
            and latest_challenge.resend_count >= max_resends_per_hour
        ):
            raise OTPRateLimitError(
                "Maximum verification resend limit reached for this hour. Please try again later.",
                cooldown_remaining=3600,
                code='rate_limited',
            )

        new_challenge, raw_otp = create_verification_challenge(
            user=target_user,
            email=target_user.email,
            purpose=purpose,
            ip_address=ip_address
        )
        if latest_challenge and latest_challenge.created_at >= one_hour_ago:
            new_challenge.resend_count = latest_challenge.resend_count + 1
        else:
            new_challenge.resend_count = 1
        lockout_start = now - timedelta(seconds=_get_lockout_window_seconds(purpose))
        if latest_challenge and latest_challenge.created_at >= lockout_start:
            new_challenge.failed_attempts = latest_challenge.failed_attempts
        new_challenge.save(update_fields=['resend_count', 'failed_attempts'])

    logger.info(f"[OTP-SERVICE] Verification OTP resent: new_challenge_id={new_challenge.id} for user_id={target_user.id} [{purpose}]")
    return new_challenge, raw_otp


def issue_admin_login_mfa_challenge(
    user: User,
    ip_address: Optional[str] = None
) -> Tuple[EmailVerificationChallenge, Optional[str], int]:
    """
    Issues (or reuses within cooldown) a dedicated admin_login_mfa challenge
    after password verification. Never resets lockouts or bypasses rate limits.
    Returns: (challenge, raw_otp_or_None_if_reused, cooldown_remaining)
    """
    check_ip_rate_limit(ip_address)
    now = timezone.now()
    purpose = 'admin_login_mfa'
    cooldown_seconds = _get_cooldown_seconds(purpose)
    max_attempts = _get_max_attempts(purpose)
    max_per_hour = _get_max_resends_per_hour(purpose)

    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        if not locked_user.is_active or not locked_user.is_admin_or_superadmin:
            raise OTPValidationError("Administrator account is not eligible for MFA.", code='invalid_challenge')

        # Block login restarts from circumventing active MFA lockouts
        _check_account_mfa_lockout(locked_user, purpose, now)

        # If an active unconsumed challenge was sent within the cooldown window, reuse it
        latest_active = EmailVerificationChallenge.objects.select_for_update().filter(
            user=locked_user,
            purpose=purpose,
            consumed_at__isnull=True,
        ).order_by('-created_at').first()

        if latest_active and not latest_active.is_expired() and not latest_active.is_locked_out(max_attempts):
            elapsed = (now - latest_active.last_sent_at).total_seconds()
            if elapsed < cooldown_seconds:
                remaining = max(1, int(cooldown_seconds - elapsed))
                return latest_active, None, remaining

        # Rolling hourly cap (initial + resends)
        one_hour_ago = now - timedelta(hours=1)
        recent_count = EmailVerificationChallenge.objects.filter(
            user=locked_user,
            purpose=purpose,
            created_at__gte=one_hour_ago
        ).count()
        if recent_count > max_per_hour:
            raise OTPRateLimitError(
                "Too many administrator verification codes requested this hour. Please wait before retrying.",
                cooldown_remaining=3600,
                code='rate_limited',
            )

        challenge, raw_otp = create_verification_challenge(
            user=locked_user,
            email=locked_user.email,
            purpose=purpose,
            ip_address=ip_address,
        )
        return challenge, raw_otp, cooldown_seconds


def verify_otp_challenge(
    otp: str,
    challenge_id: Optional[str] = None,
    email: Optional[str] = None,
    purpose: str = 'registration_verification',
    ip_address: Optional[str] = None
) -> Tuple[User, EmailVerificationChallenge]:
    """
    Atomically validates a submitted 6-digit OTP against an active challenge
    under row-level locking (select_for_update) to guarantee concurrent attempt
    counting integrity, expiration, single-use consumption, and purpose binding.
    """
    check_ip_rate_limit(ip_address)

    clean_otp = (otp or '').strip()
    if not clean_otp or len(clean_otp) != 6 or not clean_otp.isdigit():
        raise OTPValidationError("Please provide a valid 6-digit verification code.", code='malformed_otp')

    if not challenge_id and not email:
        raise OTPValidationError("Verification challenge identifier is required.", code='missing_challenge')

    max_attempts = _get_max_attempts(purpose)
    lockout_seconds = _get_lockout_window_seconds(purpose)
    now = timezone.now()

    error_to_raise = None
    with transaction.atomic():
        if challenge_id:
            challenge = EmailVerificationChallenge.objects.select_for_update().filter(
                id=challenge_id,
                purpose=purpose
            ).first()
        else:
            challenge = EmailVerificationChallenge.objects.select_for_update().filter(
                email__iexact=email.strip().lower(),
                purpose=purpose,
                consumed_at__isnull=True
            ).order_by('-created_at').first()

        if not challenge:
            raise OTPValidationError("Invalid or expired verification session.", code='invalid_challenge')

        if challenge_id and email:
            if challenge.email.strip().lower() != email.strip().lower():
                raise OTPValidationError("Verification session does not match the provided email.", code='invalid_challenge')

        # Always check lockout before consumed/expired so locked challenges remain locked
        if challenge.is_locked_out(max_attempts):
            raise OTPValidationError(
                "Too many failed attempts. This code has been invalidated. Please try again later.",
                code='too_many_attempts',
                attempts_remaining=0
            )

        if challenge.is_consumed():
            raise OTPValidationError("This verification code has already been used.", code='already_consumed')

        if challenge.is_expired():
            raise OTPValidationError("This verification code has expired. Please request a new one.", code='challenge_expired')

        # Verify HMAC digest in constant time
        is_match = verify_otp_digest(clean_otp, challenge)

        if not is_match:
            challenge.failed_attempts += 1
            update_fields = ['failed_attempts']
            if challenge.failed_attempts >= max_attempts:
                challenge.locked_until = now + timedelta(seconds=lockout_seconds)
                update_fields.append('locked_until')
            challenge.save(update_fields=update_fields)

            attempts_remaining = max(0, max_attempts - challenge.failed_attempts)
            if attempts_remaining == 0:
                error_to_raise = OTPValidationError(
                    "Too many incorrect attempts. This code has been invalidated. Please try again later.",
                    code='too_many_attempts',
                    attempts_remaining=0
                )
            else:
                error_to_raise = OTPValidationError(
                    f"Incorrect verification code. {attempts_remaining} attempt{'s' if attempts_remaining != 1 else ''} remaining.",
                    code='invalid_otp',
                    attempts_remaining=attempts_remaining
                )
        else:
            challenge.consumed_at = now
            challenge.save(update_fields=['consumed_at'])

            user = User.objects.select_for_update().get(pk=challenge.user_id)
            if purpose == 'registration_verification':
                user.is_email_verified = True
                user.email_verified_at = now
                user.save(update_fields=['is_email_verified', 'email_verified_at'])

    if error_to_raise is not None:
        raise error_to_raise

    logger.info(f"[OTP-SERVICE] Challenge verified [{purpose}]: user_id={user.id} challenge_id={challenge.id}")
    return user, challenge


def verify_admin_login_mfa_challenge(
    challenge_id: str,
    otp: str,
    ip_address: Optional[str] = None
) -> Tuple[User, EmailVerificationChallenge]:
    """
    Verifies a dedicated admin_login_mfa challenge bound exclusively to an
    active, verified canonical administrator account.
    """
    if not challenge_id:
        raise OTPValidationError("Administrator MFA challenge identifier is required.", code='missing_challenge')

    user, challenge = verify_otp_challenge(
        otp=otp,
        challenge_id=str(challenge_id),
        purpose='admin_login_mfa',
        ip_address=ip_address,
    )
    if not user.is_active or not user.is_email_verified or not user.is_admin_or_superadmin:
        raise OTPValidationError("Account is not authorized for administrator login.", code='unauthorized')
    return user, challenge
