"""
Transaction-safe PostgreSQL Row-Level Security (RLS) context propagation for Morpheus.

Compatible with Neon PgBouncer transaction pooling:
- Stores per-request / per-task actor metadata in a contextvars.ContextVar.
- Propagates the context into worker threads via contextvars.copy_context().
- Only wraps PostgreSQL queries referencing RLS-protected multi-tenant tables,
  issuing transaction-local SET CONFIG (`is_local = true`) so pooled connections
  never leak tenant identities across transactions.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import re
from typing import Optional, Tuple

from django.db import connections, transaction

RLS_STATE: ContextVar[Tuple[str, str, str]] = ContextVar(
    'morpheus_rls_state',
    default=('', '', 'anon'),
)

RLS_PROTECTED_TABLE_RE = re.compile(
    r'\b(?:'
    r'documents_knowledgecollection|'
    r'documents_document|'
    r'documents_documentchunk|'
    r'chat_conversation|'
    r'chat_message|'
    r'chat_messagecitation|'
    r'chat_savedanswer|'
    r'feedback_feedback'
    r')\b',
    re.IGNORECASE,
)

_SKIP_SQL_PREFIXES = (
    'BEGIN',
    'COMMIT',
    'ROLLBACK',
    'SAVEPOINT',
    'RELEASE',
    'SET ',
    'CREATE ',
    'ALTER ',
    'DROP ',
    'GRANT ',
    'REVOKE ',
    'COMMENT ',
    'SELECT SET_CONFIG(',
)


def _normalize_state(actor_id: str = '', actor_role: str = '', scope: str = '') -> Tuple[str, str, str]:
    return (
        str(actor_id or '').strip(),
        str(actor_role or '').strip(),
        str(scope or '').strip(),
    )


def get_rls_state() -> Tuple[str, str, str]:
    return RLS_STATE.get()


def set_rls_actor(user, scope: str = ''):
    if user is not None and getattr(user, 'is_authenticated', False):
        return RLS_STATE.set(_normalize_state(str(user.id), getattr(user, 'role', 'student'), scope))
    return RLS_STATE.set(_normalize_state('', '', scope or 'anon'))


def set_rls_system_scope(scope: str):
    return RLS_STATE.set(_normalize_state('', '', scope))


@contextmanager
def rls_context(actor_id: str = '', actor_role: str = '', scope: str = '', user=None):
    """Temporarily binds PostgreSQL RLS context for the current thread/task."""
    if user is not None and getattr(user, 'is_authenticated', False):
        state = _normalize_state(str(user.id), getattr(user, 'role', 'student'), scope)
    else:
        state = _normalize_state(actor_id, actor_role, scope)
    token = RLS_STATE.set(state)
    try:
        yield
    finally:
        RLS_STATE.reset(token)


class RLSSessionMiddleware:
    """
    Resets the thread-local RLS ContextVar on every HTTP request boundary so pooled
    Gunicorn worker threads can never inherit stale actor context.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        force_user = getattr(request, '_force_auth_user', None)
        session_user = getattr(request, 'user', None)
        if force_user is not None and getattr(force_user, 'is_authenticated', False):
            token = set_rls_actor(force_user)
        elif session_user is not None and getattr(session_user, 'is_authenticated', False):
            token = set_rls_actor(session_user)
        else:
            token = set_rls_system_scope('anon')
        try:
            return self.get_response(request)
        finally:
            RLS_STATE.reset(token)


def _should_apply_rls(sql: str) -> bool:
    if not isinstance(sql, str):
        return False
    upper = sql.lstrip().upper()
    if upper.startswith(_SKIP_SQL_PREFIXES):
        return False
    if 'PG_CLASS' in upper or 'PG_TABLES' in upper or 'INFORMATION_SCHEMA' in upper:
        return False
    return bool(RLS_PROTECTED_TABLE_RE.search(sql))


def _emit_set_config(conn, state: Tuple[str, str, str]) -> None:
    actor_id, actor_role, scope = state
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('morpheus.actor_id', %s, true), "
            "set_config('morpheus.actor_role', %s, true), "
            "set_config('morpheus.rls_scope', %s, true)",
            [actor_id, actor_role, scope],
        )


def rls_execute_wrapper(execute, sql, params, many, context):
    """
    PostgreSQL execute_wrapper injecting transaction-local Morpheus RLS GUCs for
    statements targeting RLS-protected multi-tenant tables.
    """
    conn = context.get('connection') if isinstance(context, dict) else None
    if conn is None or conn.vendor != 'postgresql':
        return execute(sql, params, many, context)

    # Guard against recursive wrapper invocation when _emit_set_config runs
    if getattr(conn, '_morpheus_setting_rls', False) or not _should_apply_rls(sql):
        return execute(sql, params, many, context)

    state = get_rls_state()
    if conn.in_atomic_block:
        conn._morpheus_setting_rls = True
        try:
            _emit_set_config(conn, state)
        finally:
            conn._morpheus_setting_rls = False
        return execute(sql, params, many, context)

    # Autocommit query: execute set_config + SQL inside one atomic micro-transaction
    # so PgBouncer transaction pooling preserves the local GUCs safely.
    with transaction.atomic(using=conn.alias):
        conn._morpheus_setting_rls = True
        try:
            _emit_set_config(conn, state)
        finally:
            conn._morpheus_setting_rls = False
        return execute(sql, params, many, context)


def install_rls_wrapper_on_connection(connection) -> None:
    if connection.vendor == 'postgresql' and rls_execute_wrapper not in connection.execute_wrappers:
        connection.execute_wrappers.append(rls_execute_wrapper)


def ensure_default_rls_wrapper() -> None:
    install_rls_wrapper_on_connection(connections['default'])
