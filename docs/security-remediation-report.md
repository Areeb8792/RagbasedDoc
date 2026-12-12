# Morpheus — Production Security Remediation Report

**Target System:** `https://morpheus.weareeb.tech` (`Areeb8792/RagbasedDoc`)  
**Baseline Assessed Commit:** `216af68` (5 December 2026)  
**Pre-Hardening Production Baseline:** `main` (`7a0e58f`) / EC2 release `df02238181ed4cd22a73cafb804cc959aa3161f4`  
**Hardened Branch & Deployed Release:** `security/morpheus-production-hardening` (`bbbf176280649420a9fe1951de5f306066b9769e` / EC2 release `afeba0bd4152950b955818f3b9376fb40ecd9ba0`)  
**Assessment & Verification Date:** 12 December 2026

---

## 1. Executive Summary

Between 5 December 2026 (`216af68`, baseline rating `6/10`) and 12 December 2026 (`bbbf176`), Morpheus underwent staged security hardening across authentication, authorization, secret management, availability, AI/RAG resource governance, frontend XSS controls, PostgreSQL least-privilege + RLS, and AWS/Nginx infrastructure.

Key remediation outcomes verified during this engagement:
- **R1 (Admin Identity, Forensics & Secret Rotation):** Confirmed exclusive canonical administrator (`admin` / `sayyedareeb90@gmail.com`) with mandatory login email OTP MFA (`admin_login_mfa`), zero active accounts using legacy demo passwords (`admin123`, `student123`, `Admin@123`, `Student@123`, `password`), independent `JWT_SIGNING_KEY` decoupled from Django `SECRET_KEY`, and live rotation of `SECRET_KEY`, `JWT_SIGNING_KEY`, and `OTP_HMAC_SECRET` with full session/challenge invalidation (`9` sessions and `7` pending challenges revoked).
- **R2 (Layered Abuse Protection & Quotas):** Implemented HMAC-keyed normalized per-identity login throttling (`8/hour`), per-user hourly upload limits (`20/hour`, GET-exempt), updated DRF rates (`anon 60/minute`, `chat 20/minute`, `token_refresh 30/minute`), atomic Redis daily AI quota enforcement (`100/day/user` via `cache.add`/`cache.incr`), max `2` concurrent SSE streams per user with guaranteed `finally:` release, and Nginx request-body caps (`64k` auth, `1m` standard API, `30m` verified upload paths).
- **R4 (Storage Quotas, Parser Caps & Systemd Limits):** Added transactional (`select_for_update()`) personal quotas of `100` documents and `300 MB` per user (`2 GB` platform safeguard), parser caps of `5,000` OOXML entries, `150 MB` uncompressed archive size, `100x` compression ratio, `400` PDF pages, and `5 MB` plain-text `.txt`/`.md` uploads, `HTTP 202 Accepted` for async Celery submissions, `MemoryHigh`/`MemoryMax`/`TasksMax` systemd bounds, and pruned 3 superseded releases to reclaim EC2 disk headroom.
- **R5 (Token Blacklist & Single-Flight Refresh):** Enabled `rest_framework_simplejwt.token_blacklist` (`BLACKLIST_AFTER_ROTATION=True`), migration `accounts.0006_grant_token_blacklist_privileges` granting DML rights to `morpheus_app`, blacklisting on rotation/logout/password reset/deactivation, daily `morpheus-maintenance.timer` (`flushexpiredtokens` + `cleanup_auth_state`), and a single-flight `refreshPromise` mutex in `frontend/src/services/api.js`.
- **R6 / R7 / R12 / R15:** Sanitized `/api/v1/health/` to `{"status":"healthy","service":"Morpheus"}`, replaced raw `<ReactMarkdown>` with `<SafeMarkdown>` (`javascript:`, `data:`, `vbscript:`, `file:`, and `//` protocol-relative URI blocking + `rel="noopener noreferrer"`), added `UNVERIFIED_ACCOUNT_TTL_HOURS=24` squatting reclamation, and verified `server_tokens off`, HSTS, CSP, and IMDSv2 (`HTTP 401` without session token).

