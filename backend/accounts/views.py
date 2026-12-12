import logging
import secrets
import time
from django.conf import settings
from django.db import IntegrityError
from django.middleware.csrf import get_token
from django.utils import timezone
from rest_framework import generics, status, permissions, exceptions
from rest_framework.authentication import CSRFCheck
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenRefreshView
from rest_framework_simplejwt.tokens import RefreshToken
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from drf_spectacular.utils import extend_schema, OpenApiResponse

from .models import User, AuthSession
from .serializers import (
    UserSerializer, RegisterSerializer, LoginSerializer,
    VerifyEmailSerializer, ResendOtpSerializer, CustomTokenRefreshSerializer,
    AdminVerifyLoginOtpSerializer, AdminResendLoginOtpSerializer,
    ProfileUpdateSerializer, ChangePasswordSerializer,
    ForgotPasswordRequestSerializer, PasswordResetVerifyOtpSerializer,
    PasswordResetResendOtpSerializer, PasswordResetConfirmSerializer,
    AdminUserManagementSerializer, issue_session_tokens,
)
from .permissions import IsAdminRole
from .services.otp_service import (
    create_verification_challenge,
    resend_verification_otp,
    verify_otp_challenge,
    issue_admin_login_mfa_challenge,
    resend_verification_otp as _resend_otp_base,
    verify_admin_login_mfa_challenge,
    request_password_reset_otp,
    resend_password_reset_otp,
    verify_password_reset_otp,
    complete_password_reset,
    invalidate_user_challenges,
    mask_email,
    OTPValidationError,
    OTPRateLimitError,
    PasswordResetValidationError,
)
from .services.email_service import (
    send_otp_verification_email,
    send_password_reset_confirmation_email,
    EmailDeliveryError,
)
from audit.services import log_audit_event
from .throttles import (
    is_identity_login_limited,
    record_identity_login_failure,
    clear_identity_login_failures,
)

logger = logging.getLogger(__name__)


def get_client_ip(request) -> str:
    """
    Extracts client IP safely without trusting attacker-spoofable leftmost X-Forwarded-For entries.
    Behind Nginx (`proxy_set_header X-Forwarded-For $remote_addr;`), takes the rightmost
    TRUSTED_PROXY_COUNT hop or falls back directly to REMOTE_ADDR.
    """
    trusted_proxies = int(getattr(settings, 'TRUSTED_PROXY_COUNT', 1))
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for and trusted_proxies > 0:
        hops = [h.strip() for h in x_forwarded_for.split(',') if h.strip()]
        if hops:
            idx = max(0, len(hops) - trusted_proxies)
            return hops[idx]
    return request.META.get('REMOTE_ADDR', '')


