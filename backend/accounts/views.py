import logging
from django.conf import settings
from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenRefreshView
from rest_framework_simplejwt.tokens import RefreshToken
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from drf_spectacular.utils import extend_schema, OpenApiResponse

from .models import User, EmailVerificationChallenge
from .serializers import (
    UserSerializer, RegisterSerializer, LoginSerializer,
    VerifyEmailSerializer, ResendOtpSerializer, CustomTokenRefreshSerializer,
    ProfileUpdateSerializer, ChangePasswordSerializer,
    AdminUserManagementSerializer
)
from .permissions import IsAdminRole
from .services.otp_service import (
    create_verification_challenge,
    resend_verification_otp,
    verify_otp_challenge,
    mask_email,
    OTPValidationError,
    OTPRateLimitError
)
from .services.email_service import send_otp_verification_email, EmailDeliveryError
from audit.services import log_audit_event

logger = logging.getLogger(__name__)

def get_client_ip(request) -> str:
    """Extracts client IP address respecting X-Forwarded-For."""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


class RegisterView(generics.CreateAPIView):
    """
    Public Student Registration Endpoint:
    - Normalizes and validates registration credentials.
    - Strictly forces role='student' (prevents privilege escalation).
    - Provisions account in pending (unverified) state.
    - Generates cryptographically secure 6-digit OTP and creates security challenge.
    - Dispatches branded verification email to student.
    - Returns challenge metadata and redirect directive (NO JWT tokens issued yet).
    """
    queryset = User.objects.all()
    permission_classes = [permissions.AllowAny]
    serializer_class = RegisterSerializer

    @extend_schema(
        summary="Register pending student account and trigger OTP email",
        responses={
            201: OpenApiResponse(description="Account registered; pending OTP email verification."),
            400: OpenApiResponse(description="Validation error or duplicate credentials.")
        }
    )
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        ip_addr = get_client_ip(request)

        # Create secure verification challenge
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
            logger.warning(f"[REGISTER] Outgoing verification email delivery failed for {user.email}: {err}")
            delivery_warning = str(err)
        except Exception as e:
            logger.error(f"[REGISTER] Unexpected error delivering email to {user.email}: {e}")
            delivery_warning = "Verification email could not be sent. Please request a resend."

        log_audit_event(
            actor=user,
            action='user_registered_pending_verification',
            target_type='User',
            target_id=str(user.id),
            metadata={
                'username': user.username,
                'email': user.email,
                'role': user.role,
                'challenge_id': str(challenge.id),
                'email_delivered': email_delivered
            }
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
    OTP Email Verification Endpoint:
    - Accepts 6-digit OTP bound to challenge_id (or registered email).
    - Enforces expiry (5 min), attempt limits (5 max), single-use consumption.
    - Atomically marks user.is_email_verified = True.
    - Issues authenticated JWT tokens upon successful verification.
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Verify email with 6-digit OTP and receive JWT tokens",
        request=VerifyEmailSerializer,
        responses={
            200: OpenApiResponse(description="Email verified; authenticated JWT tokens returned."),
            400: OpenApiResponse(description="Invalid, expired, consumed or exhausted OTP."),
            429: OpenApiResponse(description="Too many failed attempts or rate limited.")
        }
    )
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

            # Block inactive or suspended users from receiving tokens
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

            # Issue JWT tokens for verified active user
            refresh = RefreshToken.for_user(user)

            log_audit_event(
                actor=user,
                action='email_verified',
                target_type='User',
                target_id=str(user.id),
                metadata={'challenge_id': str(challenge.id), 'email': challenge.email}
            )

            return Response({
                'success': True,
                'email_verified': True,
                'message': "Email verified successfully! Welcome to Morpheus.",
                'tokens': {
                    'access': str(refresh.access_token),
                    'refresh': str(refresh)
                },
                'user': UserSerializer(user).data
            }, status=status.HTTP_200_OK)

        except OTPRateLimitError as err:
            return Response({
                'success': False,
                'error': {
                    'code': 'rate_limited',
                    'message': str(err),
                    'details': {
                        'code': 'rate_limited',
                        'cooldown_remaining': err.cooldown_remaining
                    }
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
                    'details': {
                        'code': err.code,
                        'remaining_attempts': err.attempts_remaining
                    }
                },
                'code': err.code,
                'attempts_remaining': err.attempts_remaining,
                'remaining_attempts': err.attempts_remaining
            }, status=status_code)


class ResendOtpView(APIView):
    """
    OTP Resend Endpoint:
    - Enforces 60-second cooldown and max 5 resends/hour rate limits.
    - Invalidates superseded challenge.
    - Generates fresh OTP challenge and dispatches email.
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Resend a fresh 6-digit OTP verification code",
        request=ResendOtpSerializer,
        responses={
            200: OpenApiResponse(description="New OTP code dispatched."),
            400: OpenApiResponse(description="Invalid request or account already verified."),
            429: OpenApiResponse(description="Cooldown or hourly rate limit active.")
        }
    )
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

            # Dispatch new OTP email
            send_otp_verification_email(new_challenge.user, raw_otp, new_challenge)

            log_audit_event(
                actor=new_challenge.user,
                action='otp_resent',
                target_type='User',
                target_id=str(new_challenge.user.id),
                metadata={'challenge_id': str(new_challenge.id)}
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
            err_code = 'cooldown_active' if err.cooldown_remaining <= 60 else 'rate_limited'
            resp = Response({
                'success': False,
                'error': {
                    'code': err_code,
                    'message': str(err),
                    'details': {
                        'code': err_code,
                        'cooldown_remaining': err.cooldown_remaining,
                        'retry_after': err.cooldown_remaining
                    }
                },
                'code': err_code,
                'cooldown_remaining': err.cooldown_remaining
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = str(err.cooldown_remaining)
            return resp

        except OTPValidationError as err:
            return Response({
                'success': False,
                'error': {
                    'code': err.code,
                    'message': str(err),
                    'details': {
                        'code': err.code
                    }
                },
                'code': err.code
            }, status=status.HTTP_400_BAD_REQUEST)

        except EmailDeliveryError as err:
            return Response({
                'success': False,
                'error': {
                    'code': 'delivery_failed',
                    'message': "Failed to deliver email. Please try again shortly.",
                    'details': str(err)
                }
            }, status=status.HTTP_502_BAD_GATEWAY)


class CustomTokenRefreshView(TokenRefreshView):
    """
    Guarded JWT Token Refresh Endpoint:
    Enforces that unverified or administratively suspended accounts cannot
    refresh tokens to bypass email verification.
    """
    serializer_class = CustomTokenRefreshSerializer


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = data['user']
        log_audit_event(
            actor=user,
            action='user_logged_in',
            target_type='User',
            target_id=str(user.id),
            metadata={'username': user.username, 'ip': get_client_ip(request)}
        )
        return Response({
            'success': True,
            'tokens': {
                'access': data['access'],
                'refresh': data['refresh']
            },
            'user': UserSerializer(user).data
        }, status=status.HTTP_200_OK)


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

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data['new_password'])
        request.user.save()
        log_audit_event(
            actor=request.user,
            action='password_changed',
            target_type='User',
            target_id=str(request.user.id)
        )
        return Response({
            'success': True,
            'message': 'Password changed successfully.'
        }, status=status.HTTP_200_OK)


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
        response = super().update(request, *args, **kwargs)
        log_audit_event(
            actor=request.user,
            action='admin_updated_user',
            target_type='User',
            target_id=str(kwargs.get('id')),
            metadata=request.data
        )
        return response
