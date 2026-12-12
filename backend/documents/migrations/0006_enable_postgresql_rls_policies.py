from django.db import migrations


RLS_TABLES_SQL = [
    (
        'documents_knowledgecollection',
        'morpheus_kc_isolation',
        """
        CREATE POLICY morpheus_kc_isolation ON documents_knowledgecollection
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR owner_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR owner_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        );
        """,
    ),
    (
        'documents_document',
        'morpheus_doc_select',
        """
        CREATE POLICY morpheus_doc_select ON documents_document
        FOR SELECT
        USING (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management', 'admin_analytics')
            OR uploaded_by_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            OR (is_personal = false AND current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
            OR (
                is_personal = false
                AND visibility = 'published'
                AND document_status <> 'archived'
                AND NULLIF(current_setting('morpheus.actor_id', true), '') IS NOT NULL
            )
        );
        """,
    ),
    (
        'documents_document',
        'morpheus_doc_write',
        """
        CREATE POLICY morpheus_doc_write ON documents_document
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR uploaded_by_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            OR (is_personal = false AND current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR (
                uploaded_by_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
                AND (is_personal = true OR current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
            )
            OR (is_personal = false AND current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
        );
        """,
    ),
    (
        'documents_documentchunk',
        'morpheus_chunk_select',
        """
        CREATE POLICY morpheus_chunk_select ON documents_documentchunk
        FOR SELECT
        USING (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management', 'admin_analytics')
            OR EXISTS (
                SELECT 1 FROM documents_document d
                WHERE d.id = documents_documentchunk.document_id
            )
        );
        """,
    ),
    (
        'documents_documentchunk',
        'morpheus_chunk_write',
        """
        CREATE POLICY morpheus_chunk_write ON documents_documentchunk
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR EXISTS (
                SELECT 1 FROM documents_document d
                WHERE d.id = documents_documentchunk.document_id
                  AND (
                      d.uploaded_by_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
                      OR (d.is_personal = false AND current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
                  )
            )
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('celery_worker', 'management')
            OR EXISTS (
                SELECT 1 FROM documents_document d
                WHERE d.id = documents_documentchunk.document_id
                  AND (
                      d.uploaded_by_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
                      OR (d.is_personal = false AND current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin'))
                  )
            )
        );
        """,
    ),
    (
        'chat_conversation',
        'morpheus_conv_isolation',
        """
        CREATE POLICY morpheus_conv_isolation ON chat_conversation
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        );
        """,
    ),
    (
        'chat_message',
        'morpheus_msg_isolation',
        """
        CREATE POLICY morpheus_msg_isolation ON chat_message
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR EXISTS (
                SELECT 1 FROM chat_conversation c
                WHERE c.id = chat_message.conversation_id
                  AND c.user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            )
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR EXISTS (
                SELECT 1 FROM chat_conversation c
                WHERE c.id = chat_message.conversation_id
                  AND c.user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            )
        );
        """,
    ),
    (
        'chat_messagecitation',
        'morpheus_citation_isolation',
        """
        CREATE POLICY morpheus_citation_isolation ON chat_messagecitation
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR EXISTS (
                SELECT 1 FROM chat_message m
                JOIN chat_conversation c ON c.id = m.conversation_id
                WHERE m.id = chat_messagecitation.message_id
                  AND c.user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            )
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR EXISTS (
                SELECT 1 FROM chat_message m
                JOIN chat_conversation c ON c.id = m.conversation_id
                WHERE m.id = chat_messagecitation.message_id
                  AND c.user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
            )
        );
        """,
    ),
    (
        'chat_savedanswer',
        'morpheus_savedanswer_isolation',
        """
        CREATE POLICY morpheus_savedanswer_isolation ON chat_savedanswer
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) = 'management'
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) = 'management'
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        );
        """,
    ),
    (
        'feedback_feedback',
        'morpheus_feedback_isolation',
        """
        CREATE POLICY morpheus_feedback_isolation ON feedback_feedback
        FOR ALL
        USING (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin')
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        )
        WITH CHECK (
            current_setting('morpheus.rls_scope', true) IN ('management', 'admin_analytics')
            OR current_setting('morpheus.actor_role', true) IN ('admin', 'superadmin')
            OR user_id::text = NULLIF(current_setting('morpheus.actor_id', true), '')
        );
        """,
    ),
]


def apply_postgresql_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        seen_tables = set()
        for table_name, policy_name, create_sql in RLS_TABLES_SQL:
            if table_name not in seen_tables:
                cursor.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
                seen_tables.add(table_name)
            cursor.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table_name};")
            cursor.execute(create_sql)


def revert_postgresql_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        seen_tables = set()
        for table_name, policy_name, _ in RLS_TABLES_SQL:
            cursor.execute(f"DROP POLICY IF EXISTS {policy_name} ON {table_name};")
            seen_tables.add(table_name)
        for table_name in seen_tables:
            cursor.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY;")


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0005_document_stored_file_and_chunk_nullability'),
        ('chat', '0001_initial'),
        ('feedback', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(apply_postgresql_rls, reverse_code=revert_postgresql_rls),
    ]