def set_auth_cookies(response: Response, access_token: str, refresh_token: str, is_admin: bool = False) -> None:
    """Sets HttpOnly, SameSite, and Secure authentication cookies + CSRF cookie."""
    secure = getattr(settings, 'AUTH_COOKIE_SECURE', not settings.DEBUG)
    samesite = getattr(settings, 'AUTH_COOKIE_SAMESITE', 'Lax')
    access_name = getattr(settings, 'AUTH_ACCESS_COOKIE_NAME', 'morpheus_access')
    refresh_name = getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh')

    if is_admin:
        access_max_age = getattr(settings, 'ADMIN_JWT_ACCESS_MINUTES', 15) * 60
        refresh_max_age = getattr(settings, 'ADMIN_SESSION_ABSOLUTE_SECONDS', 28800)
    else:
        access_max_age = int(settings.SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'].total_seconds())
        refresh_max_age = int(settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'].total_seconds())

    response.set_cookie(
        key=access_name,
        value=access_token,
        max_age=access_max_age,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path='/',
    )
    response.set_cookie(
        key=refresh_name,
        value=refresh_token,
        max_age=refresh_max_age,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path='/',
    )


def clear_auth_cookies(response: Response) -> None:
    access_name = getattr(settings, 'AUTH_ACCESS_COOKIE_NAME', 'morpheus_access')
    refresh_name = getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh')
    response.delete_cookie(access_name, path='/')
    response.delete_cookie(refresh_name, path='/')


def _wants_cookie_only_response(request) -> bool:
    return request.headers.get('X-Auth-Transport', '').lower() == 'cookie'


def _enforce_csrf(request) -> None:
    def dummy_get_response(req):
        return None
    check = CSRFCheck(dummy_get_response)
    check.process_request(request)
    reason = check.process_view(request, None, (), {})
    if reason:
        raise exceptions.PermissionDenied(f'CSRF Failed: {reason}')


class CsrfTokenView(APIView):
    """Issues/refreshes the CSRF cookie for browser SPA cookie-based authentication."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        token = get_token(request)
        return Response({'csrfToken': token}, status=status.HTTP_200_OK)


class RegisterView(generics.CreateAPIView):
    """
    Public Student Registration Endpoint:
    - Reserves canonical administrator identity and enforces password validators.
    - Strictly forces role='student' (prohibits public admin registration).
    - Provisions account in pending (unverified) state and dispatches 6-digit OTP.
    """
    queryset = User.objects.all()
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    serializer_class = RegisterSerializer
    throttle_scope = 'register'

    @extend_schema(
        summary="Register pending student account and trigger OTP email",
        responses={
            201: OpenApiResponse(description="Account registered; pending OTP email verification."),
            400: OpenApiResponse(description="Validation error or unavailable credentials.")
        }
    )
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = serializer.save()
        except IntegrityError:
            return Response(
                {
                    'success': False,
                    'error': {
                        'code': 'registration_conflict',
                        'message': 'Registration could not be completed with the provided details.',
                        'details': {'detail': 'Username or email unavailable.'},
                    }
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        ip_addr = get_client_ip(request)
        challenge, raw_otp = create_verification_challenge(
            user=user,
            email=user.email,
            purpose='registration_verification',
            ip_address=ip_addr
        )

        email_delivered = False
        delivery_warning = None

        try:
            email_delivered = send_otp_verification_email(user, raw_otp, challenge)
        except EmailDeliveryError as err:
            logger.warning(f"[REGISTER] Outgoing verification email delivery failed for user_id={user.id}: {err}")
            delivery_warning = str(err)
        except Exception as e:
            logger.error(f"[REGISTER] Unexpected error delivering email for user_id={user.id}: {e}")
            delivery_warning = "Verification email could not be sent. Please request a resend."

        log_audit_event(
            actor=user,
            action='user_registered_pending_verification',
            target_type='User',
            target_id=str(user.id),
            metadata={
                'username': user.username,
                'role': user.role,
                'challenge_id': str(challenge.id),
                'email_delivered': email_delivered
            },
            ip_address=ip_addr or None,
        )

        response_data = {
            'success': True,
            'status': 'pending_verification',
            'email_verified': False,
            'requires_verification': True,
            'email_sent': email_delivered,
            'message': (
                "Registration successful! Please check your email for the 6-digit verification code to activate your account."
                if email_delivered else
                "Account created, but we could not deliver the verification email right now. You can request a code resend."
            ),
            'challenge_id': str(challenge.id),
            'email': user.email,
            'masked_email': mask_email(user.email),
            'resend_cooldown': 60 if email_delivered else 0,
            'resend_cooldown_seconds': 60 if email_delivered else 0,
            'expires_in': getattr(settings, 'OTP_EXPIRY_SECONDS', 300),
            'user': UserSerializer(user).data
        }

        if delivery_warning:
            response_data['delivery_warning'] = delivery_warning

        return Response(response_data, status=status.HTTP_201_CREATED)


class VerifyEmailView(APIView):
    """
    Registration OTP Email Verification Endpoint:
    - Bound strictly to purpose='registration_verification'.
    - Marks non-admin user verified and issues tracked session cookies/JWTs.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        otp = data['otp']
        challenge_id = data.get('challenge_id')
        email = data.get('email')
        ip_addr = get_client_ip(request)

        try:
            user, challenge = verify_otp_challenge(
                otp=otp,
                challenge_id=str(challenge_id) if challenge_id else None,
                email=email,
                purpose='registration_verification',
                ip_address=ip_addr
            )

            if not user.is_active:
                return Response({
                    'success': False,
                    'error': {
                        'code': 'account_inactive',
                        'message': "This account is inactive or suspended. Please contact your campus administrator.",
                        'details': {'detail': "Account suspended."}
                    },
                    'code': 'account_inactive'
                }, status=status.HTTP_403_FORBIDDEN)

            if user.is_admin_or_superadmin:
                # Admin cannot bypass login MFA through registration verification
                return Response({
                    'success': False,
                    'error': {
                        'code': 'mfa_required',
                        'message': 'Administrator accounts must sign in via password and login MFA.',
                        'details': {'code': 'mfa_required'}
                    }
                }, status=status.HTTP_403_FORBIDDEN)

            issued = issue_session_tokens(
                user=user,
                mfa_verified=False,
                ip_address=ip_addr,
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
            )
            user.last_login = timezone.now()
            user.save(update_fields=['last_login'])

            log_audit_event(
                actor=user,
                action='email_verified',
                target_type='User',
                target_id=str(user.id),
                metadata={'challenge_id': str(challenge.id)},
                ip_address=ip_addr or None,
            )

            payload = {
                'success': True,
                'email_verified': True,
                'message': "Email verified successfully! Welcome to Morpheus.",
                'user': UserSerializer(user).data,
            }
            if _wants_cookie_only_response(request):
                payload['tokens_in_cookies'] = True
            else:
                payload['tokens'] = {'access': issued['access'], 'refresh': issued['refresh']}

            resp = Response(payload, status=status.HTTP_200_OK)
            set_auth_cookies(resp, issued['access'], issued['refresh'], is_admin=False)
            get_token(request)
            return resp

        except OTPRateLimitError as err:
            return Response({
                'success': False,
                'error': {
                    'code': 'rate_limited',
                    'message': str(err),
                    'details': {'code': 'rate_limited', 'cooldown_remaining': err.cooldown_remaining}
                },
                'code': 'rate_limited',
                'cooldown_remaining': err.cooldown_remaining
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        except OTPValidationError as err:
            status_code = status.HTTP_429_TOO_MANY_REQUESTS if err.code == 'too_many_attempts' else status.HTTP_400_BAD_REQUEST
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'remaining_attempts': err.attempts_remaining}
                },
                'code': err.code,
                'attempts_remaining': err.attempts_remaining,
                'remaining_attempts': err.attempts_remaining
            }, status=status_code)


