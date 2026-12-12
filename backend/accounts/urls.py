from django.urls import path
from .views import (
    RegisterView, LoginView, LogoutView, CsrfTokenView,
    MeProfileView, ChangePasswordView,
    ForgotPasswordRequestView, PasswordResetVerifyOtpView,
    PasswordResetResendOtpView, PasswordResetConfirmView,
    AdminUserListView, AdminUserDetailView,
    VerifyEmailView, ResendOtpView, CustomTokenRefreshView,
    AdminVerifyLoginOtpView, AdminResendLoginOtpView,
)

urlpatterns = [
    path('csrf/', CsrfTokenView.as_view(), name='auth-csrf'),
    path('register/', RegisterView.as_view(), name='auth-register'),
    path('verify-email/', VerifyEmailView.as_view(), name='auth-verify-email'),
    path('resend-otp/', ResendOtpView.as_view(), name='auth-resend-otp'),
    path('login/', LoginView.as_view(), name='auth-login'),
    path('logout/', LogoutView.as_view(), name='auth-logout'),
    path('refresh/', CustomTokenRefreshView.as_view(), name='auth-refresh'),
    path('me/', MeProfileView.as_view(), name='auth-me'),
    path('change-password/', ChangePasswordView.as_view(), name='auth-change-password'),

    # Forgot Password & Email OTP Reset Flow
    path('forgot-password/', ForgotPasswordRequestView.as_view(), name='auth-forgot-password'),
    path('reset-password/verify-otp/', PasswordResetVerifyOtpView.as_view(), name='auth-reset-password-verify-otp'),
    path('reset-password/resend-otp/', PasswordResetResendOtpView.as_view(), name='auth-reset-password-resend-otp'),
    path('reset-password/', PasswordResetConfirmView.as_view(), name='auth-reset-password'),

    # Dedicated Administrator Login MFA
    path('admin/verify-login-otp/', AdminVerifyLoginOtpView.as_view(), name='admin-verify-login-otp'),
    path('admin/resend-login-otp/', AdminResendLoginOtpView.as_view(), name='admin-resend-login-otp'),

    # Admin user management
    path('admin/users/', AdminUserListView.as_view(), name='admin-users-list'),
    path('admin/users/<uuid:id>/', AdminUserDetailView.as_view(), name='admin-user-detail'),
]
