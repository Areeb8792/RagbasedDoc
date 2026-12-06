# Morpheus — Secure Forgot Password and Email OTP Password Reset Implementation Report

**Date:** 6 December 2026  
**Production URL:** `https://morpheus.weareeb.tech`  
**Active EC2 Release:** `df02238181ed4cd22a73cafb804cc959aa3161f4` (`i-03790b9801357020b`, `ap-southeast-1`)  
**Rollback Target Staged on EC2:** `60fb06630e5c88f8ba26a764ef2c45ed7dd18c69`  
**Repository:** `https://github.com/Areeb8792/RagbasedDoc` (`main`)

---

## 1. Architecture Summary

Morpheus now provides an end-to-end, security-hardened **Forgot Password & Email OTP Password Reset** workflow layered cleanly onto the existing authentication, Resend email, audit logging, and JWT session-epoch architecture (`User.token_version` + `AuthSession`).

### Key Components Added / Updated

| Layer | File | Purpose |
| :--- | :--- | :--- |
| Model & Revocation | `backend/accounts/models.py` | Added `PasswordResetToken` (keyed HMAC-SHA256 `token_digest`, FK to `User` and `EmailVerificationChallenge`, 10-min `expires_at`, `consumed_at`); updated `User.revoke_all_sessions()` to consume unspent `PasswordResetToken` records alongside `AuthSession` and `EmailVerificationChallenge` revocations. |
| Migration | `backend/accounts/migrations/0005_password_reset_token.py` | Additive-only schema migration creating `accounts_passwordresettoken` and two composite indexes (`user_id, consumed_at` and `expires_at, consumed_at`). Zero modifications or locks on existing tables. |
| OTP & Reset Services | `backend/accounts/services/otp_service.py` | Added `request_password_reset_otp`, `resend_password_reset_otp`, `verify_password_reset_otp`, `complete_password_reset`, `compute_reset_token_digest`, `verify_reset_token_digest`, symmetric HMAC-keyed cache/emergency rate-limit buckets (`_anon_reset_cache_key`), and aggregate failure enforcement across regenerated challenges. |
| Email Delivery | `backend/accounts/services/email_service.py` | Extracted shared `_dispatch_email()` (Resend HTTPS API / Django backend), added `purpose='password_reset'` OTP template (`"Morpheus — Password Reset Verification Code"`), and added `send_password_reset_confirmation_email()` (`"Morpheus — Your Password Was Changed"`). |
| Serializers & Views | `backend/accounts/serializers.py`, `backend/accounts/views.py`, `backend/accounts/urls.py` | Added `ForgotPasswordRequestView`, `PasswordResetVerifyOtpView`, `PasswordResetResendOtpView`, `PasswordResetConfirmView`, matching DRF serializers, scoped throttles, CSRF-exempt public auth configuration, and redacted audit events. |
| Settings & Audit | `backend/config/settings.py`, `backend/audit/services.py`, `backend/accounts/admin.py` | Added `PASSWORD_RESET_OTP_*` / `PASSWORD_RESET_TOKEN_EXPIRY_SECONDS=600` settings, throttle scopes (`password_reset_request`, `password_reset_verify`, `password_reset_confirm`), redaction of `new_password_confirm` / `reset_token` / `token_digest`, and read-only Django admin registration. |
| Nginx Config | `deploy/aws/nginx-site.conf` | Added `forgot-password` and `reset-password` paths to the `morpheus_auth` rate-limited location pattern. |
| Frontend UI & Client | `frontend/src/pages/auth/ForgotPasswordPage.jsx`, `LoginPage.jsx`, `App.jsx`, `frontend/src/services/authService.js`, `api.js`, `frontend/src/utils/passwordValidation.js` | Added visible **Forgot Password?** link on `/login`, implemented 4-step `/forgot-password` interface, real-time strength & validator checklist, password mismatch check, show/hide toggles, strict in-memory state (`useState` only), and public 401-refresh exclusions. |
| Tests | `backend/tests/test_forgot_password.py`, `frontend/tests/forgotPassword.test.mjs` | Added 12 comprehensive Django tests (including multi-threaded concurrency) and 4 Node/Vite SSR frontend tests. |

---

## 2. API Endpoints

