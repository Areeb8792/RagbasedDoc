import hmac
import hashlib
import secrets
import logging
import uuid
from datetime import timedelta
from typing import Tuple, Optional
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum
from ..models import User, EmailVerificationChallenge, PasswordResetToken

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


class PasswordResetValidationError(OTPError):
    """Raised when new password validation fails during password reset."""
    def __init__(self, messages, code: str = 'password_validation_error'):
        msg_list = list(messages) if isinstance(messages, (list, tuple)) else [str(messages)]
        super().__init__(msg_list[0] if msg_list else 'Invalid password.')
        self.messages = msg_list
        self.code = code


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


_PURPOSE_SETTING_PREFIX = {
    'admin_login_mfa': 'ADMIN_OTP_',
    'password_reset': 'PASSWORD_RESET_OTP_',
}


def _purpose_setting(purpose: str, suffix: str, default: int) -> int:
    prefix = _PURPOSE_SETTING_PREFIX.get(purpose, 'OTP_')
    fallback = getattr(settings, f"OTP_{suffix}", default)
    return getattr(settings, f"{prefix}{suffix}", fallback)


def _get_lockout_window_seconds(purpose: str) -> int:
    return _purpose_setting(purpose, 'LOCKOUT_SECONDS', 1800)


def _get_max_attempts(purpose: str) -> int:
    return _purpose_setting(purpose, 'MAX_ATTEMPTS', 5)


def _get_aggregate_max_attempts(purpose: str) -> int:
    return _purpose_setting(purpose, 'AGGREGATE_MAX_ATTEMPTS', 10)


def _get_cooldown_seconds(purpose: str) -> int:
    return _purpose_setting(purpose, 'RESEND_COOLDOWN_SECONDS', 60)


def _get_expiry_seconds(purpose: str) -> int:
    return _purpose_setting(purpose, 'EXPIRY_SECONDS', 300)


