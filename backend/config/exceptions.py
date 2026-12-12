import logging
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


def _extract_ip_safely(request) -> str | None:
    if not request:
        return None
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        parts = [p.strip() for p in xff.split(',') if p.strip()]
        if parts:
            return parts[-1]
    return request.META.get('REMOTE_ADDR') or None


def custom_exception_handler(exc, context):
    """
    Standardize all API error responses into a consistent JSON shape while
    translating Django validation/integrity errors cleanly and auditing security blocks.
    """
    request = (context or {}).get('request')

    if isinstance(exc, DjangoValidationError):
        messages = exc.messages if hasattr(exc, 'messages') else [str(exc)]
        return Response(
            {
                'success': False,
                'error': {
                    'code': 'validation_error',
                    'message': messages[0] if messages else 'Invalid input parameter.',
                    'details': {'detail': messages},
                }
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    if isinstance(exc, IntegrityError):
        logger.warning('Database integrity constraint conflict handled as HTTP 409.')
        return Response(
            {
                'success': False,
                'error': {
                    'code': 'conflict',
                    'message': 'Request conflicted with existing record or database integrity constraint.',
                    'details': None,
                }
            },
            status=status.HTTP_409_CONFLICT
        )

    response = exception_handler(exc, context)

    if response is not None:
        if isinstance(exc, exceptions.Throttled):
            wait_sec = int(exc.wait) + 1 if getattr(exc, 'wait', None) is not None else 60
            response['Retry-After'] = str(wait_sec)
            try:
                from audit.services import log_audit_event
                log_audit_event(
                    actor=getattr(request, 'user', None),
                    action='rate_limit_exceeded',
                    target_type='Endpoint',
                    target_id=getattr(request, 'path', '')[:120],
                    metadata={'wait_seconds': wait_sec, 'method': getattr(request, 'method', '')},
                    ip_address=_extract_ip_safely(request),
                )
            except Exception:
                pass
        elif isinstance(exc, exceptions.PermissionDenied) and request is not None:
            try:
                from audit.services import log_audit_event
                log_audit_event(
                    actor=getattr(request, 'user', None),
                    action='authorization_denied',
                    target_type='Endpoint',
                    target_id=getattr(request, 'path', '')[:120],
                    metadata={'method': getattr(request, 'method', '')},
                    ip_address=_extract_ip_safely(request),
                )
            except Exception:
                pass

        error_payload = {
            'success': False,
            'error': {
                'code': getattr(exc, 'default_code', 'api_error'),
                'message': str(exc.detail) if hasattr(exc, 'detail') and isinstance(exc.detail, str) else 'Validation or request error occurred.',
                'details': response.data,
            }
        }
        response.data = error_payload
        return response

    # Unhandled server errors (500)
    logger.error("Unhandled API exception: %s", type(exc).__name__, exc_info=True)
    return Response(
        {
            'success': False,
            'error': {
                'code': 'server_error',
                'message': 'An unexpected internal server error occurred. Please try again later.',
                'details': None
            }
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR
    )