class ResendOtpView(APIView):
    """OTP Resend Endpoint for registration verification."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'otp_resend'

    def post(self, request):
        serializer = ResendOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        challenge_id = data.get('challenge_id')
        email = data.get('email')
        ip_addr = get_client_ip(request)

        try:
            new_challenge, raw_otp = resend_verification_otp(
                challenge_id=str(challenge_id) if challenge_id else None,
                email=email,
                ip_address=ip_addr,
                purpose='registration_verification'
            )

            send_otp_verification_email(new_challenge.user, raw_otp, new_challenge)

            log_audit_event(
                actor=new_challenge.user,
                action='otp_resent',
                target_type='User',
                target_id=str(new_challenge.user.id),
                metadata={'challenge_id': str(new_challenge.id)},
                ip_address=ip_addr or None,
            )

            return Response({
                'success': True,
                'message': "A fresh verification code has been sent to your email address.",
                'challenge_id': str(new_challenge.id),
                'email': new_challenge.email,
                'masked_email': mask_email(new_challenge.email),
                'resend_cooldown': 60,
                'resend_cooldown_seconds': 60,
                'expires_in': getattr(settings, 'OTP_EXPIRY_SECONDS', 300)
            }, status=status.HTTP_200_OK)

        except OTPRateLimitError as err:
            err_code = err.code if err.code in ('cooldown_active', 'mfa_locked') else ('cooldown_active' if err.cooldown_remaining <= 60 else 'rate_limited')
            resp = Response({
                'success': False,
                'error': {
                    'code': err_code,
                    'message': str(err),
                    'details': {'code': err_code, 'cooldown_remaining': err.cooldown_remaining, 'retry_after': err.cooldown_remaining}
                },
                'code': err_code,
                'cooldown_remaining': err.cooldown_remaining
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp

        except OTPValidationError as err:
            # Avoid enumerating whether an email is verified vs nonexistent
            if err.code in ('not_found', 'already_verified'):
                return Response({
                    'success': False,
                    'error': {
                        'code': 'resend_unavailable',
                        'message': "If an unverified account matches this request, a verification code has been dispatched.",
                        'details': {'code': 'resend_unavailable'}
                    },
                    'code': 'resend_unavailable'
                }, status=status.HTTP_400_BAD_REQUEST)
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code}
                },
                'code': err.code
            }, status=status.HTTP_400_BAD_REQUEST)

        except EmailDeliveryError as err:
            return Response({
                'success': False,
                'error': {
                    'code': 'delivery_failed',
                    'message': "Failed to deliver email. Please try again shortly.",
                    'details': {'detail': str(err)}
                }
            }, status=status.HTTP_502_BAD_GATEWAY)


class LoginView(APIView):
    """
    Primary Authentication Endpoint:
    - For students: validates credentials + email verification, then issues tracked session.
    - For canonical administrator: NEVER issues tokens on password alone; creates/reuses
      an admin_login_mfa challenge, sends OTP exclusively to canonical admin email,
      and requires /admin/verify-login-otp/ completion.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'login'

    def post(self, request):
        ip_addr = get_client_ip(request)
        raw_identifier = str(request.data.get('username', '') or '').strip()

        limited, retry_after = is_identity_login_limited(raw_identifier)
        if limited:
            log_audit_event(
                actor=None,
                action='rate_limit_exceeded',
                target_type='User',
                target_id=raw_identifier[:64] or 'anonymous',
                metadata={'scope': 'login_identity', 'retry_after': retry_after},
                ip_address=ip_addr or None,
            )
            resp = Response({
                'success': False,
                'error': {
                    'code': 'rate_limit_exceeded',
                    'message': 'Too many authentication attempts for this account. Please wait before trying again.',
                    'details': {'code': 'rate_limit_exceeded', 'retry_after': retry_after},
                },
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(retry_after)
            return resp

        serializer = LoginSerializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except Exception:
            record_identity_login_failure(raw_identifier)
            log_audit_event(
                actor=None,
                action='login_failed',
                target_type='User',
                target_id=raw_identifier[:64],
                metadata={'reason': 'invalid_credentials_or_unverified'},
                ip_address=ip_addr or None,
            )
            raise

        data = serializer.validated_data
        user = data['user']
        clear_identity_login_failures(raw_identifier)
        clear_identity_login_failures(user.username)
        clear_identity_login_failures(user.email)

        if data.get('mfa_required'):
            try:
                challenge, raw_otp, cooldown_rem = issue_admin_login_mfa_challenge(
                    user=user,
                    ip_address=ip_addr,
                )
                if raw_otp is not None:
                    try:
                        send_otp_verification_email(user, raw_otp, challenge)
                    except EmailDeliveryError:
                        # Do not leave an undelivered active challenge and NEVER issue tokens
                        challenge.consumed_at = timezone.now()
                        challenge.save(update_fields=['consumed_at'])
                        log_audit_event(
                            actor=user,
                            action='admin_mfa_delivery_failed',
                            target_type='User',
                            target_id=str(user.id),
                            metadata={'challenge_id': str(challenge.id)},
                            ip_address=ip_addr or None,
                        )
                        return Response({
                            'success': False,
                            'error': {
                                'code': 'mfa_delivery_failed',
                                'message': 'Unable to deliver administrator verification code. Sign-in cannot proceed.',
                                'details': {'code': 'mfa_delivery_failed'}
                            }
                        }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

                log_audit_event(
                    actor=user,
                    action='admin_mfa_challenge_issued',
                    target_type='User',
                    target_id=str(user.id),
                    metadata={'challenge_id': str(challenge.id), 'email_sent': raw_otp is not None},
                    ip_address=ip_addr or None,
                )

                return Response({
                    'success': True,
                    'mfa_required': True,
                    'challenge_type': 'admin_login_mfa',
                    'challenge_id': str(challenge.id),
                    'masked_email': mask_email(user.email),
                    'resend_cooldown': cooldown_rem,
                    'resend_cooldown_seconds': cooldown_rem,
                    'expires_in': getattr(settings, 'ADMIN_OTP_EXPIRY_SECONDS', 300),
                    'message': 'Administrator verification code sent. Complete OTP verification to continue.',
                }, status=status.HTTP_200_OK)

            except OTPRateLimitError as err:
                log_audit_event(
                    actor=user,
                    action='admin_mfa_rate_limited',
                    target_type='User',
                    target_id=str(user.id),
                    metadata={'code': err.code},
                    ip_address=ip_addr or None,
                )
                resp = Response({
                    'success': False,
                    'error': {
                        'code': err.code,
                        'message': str(err),
                        'details': {'code': err.code, 'cooldown_remaining': err.cooldown_remaining}
                    },
                    'code': err.code,
                    'cooldown_remaining': err.cooldown_remaining,
                }, status=status.HTTP_429_TOO_MANY_REQUESTS)
                resp['Retry-After'] = str(err.cooldown_remaining)
                return resp

        # Ordinary verified student login
        issued = issue_session_tokens(
            user=user,
            mfa_verified=False,
            ip_address=ip_addr,
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
        )
        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])

        log_audit_event(
            actor=user,
            action='user_logged_in',
            target_type='User',
            target_id=str(user.id),
            metadata={'username': user.username, 'session_id': str(issued['session'].id)},
            ip_address=ip_addr or None,
        )

        payload = {
            'success': True,
            'mfa_required': False,
            'user': UserSerializer(user).data,
        }
        if _wants_cookie_only_response(request):
            payload['tokens_in_cookies'] = True
        else:
            payload['tokens'] = {'access': issued['access'], 'refresh': issued['refresh']}

        resp = Response(payload, status=status.HTTP_200_OK)
        set_auth_cookies(resp, issued['access'], issued['refresh'], is_admin=False)
        get_token(request)
        return resp


class AdminVerifyLoginOtpView(APIView):
    """
    Second factor verification endpoint for administrator login.
    Only issues authenticated admin JWTs/cookies after atomic OTP verification.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'admin_mfa'

    def post(self, request):
        serializer = AdminVerifyLoginOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ip_addr = get_client_ip(request)

        try:
            user, challenge = verify_admin_login_mfa_challenge(
                challenge_id=str(data['challenge_id']),
                otp=data['otp'],
                ip_address=ip_addr,
            )

            issued = issue_session_tokens(
                user=user,
                mfa_verified=True,
                ip_address=ip_addr,
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
            )
            user.last_login = timezone.now()
            user.save(update_fields=['last_login'])

            log_audit_event(
                actor=user,
                action='admin_mfa_login_succeeded',
                target_type='User',
                target_id=str(user.id),
                metadata={'challenge_id': str(challenge.id), 'session_id': str(issued['session'].id)},
                ip_address=ip_addr or None,
            )

            payload = {
                'success': True,
                'mfa_verified': True,
                'message': 'Administrator multi-factor authentication verified.',
                'user': UserSerializer(user).data,
            }
            if _wants_cookie_only_response(request):
                payload['tokens_in_cookies'] = True
            else:
                payload['tokens'] = {'access': issued['access'], 'refresh': issued['refresh']}

            resp = Response(payload, status=status.HTTP_200_OK)
            set_auth_cookies(resp, issued['access'], issued['refresh'], is_admin=True)
            get_token(request)
            return resp

        except OTPRateLimitError as err:
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'cooldown_remaining': err.cooldown_remaining}
                },
                'code': err.code,
                'cooldown_remaining': err.cooldown_remaining,
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        except OTPValidationError as err:
            log_audit_event(
                actor=None,
                action='admin_mfa_verification_failed',
                target_type='EmailVerificationChallenge',
                target_id=str(data['challenge_id']),
                metadata={'code': err.code, 'attempts_remaining': err.attempts_remaining},
                ip_address=ip_addr or None,
            )
            status_code = status.HTTP_429_TOO_MANY_REQUESTS if err.code == 'too_many_attempts' else status.HTTP_400_BAD_REQUEST
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'remaining_attempts': err.attempts_remaining}
                },
                'code': err.code,
                'attempts_remaining': err.attempts_remaining,
                'remaining_attempts': err.attempts_remaining,
            }, status=status_code)


class AdminResendLoginOtpView(APIView):
    """Resends an administrator login MFA code while preserving cooldown, lockout, and rolling hourly cap."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'admin_mfa'

    def post(self, request):
        serializer = AdminResendLoginOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge_id = str(serializer.validated_data['challenge_id'])
        ip_addr = get_client_ip(request)

        try:
            new_challenge, raw_otp = _resend_otp_base(
                challenge_id=challenge_id,
                ip_address=ip_addr,
                purpose='admin_login_mfa',
            )
            try:
                send_otp_verification_email(new_challenge.user, raw_otp, new_challenge)
            except EmailDeliveryError:
                new_challenge.consumed_at = timezone.now()
                new_challenge.save(update_fields=['consumed_at'])
                return Response({
                    'success': False,
                    'error': {
                        'code': 'mfa_delivery_failed',
                        'message': 'Failed to deliver administrator verification code.',
                        'details': {'code': 'mfa_delivery_failed'}
                    }
                }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

            log_audit_event(
                actor=new_challenge.user,
                action='admin_mfa_otp_resent',
                target_type='User',
                target_id=str(new_challenge.user.id),
                metadata={'challenge_id': str(new_challenge.id)},
                ip_address=ip_addr or None,
            )

            cooldown = getattr(settings, 'ADMIN_OTP_RESEND_COOLDOWN_SECONDS', 60)
            return Response({
                'success': True,
                'message': 'A new administrator verification code has been sent.',
                'challenge_id': str(new_challenge.id),
                'masked_email': mask_email(new_challenge.email),
                'resend_cooldown': cooldown,
                'resend_cooldown_seconds': cooldown,
                'expires_in': getattr(settings, 'ADMIN_OTP_EXPIRY_SECONDS', 300),
            }, status=status.HTTP_200_OK)

        except OTPRateLimitError as err:
            resp = Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'cooldown_remaining': err.cooldown_remaining}
                },
                'code': err.code,
                'cooldown_remaining': err.cooldown_remaining,
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp

        except OTPValidationError as err:
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code}
                },
                'code': err.code,
            }, status=status.HTTP_400_BAD_REQUEST)