| Method | Path | Throttle Scope | Response Behaviour |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/forgot-password/` | `password_reset_request` (`10/minute`) | Normalizes email, checks IP + per-email hourly cap, issues `password_reset` OTP for active verified students only, returns identical generic `200 OK` JSON (`"If an account exists with this email address, a verification code has been sent."`) without `challenge_id` or status leakage. Returns `503` if Resend fails (consuming the undelivered challenge). |
| `POST` | `/api/v1/auth/reset-password/resend-otp/` | `password_reset_request` | Enforces 60s resend cooldown and 5/hr rolling limit identically across registered and unregistered emails (`429 Too Many Requests` + `Retry-After` on cooldown/cap; generic `200 OK` on success). |
| `POST` | `/api/v1/auth/reset-password/verify-otp/` | `password_reset_verify` (`15/minute`) | Validates 6-digit OTP bound to `purpose='password_reset'` with row-level `select_for_update()`. Returns generic `400` (`"Invalid or expired verification code..."`) or `429` at 5 failed attempts identically for registered and unregistered emails. On success, consumes OTP and issues single-use `reset_token` (`<uuid>.<secret>`, 10-min TTL) with zero JWT/cookie issuance. |
| `POST` | `/api/v1/auth/reset-password/` | `password_reset_confirm` (`10/minute`) | Atomically locks and validates `PasswordResetToken`, optional email binding, user eligibility (`is_active`, `is_email_verified`, non-admin), `new_password == new_password_confirm`, and Django `AUTH_PASSWORD_VALIDATORS`. Updates password hash + `last_password_change_at`, increments `token_version`, revokes all `AuthSession`s, consumes all reset tokens/challenges, clears auth cookies, sends confirmation email, and returns `200 OK` with `reauthentication_required: true`. |

---

## 3. Mandatory Security Controls Verified

- **Cryptographic OTP & Token Storage**: OTPs use `secrets.randbelow(1_000_000)`; reset credentials use `secrets.token_urlsafe(32)`. Only keyed HMAC-SHA256 digests (`compute_otp_digest`, `compute_reset_token_digest`) are persisted and checked via `hmac.compare_digest`.
- **Purpose Isolation**: `verify_otp_challenge` queries by exact `purpose`. Registration OTPs (`registration_verification`), password-reset OTPs (`password_reset`), and admin login OTPs (`admin_login_mfa`) cannot substitute for one another.
- **Account Enumeration Resistance**: `/forgot-password/` returns byte-for-byte identical `200 OK` JSON for registered students, unregistered addresses, suspended accounts, unverified accounts, and the canonical administrator email (`raw_otp is None` path also computes dummy HMAC digests and adds randomized timing floor under Resend). `/reset-password/resend-otp/` and `/reset-password/verify-otp/` mirror 60s cooldowns, 400 error text, and 5-attempt `429` lockouts via HMAC-keyed cache/emergency buckets.
- **Cumulative Brute-Force & Race Condition Protection**:
  - `EmailVerificationChallenge.failed_attempts` carries over across replacement OTPs within the 30-minute lockout window, and `verify_otp_challenge` enforces both per-challenge (`5`) and cumulative aggregate (`10`) caps.
  - Row locking (`User.objects.select_for_update()`, `EmailVerificationChallenge.objects.select_for_update()`, `PasswordResetToken.objects.select_for_update()`) inside `transaction.atomic()` prevents concurrent OTP replay or parallel reset-token reuse.
- **Canonical Administrator & Account Integrity Policy**:
  - Password reset never flips `is_active` or `is_email_verified` and never alters roles/permissions.
  - Self-service web email OTP password reset for privileged accounts (`is_admin_or_superadmin`) is silently blocked so compromising the sole administrator inbox cannot collapse two-factor authentication (password + `admin_login_mfa` email OTP) into single-factor access; host-level recovery remains protected via `sudo morpheus-manage recover_admin_access` / `changepassword admin`.
- **Global Session & JWT Revocation**: `User.revoke_all_sessions(reason='password_reset')` atomically increments `User.token_version`, revokes all active `AuthSession` rows, and invalidates all active challenges/tokens. `MorpheusJWTAuthentication` validates live `tv == user.token_version` and `session.revoked_at is None` on every request.
- **Browser Secret Hygiene**: `ForgotPasswordPage.jsx` stores `otp`, `resetToken`, `newPassword`, and `confirmPassword` solely in React `useState` memory (zero `localStorage`, zero `sessionStorage`, zero URL query/hash leakage).

---

## 4. Automated Test & Build Results

| Suite / Check | Command | Result |
| :--- | :--- | :--- |
| Password Reset Backend Suite (SQLite isolated) | `DATABASE_URL="" ../.venv/bin/python manage.py test tests.test_forgot_password --verbosity=2` | **PASS** (`12/12` tests in `13.418s`, including concurrency tests) |
| Full Backend Regression + Security Suite | `DATABASE_URL="" ../.venv/bin/python manage.py test tests --verbosity=1` | **PASS** (`87` tests ran, `0` failures, `2` live Testmail tests skipped by default gated on `RUN_TESTMAIL_INTEGRATION=1`) |
| Django Migration Consistency | `DATABASE_URL="" ../.venv/bin/python manage.py makemigrations --check --dry-run` | **PASS** (`No changes detected`) |
| Frontend Targeted Lint (`oxlint`) | `npx oxlint src/pages/auth/ForgotPasswordPage.jsx src/pages/auth/LoginPage.jsx src/services/authService.js src/services/api.js src/utils/passwordValidation.js src/App.jsx` | **PASS** (`0` warnings, `0` errors) |
| Frontend Full Lint | `npm run lint` | **PASS** (`0` errors, `95` pre-existing warnings in unrelated legacy files) |
| Frontend Automated Unit & Vite SSR Tests | `node --test tests/forgotPassword.test.mjs` | **PASS** (`4/4` tests passed) |
| Frontend Production Build | `npm run build` | **PASS** (`vite v8.3.8`, `2789` modules transformed in `1.08s`) |

---

## 5. Production Deployment & Live End-to-End Evidence

### Backup & Schema Migration
- **Neon Branch Backup**: Created point-in-time branch `pre-pwreset-staging-20261206` (`br-purple-king-bi62y8yk`, parent LSN `0/3288628`) on Neon project `rapid-shape-54311607`.
- **Local Logical Backup**: Exported `accounts` and `audit` data via `sudo morpheus-manage dumpdata accounts audit` to `/home/areeb/morpheus-aws/backups/pre_pwreset_accounts_audit_20261206.json` (`98` records, `49K`, mode `0600`, excluded from Git).
- **SSM Deployment & Migration**:
  - `./deploy/aws/deploy.sh --dry-run` (`MORPHEUS_TRANSPORT=ssm`) validated candidate `df02238181ed4cd22a73cafb804cc959aa3161f4`.
  - `./deploy/aws/deploy.sh --migrate` (`MORPHEUS_TRANSPORT=ssm`) applied `accounts.0005_password_reset_token... OK`, activated release `df02238181ed4cd22a73cafb804cc959aa3161f4` (preserving `60fb06630e5c88f8ba26a764ef2c45ed7dd18c69` on EC2 for rollback), confirmed `nginx -t` ok, and verified public HTTPS health (`https://morpheus.weareeb.tech/api/v1/health/` → `200`, `healthy`).

