from django.db import migrations


def grant_token_blacklist_privileges(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'morpheus_app') THEN
                    IF to_regclass('public.token_blacklist_outstandingtoken') IS NOT NULL THEN
                        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.token_blacklist_outstandingtoken TO morpheus_app';
                    END IF;
                    IF to_regclass('public.token_blacklist_blacklistedtoken') IS NOT NULL THEN
                        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.token_blacklist_blacklistedtoken TO morpheus_app';
                    END IF;
                    EXECUTE 'GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO morpheus_app';
                END IF;
            END
            $$;
            """
        )


def noop_reverse(apps, schema_editor):
    return


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0005_password_reset_token'),
        ('token_blacklist', '0013_alter_blacklistedtoken_options_and_more'),
    ]

    operations = [
        migrations.RunPython(grant_token_blacklist_privileges, reverse_code=noop_reverse),
    ]
