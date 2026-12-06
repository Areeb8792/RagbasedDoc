import logging
from .models import AuditLog

logger = logging.getLogger(__name__)

SENSITIVE_KEYS = {
    'password', 'old_password', 'new_password', 'password_confirm',
    'new_password_confirm', 'otp', 'raw_otp', 'otp_digest',
    'token', 'reset_token', 'token_digest', 'access', 'refresh',
    'secret', 'secret_key', 'api_key', 'authorization',
}


def redact_metadata(data):
    """Recursively redacts sensitive credential/OTP/token keys from audit metadata."""
    if isinstance(data, dict):
        cleaned = {}
        for k, v in data.items():
            if str(k).lower() in SENSITIVE_KEYS:
                cleaned[k] = '[REDACTED]'
            else:
                cleaned[k] = redact_metadata(v)
        return cleaned
    if isinstance(data, list):
        return [redact_metadata(item) for item in data]
    return data


def log_audit_event(actor=None, action="", target_type="", target_id="", metadata=None, ip_address=None):
    """Safely records a redacted audit event in the database and server logs."""
    safe_metadata = redact_metadata(metadata if metadata is not None else {})

    actor_email = ""
    actor_instance = None
    if actor and getattr(actor, 'is_authenticated', False):
        actor_instance = actor
        actor_email = getattr(actor, 'email', str(actor))

    try:
        log_entry = AuditLog.objects.create(
            actor=actor_instance,
            actor_email=actor_email,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            metadata=safe_metadata,
            ip_address=ip_address
        )
        logger.info(f"AUDIT LOG: {action} on {target_type}:{target_id} by {actor_email or 'anonymous'}")
        return log_entry
    except Exception as e:
        logger.error(f"Failed to record audit log: {str(e)}", exc_info=True)
        return None
