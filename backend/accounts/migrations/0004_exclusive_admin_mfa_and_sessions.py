import uuid
import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q, Value


def consolidate_canonical_admin_for_constraints(apps, schema_editor):
    """
    Idempotently consolidates pre-existing accounts before applying the
    exclusive canonical administrator database constraints:
    1. Normalizes all emails to lowercase.
    2. Demotes any non-canonical privileged accounts (e.g. lifecycle_admin) to student
       while preserving their user records and dependent objects.
    3. Updates the canonical 'admin' record's email to CANONICAL_ADMIN_EMAIL
       (preserving its PK) and increments token_version to revoke legacy sessions.
    """
    User = apps.get_model('accounts', 'User')
    canonical_username = getattr(settings, 'CANONICAL_ADMIN_USERNAME', 'admin').strip()
    canonical_email = getattr(settings, 'CANONICAL_ADMIN_EMAIL', 'sayyedareeb90@gmail.com').strip().lower()

    # 1. Check if a conflicting non-admin account holds the reserved email
    conflicting = User.objects.filter(email__iexact=canonical_email).exclude(username=canonical_username).first()
    if conflicting:
        raise RuntimeError(
            f"Conflicting non-admin account '{conflicting.username}' ({conflicting.id}) already holds {canonical_email}. "
            "Inspect and resolve its dependent records before applying exclusive admin constraints."
        )

    # 2. Demote any secondary privileged accounts (preserve all their data)
    for extra in User.objects.filter(
        Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)
    ).exclude(username=canonical_username):
        extra.role = 'student'
        extra.is_staff = False
        extra.is_superuser = False
        extra.token_version = (extra.token_version or 1) + 1
        extra.save(update_fields=['role', 'is_staff', 'is_superuser', 'token_version'])

    # 3. Normalize remaining emails
    for u in User.objects.all():
        norm_email = (u.email or '').strip().lower()
        if u.email != norm_email:
            u.email = norm_email
            u.save(update_fields=['email'])

    # 4. Update canonical admin record if present (preserving PK)
    admin_user = User.objects.filter(username__iexact=canonical_username).first()
    if admin_user:
        admin_user.username = canonical_username
        admin_user.email = canonical_email
        admin_user.role = 'admin'
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.is_active = True
        admin_user.is_email_verified = True
        if not admin_user.email_verified_at:
            admin_user.email_verified_at = django.utils.timezone.now()
        admin_user.token_version = (admin_user.token_version or 1) + 1
        admin_user.save(update_fields=[
            'username', 'email', 'role', 'is_staff', 'is_superuser',
            'is_active', 'is_email_verified', 'email_verified_at', 'token_version'
        ])


def reverse_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_grandfather_existing_users'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='last_password_change_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='user',
            name='token_version',
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name='emailverificationchallenge',
            name='locked_until',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='emailverificationchallenge',
            name='purpose',
            field=models.CharField(
                choices=[
                    ('registration_verification', 'Registration Verification'),
                    ('admin_login_mfa', 'Administrator Login MFA'),
                    ('email_change', 'Email Change Verification'),
                    ('password_reset', 'Password Reset Verification'),
                ],
                db_index=True,
                default='registration_verification',
                max_length=50,
            ),
        ),
        migrations.CreateModel(
            name='AuthSession',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('token_version', models.PositiveIntegerField(default=1)),
                ('current_refresh_jti', models.CharField(db_index=True, max_length=128)),
                ('mfa_verified', models.BooleanField(default=False)),
                ('mfa_verified_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('last_refreshed_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('absolute_expires_at', models.DateTimeField(db_index=True)),
                ('revoked_at', models.DateTimeField(blank=True, db_index=True, null=True)),
                ('revoked_reason', models.CharField(blank=True, default='', max_length=100)),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('user_agent', models.CharField(blank=True, default='', max_length=255)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='auth_sessions', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-created_at'],
                'indexes': [
                    models.Index(fields=['user', 'revoked_at'], name='accounts_au_user_id_482cc7_idx'),
                    models.Index(fields=['current_refresh_jti'], name='accounts_au_current_d566ab_idx'),
                ],
            },
        ),
        migrations.RunPython(consolidate_canonical_admin_for_constraints, reverse_noop),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower('email'),
                name='uniq_user_email_ci',
            ),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower('username'),
                name='uniq_user_username_ci',
            ),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                Value(1),
                condition=Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True),
                name='uniq_single_privileged_user',
            ),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.CheckConstraint(
                condition=(
                    (
                        ~Q(username__iexact='admin')
                        & ~Q(email__iexact='sayyedareeb90@gmail.com')
                        & Q(role='student')
                        & Q(is_staff=False)
                        & Q(is_superuser=False)
                    )
                    | (
                        Q(username='admin')
                        & Q(email__iexact='sayyedareeb90@gmail.com')
                        & Q(role='admin')
                        & Q(is_staff=True)
                        & Q(is_superuser=True)
                    )
                ),
                name='chk_exclusive_canonical_admin',
            ),
        ),
    ]
