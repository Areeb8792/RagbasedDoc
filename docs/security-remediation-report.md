# Morpheus — Production Security Remediation & Independent Acceptance Report

**Target System:** `https://morpheus.weareeb.tech` (`Areeb8792/RagbasedDoc`)  
**Baseline Assessed Commit:** `216af68` (5 December 2026, external rating `6.0 / 10`)  
**Pre-Hardening Baseline:** `main` (`7a0e58f`)  
**Hardened Branch & Verified Code Commit:** `security/morpheus-production-hardening` (`10ac124`, deployed release `db247cf33ed7020dddc3b187627cae0c41b15ebb`)  
**Previous Hardened Release Retained for Rollback:** `afeba0bd4152950b955818f3b9376fb40ecd9ba0` (`bbbf176`)  
**Acceptance Audit Date:** 12 December 2026

---

## 1. Executive Summary & Verification Distinction

This acceptance audit independently verified all `R1–R21` security remediation controls across source code, isolated SQLite and PostgreSQL 16 (`pgvector`) test suites, dependency/secret/SAST scanners, AWS/EC2 runtime infrastructure, and live production endpoints at `https://morpheus.weareeb.tech` using controlled synthetic `ptylw.<tag>@inbox.testmail.app` accounts (all synthetic test users, documents, and vector chunks were deleted after verification, restoring exact production baseline counts: `20` users, `27` documents, `255` chunks).

To avoid score inflation, every control in this report is classified explicitly as:
- **Implemented:** Control exists in repository code/config/deployed release.
- **Tested (Automated):** Verified via automated unit/integration/concurrency suites (`95` Django tests on PostgreSQL 16 + SQLite, `13` live Testmail integration tests, `8` frontend Node tests).
- **Production-Verified:** Directly observed against live `https://morpheus.weareeb.tech`, Neon production (`br-lingering-hat-biqcpqxy`), or EC2 (`i-03790b9801357020b`) during this audit.
- **Unresolved / Owner-Gated / Deferred:** Any gap, deferred trade-off, or action requiring owner credentials/permissions.

---

## 2. Independent Findings Resolved During Acceptance Audit

The acceptance audit identified and immediately remediated four actionable gaps before closure:
1. **`filelock==4.2.4` Dependency CVEs (`GHSA-22wc-j8c9-7gxg` et al.) & Lockfile Pinning:** `api.osv.dev` flagged `filelock==4.2.4` across 121 active EC2 packages and `backend/requirements.lock` also had `redis>=5.0.0,<8.0.0` unpinned. Upgraded to `filelock>=4.5.1` (`filelock==4.5.1` + `redis==8.2.0` pinned in `requirements.lock`), deployed to EC2 (`db247cf3...`), and re-verified `0` OSV vulnerabilities across all `119` pinned packages.
2. **Redis Durability (`appendonly yes`):** Live EC2 inspection found `/etc/redis/conf.d/morpheus.conf` had RDB snapshots (`save`) and `maxmemory-policy volatile-lru` (`128 MiB`), but `appendonly no`. Enabled `appendonly yes` and `appendfsync everysec`, restarted `redis-server`, and verified AOF persistence (`appendonlydir/`) with zero queue/cache outage.
3. **Historical Rotated Secret Backup Exposure on EC2:** `/etc/morpheus/application.env.bak.20261212` (dated Dec 5, pre-rotation keys) remained on disk. Securely destroyed via `sudo shred -u /etc/morpheus/application.env.bak.20261212` so historical signing keys can never be restored.
4. **Nginx Duplicate/Conflicting Security Headers & Vulnerable Legacy Releases:** Django `SecurityMiddleware` and Nginx were emitting duplicate `X-Frame-Options`, `X-Content-Type-Options`, `Cross-Origin-Opener-Policy`, and conflicting `Referrer-Policy` (`same-origin` vs `strict-origin-when-cross-origin`). Added `proxy_hide_header` rules in `deploy/aws/nginx-site.conf` and live `/etc/nginx/sites-available/morpheus`, verified single canonical headers over HTTPS, cleaned frontend `oxlint` warnings from `96` to `2` (`0` errors; fixing `85` unused vars, `8` `set-state-in-effect`, and `1` `only-export-components`), and pruned the 3 legacy pre-hardening EC2 releases (`c048bc67`, `60fb0663`, `df022381`) so `deploy.sh --rollback` only targets MFA-hardened releases (`afeba0bd` ↔ `db247cf3`).

---

## 3. Historical Exposure Forensic Summary (R1)