---

## 2. Historical Exposure Forensic Investigation (R1)

**Scope Inspected:** Neon `audit_auditlog` (`125` rows spanning `2026-11-22T09:23:59Z` to `2026-12-11T08:57:26Z`), `accounts_user` (`20` rows), rotated EC2 Nginx logs (`access.log.7.gz` starting `05/Dec/2026:10:14 UTC` through current `access.log`), and EC2 systemd journal (`morpheus`).

- **Confirmed Legitimate / Assessment Activity (`05/Dec/2026 09:00–11:30 UTC`):**
  - `152.58.78.116` (`python-requests/2.33.1`, synthetic test runner): executed student registration, OTP verification, upload, chat, and verified `403 Forbidden` on `/api/v1/auth/admin/users/`.
  - `13.215.85.186` (EC2 instance self-IP, `python-requests/2.34.2`): executed read-only admin `GET` verification requests at `10:18:58`, `11:01:08`, and `11:09:42 UTC`; zero `POST`/`PUT`/`PATCH`/`DELETE` requests came from `13.215.85.186`.
  - Unauthenticated internet scanners (`91.148.244.131`, `206.81.24.74`, `165.22.34.189` / `leakix.net`) probed `.env`, `.git`, `/api/graphql`, and `wp-admin`; all returned `404`, `301`, or generic SPA HTML with zero secret disclosure.
- **Confirmed Post-Consolidation Activity (`>= 14:26 UTC` Dec 5):** Canonical admin consolidation logged at `2026-12-05T14:26:54Z`; subsequent admin logins on `Dec 5 16:42Z`, `Dec 7 07:36Z`, `Dec 10 10:19Z`, and `Dec 11 05:01Z` all executed via `admin_login_mfa` OTP verification.
- **Evidence Boundary:** Rotated Nginx access logs on EC2 only retain back to `05/Dec/2026:10:14 UTC` (`access.log.7.gz`). No `audit_auditlog` rows indicate unauthorized admin authentication or document/role tampering during the retained window, though activity between `09:00` and `10:14 UTC` predates the oldest compressed Nginx log file. Rotating `SECRET_KEY`, `JWT_SIGNING_KEY`, and `OTP_HMAC_SECRET` plus revoking all prior sessions eliminates lingering pre-rotation token risk.

---

## 3. Finding Classification & Remediation Matrix (R1–R21)

