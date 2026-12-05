from rest_framework import serializers
from django.contrib.auth import authenticate
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.exceptions import InvalidToken
from .models import User, EmailVerificationChallenge
from .services.otp_service import mask_email, create_verification_challenge
from .services.email_service import send_otp_verification_email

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
            'id', 'role', 'date_joined', 'is_active',
            'is_email_verified', 'email_verified_at'
        )

class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    password_confirm = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = (
            'id', 'username', 'email', 'password', 'password_confirm',
            'first_name', 'last_name', 'department', 'student_id',
            'preferred_language', 'theme_preference', 'interests'
        )

    def validate_email(self, value):
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("An account with this email address already exists.")
        return normalized

    def validate(self, attrs):
        if attrs.get('password') != attrs.get('password_confirm'):
            raise serializers.ValidationError({"password": "Passwords do not match."})

        # Security Enforcement: All public registrations are strictly assigned 'student' role.
        # Administrative accounts (admin / superadmin) cannot be created via public registration.
        attrs['role'] = 'student'
        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm', None)
        password = validated_data.pop('password')
        # Explicitly ensure role is student and is_email_verified is False
        validated_data['role'] = 'student'
        validated_data['is_email_verified'] = False
        user = User.objects.create_user(password=password, **validated_data)
        return user

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username_or_email = attrs.get('username', '').strip()
        password = attrs.get('password', '')

        # Allow login via username or email
        user = None
        if '@' in username_or_email:
            try:
                user_obj = User.objects.get(email__iexact=username_or_email)
                user = authenticate(username=user_obj.username, password=password)
            except User.DoesNotExist:
                user = None
        else:
            user = authenticate(username=username_or_email, password=password)

        if not user:
            raise serializers.ValidationError({"detail": "Invalid credentials provided."})

        # Check administrative account suspension
        if not user.is_active:
            raise serializers.ValidationError({"detail": "This account is inactive. Please contact your administrator."})

        # Check email verification status
        if not user.is_email_verified:
            # Locate active challenge or provision a fresh one
            challenge = user.email_challenges.filter(
                purpose='registration_verification',
                consumed_at__isnull=True
            ).order_by('-created_at').first()

            challenge_id = None
            if challenge and not challenge.is_expired():
                challenge_id = str(challenge.id)
            else:
                try:
                    new_ch, raw_otp = create_verification_challenge(user=user, purpose='registration_verification')
                    send_otp_verification_email(user, raw_otp, new_ch)
                    challenge_id = str(new_ch.id)
                except Exception:
                    pass

            raise serializers.ValidationError({
                "detail": "Please verify your email address before logging in.",
                "code": "EMAIL_NOT_VERIFIED",
                "email_verified": False,
                "challenge_id": challenge_id,
                "email": user.email,
                "masked_email": mask_email(user.email)
            })

        refresh = RefreshToken.for_user(user)
        return {
            'user': user,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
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

class CustomTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Guarantees that unverified users or administratively deactivated users
    cannot refresh JWT access tokens to bypass verification controls.
    """
    def validate(self, attrs):
        data = super().validate(attrs)
        # Extract user_id from token
        try:
            token_obj = self.token_class(attrs['refresh'])
            user_id = token_obj.get('user_id')
            user = User.objects.filter(id=user_id).first()
            if not user or not user.is_active:
                raise InvalidToken("User account is inactive or not found.")
            if not user.is_email_verified:
                raise InvalidToken("User email address has not been verified.")
        except InvalidToken:
            raise
        except Exception:
            raise InvalidToken("Invalid refresh token.")

        return data

class ProfileUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            'first_name', 'last_name', 'department', 'student_id',
            'preferred_language', 'theme_preference', 'interests'
        )

class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True)
    new_password = serializers.CharField(required=True, min_length=8)

    def validate_old_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is not correct.")
        return value

class AdminUserManagementSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'is_active', 'is_email_verified', 'email_verified_at',
            'department', 'student_id', 'date_joined'
        )
        read_only_fields = ('id', 'date_joined')