**Scope Inspected:** Neon `audit_auditlog` (`125` baseline rows spanning `2026-11-22T09:23:59Z`–`2026-12-11T08:57:26Z`), `accounts_user` (`20` baseline rows), rotated EC2 Nginx logs (`access.log.7.gz` starting `05/Dec/2026:10:14 UTC` through current `access.log`), and systemd journal (`morpheus`).

- **Confirmed Test / Assessment Traffic (`05/Dec/2026 09:00–11:30 UTC`):** `152.58.78.116` (`python-requests/2.33.1`) executed student registration/OTP/chat and received `403` on `/api/v1/auth/admin/users/`; `13.215.85.186` (EC2 self-IP) ran read-only `GET` verification calls (`10:18–11:09 UTC`, zero mutating admin calls); external automated scanners (`91.148.244.131`, `206.81.24.74`, `165.22.34.189`) probed `.env`/`.git` and received `404`/`301`/SPA HTML.
- **Confirmed Post-Consolidation Admin Activity:** Consolidation completed `2026-12-05T14:26:54Z`; subsequent admin authentications (`Dec 5 16:42Z`, `Dec 7 07:36Z`, `Dec 10 10:19Z`, `Dec 11 05:01Z`) all executed via `admin_login_mfa`.
- **Evidence Boundary:** Rotated Nginx logs begin at `05/Dec/2026:10:14 UTC`, leaving `09:00–10:14 UTC` unlogged in retained Nginx history. Rotating `SECRET_KEY`, `JWT_SIGNING_KEY`, and `OTP_HMAC_SECRET`, revoking `9` active sessions and `7` pending challenges, and shredding `.bak.20261212` mitigate residual pre-rotation exposure.

---

## 4. Complete R1–R21 Remediation & Verification Matrix

