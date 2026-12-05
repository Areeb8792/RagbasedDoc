from django.db import migrations
from django.utils import timezone

def grandfather_existing_accounts(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    # Pre-existing accounts created before this migration are marked verified
    # so administrators and legitimate existing accounts remain operational.
    # Future registrations will strictly default to is_email_verified=False.
    updated_count = 0
    for user in User.objects.all():
        if not user.is_email_verified:
            user.is_email_verified = True
            user.email_verified_at = user.date_joined or timezone.now()
            user.save(update_fields=['is_email_verified', 'email_verified_at'])
            updated_count += 1
    if updated_count > 0:
        print(f" [Migration] Grandfathered {updated_count} pre-existing user accounts with verified email status.")

def reverse_grandfathering(apps, schema_editor):
    # Reversal preserves state
    pass

class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_add_email_verification_and_challenge'),
    ]

    operations = [
        migrations.RunPython(grandfather_existing_accounts, reverse_grandfathering),
    ]
