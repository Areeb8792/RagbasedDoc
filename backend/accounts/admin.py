from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.core.exceptions import ValidationError
from .models import User, AuthSession, EmailVerificationChallenge, PasswordResetToken


@admin.register(User)
class MorpheusUserAdmin(BaseUserAdmin):
    list_display = ('username', 'email', 'role', 'is_active', 'is_email_verified', 'is_staff', 'is_superuser')
    list_filter = ('role', 'is_active', 'is_email_verified', 'is_staff')
    search_fields = ('username', 'email')
    readonly_fields = ('id', 'token_version', 'last_password_change_at', 'date_joined', 'last_login')

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        # Prevent modifying reserved role/staff/superuser/groups via Django admin UI
        ro.extend(['role', 'is_staff', 'is_superuser', 'groups', 'user_permissions'])
        if obj and obj.is_admin_or_superadmin:
            ro.extend(['username', 'email', 'is_active'])
        return list(dict.fromkeys(ro))

    def has_delete_permission(self, request, obj=None):
        if obj and obj.is_admin_or_superadmin:
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        if not change and obj.role != 'student':
            raise ValidationError('Privileged accounts cannot be created via Django admin.')
        super().save_model(request, obj, form, change)


@admin.register(AuthSession)
class AuthSessionAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'mfa_verified', 'created_at', 'absolute_expires_at', 'revoked_at')
    readonly_fields = [f.name for f in AuthSession._meta.fields]


@admin.register(EmailVerificationChallenge)
class EmailVerificationChallengeAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'purpose', 'created_at', 'expires_at', 'consumed_at', 'failed_attempts')
    readonly_fields = [f.name for f in EmailVerificationChallenge._meta.fields]


@admin.register(PasswordResetToken)
class PasswordResetTokenAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'challenge', 'created_at', 'expires_at', 'consumed_at')
    readonly_fields = [f.name for f in PasswordResetToken._meta.fields]
