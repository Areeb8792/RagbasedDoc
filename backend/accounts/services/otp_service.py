import hmac
import hashlib
import secrets
import logging
from datetime import timedelta
from typing import Tuple, Optional
from django.conf import settings
from django.utils import timezone
from django.db import transaction
from ..models import User, EmailVerificationChallenge

logger = logging.getLogger(__name__)

class OTPError(Exception):
    """Base exception for OTP service operations."""
    pass

class OTPRateLimitError(OTPError):
    """Raised when cooldown or hourly resend limits are violated."""
    def __init__(self, message: str, cooldown_remaining: int = 0):
        super().__init__(message)
        self.cooldown_remaining = cooldown_remaining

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
    Examples:
        'student@college.edu' -> 's***t@college.edu'
        'ab@domain.com' -> 'a***b@domain.com'
        'a@domain.com' -> 'a***@domain.com'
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
    # Skip loopback in testing/dev environments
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
    expiry_seconds = getattr(settings, 'OTP_EXPIRY_SECONDS', 300)
    now = timezone.now()

    # Generate secure OTP & compute keyed HMAC
    raw_otp = generate_secure_otp()
    digest = compute_otp_digest(
        otp=raw_otp,
        user_id=str(user.id),
        email=target_email,
        purpose=purpose
    )

    with transaction.atomic():
        # Atomically invalidate old challenges for this user and purpose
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
    Issues a replacement OTP for an unverified account while strictly enforcing
    cooldown (60s) and hourly frequency limits (max 5/hr).
    """
    now = timezone.now()
    cooldown_seconds = getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60)
    max_resends_per_hour = getattr(settings, 'OTP_MAX_RESENDS_PER_HOUR', 5)
    max_attempts = getattr(settings, 'OTP_MAX_ATTEMPTS', 5)

    with transaction.atomic():
        # Resolve user & active challenge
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

        if target_user.is_email_verified:
            raise OTPValidationError("This email address is already verified.", code='already_verified')

        # Check most recent challenge for this user/purpose
        latest_challenge = EmailVerificationChallenge.objects.filter(
            user=target_user,
            purpose=purpose
        ).order_by('-created_at').first()

        if latest_challenge:
            # Enforce lockout if previous challenge already exhausted attempts
            if latest_challenge.is_locked_out(max_attempts):
                raise OTPRateLimitError(
                    "Too many failed verification attempts. Verification is locked. Please try again later.",
                    cooldown_remaining=3600
                )

            time_since_last_sent = (now - latest_challenge.last_sent_at).total_seconds()
            if time_since_last_sent < cooldown_seconds:
                remaining = int(cooldown_seconds - time_since_last_sent)
                raise OTPRateLimitError(
                    f"Please wait {remaining} seconds before requesting another verification code.",
                    cooldown_remaining=remaining
                )

        # Check hourly resend rate limit
        one_hour_ago = now - timedelta(hours=1)
        recent_count = EmailVerificationChallenge.objects.filter(
            user=target_user,
            purpose=purpose,
            created_at__gte=one_hour_ago
        ).count()

        if recent_count >= max_resends_per_hour or (latest_challenge and latest_challenge.resend_count >= max_resends_per_hour):
            raise OTPRateLimitError(
                f"Maximum verification attempts exceeded. Please try again in one hour.",
                cooldown_remaining=3600
            )

        # Create fresh replacement challenge (this supersedes old challenges)
        new_challenge, raw_otp = create_verification_challenge(
            user=target_user,
            email=target_user.email,
            purpose=purpose,
            ip_address=ip_address
        )
        if latest_challenge:
            new_challenge.resend_count = latest_challenge.resend_count + 1
            # Persist cumulative failed attempts across resends
            new_challenge.failed_attempts = latest_challenge.failed_attempts
            new_challenge.save(update_fields=['resend_count', 'failed_attempts'])

    logger.info(f"[OTP-SERVICE] Verification OTP resent: new_challenge_id={new_challenge.id} for user_id={target_user.id}")
    return new_challenge, raw_otp


def verify_otp_challenge(
    otp: str,
    challenge_id: Optional[str] = None,
    email: Optional[str] = None,
    purpose: str = 'registration_verification',
    ip_address: Optional[str] = None
) -> Tuple[User, EmailVerificationChallenge]:
    """
    Validates a submitted 6-digit OTP against an active challenge.
    Enforces expiration, attempt limits, single-use consumption, and user binding.
    Atomically updates challenge and user status upon success.
    Returns: (verified_user, consumed_challenge)
    """
    check_ip_rate_limit(ip_address)

    clean_otp = (otp or '').strip()
    if not clean_otp or len(clean_otp) != 6 or not clean_otp.isdigit():
        raise OTPValidationError("Please provide a valid 6-digit verification code.", code='malformed_otp')

    max_attempts = getattr(settings, 'OTP_MAX_ATTEMPTS', 5)
    now = timezone.now()

    if challenge_id:
        challenge = EmailVerificationChallenge.objects.filter(id=challenge_id, purpose=purpose).first()
    elif email:
        challenge = EmailVerificationChallenge.objects.filter(
            email__iexact=email.strip().lower(),
            purpose=purpose,
            consumed_at__isnull=True
        ).order_by('-created_at').first()
    else:
        raise OTPValidationError("Verification challenge identifier is required.", code='missing_challenge')

    if not challenge:
        raise OTPValidationError("Invalid or expired verification session.", code='invalid_challenge')

    if challenge_id and email:
        if challenge.email.strip().lower() != email.strip().lower():
            raise OTPValidationError("Verification session does not match the provided email.", code='invalid_challenge')

    if challenge.is_consumed():
        raise OTPValidationError("This verification code has already been used.", code='already_consumed')

    if challenge.is_expired():
        raise OTPValidationError("This verification code has expired. Please request a new one.", code='challenge_expired')

    if challenge.is_locked_out(max_attempts):
        raise OTPValidationError(
            "Too many failed attempts. This code has been invalidated. Please request a new code.",
            code='too_many_attempts',
            attempts_remaining=0
        )

    # Verify HMAC digest
    is_match = verify_otp_digest(clean_otp, challenge)

    if not is_match:
        challenge.failed_attempts += 1
        challenge.save(update_fields=['failed_attempts'])
        attempts_remaining = max(0, max_attempts - challenge.failed_attempts)
        if attempts_remaining == 0:
            raise OTPValidationError(
                "Too many incorrect attempts. This code has been invalidated. Please request a new code.",
                code='too_many_attempts',
                attempts_remaining=0
            )
        raise OTPValidationError(
            f"Incorrect verification code. {attempts_remaining} attempt{'s' if attempts_remaining != 1 else ''} remaining.",
            code='invalid_otp',
            attempts_remaining=attempts_remaining
        )

    # Mark challenge consumed and verify user atomically with row-level lock
    with transaction.atomic():
        locked_challenge = EmailVerificationChallenge.objects.select_for_update().filter(id=challenge.id).first()
        if not locked_challenge or locked_challenge.is_consumed():
            raise OTPValidationError("This verification code has already been used.", code='already_consumed')

        locked_challenge.consumed_at = now
        locked_challenge.save(update_fields=['consumed_at'])

        user = locked_challenge.user
        user.is_email_verified = True
        user.email_verified_at = now
        user.save(update_fields=['is_email_verified', 'email_verified_at'])

    logger.info(f"[OTP-SERVICE] Email successfully verified: user_id={user.id} challenge_id={locked_challenge.id}")
    return user, locked_challenge