### Live End-to-End Verification (`https://morpheus.weareeb.tech`)
Executed against live Resend delivery (`"Morpheus" <noreply@mail.morpheus.weareeb.tech>`) using disposable Testmail inbox `ptylw.pwr_1796555967@inbox.testmail.app` (`pwre2e_1796555967`):

1. **Registration & Email Verification UI**: Registered on `/register`, received real Resend registration OTP (`61209-ptylw-atyk6gx3WWSfW1xyJ74QRF`), verified on `/verify-email`, landed cleanly on `/student/chat`, and signed out cleanly.
2. **Forgot Password Screen 1 → Screen 2**: Clicked **Forgot Password?** on `/login`, submitted disposable email on `/forgot-password`, received real Resend reset OTP email (`61209-ptylw-hsVW8WyyomM928YbvVKgPi`, subject `"Morpheus — Password Reset Verification Code"`, confirmed 5-minute expiry and security warnings).
3. **Pre-Reset Session Captured**: Verified active API Bearer session returned `200` on `/api/v1/auth/me/`.
4. **OTP Verification & Password Reset UI (Screen 2 → Screen 3 → Screen 4)**: Entered OTP on Screen 2, confirmed clean transition to Screen 3 (`Set New Password`) with URL remaining `https://morpheus.weareeb.tech/forgot-password` (no secrets in URL), verified show/hide toggles and `Strong` password strength feedback, submitted **Reset Password**, and confirmed Screen 4 (`Password Reset Complete`) did not auto-login. Clicked **Return to Sign In** to return to `/login`.
5. **Password Change Confirmation Email**: Verified Resend delivered `"Morpheus — Your Password Was Changed"` (`CONF_EMAIL_NO_SECRETS=True`).
6. **Old Password Rejection & New Password Login**: Confirmed old password returned `400` (`"Invalid credentials provided."`), while new password logged in (`200`) and loaded `/student/chat`.
7. **Token/Session Revocation & Replay Checks**: Confirmed previously issued access token on `/api/v1/auth/me/` returned `401 Unauthorized`, previously issued refresh token on `/api/v1/auth/refresh/` returned `401 Unauthorized`, and OTP replay on `/api/v1/auth/reset-password/verify-otp/` returned `400 Bad Request`.
8. **Enumeration Parity**: Confirmed `/api/v1/auth/forgot-password/` returned identical `200 OK` JSON payloads for unregistered probe email and canonical admin email (`IDENTICAL_JSON=True`).
9. **Neon Database Persistence Verified**: Confirmed `pwre2e_1796555967` recorded `token_version=2`, non-null `last_password_change_at`, `revoked_by_pwreset=1`, `consumed_pw_otps=1`, and `consumed_pw_tokens=1`.
10. **Regression Services & Cleanup**: Verified live Gemini chat + conversation reload persistence, document list API (`200`, `count=9`), live `HybridRetriever` dense+sparse+RRF retrieval (`3` chunks, `12060.59ms`, dense `11964.46ms`, sparse `49.85ms`, fusion `12.68ms`), systemd services (`morpheus`, `nginx`, `certbot.timer` all `active`), cleaned up synthetic E2E user/conversation/audit rows (`users_count=13`, `docs_count=22`, `chunks_count=230`, `convs_count=27`, `pw_tokens_count=0`), and confirmed canonical `admin` intact (`role='admin'`, `is_active=True`, `is_email_verified=True`).