def _get_max_resends_per_hour(purpose: str) -> int:
    return _purpose_setting(purpose, 'MAX_RESENDS_PER_HOUR', 5)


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

        # Check lockout BEFORE consumed/expired, including cumulative failure cap across regenerated challenges
        if challenge.is_locked_out(max_attempts):
            raise OTPValidationError(
                "Too many failed attempts. This code has been invalidated. Please try again later.",
                code='too_many_attempts',
                attempts_remaining=0
            )

        agg_max = _get_aggregate_max_attempts(purpose)
        agg_window_start = now - timedelta(seconds=lockout_seconds)
        prior_other_failures = (
            EmailVerificationChallenge.objects.filter(
                user_id=challenge.user_id,
                purpose=purpose,
                created_at__gte=agg_window_start,
            )
            .exclude(pk=challenge.pk)
            .aggregate(total=Sum('failed_attempts'))['total']
            or 0
        )
        if prior_other_failures + challenge.failed_attempts >= agg_max:
            challenge.locked_until = now + timedelta(seconds=lockout_seconds)
            challenge.save(update_fields=['locked_until'])
            raise OTPValidationError(
                "Too many failed attempts across recent codes. Verification is temporarily locked.",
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
            cumulative_failures = prior_other_failures + challenge.failed_attempts
            if challenge.failed_attempts >= max_attempts or cumulative_failures >= agg_max:
                challenge.locked_until = now + timedelta(seconds=lockout_seconds)
                update_fields.append('locked_until')
            challenge.save(update_fields=update_fields)

            attempts_remaining = max(0, min(max_attempts - challenge.failed_attempts, agg_max - cumulative_failures))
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


def compute_reset_token_digest(raw_secret: str, token_id: str, user_id: str, challenge_id: str) -> str:
    """Computes a keyed HMAC-SHA256 digest binding a reset secret to token_id, user_id, and challenge_id."""
    secret = get_otp_hmac_secret()
    payload = f"pwreset:{token_id}:{user_id}:{challenge_id}:{raw_secret}".encode('utf-8')
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def verify_reset_token_digest(raw_secret: str, token_obj: PasswordResetToken) -> bool:
    """Constant-time verification of a PasswordResetToken secret."""
    expected = compute_reset_token_digest(
        raw_secret=raw_secret,
        token_id=str(token_obj.id),
        user_id=str(token_obj.user_id),
        challenge_id=str(token_obj.challenge_id),
    )
    return hmac.compare_digest(token_obj.token_digest, expected)


def _anon_reset_cache_key(kind: str, email: str) -> str:
    digest = hmac.new(
        get_otp_hmac_secret(),
        f"anon_pwreset:{kind}:{email.strip().lower()}".encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    return f"morpheus:pwreset:{kind}:{digest}"


def _cache_get_state(key: str, default):
    from ..throttles import _EMERGENCY_CACHE, _EMERGENCY_LOCK
    try:
        val = cache.get(key)
        if val is not None:
            return val
    except Exception:
        pass
    with _EMERGENCY_LOCK:
        val = _EMERGENCY_CACHE.get(key)
    return default if val is None else val


def _cache_set_state(key: str, value, timeout: int) -> None:
    from ..throttles import _EMERGENCY_CACHE, _EMERGENCY_LOCK
    try:
        cache.set(key, value, timeout=timeout)
    except Exception:
        pass
    with _EMERGENCY_LOCK:
        _EMERGENCY_CACHE.set(key, value, timeout=timeout)


def _cache_delete_state(key: str) -> None:
    from ..throttles import _EMERGENCY_CACHE, _EMERGENCY_LOCK
    try:
        cache.delete(key)
    except Exception:
        pass
    with _EMERGENCY_LOCK:
        _EMERGENCY_CACHE.delete(key)


def _check_and_record_email_request_bucket(email: str, now) -> None:
    """
    Symmetric rolling hourly request cap per normalized email for forgot-password,
    applied equally to registered and unregistered emails to prevent enumeration.
    """
    max_per_hour = _get_max_resends_per_hour('password_reset') + 1
    key = _anon_reset_cache_key('req', email)
    cutoff = now.timestamp() - 3600
    timestamps = [ts for ts in _cache_get_state(key, []) if ts > cutoff]
    if len(timestamps) >= max_per_hour:
        raise OTPRateLimitError(
            "Too many password reset requests for this address. Please try again later.",
            cooldown_remaining=3600,
            code='rate_limited',
        )
    timestamps.append(now.timestamp())
    _cache_set_state(key, timestamps, timeout=3600)


def _record_resend_clock(email: str, now) -> None:
    """Records last-sent time and rolling hourly send timestamps symmetrically."""
    key = _anon_reset_cache_key('resend', email)
    cutoff = now.timestamp() - 3600
    state = _cache_get_state(key, {'last': 0.0, 'ts': []})
    ts_list = [t for t in state.get('ts', []) if t > cutoff]
    ts_list.append(now.timestamp())
    _cache_set_state(key, {'last': now.timestamp(), 'ts': ts_list}, timeout=3600)


def _check_and_record_anon_resend_bucket(email: str, now) -> None:
    """Enforces identical 60s cooldown and hourly cap when email has no eligible user."""
    cooldown = _get_cooldown_seconds('password_reset')
    max_per_hour = _get_max_resends_per_hour('password_reset')
    key = _anon_reset_cache_key('resend', email)
    cutoff = now.timestamp() - 3600
    state = _cache_get_state(key, {'last': 0.0, 'ts': []})
    last_ts = float(state.get('last', 0.0) or 0.0)
    elapsed = now.timestamp() - last_ts
    if last_ts > 0 and elapsed < cooldown:
        remaining = max(1, int(cooldown - elapsed))
        raise OTPRateLimitError(
            f"Please wait {remaining} seconds before requesting another verification code.",
            cooldown_remaining=remaining,
            code='cooldown_active',
        )
    ts_list = [t for t in state.get('ts', []) if t > cutoff]
    if len(ts_list) >= max_per_hour:
        raise OTPRateLimitError(
            "Maximum verification resend limit reached for this hour. Please try again later.",
            cooldown_remaining=3600,
            code='rate_limited',
        )
    ts_list.append(now.timestamp())
    _cache_set_state(key, {'last': now.timestamp(), 'ts': ts_list}, timeout=3600)


def _check_and_record_anon_verify_failure(email: str, now) -> None:
    """
    Mirrors the 5-attempt lockout threshold in cache for unregistered or ineligible
    emails so wrong-OTP vs unregistered-email responses and 429 cutoffs match identically.
    """
    max_attempts = _get_max_attempts('password_reset')
    lockout_seconds = _get_lockout_window_seconds('password_reset')
    key = _anon_reset_cache_key('verify_fail', email)
    cutoff = now.timestamp() - lockout_seconds
    state = _cache_get_state(key, {'attempts': [], 'locked_until': 0.0})
    locked_until = float(state.get('locked_until', 0.0) or 0.0)
    if locked_until > now.timestamp():
        rem = max(1, int(locked_until - now.timestamp()))
        raise OTPRateLimitError(
            "Too many verification attempts. Please try again later or request a new verification code.",
            cooldown_remaining=rem,
            code='too_many_attempts',
        )
    attempts = [t for t in state.get('attempts', []) if t > cutoff]
    attempts.append(now.timestamp())
    if len(attempts) >= max_attempts:
        locked_until = now.timestamp() + lockout_seconds
        _cache_set_state(key, {'attempts': attempts, 'locked_until': locked_until}, timeout=lockout_seconds)
        raise OTPRateLimitError(
            "Too many verification attempts. Please try again later or request a new verification code.",
            cooldown_remaining=lockout_seconds,
            code='too_many_attempts',
        )
    _cache_set_state(key, {'attempts': attempts, 'locked_until': 0.0}, timeout=lockout_seconds)


def _is_password_reset_eligible_user(user: Optional[User]) -> Tuple[bool, str]:
    """
    Evaluates whether a user may use self-service email OTP password reset.
    Canonical administrators are protected by infrastructure-level recovery + MFA policy.
    Inactive and unverified accounts cannot bypass status or email verification.
    """
    if user is None:
        return False, 'not_found'
    if not user.is_active:
        return False, 'inactive_blocked'
    if user.is_admin_or_superadmin:
        return False, 'privileged_blocked'
    if not user.is_email_verified:
        return False, 'unverified_blocked'
    return True, 'eligible'


def request_password_reset_otp(
    email: str,
    ip_address: Optional[str] = None,
) -> Tuple[Optional[User], Optional[EmailVerificationChallenge], Optional[str], str]:
    """
    Processes a forgot-password request with strict anti-enumeration & anti-race guarantees.
    Returns: (user_or_None, challenge_or_None, raw_otp_or_None, status_reason)
    """
    check_ip_rate_limit(ip_address)
    normalized_email = (email or '').strip().lower()
    now = timezone.now()

    _check_and_record_email_request_bucket(normalized_email, now)

    candidate = User.objects.filter(email__iexact=normalized_email).first()
    eligible, reason = _is_password_reset_eligible_user(candidate)
    if not eligible:
        # Constant-work HMAC operation equalizes non-sending branch CPU work
        compute_otp_digest('000000', str(uuid.UUID(int=0)), normalized_email, 'password_reset')
        _record_resend_clock(normalized_email, now)
        return candidate, None, None, reason

    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=candidate.pk)
        eligible_locked, reason_locked = _is_password_reset_eligible_user(locked_user)
        if not eligible_locked:
            compute_otp_digest('000000', str(uuid.UUID(int=0)), normalized_email, 'password_reset')
            _record_resend_clock(normalized_email, now)
            return locked_user, None, None, reason_locked

        try:
            _check_account_mfa_lockout(locked_user, 'password_reset', now)
        except OTPRateLimitError:
            # Never unlock lockout on regeneration and never leak lockout existence via 429 vs 200
            compute_otp_digest('000000', str(locked_user.id), normalized_email, 'password_reset')
            _record_resend_clock(normalized_email, now)
            return locked_user, None, None, 'locked_out'

        latest_challenge = EmailVerificationChallenge.objects.filter(
            user=locked_user,
            purpose='password_reset',
        ).order_by('-created_at').first()

        challenge, raw_otp = create_verification_challenge(
            user=locked_user,
            email=locked_user.email,
            purpose='password_reset',
            ip_address=ip_address,
        )
        lockout_start = now - timedelta(seconds=_get_lockout_window_seconds('password_reset'))
        if latest_challenge and latest_challenge.created_at >= lockout_start and latest_challenge.failed_attempts > 0:
            challenge.failed_attempts = latest_challenge.failed_attempts
            challenge.save(update_fields=['failed_attempts'])

        _record_resend_clock(normalized_email, now)
        return locked_user, challenge, raw_otp, 'issued'


def resend_password_reset_otp(
    email: str,
    ip_address: Optional[str] = None,
) -> Tuple[Optional[User], Optional[EmailVerificationChallenge], Optional[str], str]:
    """
    Issues a replacement password-reset OTP with symmetric cooldown (60s),
    lockout, and rolling hourly rate limits across registered and unregistered emails.
    """
    check_ip_rate_limit(ip_address)
    normalized_email = (email or '').strip().lower()
    now = timezone.now()

    candidate = User.objects.filter(email__iexact=normalized_email).first()
    eligible, reason = _is_password_reset_eligible_user(candidate)
    if not eligible:
        compute_otp_digest('000000', str(uuid.UUID(int=0)), normalized_email, 'password_reset')
        _check_and_record_anon_resend_bucket(normalized_email, now)
        return candidate, None, None, reason

    try:
        new_challenge, raw_otp = resend_verification_otp(
            email=candidate.email,
            ip_address=ip_address,
            purpose='password_reset',
        )
    except OTPValidationError as err:
        if err.code == 'not_found':
            _check_and_record_anon_resend_bucket(normalized_email, now)
            return candidate, None, None, 'not_found'
        raise

    _record_resend_clock(normalized_email, now)
    return new_challenge.user, new_challenge, raw_otp, 'resent'


def verify_password_reset_otp(
    email: str,
    otp: str,
    ip_address: Optional[str] = None,
) -> Tuple[User, EmailVerificationChallenge, str, int]:
    """
    Atomically verifies a password_reset OTP for an eligible user and issues a
    single-use, short-lived PasswordResetToken bound to the user and challenge.
    Unregistered or ineligible emails produce identical timing/error semantics.
    """
    check_ip_rate_limit(ip_address)
    normalized_email = (email or '').strip().lower()
    clean_otp = (otp or '').strip()
    now = timezone.now()

    if not clean_otp or len(clean_otp) != 6 or not clean_otp.isdigit():
        raise OTPValidationError("Please provide a valid 6-digit verification code.", code='malformed_otp')

    candidate = User.objects.filter(email__iexact=normalized_email).first()
    eligible, _ = _is_password_reset_eligible_user(candidate)
    if not eligible:
        compute_otp_digest(clean_otp, str(uuid.UUID(int=0)), normalized_email, 'password_reset')
        _check_and_record_anon_verify_failure(normalized_email, now)
        raise OTPValidationError(
            "Invalid or expired verification code. Please check the code or request a new one.",
            code='invalid_or_expired_otp',
        )

    # Check active lockout before verifying (in case an earlier challenge was locked out)
    try:
        with transaction.atomic():
            locked_user = User.objects.select_for_update().get(pk=candidate.pk)
            _check_account_mfa_lockout(locked_user, 'password_reset', now)
    except OTPRateLimitError:
        raise

    try:
        user, challenge = verify_otp_challenge(
            otp=clean_otp,
            email=normalized_email,
            purpose='password_reset',
            ip_address=ip_address,
        )
    except OTPValidationError as err:
        if err.code == 'too_many_attempts':
            raise OTPRateLimitError(
                "Too many verification attempts. Please try again later or request a new verification code.",
                cooldown_remaining=_get_lockout_window_seconds('password_reset'),
                code='too_many_attempts',
            )
        if err.code == 'invalid_challenge':
            # User has no active password_reset challenge; mirror 5-attempt failure tracking
            _check_and_record_anon_verify_failure(normalized_email, now)
        raise OTPValidationError(
            "Invalid or expired verification code. Please check the code or request a new one.",
            code='invalid_or_expired_otp',
        )

    token_ttl = getattr(settings, 'PASSWORD_RESET_TOKEN_EXPIRY_SECONDS', 600)
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        eligible_after, _ = _is_password_reset_eligible_user(locked_user)
        if not eligible_after:
            raise OTPValidationError(
                "Invalid or expired verification code. Please check the code or request a new one.",
                code='invalid_or_expired_otp',
            )

        # Invalidate any previously issued unused reset tokens for this user
        PasswordResetToken.objects.filter(
            user=locked_user,
            consumed_at__isnull=True,
        ).update(consumed_at=now)

        token_id = uuid.uuid4()
        raw_secret = secrets.token_urlsafe(32)
        digest = compute_reset_token_digest(
            raw_secret=raw_secret,
            token_id=str(token_id),
            user_id=str(locked_user.id),
            challenge_id=str(challenge.id),
        )
        token_obj = PasswordResetToken.objects.create(
            id=token_id,
            user=locked_user,
            challenge=challenge,
            token_digest=digest,
            expires_at=now + timedelta(seconds=token_ttl),
            ip_address=ip_address,
        )

    _cache_delete_state(_anon_reset_cache_key('verify_fail', normalized_email))
    raw_token = f"{token_obj.id}.{raw_secret}"
    logger.info(f"[OTP-SERVICE] Password reset token issued: token_id={token_obj.id} user_id={locked_user.id}")
    return locked_user, challenge, raw_token, token_ttl


def complete_password_reset(
    reset_token: str,
    new_password: str,
    new_password_confirm: str,
    email: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> Tuple[User, PasswordResetToken]:
    """
    Atomically validates a single-use PasswordResetToken, enforces Django password
    validators, updates password hash, consumes reset tokens/challenges, and revokes
    all active sessions and JWTs via token_version increment.
    """
    token_str = (reset_token or '').strip()
    token_id_str, sep, raw_secret = token_str.partition('.')
    if not sep or not raw_secret:
        raise OTPValidationError("Invalid or expired password reset authorization.", code='invalid_reset_token')

    try:
        token_uuid = uuid.UUID(token_id_str)
    except ValueError:
        raise OTPValidationError("Invalid or expired password reset authorization.", code='invalid_reset_token')

    now = timezone.now()
    with transaction.atomic():
        token_obj = PasswordResetToken.objects.select_for_update().filter(id=token_uuid).first()
        if not token_obj or not verify_reset_token_digest(raw_secret, token_obj):
            raise OTPValidationError("Invalid or expired password reset authorization.", code='invalid_reset_token')

        if token_obj.is_consumed():
            raise OTPValidationError("This password reset authorization has already been used.", code='reset_token_consumed')

        if token_obj.is_expired():
            raise OTPValidationError("Password reset authorization has expired. Please verify your code again.", code='reset_token_expired')

        user = User.objects.select_for_update().get(pk=token_obj.user_id)
        challenge = EmailVerificationChallenge.objects.get(pk=token_obj.challenge_id)
        if challenge.purpose != 'password_reset' or not challenge.is_consumed():
            raise OTPValidationError("Invalid password reset challenge binding.", code='invalid_reset_token')

        if email and email.strip().lower() != user.email.strip().lower():
            raise OTPValidationError("Password reset authorization does not match this account.", code='invalid_reset_token')

        if not user.is_active or user.is_admin_or_superadmin or not user.is_email_verified:
            token_obj.consumed_at = now
            token_obj.save(update_fields=['consumed_at'])
            raise OTPValidationError("This account is not eligible for password reset.", code='account_ineligible')

        if new_password != new_password_confirm:
            raise PasswordResetValidationError(["Passwords do not match."], code='password_mismatch')

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            raise PasswordResetValidationError(exc.messages, code='weak_password')

        user.set_password(new_password)
        user.last_password_change_at = now
        user.save(update_fields=['password', 'last_password_change_at'])

        # Atomically revokes all JWTs (token_version += 1), AuthSessions, challenges & PasswordResetTokens
        user.revoke_all_sessions(reason='password_reset')
        token_obj.refresh_from_db(fields=['consumed_at'])

    logger.info(f"[OTP-SERVICE] Password reset completed cleanly for user_id={user.id} ip={ip_address or 'unknown'}")
    return user, token_obj
