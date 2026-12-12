# Morpheus — Security Architecture

## 1. High-Level Trust Boundaries

```text
Internet Client (Browser / HTTPS)
   │  TLS 1.2 / 1.3 (Let's Encrypt, HSTS 1y, server_tokens off)
   ▼
Nginx Reverse Proxy (0.0.0.0:80 -> 301, 0.0.0.0:443)
   ├─ Static React SPA (/opt/morpheus/current/frontend/dist, zero .map, SafeMarkdown)
   ├─ Auth endpoints: client_max_body_size 64k, limit_req morpheus_auth (12r/m)
   ├─ Upload endpoints: client_max_body_size 30m, limit_req morpheus_upload (15r/m)
   ├─ API/SSE endpoints: client_max_body_size 1m, limit_req morpheus_api (90r/m), proxy_buffering off
   │  (Overwrites X-Forwarded-For with $remote_addr; enforces CSP, XFO, XCTO, COOP, Referrer-Policy)
   ▼  Loopback only (127.0.0.1:8000)
Gunicorn (1 worker, 6 gthread threads, MemoryHigh=950M, MemoryMax=1200M)
   ├─ MorpheusJWTAuthentication (independent JWT_SIGNING_KEY, AuthSession + token_version + MFA check)
   ├─ Fail-closed Redis + LocMem emergency throttles & normalized HMAC login identity cap (8/hr)
   ├─ Upload validators (magic bytes, PDF/OOXML active-content scan, 5MB txt, 100 docs / 300MB transactional quota)
   └─ RAG Pipeline (ownership/RLS pre-retrieval isolation, atomic 100/day quota, max 2 concurrent streams)
        │                          │                              │
        ▼ Loopback Redis           ▼ Loopback Celery Worker       ▼ External TLS APIs
Redis (127.0.0.1:6379, pw auth)  morpheus-celery (1 proc,        Google Gemini API
- Cache & AI quotas/slots        240s time-limit, MemMax 850M)    Resend Email API
- Celery broker/results
                                   │
                                   ▼ Neon Serverless PostgreSQL 18 + pgvector (sslmode=verify-full)
                                 morpheus_app runtime role + Row-Level Security (RLS)
                                 (Migrations separated under morpheus_migrator in /etc/morpheus/migration.env)
```

## 2. Cryptographic Key Separation & Session Model
- **`SECRET_KEY`**: Dedicated solely to Django sessions, CSRF signing, and cryptographic signing tokens.
- **`JWT_SIGNING_KEY`**: Independently rotated `HS256` signing key for access & refresh JWTs (`deploy/aws/settings_ec2.py` fails startup if `JWT_SIGNING_KEY == SECRET_KEY`).
- **`OTP_HMAC_SECRET`**: Dedicated keyed `HMAC-SHA256` secret for OTP challenges, password reset tokens, and normalized login-identity throttle cache keys (`morpheus:login_id:<hmac>`).
- **Session Lifecycle (`AuthSession` + `token_blacklist`)**:
  - Tokens embed `sid`, `tv` (`User.token_version`), `role`, and `mfa` claims, validated against live DB state on every request via `MorpheusJWTAuthentication`.
  - Refresh tokens rotate single-use JTIs (`BLACKLIST_AFTER_ROTATION=True`) backed by `AuthSession.current_refresh_jti` replay detection and `OutstandingToken`/`BlacklistedToken`.
  - `frontend/src/services/api.js` uses `HttpOnly` cookies + CSRF `X-CSRFToken` with a single-flight `refreshPromise` lock to prevent concurrent refresh races.

## 3. PostgreSQL Isolation & Maintenance
- Normal API & Celery operations run exclusively under the least-privilege `morpheus_app` role (`RLSSessionMiddleware` sets `morpheus.actor_id`, `morpheus.actor_role`, `morpheus.rls_scope` per request/task).
- Database DDL migrations run via `/etc/morpheus/migration.env` under `morpheus_migrator`; `accounts.0006` explicitly guarantees `morpheus_app` DML privileges on `token_blacklist_*` tables.
- Daily systemd timer `morpheus-maintenance.timer` executes `flushexpiredtokens` and `cleanup_auth_state` (pruning expired sessions >30 days and abandoned unverified accounts >24h with zero documents/conversations).