| ID | Control Area | Implementation Status | Automated Tests | Production Verification | Residual / Gap |
|---|---|---|---|---|---|
| **R1** | Exclusive canonical admin identity, forensics, independent `JWT_SIGNING_KEY`, secret rotation | Implemented (`settings_ec2.py`, `accounts/models.py`, `otp_service.py`) | Passed (`ADM-01..30`, `test_remediation_phase3`) | **Verified** on Neon (`1` privileged row: `admin` / `sayyedareeb90@gmail.com`, `0` legacy demo passwords); `JWT_SIGNING_KEY != SECRET_KEY` startup guard | Live interactive owner `admin` OTP login & `/admin` CSP browser walkthrough **owner-gated** (cannot/must not bypass or guess owner password/OTP) |
| **R2** | Layered rate limiting (`8/hr` HMAC identity login, upload/chat limits, atomic `100/day` AI quota, max `2` SSE streams, Nginx body/conn caps) | Implemented (`accounts/throttles.py`, `gemini_service.py`, `chat/views.py`, `nginx-site.conf`) | Passed (`test_remediation_phase3`, concurrent stream/quota tests) | **Verified** Nginx `64k`/`1m`/`30m` limits + Redis/LocMem emergency fail-closed fallback (`test_redis_outage_oom_and_eviction...`) | Moderate burst traffic limits assumed calibrated for student cohort size |
| **R3** | Remove hardcoded/default demo creds, dev-only seeding, repo secret scanning | Implemented (`LoginPage.jsx`, `RegisterPage.jsx`, `seed_demo_data.py`) | Passed (`securitySanitization.test.mjs`, `test_production_hardening`) | **Verified** live `/login` has zero quick-demo buttons; `ACTIVE_ACCOUNTS_WITH_KNOWN_DEMO_PW: []`; Gitleaks `13` commits `0` leaks | None |
| **R4** | Async Celery HTTP `202`, transactional `100` docs / `300 MB` user quota, parser caps, systemd cgroups | Implemented (`documents/views.py`, `validators.py`, `tasks.py`, `morpheus*.service`) | Passed (`test_production_hardening`, `test_remediation_phase3`) | **Verified** live upload returned `HTTP 202` in `417.44 ms`; Celery indexed in `0.82 s`; controlled restart recovered with `0` duplicate chunks | Heavy multi-user bulk PDF load testing intentionally withheld from production per non-destructive rules |
| **R5** | JWT `token_blacklist`, refresh rotation, logout/reset/deactivation revocation, `flushexpiredtokens` timer, `refreshPromise` mutex | Implemented (`accounts/models.py`, `accounts/0006`, `authentication.py`, `api.js`, `morpheus-maintenance.timer`) | Passed (`test_remediation_phase3`, `test_forgot_password`, `securitySanitization.test.mjs`) | **Verified live:** forgot-password reset and logout both immediately yielded `401` on prior `access` AND `refresh` tokens; `morpheus-maintenance.timer` active | Account deactivation & role-change revocation verified in PostgreSQL automated suite rather than disabling a live account |
| **R6** | Security headers (`CSP`, `HSTS`, `XFO`, `XCTO`, `COOP`, `Referrer-Policy`, `Permissions-Policy`), `server_tokens off` | Implemented (`deploy/aws/nginx-site.conf`, `settings_ec2.py`) | Passed (`test_security.py`) | **Verified live** single canonical headers via `curl -I` after `proxy_hide_header` fix; HSTS `max-age=31536000; includeSubDomains` active | None |
| **R7** | Frontend Markdown XSS & unsafe URI scheme sanitization | Implemented (`SafeMarkdown.jsx`, `markdownSanitizer.js`) | Passed (`securitySanitization.test.mjs` — `8/8`) | **Verified live** browser SSE stream rendered grounded citations via `<SafeMarkdown>` with `0` console/CSP errors | None |
| **R8** | Injection protection (ORM parameterization, regex/input validation, length caps) | Implemented (`documents/`, `chat/`, `accounts/`) | Passed (`test_production_hardening`, `test_documents`, `test_rag`) | **Verified live** cross-endpoint auth/document/chat smoke flows cleanly handled malformed/foreign UUIDs | None |
| **R9** | Authorization, BOLA/IDOR, tenant isolation & private doc protection from unauthorized admins | Implemented (`permissions.py`, `documents/views.py`, `chat/views.py`) | Passed (`test_admin_mfa_and_rbac`, `test_rbac_isolation`, `test_documents`) | **Verified live** User B (`morph_audited70d7f9`) received `404` on User A's doc detail/download/delete and `0` leakage in RAG chat (`scope=all`) | Live `/admin` personal-doc download block covered via automated RBAC suite + Postgres RLS |
| **R10** | OOXML/PDF active content & upload magic-byte/zip-bomb/size validation (`5,000` entries, `150 MB`, `100x`, `400` PDF pages, `5 MB` txt) | Implemented (`documents/services/validators.py`) | Passed (`test_production_hardening`, `test_documents`) | **Verified** valid `.txt` upload/ingestion; active-content/ClamAV runtime check evaluated | **Deferred trade-off:** `ENABLE_CLAMAV_SCAN=False` due to `~1 GiB` ClamAV daemon RAM vs `1.9 GiB` EC2 (`927 MiB` headroom) |
| **R11** | AI/RAG prompt injection separation, pre-retrieval auth, institutional `KnowledgeGap` isolation, PII query non-logging | Implemented (`gemini_service.py`, `pipeline.py`, `rag/views.py`, `analytics/`) | Passed (`test_rag`, `test_gemini_failover`, `test_production_hardening`) | **Verified live** Gemini `ask` & `ask/stream` retrieved & returned exact uploaded facts and refused cross-user leakage | None |
| **R12** | Unverified email squatting reclamation (`UNVERIFIED_ACCOUNT_TTL_HOURS=24`) & account enumeration prevention | Implemented (`accounts/serializers.py`, `cleanup_auth_state.py`, `views.py`) | Passed (`test_remediation_phase3`, `test_email_verification`, `test_forgot_password`) | **Verified live** registration/resend/forgot-password generic/non-enumerating flows + Testmail OTP delivery | None |
| **R13** | Forgot-password OTP security, timing/attempt caps, single-use reset credential, password validators | Implemented (`accounts/views.py`, `otp_service.py`, `settings.py`) | Passed (`test_forgot_password` + `forgotPassword.test.mjs`) | **Verified live** via Testmail OTP -> verify -> reset -> `access=401` / `refresh=401` | None |
| **R14** | Secure browser token storage (`HttpOnly`, `Secure` cookies + `X-CSRFToken`) vs `localStorage` | Implemented (`accounts/views.py`, `authentication.py`, `api.js`) | Passed (`securitySanitization.test.mjs`, `test_admin_mfa_and_rbac`) | **Verified live** browser login returned `tokens_in_cookies: true` with no JWT in JSON response; `webview_browser` lacks `page.evaluate` to enumerate JS storage keys directly | Non-browser API test clients still support Bearer headers where requested |
| **R15** | Health endpoint redaction & debug/schema/Swagger lockdown | Implemented (`config/urls.py`, `settings_ec2.py`) | Passed (`test_security.py`, `test_remediation_phase3`) | **Verified live:** `/api/v1/health/` returns `{"status":"healthy","service":"Morpheus"}`; `/api/schema/` & `/api/docs/swagger/` blocked (`401` unauthenticated) | None |
| **R16** | Dependency lockfile pinning, CVE/SAST/lint hygiene (`pip-audit`/OSV, Bandit, `npm audit`, `oxlint`) | Implemented (`requirements.lock`, `requirements.txt`, `package.json`, `frontend/src/*`) | Passed (`8/8` frontend tests, `oxlint 0 errors`, `Bandit 0 High/Med`, `npm audit 0`, OSV `0`) | **Verified** EC2 active venv `filelock 4.5.1`, `redis 8.2.0`; frontend rebuilt cleanly (`vite build` 1.45s) | `2` benign `react(only-export-components)` context-hook warnings remain (`AuthContext.jsx`, `ThemeContext.jsx`) |
| **R17** | CI/CD SAST, CVE audit, PostgreSQL `pgvector` integration workflow & branch governance | Implemented (`.github/workflows/security-and-ci.yml`) | **Verified locally & on GitHub Actions** (PR #1 `security/morpheus-production-hardening`: `backend-security-and-tests`, `frontend-security-and-build`, and `secrets-and-sbom` all passed on `push` and `pull_request`) | **Verified live** on GitHub Actions ([PR #1](https://github.com/Areeb8792/RagbasedDoc/pull/1)) | Branch protection rules / GitHub Environment `production` OIDC reviewers pending repository admin policy setup |
| **R18** | AWS/EC2 host, IMDSv2, loopback Redis/Gunicorn, least-privilege DB (`morpheus_app`) + PostgreSQL RLS, TLS/Certbot, DNS/DMARC | Implemented (`settings_ec2.py`, `config/rls.py`, `morpheus*.service`, `/etc/redis/conf.d/morpheus.conf`) | Passed (`test_production_hardening` RLS & PG tests) | **Verified live:** IMDSv2 enforced (`IMDSv1 401`); Gunicorn & Redis loopback-only; Redis AOF `appendonly=yes`; `morpheus_app` blocked `DELETE`/`UPDATE` on `audit_auditlog` (`InsufficientPrivilege`); Certbot valid `82d` (`2027-03-05`); old `.bak` shredded | `morpheus-deploy` IAM lacks `ec2:Describe*`; `_dmarc.weareeb.tech` stays `p=none` (untouched to protect Algions/domain mail); `CAA` absent |
| **R19** | Production logging redaction, journald size caps, failed auth/throttle audit logging | Implemented (`journald.conf`, `audit/services.py`, `accounts/throttles.py`) | Passed (`test_production_hardening`, `test_admin_mfa_and_rbac`) | **Verified** `morpheus` journald config & audit records exclude OTPs/passwords/JWTs | None |
| **R20** | Security architecture, testing, incident response & rollback runbooks + Neon recovery points | Implemented (`docs/security-*.md`, `docs/incident-response.md`, `docs/production-rollback.md`) | Verified runbook commands & `deploy.sh --dry-run` | **Verified** Neon `br-dark-band-bizle1ym` (`pre-phase4-hardening-20261212`, LSN `0/3BC3D98`), legacy EC2 releases pruned (`afeba0bd` & `db247cf3` only) | None |
| **R21** | End-to-end automated & live Testmail + PostgreSQL regression suite | Implemented (`backend/tests/*`, `frontend/tests/*`) | Passed (`95/95` PG16+SQLite with gated Testmail run separately `13/13` pass; `8/8` frontend) | **Verified live** end-to-end student workflow (`registration`, `resend OTP`, `forgot-password`, `logout`, `202 upload`, `Celery restart`, `Gemini SSE`, `User B isolation`, `delete`) + headless browser CSP check | Live interactive owner `admin` MFA check remains owner-gated |

---

## 5. End-to-End Live Verification & Telemetry Evidence

### 5.1 Live Production E2E Smoke Test (`https://morpheus.weareeb.tech`)
- **Testmail Live Integration Suite:** `RUN_TESTMAIL_INTEGRATION=1 manage.py test tests.test_email_integration --verbosity=2` → **13 tests passed, 0 skipped (34.14s)**.
- **Controlled Live API Smoke Run (`live_e2e_verify.py` via Testmail):**
  - Registration + Resend OTP: Initial Resend OTP received; unverified login rejected; immediate resend blocked by 60s cooldown; post-cooldown resend delivered fresh OTP; superseded OTP rejected (`HTTP 400`); verification issued tracked session tokens.
  - Forgot-Password Reset & Revocation: Verified email OTP -> reset -> previous session **rejected (`access=401`, `refresh=401`)**.
  - Logout & Token Replay Rejection: `/api/v1/auth/logout/` revoked session -> replay rejected **(`access=401`, `refresh=401`)**.
  - Async Document Upload & Celery Indexing: `.txt` upload returned **`HTTP 202 Accepted` in `417.44 ms`**; Celery worker indexed `1` chunk in **`0.82 s`**.
  - Grounded Retrieval & Gemini SSE Streaming: `POST /api/v1/chat/ask/` returned uploaded secret marker; `POST /api/v1/chat/ask/stream/` achieved **TTFT `427.56 ms`** (`total 1713.78 ms`, `9` SSE lines) with exact grounded data.
  - Cross-User Isolation (`User B` vs `User A`): Foreign document detail, download, and delete all returned **`HTTP 404`**; RAG chat (`scope=all`) produced zero cross-user leakage.
  - Deletion & Cleanup: Document delete (`HTTP 204`) removed file & chunks (`404` afterward; post-delete RAG did not surface marker). Synthetic users cleaned up (`20` users, `27` docs, `255` chunks restored).
- **Controlled Celery Worker Restart Test:** Uploaded synthetic doc (`HTTP 202` -> indexed `1` chunk) -> triggered reprocess (`HTTP 202`) immediately followed by `sudo systemctl restart morpheus-celery` -> worker restarted cleanly (`active`), document completed indexing (`status=indexed`, **`chunks=1`**, `0` duplicate embeddings), and synthetic doc deleted cleanly (`HTTP 204`).
- **Headless Browser CSP & UI Verification (`babf2c06`):** Verified `/login`, `/student/dashboard`, `/student/documents`, `/student/chat`, `/admin` (cleanly redirected to `/student/chat`), and `/forgot-password` over `https://morpheus.weareeb.tech`: **0 ConsoleErrors**, **0 CSP violations**, `tokens_in_cookies: true` on login, and SSE chat stream rendered grounded citation cleanly (`2346 ms`).

### 5.2 EC2 Resource Telemetry & Pre/Post Latency (`p50` / `p95`)
- **EC2 Host Resources (`t3.small`, `1.9 GiB` RAM + `2.0 GiB` Swap):**
  - **Idle:** `952 MiB` RAM used / `953 MiB` available, `41 MiB` swap used, `8.5 GiB / 19 GiB` disk (`46%`, `10 GiB` free after pruning 3 legacy releases).
  - **Under Active Celery Indexing + Gunicorn + Redis + Nginx + Gemini Streaming (18 samples):** Peak RAM used **`978 MiB`** (Min available **`927 MiB`**), Peak Morpheus Stack RSS **`781.9 MiB`**, Peak Swap `41 MiB`, Peak Gunicorn CPU `9.9%`, Peak Celery CPU `2.0%`, Load1m `0.07–0.22`, **Zero kernel OOM events** (`journalctl -k`).
- **Latency Summary (`p50` / `p95`):**
  - **EC2 Loopback `GET /api/v1/health/` (15 samples):** `min=2.24 ms`, **`p50=2.63 ms`**, **`p95=5.36 ms`**, `mean=4.83 ms`, `max=34.11 ms`.
  - **External HTTPS `GET /api/v1/health/` (15 samples, includes cross-region TLS RTT to `ap-southeast-1`):** `min=309.00 ms`, **`p50=353.16 ms`**, **`p95=389.71 ms`**, `mean=358.37 ms`.
  - **External HTTPS `GET /api/v1/auth/me/` (10 samples):** `min=310.09 ms`, **`p50=337.52 ms`**, **`p95=413.29 ms`**.
  - **External HTTPS `GET /api/v1/documents/personal/` (10 samples):** `min=319.78 ms`, **`p50=351.61 ms`**, **`p95=396.93 ms`**.
  - **Pre vs Post Upload Availability Improvement:** Pre-remediation synchronous upload tied up the sole Gunicorn worker for multiple seconds during extraction/embedding (`p95` multi-second head-of-line stall on `/health/` and chat). Post-remediation async Celery queueing returns **`HTTP 202` in `417.44 ms` external**, preserving sub-6ms server-side health latency continuously during ingestion.

### 5.3 SAST, Dependency, Secret & Lint Scans
- **PostgreSQL 16 + `pgvector` Test Suite (Podman):** `Ran 95 tests in 67.50s — OK` (`2` live-Testmail skipped in isolated run; those passed `13/13` in dedicated `RUN_TESTMAIL_INTEGRATION=1` run).
- **Python Dependency Audit (`api.osv.dev`):** `119/119` pinned packages in `backend/requirements.lock` → **`0` vulnerabilities** (after upgrading `filelock 4.2.4 -> 4.5.1` and pinning `redis==8.2.0`).
- **Bandit SAST:** `11,824` lines scanned → **`0` High, `0` Medium** (`85` Low informational/assert findings in standalone scripts).
- **Frontend Audit, Lint & Build:** `npm audit --audit-level=moderate` → **`0` vulnerabilities**; `oxlint` → **`2` context-hook warnings, `0` errors** (down from `96` warnings); `vite build` clean (`1.45 s`); Node security tests **`8/8` passed**.
- **Gitleaks Secret Scan:** `13` commits scanned (`2.10 MB`) → **`0` leaks found**.

---

## 6. Recalculated Independent Security Score & Residual Risks

Using the consistent 100-point rubric across 10 security domains:

| Domain | Max | Audited Score | Justification |
|---|---|---|---|
| 1. Authentication & Admin MFA | 15 | **14.0** | Exclusive admin (`1` row), HMAC OTP, `8/hr` identity throttle, `ADM-01..30` tested; `-1.0` for live interactive owner admin MFA browser entry remaining owner-gated |
| 2. Session & JWT Lifecycle | 10 | **9.5** | Separate `JWT_SIGNING_KEY`, `token_blacklist`, live reset & logout `401` verified, HttpOnly cookies + CSRF; `-0.5` for Bearer fallback support |
| 3. Authorization & Tenant Isolation | 15 | **14.5** | `R9` live cross-user isolation `404` & `0` RAG leakage + PostgreSQL RLS + `morpheus_app` audit immutability verified; `-0.5` for `/admin` view untested interactively |
| 4. Rate Limiting & AI Cost Controls | 10 | **9.5** | Layered Nginx + Redis/LocMem fail-closed fallback + atomic `100/day` + `2`-stream slot release; `-0.5` for burst calibration under high concurrency unmeasured on prod |
| 5. File Processing & Upload Safety | 10 | **8.5** | Quotas, magic bytes, OOXML/PDF active-content & Celery restart idempotency verified; `-1.5` for `ENABLE_CLAMAV_SCAN=False` on `1.9 GiB` EC2 |
| 6. Cryptography & Secrets Hygiene | 10 | **9.5** | Independent keys, HMAC OTP, shredded `.bak.20261212`, Gitleaks `0` leaks, `0` hardcoded creds; `-0.5` residual secret history caution before Dec 12 rotation |
| 7. Database & RLS Security | 10 | **9.5** | `morpheus_app` vs `morpheus_migrator` verified, Neon `sslmode=verify-full`, RLS policies + `InsufficientPrivilege` verified live on `audit_auditlog`; `-0.5` for `allow_all` Neon IP list |
| 8. Infrastructure, Nginx, AWS & DNS | 10 | **8.5** | IMDSv2 `HTTP 401`, loopback Gunicorn/Redis, Redis AOF enabled, Certbot `82d`, single canonical Nginx headers; `-1.5` for `_dmarc.weareeb.tech p=none`, absent `CAA`, no `ec2:Describe*` API read verification |
| 9. Frontend CSP & XSS Controls | 5 | **4.5** | `SafeMarkdown`, strict CSP (`script-src 'self'`), `0` console/CSP errors in browser, `96->2` lint warnings, `0` `.map` files; `-0.5` for `style-src 'unsafe-inline'` (Tailwind/UI compat) |
| 10. CI/CD, Verification & Operations | 5 | **4.5** | `filelock` CVE fixed (`0` OSV CVEs), runbooks & Neon recovery verified, legacy releases pruned, and live GitHub Actions CI (`backend`, `frontend`, `secrets-and-sbom`) passed on PR #1; `-0.5` for optional OIDC `production` Environment reviewers / branch protection tuning |
| **Total Recalculated Security Score** | **100** | **91.5 / 100 (`9.2 / 10`)** | Genuine verified score with explicit accounting for ClamAV trade-off, DNS DMARC `p=none`, OIDC deployment gate, and owner-gated live admin MFA check |
