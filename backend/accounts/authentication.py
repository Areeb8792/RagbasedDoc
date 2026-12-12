from django.conf import settings
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import CSRFCheck
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from config.rls import set_rls_actor
from .models import AuthSession


class MorpheusJWTAuthentication(JWTAuthentication):
    """
    Hardened JWT Authentication supporting both:
    1. HttpOnly browser cookies (with mandatory CSRF verification on unsafe methods)
    2. Authorization: Bearer <token> headers (API/test clients)

    On every request, validates live database state rather than trusting stale JWT claims:
    - user.is_active and user.is_email_verified
    - token['tv'] == user.token_version
    - token['role'] == user.role
    - active, unrevoked AuthSession within absolute_expires_at
    - for privileged accounts (admin/superadmin): mandatory mfa=True claim + verified AuthSession
    """

    def enforce_csrf(self, request):
        def dummy_get_response(req):
            return None

        check = CSRFCheck(dummy_get_response)
        check.process_request(request)
        reason = check.process_view(request, None, (), {})
        if reason:
            raise exceptions.PermissionDenied(f'CSRF Failed: {reason}')

    def authenticate(self, request):
        header = self.get_header(request)
        using_cookie = False

        if header is not None:
            raw_token = self.get_raw_token(header)
        else:
            cookie_name = getattr(settings, 'AUTH_ACCESS_COOKIE_NAME', 'morpheus_access')
            raw_token = request.COOKIES.get(cookie_name)
            if raw_token is not None:
                raw_token = raw_token.encode('utf-8')
                using_cookie = True

        if raw_token is None:
            return None

        validated_token = self.get_validated_token(raw_token)
        if using_cookie and request.method not in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            self.enforce_csrf(request)

        user = self.get_user(validated_token)
        self.validate_live_user_and_session(user, validated_token)
        set_rls_actor(user)
        return (user, validated_token)

    @staticmethod
    def validate_live_user_and_session(user, validated_token):
        if not user or not user.is_active:
            raise AuthenticationFailed('User account is inactive.', code='user_inactive')
        if not user.is_email_verified:
            raise AuthenticationFailed('Email verification is required.', code='email_not_verified')

        token_version = validated_token.get('tv')
        if token_version != user.token_version:
            raise AuthenticationFailed('Session has been revoked.', code='token_revoked')

        token_role = validated_token.get('role')
        if token_role != user.role:
            raise AuthenticationFailed('Privilege state changed; re-authentication required.', code='role_changed')

        sid = validated_token.get('sid')
        if not sid:
            raise AuthenticationFailed('Missing tracked session identifier.', code='session_required')

        session = AuthSession.objects.filter(id=sid, user=user).first()
        if not session or session.revoked_at is not None:
            raise AuthenticationFailed('Session has been revoked.', code='session_revoked')
        if timezone.now() >= session.absolute_expires_at:
            raise AuthenticationFailed('Session expired. Please sign in again.', code='session_expired')
        if session.token_version != user.token_version:
            raise AuthenticationFailed('Session invalidated.', code='session_invalidated')

        if user.is_admin_or_superadmin:
            if validated_token.get('mfa') is not True or not session.mfa_verified or session.mfa_verified_at is None:
                raise AuthenticationFailed('Administrator MFA verification is required.', code='mfa_required')
