# Morpheus — Security & Regression Verification Guide

## 1. Automated Backend Suites (SQLite Isolated + Neon PostgreSQL)

### Full Backend Security Suite (SQLite Ephemeral)
```bash
cd backend
SECRET_KEY='ci-only-ephemeral-signing-key-for-automated-tests-only' \
JWT_SIGNING_KEY='ci-only-jwt-signing-key-distinct-from-secret' \
DATABASE_URL='' DEBUG=False \
python manage.py test tests --verbosity=1
```
Covers:
- `tests.test_remediation_phase3`: Independent `JWT_SIGNING_KEY` rejection, HMAC normalized 8/hr login throttling across rotating IPs, GET exemption from `upload_hourly`, atomic concurrent daily AI quota + max-2 concurrent stream slot release, `100` docs / `300 MB` transactional storage quota & `5 MB` plain-text cap, `token_blacklist` rotation/logout revocation, `24h` unverified email squatting reclamation, and redacted `/api/v1/health/`.
- `tests.test_admin_mfa_and_rbac` (`ADM-01`..`ADM-30`), `tests.test_production_hardening` (`MOR-003`..`MOR-020`), `tests.test_forgot_password`, `tests.test_otp_verification`, `tests.test_rbac_isolation`, `tests.test_documents`, `tests.test_rag`.

### Real PostgreSQL + pgvector + RLS Staging Verification
Run against an isolated PostgreSQL staging branch (e.g., Neon `br-purple-king-bi62y8yk` or Docker `pgvector/pgvector:pg16`, never production):
```bash
cd backend
SECRET_KEY='staging-ephemeral-signing-key-only' \
JWT_SIGNING_KEY='staging-ephemeral-jwt-signing-key-only' \
CONN_MAX_AGE=0 DEBUG=False DATABASE_URL='<STAGING_POSTGRES_URL>' \
python manage.py test tests.test_remediation_phase3 tests.test_admin_mfa_and_rbac --verbosity=1
```

## 2. Static Analysis & Dependency Auditing
```bash
ruff check backend --select E9,F63,F7,F82
bandit -r backend -x backend/tests -ll -ii
cd frontend && npm run lint && npm audit --json
```

## 3. Frontend Sanitization, Build & Bundle Secret Verification
```bash
cd frontend
npm run build
node --test tests/forgotPassword.test.mjs tests/securitySanitization.test.mjs
```
Validates `SafeMarkdown` blocking of `javascript:`, `data:`, `vbscript:`, `file:`, and `//` URLs, single-flight `refreshPromise` concurrency protection, and absence of `.map` source maps or embedded demo credentials in `dist/assets/`.

## 4. Non-Destructive Production Live Verification
```bash
# Redacted health payload & security headers
curl -fsS -D - https://morpheus.weareeb.tech/api/v1/health/

# Auth & admin schema denials (all expect HTTP 401)
for p in /api/v1/auth/me/ /api/schema/ /api/docs/swagger/ /api/v1/documents/personal/ /api/v1/admin/analytics/metrics/; do
  curl -sS -o /dev/null -w "$p -> %{http_code}\n" "https://morpheus.weareeb.tech$p"
done

# Nginx auth body limit (>64k expects HTTP 413)
python3 -c "import requests; print(requests.post('https://morpheus.weareeb.tech/api/v1/auth/login/', data={'username':'x','password':'y'*70000}, timeout=10).status_code)"
```
