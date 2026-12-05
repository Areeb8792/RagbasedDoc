from rest_framework import permissions


class IsAdminRole(permissions.BasePermission):
    """
    Allows access only to authenticated, active, email-verified canonical administrators.
    Always validates live database state and enforces MFA completion on JWT tokens.
    """
    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if not (
            user
            and user.is_authenticated
            and user.is_active
            and user.is_email_verified
            and user.is_admin_or_superadmin
        ):
            return False

        # Enforce MFA claim whenever authenticated via a JWT token (request.auth is Token)
        auth_token = getattr(request, 'auth', None)
        if auth_token is not None and hasattr(auth_token, 'get'):
            if auth_token.get('mfa') is not True:
                return False
            if auth_token.get('role') != user.role:
                return False

        return True


class IsStudentRole(permissions.BasePermission):
    """Allows access to authenticated active verified users."""
    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.is_email_verified
        )


class IsOwnerOrAdmin(permissions.BasePermission):
    """Object-level permission: owner can view/edit their own object; admins can view institutional objects."""
    def has_object_permission(self, request, view, obj):
        if IsAdminRole().has_permission(request, view):
            if getattr(obj, 'is_personal', False):
                return getattr(obj, 'uploaded_by', None) == request.user
            return True
        user_attr = getattr(obj, 'user', None) or getattr(obj, 'uploaded_by', None)
        return user_attr == request.user