class CustomTokenRefreshView(TokenRefreshView):
    """
    Guarded JWT Token Refresh Endpoint supporting cookie and body refresh tokens.
    """
    serializer_class = CustomTokenRefreshSerializer
    authentication_classes = []
    throttle_scope = 'token_refresh'

    def post(self, request, *args, **kwargs):
        refresh_cookie = request.COOKIES.get(getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh'))
        if refresh_cookie and not request.data.get('refresh'):
            _enforce_csrf(request)

        serializer = self.get_serializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        is_admin = validated.pop('is_admin', False)
        if _wants_cookie_only_response(request):
            resp = Response({'success': True, 'tokens_in_cookies': True}, status=status.HTTP_200_OK)
        else:
            resp = Response({'access': validated['access'], 'refresh': validated['refresh']}, status=status.HTTP_200_OK)

        set_auth_cookies(resp, validated['access'], validated['refresh'], is_admin=is_admin)
        return resp


class LogoutView(APIView):
    """Revokes the active AuthSession server-side and clears auth cookies."""
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        ip_addr = get_client_ip(request)
        if request.COOKIES.get(getattr(settings, 'AUTH_ACCESS_COOKIE_NAME', 'morpheus_access')) or request.COOKIES.get(getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh')):
            if not request.META.get('HTTP_AUTHORIZATION'):
                _enforce_csrf(request)

        sid = None
        if request.auth and hasattr(request.auth, 'get'):
            sid = request.auth.get('sid')

        raw_refresh = request.data.get('refresh') or request.COOKIES.get(getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'morpheus_refresh'))
        if raw_refresh:
            try:
                tok = RefreshToken(raw_refresh)
                if not sid:
                    sid = tok.get('sid')
                tok.blacklist()
            except Exception:
                pass

        revoked_user = request.user if getattr(request.user, 'is_authenticated', False) else None
        if sid:
            session = AuthSession.objects.filter(id=sid, revoked_at__isnull=True).first()
            if session:
                session.revoke('user_logout')
                revoked_user = revoked_user or session.user

        if revoked_user:
            log_audit_event(
                actor=revoked_user,
                action='user_logged_out',
                target_type='User',
                target_id=str(revoked_user.id),
                metadata={'session_id': str(sid or '')},
                ip_address=ip_addr or None,
            )

        resp = Response({'success': True, 'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)
        clear_auth_cookies(resp)
        return resp


class MeProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user

    def update(self, request, *args, **kwargs):
        serializer = ProfileUpdateSerializer(self.request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({
            'success': True,
            'message': 'Profile updated successfully.',
            'user': UserSerializer(self.request.user).data
        })


class ChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope = 'password_change'

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        user = request.user
        user.set_password(serializer.validated_data['new_password'])
        user.last_password_change_at = timezone.now()
        user.save(update_fields=['password', 'last_password_change_at'])

        # Invalidate all existing sessions, JWTs, and pending OTP challenges
        user.revoke_all_sessions(reason='password_changed')
        invalidate_user_challenges(user)

        log_audit_event(
            actor=user,
            action='password_changed',
            target_type='User',
            target_id=str(user.id),
            ip_address=get_client_ip(request) or None,
        )
        resp = Response({
            'success': True,
            'message': 'Password changed successfully. Please sign in again.',
            'reauthentication_required': True,
        }, status=status.HTTP_200_OK)
        clear_auth_cookies(resp)
        return resp


class ForgotPasswordRequestView(APIView):
    """
    Initiates a password reset OTP flow without disclosing account existence,
    account status, or canonical administrator identity.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'password_reset_request'

    def post(self, request):
        serializer = ForgotPasswordRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        ip_addr = get_client_ip(request)

        try:
            user, challenge, raw_otp, reason = request_password_reset_otp(
                email=email,
                ip_address=ip_addr,
            )
        except OTPRateLimitError as err:
            resp = Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'cooldown_remaining': err.cooldown_remaining}
                },
                'code': err.code,
                'cooldown_remaining': err.cooldown_remaining,
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp

        if raw_otp is not None and challenge is not None and user is not None:
            try:
                send_otp_verification_email(user, raw_otp, challenge)
            except EmailDeliveryError:
                challenge.consumed_at = timezone.now()
                challenge.save(update_fields=['consumed_at'])
                log_audit_event(
                    actor=user,
                    action='password_reset_delivery_failed',
                    target_type='User',
                    target_id=str(user.id),
                    metadata={'challenge_id': str(challenge.id)},
                    ip_address=ip_addr or None,
                )
                return Response({
                    'success': False,
                    'error': {
                        'code': 'delivery_failed',
                        'message': 'Unable to process verification request right now. Please try again shortly.',
                        'details': {'code': 'delivery_failed'}
                    }
                }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

            log_audit_event(
                actor=user,
                action='password_reset_otp_requested',
                target_type='User',
                target_id=str(user.id),
                metadata={'challenge_id': str(challenge.id)},
                ip_address=ip_addr or None,
            )
        elif reason in ('inactive_blocked', 'privileged_blocked', 'unverified_blocked', 'locked_out') and user is not None:
            log_audit_event(
                actor=None,
                action=f'password_reset_{reason}',
                target_type='User',
                target_id=str(user.id),
                metadata={'reason': reason},
                ip_address=ip_addr or None,
            )

        cooldown = getattr(settings, 'PASSWORD_RESET_OTP_RESEND_COOLDOWN_SECONDS', 60)
        expires_in = getattr(settings, 'PASSWORD_RESET_OTP_EXPIRY_SECONDS', 300)
        # In live network email mode, enforce a small minimum timing floor to reduce branch timing signals
        if raw_otp is None and getattr(settings, 'EMAIL_PROVIDER', 'smtp').lower() == 'resend':
            time.sleep(0.18 + (secrets.randbelow(40) / 1000.0))
        return Response({
            'success': True,
            'message': 'If an account exists with this email address, a verification code has been sent.',
            'resend_cooldown': cooldown,
            'resend_cooldown_seconds': cooldown,
            'expires_in': expires_in,
        }, status=status.HTTP_200_OK)


class PasswordResetResendOtpView(APIView):
    """
    Resends a password-reset OTP while enforcing symmetric 60s cooldowns and
    rolling hourly rate limits for both registered and unregistered emails.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'password_reset_request'

    def post(self, request):
        serializer = PasswordResetResendOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        ip_addr = get_client_ip(request)

        try:
            user, new_challenge, raw_otp, reason = resend_password_reset_otp(
                email=email,
                ip_address=ip_addr,
            )
        except OTPRateLimitError as err:
            err_code = err.code if err.code in ('cooldown_active', 'mfa_locked', 'rate_limited') else 'rate_limited'
            resp = Response({
                'success': False,
                'error': {
                    'code': err_code,
                    'message': str(err),
                    'details': {'code': err_code, 'cooldown_remaining': err.cooldown_remaining, 'retry_after': err.cooldown_remaining}
                },
                'code': err_code,
                'cooldown_remaining': err.cooldown_remaining,
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp
        except OTPValidationError as err:
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code}
                },
                'code': err.code,
            }, status=status.HTTP_400_BAD_REQUEST)

        if raw_otp is not None and new_challenge is not None and user is not None:
            try:
                send_otp_verification_email(user, raw_otp, new_challenge)
            except EmailDeliveryError:
                new_challenge.consumed_at = timezone.now()
                new_challenge.save(update_fields=['consumed_at'])
                return Response({
                    'success': False,
                    'error': {
                        'code': 'delivery_failed',
                        'message': 'Failed to deliver verification code right now. Please try again shortly.',
                        'details': {'code': 'delivery_failed'}
                    }
                }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

            log_audit_event(
                actor=user,
                action='password_reset_otp_resent',
                target_type='User',
                target_id=str(user.id),
                metadata={'challenge_id': str(new_challenge.id)},
                ip_address=ip_addr or None,
            )
        elif reason in ('inactive_blocked', 'privileged_blocked', 'unverified_blocked') and user is not None:
            log_audit_event(
                actor=None,
                action=f'password_reset_resend_{reason}',
                target_type='User',
                target_id=str(user.id),
                metadata={'reason': reason},
                ip_address=ip_addr or None,
            )

        cooldown = getattr(settings, 'PASSWORD_RESET_OTP_RESEND_COOLDOWN_SECONDS', 60)
        expires_in = getattr(settings, 'PASSWORD_RESET_OTP_EXPIRY_SECONDS', 300)
        return Response({
            'success': True,
            'message': 'If an account exists with this email address, a new verification code has been sent.',
            'resend_cooldown': cooldown,
            'resend_cooldown_seconds': cooldown,
            'expires_in': expires_in,
        }, status=status.HTTP_200_OK)


class PasswordResetVerifyOtpView(APIView):
    """
    Verifies a password-reset 6-digit OTP and issues a short-lived single-use
    reset authorization credential without disclosing account existence or issuing JWTs.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'password_reset_verify'

    def post(self, request):
        serializer = PasswordResetVerifyOtpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        otp = serializer.validated_data['otp']
        ip_addr = get_client_ip(request)

        try:
            user, challenge, reset_token, token_ttl = verify_password_reset_otp(
                email=email,
                otp=otp,
                ip_address=ip_addr,
            )
        except OTPRateLimitError as err:
            resp = Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code, 'cooldown_remaining': err.cooldown_remaining}
                },
                'code': err.code,
                'cooldown_remaining': err.cooldown_remaining,
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp
        except OTPValidationError as err:
            log_audit_event(
                actor=None,
                action='password_reset_otp_failed',
                target_type='EmailVerificationChallenge',
                target_id=str(challenge_ref := getattr(err, 'code', 'invalid')),
                metadata={'code': challenge_ref},
                ip_address=ip_addr or None,
            )
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code}
                },
                'code': err.code,
            }, status=status.HTTP_400_BAD_REQUEST)

        log_audit_event(
            actor=user,
            action='password_reset_otp_verified',
            target_type='User',
            target_id=str(user.id),
            metadata={'challenge_id': str(challenge.id)},
            ip_address=ip_addr or None,
        )

        return Response({
            'success': True,
            'message': 'Verification code confirmed. You may now set a new password.',
            'reset_token': reset_token,
            'expires_in': token_ttl,
        }, status=status.HTTP_200_OK)


class PasswordResetConfirmView(APIView):
    """
    Completes password reset using a verified single-use PasswordResetToken,
    revokes all prior JWT/AuthSessions, and sends a confirmation email.
    Does not auto-authenticate the user.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'password_reset_confirm'

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ip_addr = get_client_ip(request)

        try:
            user, token_obj = complete_password_reset(
                reset_token=data['reset_token'],
                new_password=data['new_password'],
                new_password_confirm=data['new_password_confirm'],
                email=data.get('email') or None,
                ip_address=ip_addr,
            )
        except PasswordResetValidationError as err:
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'new_password': err.messages, 'code': err.code}
                },
                'code': err.code,
            }, status=status.HTTP_400_BAD_REQUEST)
        except OTPValidationError as err:
            log_audit_event(
                actor=None,
                action='password_reset_token_rejected',
                target_type='PasswordResetToken',
                target_id=err.code,
                metadata={'code': err.code},
                ip_address=ip_addr or None,
            )
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {'code': err.code}
                },
                'code': err.code,
            }, status=status.HTTP_400_BAD_REQUEST)

        changed_at_display = timezone.now().strftime('%Y-%m-%d %H:%M UTC')
        confirmation_sent = False
        try:
            confirmation_sent = send_password_reset_confirmation_email(user, changed_at_display)
        except EmailDeliveryError as err:
            logger.warning(f"[PASSWORD-RESET] Confirmation email failed for user_id={user.id}: {err}")
        except Exception as err:
            logger.warning(f"[PASSWORD-RESET] Unexpected error sending confirmation email for user_id={user.id}: {err}")

        log_audit_event(
            actor=user,
            action='password_reset_completed',
            target_type='User',
            target_id=str(user.id),
            metadata={
                'token_id': str(token_obj.id),
                'challenge_id': str(token_obj.challenge_id),
                'confirmation_email_sent': confirmation_sent,
            },
            ip_address=ip_addr or None,
        )

        resp = Response({
            'success': True,
            'message': 'Your password has been reset successfully. Please sign in with your new password.',
            'reauthentication_required': True,
        }, status=status.HTTP_200_OK)
        clear_auth_cookies(resp)
        return resp