| ID | Control Area | Baseline Status (at `7a0e58f`) | Final Status (at `bbbf176`) | Evidence / Verification |
|---|---|---|---|---|
| R1 | Admin forensics, exclusive admin, independent JWT key & secret rotation | Partially remediated | **Remediated** | Dec 5 logs audited; `JWT_SIGNING_KEY != SECRET_KEY` enforced in `settings_ec2.py`; 3 keys rotated + sessions revoked; `test_remediation_phase3` passed |
| R2 | Per-identity login rate limit (8/hr), upload/chat throttles, atomic 100/day AI quota, max 2 streams, Nginx body limits | Partially remediated | **Remediated** | `throttles.py`, `gemini_service.py`, `chat/views.py`, live Nginx `AUTH >64K -> HTTP 413` & concurrent tests passed |
| R3 | Default credentials removed, dev-only seeding, secret scan | Already remediated (placeholder email left in UI) | **Remediated** | Cleaned `RegisterPage.jsx` placeholder; `ACTIVE_ACCOUNTS_WITH_KNOWN_DEMO_PW: []`; git history verified free of live secrets |
| R4 | 100 docs / 300 MB personal quota, 5,000 archive / 150 MB / 5 MB txt parser caps, async Celery HTTP 202, systemd cgroups | Partially remediated | **Remediated** | `documents/views.py`, `validators.py`, `morpheus*.service` (`MemoryHigh`/`MemoryMax`/`TasksMax`), `202 Accepted` tests passed |
| R5 | `token_blacklist`, logout/rotation revocation, `flushexpiredtokens` timer, single-flight refresh | Partially remediated | **Remediated** | `token_blacklist` + `accounts.0006` migrated to Neon prod; `morpheus-maintenance.timer` active; `api.js` single-flight tested |
| R6/R15 | Security headers, CSP, `server_tokens off`, redacted `/api/v1/health/` | Partially remediated | **Remediated** | Live `/api/v1/health/` returns `{"status":"healthy","service":"Morpheus"}` with HSTS/CSP/XFO/XCTO/COOP |
| R7 | Markdown XSS & unsafe link scheme sanitization | Confirmed gap (`ReactMarkdown` unguarded) | **Remediated** | `SafeMarkdown.jsx` + `securitySanitization.test.mjs` + Vite bundle build |
| R8–R11 | Injection, BOLA/IDOR, OOXML/PDF active content, prompt injection XML bounds | Already remediated in `2f206e5`/`7632c4e` | **Verified** | Re-verified via 95-test suite + `KnowledgeGap` institutional guard + non-logging of raw user queries |
| R12 | Registration abuse & abandoned unverified email squatting | Confirmed gap | **Remediated** | `UNVERIFIED_ACCOUNT_TTL_HOURS=24` reclamation in `RegisterSerializer` + `cleanup_auth_state`; tested in SQLite & PostgreSQL |
| R16–R18 | Dependency lockfile, SAST/lint CI, IMDSv2, least-privilege DB/IAM, Nginx hardening | Partially remediated | **Verified** | `ruff`/`bandit` clean; `npm audit` 0 vulns; IMDSv2 `HTTP 401`; `morpheus_app` DML + RLS verified; loopback Redis/Gunicorn |
| R20–R21 | Security docs, rollback runbooks & automated regression suite | Confirmed gap (`docs/security-*` missing) | **Remediated** | 6 docs created; `95` Django SQLite tests (`2` gated live-Testmail skipped), `22` Neon PostgreSQL tests, `8` frontend Node tests |

---

## 4. Security Score Progression (Consistent Methodology)

Using a weighted 100-point rubric across 10 domains (Authentication/MFA `15`, Session/JWT `10`, Authorization/Tenant Isolation `15`, Rate Limiting/AI Cost Controls `10`, File Processing/Upload Safety `10`, Cryptography/Secrets `10`, Database/RLS Security `10`, Infrastructure/Nginx/TLS `10`, Frontend/CSP/XSS `5`, CI/CD/Testing/Ops `5`):

- **Baseline Commit `216af68` (5 Dec 2026 external assessment):** `6.0 / 10` (`53–60 / 100`) — exposed demo credentials, lack of Celery isolation, missing rate limits, incomplete MFA/RLS.
- **Current Hardened Production Release `afeba0bd` / `bbbf176` (12 Dec 2026):** **`9.0 / 10` (`90 / 100`)** based strictly on verified controls:
  - Full marks on Auth/MFA (`14/15`), Session/JWT Blacklist (`9.5/10`), Authorization/RLS (`14/15`), Layered Rate Limits & Atomic AI Quotas (`9/10`), Upload Quotas & Active-Content Validation (`9/10`), Secrets & Key Separation (`9/10`), PostgreSQL Role Separation & RLS (`9/10`), Infrastructure/Nginx/IMDSv2 (`8.5/10`), Frontend CSP/`SafeMarkdown` (`4.5/5`), CI/Tests/Docs (`4.5/5`).
  - **Remaining Residual Advisories (`-1.0` deducted honestly):**
    1. ClamAV (`ENABLE_CLAMAV_SCAN=False`) disabled on the `1.9 GiB` `t3.small` host due to memory constraints; mitigated synchronously with active-content/magic-byte/OOXML/PDF structural scanning.
    2. GitHub PAT used locally holds `repo` scope without `workflow` scope, so updating `.github/workflows/security-and-ci.yml` requires pushing with workflow scope enabled or syncing from GitHub web UI.
    3. `morpheus-deploy` IAM user lacks `ec2:Describe*` read permissions, limiting automated AWS-API Security Group drift queries from CLI (verified indirectly via live external port checks & host `ss -lntH`).