---

## 6. Deployment & Rollback Commands

```bash
# Dry-run validation over SSM (builds frontend cleanly with Node >=20.19)
MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --dry-run

# Deploy changes requiring pending Django migrations
MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --migrate

# Check active release, systemd state, and HTTPS health
MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --status

# Roll back immediately to the prior staged EC2 release if ever required
MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --rollback 60fb06630e5c88f8ba26a764ef2c45ed7dd18c69
```

### Known Observations / Operational Notes
- During browser testing of student chat streaming, the browser HUD noted `POST /api/v1/chat/ask/stream/ -> net::ERR_ABORTED` on initial stream teardown/fallback before rendering the grounded response cleanly; unrelated to password reset and pre-existing streaming client behaviour.

---

## 7. GitHub Synchronization Status

- **Secret Audit**: Passed cleanly across all tracked files (`git ls-files`) and the full outgoing commit range (`origin/main..HEAD`, commits `2f206e5`, `7632c4e`, `b760ff4`, `a3fabc6`, `3280a81`).
- **Local Commit Status**: Fast-forwarded local `main` to `HEAD` (5 commits ahead of `origin/main` at `216af682b5561c710b03ef739f432cbe116d5e0a`), `git status -s` clean.
- **Push Blocked (`GH013`)**: `git push origin main` was declined by GitHub repository rules:
  1. `main` enforces Pull Request merges and requires `3 of 3` status checks.
  2. Outgoing history (`2f206e5`) adds `.github/workflows/security-and-ci.yml`, which GitHub rejects under the current `gh` OAuth token (`gist`, `read:org`, `repo`) without the `workflow` scope.
- **Next Action**: Refresh GitHub CLI scopes (`gh auth refresh -h github.com -s workflow`) in the browser, push a feature/PR branch (`git push -u origin security/complete-production-hardening`), and merge via Pull Request once the 3 required checks pass.