class AdminUserListView(generics.ListAPIView):
    queryset = User.objects.all().order_by('-date_joined')
    serializer_class = AdminUserManagementSerializer
    permission_classes = [IsAdminRole]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['role', 'is_active', 'is_email_verified', 'department']
    search_fields = ['username', 'email', 'first_name', 'last_name', 'student_id']
    ordering_fields = ['date_joined', 'last_login', 'username']


class AdminUserDetailView(generics.RetrieveUpdateAPIView):
    queryset = User.objects.all()
    serializer_class = AdminUserManagementSerializer
    permission_classes = [IsAdminRole]
    lookup_field = 'id'

    def update(self, request, *args, **kwargs):
        target = self.get_object()

        # Block any attempt to modify role, staff, superuser, username, email, groups, or permissions
        forbidden_fields = {'role', 'is_staff', 'is_superuser', 'username', 'email', 'groups', 'user_permissions', 'is_email_verified'}
        attempted_forbidden = forbidden_fields.intersection(set(request.data.keys()))
        if attempted_forbidden:
            return Response({
                'success': False,
                'error': {
                    'code': 'privilege_modification_forbidden',
                    'message': 'Modifying roles, permissions, or reserved account identities via API is prohibited.',
                    'details': {'forbidden_fields': sorted(attempted_forbidden)}
                }
            }, status=status.HTTP_403_FORBIDDEN)

        # Sole canonical administrator cannot accidentally suspend, demote, or modify itself here
        if target.id == request.user.id or target.is_admin_or_superadmin:
            return Response({
                'success': False,
                'error': {
                    'code': 'canonical_admin_protected',
                    'message': 'The canonical administrator account cannot be modified or suspended through this endpoint.',
                    'details': {'code': 'canonical_admin_protected'}
                }
            }, status=status.HTTP_403_FORBIDDEN)

        response = super().update(request, *args, **kwargs)
        target.refresh_from_db()
        if not target.is_active:
            target.revoke_all_sessions(reason='admin_suspended')

        log_audit_event(
            actor=request.user,
            action='admin_updated_user',
            target_type='User',
            target_id=str(target.id),
            metadata={'is_active': target.is_active},
            ip_address=get_client_ip(request) or None,
        )
        return response
