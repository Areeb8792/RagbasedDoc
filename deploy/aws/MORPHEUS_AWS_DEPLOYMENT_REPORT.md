# Morpheus AWS deployment report

## Management Wrapper, Embedding Cache Fix & Final Verification, 5 December 2026

- **Root Cause of `PermissionError` During `manage.py changepassword admin`**:
  1. `RagConfig.ready()` in `backend/rag/apps.py` only skipped a small allowlist of commands, so `manage.py changepassword` spawned a background thread to initialize `sentence-transformers/all-MiniLM-L6-v2`.
  2. The manual command ran from `/home/ubuntu` without `/etc/morpheus/runtime.env` (`HF_HOME=/var/lib/morpheus/models`, `HF_HUB_OFFLINE=1`). `huggingface_hub` fell back to `/var/lib/morpheus/.cache/huggingface` (which lacked the cached model) and `sentence-transformers` attempted relative access to `sentence-transformers/all-MiniLM-L6-v2/modules.json` under `/home/ubuntu` (`0750 ubuntu:ubuntu`), causing `PermissionError` for user `morpheus`.
  3. Neon confirmed `admin.updated_at` remained `2026-11-22 09:23:32.678644+00:00` (`last_login=None`), so the previous `changepassword` attempt did not complete.
- **Permanent Fixes Applied**:
  - Updated `backend/rag/apps.py` (`RagConfig.ready()`) so eager warm-up runs only in server processes (`gunicorn` or `manage.py runserver`), never during administrative `manage.py` commands or tests. (Explicit calls to `embedding_service` continue to lazy-load on demand.)
  - Updated `/home/areeb/morpheus-aws/runtime.env` to include `HOME=/var/lib/morpheus`, `HF_HOME=/var/lib/morpheus/models`, and `HF_HUB_OFFLINE=1`.
  - Updated `/home/areeb/morpheus-aws/wsgi_ec2.py` to prefer `get_embedding_dimension()` (eliminating the `FutureWarning` on worker boot).
  - Removed the stray partial `/var/lib/morpheus/.cache/huggingface` directory and confirmed `morpheus:morpheus` ownership on `/var/lib/morpheus/models` and `/var/lib/morpheus/media`.
  - Installed reusable wrapper `/usr/local/sbin/morpheus-manage` (`0755 root:root`, mirrored at `/home/areeb/morpheus-aws/morpheus-manage`) that loads `/etc/morpheus/runtime.env`, sets `cd /opt/morpheus/current/backend`, and executes `manage.py` as `morpheus`.
  - Built, staged, and activated release `055bd76481b53b412fe014cff2fb576e250d1cb7` (`/opt/morpheus/current -> /opt/morpheus/releases/055bd76481b53b412fe014cff2fb576e250d1cb7`), and removed the superseded `e3a117e218ced3da7a4249d30c1690e52e8f671a` release.
- **Post-Fix Verification Results**:
  - `morpheus-manage check`, `morpheus-manage migrate --check`, and `morpheus-manage changepassword admin` startup verified cleanly with zero `PermissionError` and zero unnecessary model loading.
  - `morpheus.service` (`487.1M` memory), `nginx.service` (`nginx -t` ok), and `certbot.timer` are all `enabled` and `active`; `wsgi_ec2` warmed `all-MiniLM-L6-v2` offline cleanly.
  - Live HTTPS E2E (`https://morpheus.weareeb.tech`) passed: HTTP→HTTPS `301`, frontend `200`, `/api/v1/health/` `healthy`, registration + real Resend OTP email delivery (`01a245dd-4096-7d03-bafe-69c9d479cf63`) + OTP verification, login, student `403` admin guard, all 7 admin dashboard/analytics/audit/FAQ/documents endpoints (`200` with `admin` JWT), document upload & indexing, dense pgvector + sparse + RRF hybrid RAG (`dense: 68.91ms` / `73.74ms`, zero fallback/degradation), Gemini responses (`gemini-3.1-flash-lite`), and conversation persistence. Synthetic test records were removed (`users=9`, `docs=19`, `chunks=226`, `convs=25`, `15` media files).
  - Host resources: `1.9Gi` RAM (`973Mi` available after closing abandoned `PID 12739`), `2.0Gi` swap (`2.7Mi` used), `13G` disk free (`34%` used on `/`), load average `0.01, 0.08, 0.10`.
- **Administrator Password Reset & Post-Reset Verification (Completed)**:
  - Terminated abandoned earlier `changepassword` process (`PID 12737`–`12739`) safely.
  - Completed private interactive administrator password reset for `admin` (`admin@college.edu`) via `sudo morpheus-manage changepassword admin` (`updated_at: 2026-12-05 11:09:18.026395+00:00`).
  - Verified `admin` account (`role=admin`, `is_staff=True`, `is_superuser=True`, `is_active=True`, `is_email_verified=True`, `has_usable_password=True`) and `200 OK` across `/api/v1/auth/me/`, `/api/v1/auth/admin/users/`, `/api/v1/admin/analytics/overview/`, `/api/v1/admin/analytics/questions/`, `/api/v1/admin/analytics/knowledge-gaps/`, `/api/v1/admin/audit-logs/`, `/api/v1/faqs/admin/`, and `/api/v1/documents/`.
  - Re-verified live HTTPS stack (`https://morpheus.weareeb.tech`), Neon `pgvector` `0.8.7`, Resend OTP delivery (`01a245e5-57ce-73dc-97a4-87df56f32cc5`), dense + sparse + RRF RAG (`dense: 47.76ms` / `54.94ms`, zero fallback), Gemini (`gemini-3.1-flash-lite`), conversation persistence, and cleanup (`users=9`, `docs=19`, `chunks=226`, `convs=25`, `15` media files).
- **Maintainability, Git Hygiene & Operations Documentation**:
  - Created reusable deployment & rollback wrapper `deploy.sh` (mirrored in `deploy/aws/deploy.sh` and `/home/areeb/morpheus-aws/deploy.sh`) supporting `--dry-run`, standard deploy, `--migrate`, `--status`, and `--rollback [REV]`, reusing `stage-release.sh`, `stage-on-host.sh`, and `activate-release.sh` with automatic rollback if public HTTPS health checks fail.
  - Configured AWS Systems Manager Session Manager end-to-end without Terraform/Ansible or permanent IAM access keys:
    - Attached dedicated EC2 IAM role `morpheus-prod-ec2-ssm-role` (`AmazonSSMManagedInstanceCore`, instance profile `morpheus-prod-ec2-ssm-profile`) to `i-03790b9801357020b`, restarted `snap.amazon-ssm-agent`, and confirmed `PingStatus: Online` (`AgentVersion: 3.3.4793.0`).
    - Attached least-privilege policy `MorpheusWorkstationSSMPolicy` (scoped to `i-03790b9801357020b` + SSM session documents) to IAM user `morpheus-deploy` and authenticated cleanly via `aws login --remote --region ap-southeast-1` (temporary OAuth credentials; root CLI session logged out and cleared).
    - Installed `aws-cli/2.43.3` and `session-manager-plugin 1.2.896.0` locally in `~/.local/bin`, added `MORPHEUS_TRANSPORT=auto|ssh|ssm` to `deploy.sh` and `stage-release.sh`, configured `Host morpheus-ssm` in `~/.ssh/config` (`0600`), and verified `aws ssm start-session`, `ssh morpheus-ssm`, `scp` roundtrip over SSM, `MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --status`, and `MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --dry-run`.
    - Added `ensure_compatible_node_in_path` inside `stage-release.sh` (mirrored to `/home/areeb/morpheus-aws/stage-release.sh`) so Morpheus frontend builds automatically select Node `>=20.19.0` / `>=22.0.0` (e.g., `~/.nvm/versions/node/v20.20.2/bin`) when an older binary (such as `~/.local/bin/node` `v20.18.0`) precedes it in `PATH`, without modifying global binaries or affecting other projects.
    - Removed both public inbound TCP port `22` rules from security group `sg-01fc3110c590a5bad` while preserving HTTP (`80`), HTTPS (`443`), and internal `ssh.service` on EC2 for SSM SSH tunneling. Verified direct public SSH (`13.215.85.186:22`) timed out (`exit 255`), while `morpheus-deploy` SSM checks (`aws ssm start-session`, `ssh morpheus-ssm`, `scp` roundtrip, `MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --status`, `MORPHEUS_TRANSPORT=ssm ./deploy/aws/deploy.sh --dry-run` under constrained `PATH="$HOME/.local/bin:/usr/bin:/bin"`) and public HTTPS (`https://morpheus.weareeb.tech/`) all passed.
  - Tracked non-secret deployment configurations under `deploy/aws/` in Git while keeping `.env`, `backend/.env`, `application.env*`, `backups/`, `releases/`, `*.pem`, `*.sqlite3`, `*.dump`, `.neon`, and `backend/media/` excluded via `.gitignore`.
  - Updated `README.md` with the final production architecture, update workflow, Neon PostgreSQL + media backup/restore procedures, `morpheus-manage` administration, log inspection, SSL renewal, SSM setup, and troubleshooting.
  - **GitHub Sync Completed**: Installed `gh` CLI (`v2.106.1`), authenticated `Areeb8792`, configured Git credential helper (`gh auth setup-git`), audited outgoing commits for secrets/private data, and pushed `main` cleanly (no force-push) to `https://github.com/Areeb8792/RagbasedDoc.git`.

## Production Go-Live & Verification, 5 December 2026

- **Live Production URL**: https://morpheus.weareeb.tech
- **Active Release**: `e3a117e218ced3da7a4249d30c1690e52e8f671a` (`/opt/morpheus/current -> /opt/morpheus/releases/e3a117e218ced3da7a4249d30c1690e52e8f671a`; superseded unactivated release `c59e8975df41a872dd855162d28595e7c1e7d67b` removed).
- **DNS & HTTPS**:
  - `morpheus.weareeb.tech` A record resolves to `13.215.85.186` (`1.1.1.1`, `8.8.8.8`, `ns1.dns.host`).
  - Let's Encrypt certificate issued for `morpheus.weareeb.tech` (`notBefore: Dec 5 09:15:53 2026 GMT`, `notAfter: Mar 5 09:15:52 2027 GMT`).
  - HTTP-to-HTTPS `301` redirect active (`http://morpheus.weareeb.tech/` → `https://morpheus.weareeb.tech/`).
  - Automatic renewal verified: `certbot.timer` enabled & active, deploy hook `/etc/letsencrypt/renewal-hooks/deploy/50-morpheus-nginx` installed, `certbot renew --cert-name morpheus.weareeb.tech --dry-run --no-random-sleep-on-renew` succeeded.
- **Configuration & Services**:
  - `/etc/morpheus/application.env` (`0640 root:morpheus`) updated with `EMAIL_PROVIDER=resend`, `RESEND_API_KEY` (`re_...`), and `DEFAULT_FROM_EMAIL="Morpheus <noreply@mail.morpheus.weareeb.tech>"` (DKIM TXT verified in DNS).
  - `manage.py check --deploy`, `preflight.py`, and `manage.py migrate --check` passed.
  - `morpheus.service` (Gunicorn 1 sync worker, `wsgi_ec2:application` warming `sentence-transformers/all-MiniLM-L6-v2` offline), `nginx.service`, and `certbot.timer` are all `enabled` and `active`.
- **End-to-End Live Verification (over HTTPS)**:
  - **Browser check**: `https://morpheus.weareeb.tech/`, `/login`, and `/register` rendered cleanly (`200 OK`, zero console/page errors, zero failed network requests); `http://morpheus.weareeb.tech` redirected to `https://morpheus.weareeb.tech/`.
  - **Health endpoint**: `GET https://morpheus.weareeb.tech/api/v1/health/` returned `{"status":"healthy","service":"G38 AI College Assistant","version":"1.0.0","ai_model":"gemini-3.1-flash-lite","embedding_model":"sentence-transformers/all-MiniLM-L6-v2"}`.
  - **Registration & Resend Email OTP**: Registered disposable Testmail account (`ptylw.*@inbox.testmail.app`), confirmed `email_sent: true`, received the live OTP email from `"Morpheus" <noreply@mail.morpheus.weareeb.tech>`, verified OTP via `/api/v1/auth/verify-email/` (`200`), and logged in via `/api/v1/auth/login/` (`200`) + `/api/v1/auth/me/` (`200`, `is_email_verified: true`).
  - **RBAC & Admin Authorization**: Student token rejected (`403`) on `/api/v1/auth/admin/users/`; `admin` JWT returned `200` on `/api/v1/auth/admin/users/` and `/api/v1/admin/analytics/overview/`.
  - **Documents, Embeddings, RAG & Gemini**: Listed existing institutional documents (`200`), downloaded stored media file (`2084` bytes), uploaded & indexed a personal `.txt` document (`status=indexed`, `chunks=1`), queried `/api/v1/chat/ask/` against both the uploaded document and existing institutional attendance policy (`75%` requirement grounded with citations), and verified conversation persistence via `/api/v1/chat/conversations/<id>/` (`2` messages stored). Cleaned up synthetic test records afterward (`users=9`, `docs=19`, `chunks=226`, `convs=25`, `15` media files in `/var/lib/morpheus/media`).
  - **Restart Recovery & Resource Usage**: `sudo systemctl restart morpheus` recovered healthy in ~8s. Post-restart `morpheus.service` memory: `408.8M`; host RAM: `1.9Gi` total / `849Mi` used / `1.0Gi` available; swap: `2.0Gi` (`16Ki` used); disk `/`: `6.2G` used / `13G` available (`34%`).
- **Remaining Manual Step**:
  - Set your chosen production password for `admin` interactively via SSH:
    `sudo -u morpheus env DJANGO_SETTINGS_MODULE=settings_ec2 DEBUG=False MEDIA_ROOT=/var/lib/morpheus/media /opt/morpheus/current/venv/bin/python /opt/morpheus/current/backend/manage.py changepassword admin`
- **Operations Quick Reference**:
  - Service status & logs: `sudo systemctl status morpheus nginx certbot.timer` / `sudo journalctl --namespace=morpheus -u morpheus -n 100`
  - Restart backend: `sudo systemctl restart morpheus`
  - Cert renewal test: `sudo certbot renew --cert-name morpheus.weareeb.tech --dry-run --no-random-sleep-on-renew`

## Neon PostgreSQL, Data Migration & EC2 Staging Checkpoint, 4 December 2026

- **Neon PostgreSQL (`morpheus` / `rapid-shape-54311607`, branch `production`, PostgreSQL 18.7, AWS `ap-southeast-1`)**:
  - Linked via Neon CLI (`neon init`, `neon.ts` policy with PostgreSQL only, `auth: false`).
  - Pooled `DATABASE_URL` (`ep-patient-dust-bimi8rqg-pooler.c-5.ap-southeast-1.aws.neon.tech/neondb?channel_binding=require&sslmode=require`), `DATABASE_URL_UNPOOLED`, and `CONN_MAX_AGE=600` configured in `/home/areeb/morpheus-aws/application.env` (`0600`) and `/etc/morpheus/application.env` (`0640 root:morpheus`).
  - Verified encrypted client TLS (`pgconn.ssl_in_use=True`, `sslmode=verify-full`, `sslrootcert=/etc/ssl/certs/ca-certificates.crt`, `channel_binding=require`) from EC2.
- **Secrets & Credential Hardening**:
  - Generated fresh cryptographically secure production `SECRET_KEY` and `OTP_HMAC_SECRET` in `application.env` (mode `0600`).
  - Backed up local SQLite database to `/home/areeb/morpheus-aws/backups/db.sqlite3.pre-neon.bak` (`0600`).
  - Audited all 9 migrated user accounts on Neon: rotated the insecure public default password on `admin` and deactivated/locked `lifecycle_admin` and `lifecycle_student` test accounts while preserving all records and relationships.
- **Schema, pgvector & Data Migration**:
  - Added `backend/documents/migrations/0004_pgvector_embedding.py` (PostgreSQL-only `CREATE EXTENSION IF NOT EXISTS vector;` and `vector(384)` conversion, safe no-op on SQLite) and updated `/home/areeb/morpheus-aws/preflight.py` to accept client TLS (`pgconn.ssl_in_use`) across Neon's TLS-terminating proxy.
  - Applied all Django migrations on the empty Neon database; `makemigrations --check --dry-run` reported `No changes detected`.
  - Migrated all SQLite rows atomically into Neon with 1:1 verified counts (`accounts_user`: 9, `accounts_emailverificationchallenge`: 2, `documents_knowledgecollection`: 7, `documents_document`: 19, `documents_documentchunk`: 226 with 384-d `vector(384)` embeddings, `chat_conversation`: 25, `chat_message`: 58, `chat_messagecitation`: 64, `faqs_faq`: 4, `analytics_knowledgegap`: 4, `audit_auditlog`: 58) and reset serial sequences.
- **Persistent Media & Updated Release**:
  - Transferred all 15 referenced media files (~24.5 MiB) to `/var/lib/morpheus/media/documents/2026/11/` (`morpheus:morpheus`, dirs `0750`, files `0640`).
  - Built and prepared updated release `e3a117e218ced3da7a4249d30c1690e52e8f671a` at `/opt/morpheus/releases/e3a117e218ced3da7a4249d30c1690e52e8f671a` (`DEPENDENCIES_READY`, `pip check` clean, `collectstatic` completed).
  - Verified `preflight.py` (`TLS, schema and embedding model checks passed`), offline `sentence-transformers/all-MiniLM-L6-v2` warm-up, `pgvector` `CosineDistance` queries, and `HybridRetriever` retrieval (6 chunks in `102.4ms`).
- **Remaining Blockers Before Activation & HTTPS**:
  1. Outbound email credentials (`EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, verified `DEFAULT_FROM_EMAIL`) in `application.env` so `settings_ec2` passes deployment checks and OTP delivery works.
  2. DNS `A` record `morpheus` → `13.215.85.186` in `weareeb.tech` (`morpheus.weareeb.tech` currently returns `NXDOMAIN`), required for Certbot TLS issuance.

## EC2 deployment checkpoint, 4 December 2026

SSH from 152.59.119.91 succeeded. The host reported instance ID i-03790b9801357020b and Ubuntu 24.04.5. The existing 2 GiB swap is active and present in fstab. Swappiness is 10. Nginx and certbot.timer are active.

The existing archive c59e8975df41a872dd855162d28595e7c1e7d67b is unpacked under /opt/morpheus/releases on EC2. The release virtual environment passed pip check. Static collection succeeded and the frontend index is present. The Morpheus service account loaded all-MiniLM-L6-v2 and produced a 384-dimensional embedding. Staging now supports --prepare-only and preserves installed dependencies for subsequent production checks. The current staging, activation and HTTPS scripts are in /home/ubuntu/morpheus-deploy.

Nginx serves the pre-certificate configuration. An external HTTP request to the IP returned 503 for the maintenance page. An external challenge request using the domain Host header returned the exact probe contents. Public DNS returned NXDOMAIN. Production database and storage preflight, migration review, backend activation and HTTPS are pending.

The private local application.env contains the reusable project configuration. It still needs the existing signing key, production database URL, outbound mail configuration and confirmation of production storage. No production database writes were made.

## Earlier workstation findings, before SSH access

The current Fedora working tree has not been activated on EC2. No successful public application health check or HTTPS connection was recorded. No server configuration changes, DNS changes, database writes or changes to Algions were made in this attempt.

| Check | Observed result |
| --- | --- |
| Release source | `/home/areeb/my_personal/djangoProject`, including modified and untracked files. The Git base is `cc90cbd0d2c034ed652ef422c56993166e560fb1`. The base commit alone omits the OTP implementation. |
| Target | Owner-specified Ubuntu 24.04 instance `i-03790b9801357020b`, Elastic IP `13.215.85.186`, Singapore. Live instance state and swap remain unverified. |
| SSH | Three approved direct connections to TCP 22 timed out before authentication. All used the supplied key, a ten-second connection timeout and strict host-key checking. The Fedora key is mode 0400. |
| EC2 management | The workstation AWS SDK found no configured credentials or profiles. Instance status, security groups and address association could not be inspected through the control plane. |
| Public HTTP | Connection to port 80 on the Elastic IP failed before the HTTP health endpoint answered. |
| DNS | Both A and AAAA lookups for `morpheus.weareeb.tech` returned NXDOMAIN. The zone's SOA named `ns1.dns.host`. |
| HTTPS, startup and live workflows | Awaiting instance access, production environment and DNS. No certificate issuance, renewal dry run, systemd enablement, reboot or live account, OTP, upload, RAG or history test completed. |

## Source, storage and credentials

The registration serializer forces the student role, uses a field allowlist and creates an unverified user. The working tree includes challenge creation, keyed OTP digests, expiry, resend, verification and JWT gates, account migrations, a verification page and tests. The earlier report's findings about missing OTP and public administrator registration applied to the Git base.

Both `.env` and `backend/.env` exist. Both have an empty `DATABASE_URL`, a development signing key and no production SMTP or Resend settings. The local files were restricted to mode 0600. Testmail settings provide inbox access for testing. Outbound delivery needs the production sender. No environment values or private keys are included here.

The local upload directory `backend/media/` contains 41 files excluding the Git placeholder (about 25 MiB). A read-only SQLite inventory found 9 users, 19 document rows, 226 chunks and 25 conversations. All 15 nonempty file references resolve locally. These counts describe the copied SQLite database only. The deployment must check every Neon stored-file reference against the actual production storage before activation.

The initial document migration declares a JSON embedding. On PostgreSQL the runtime expects pgvector with the configured embedding dimension. No live PostgreSQL schema or migration history was available. No migrations were executed against Neon. Review its actual column, dimensions, records and migration history, including the account verification backfill, before choosing any schema change.

## Deployment changes on Fedora

- Updated the existing staging script to read current file contents, including new source files, and identify the release by a content digest. The Windows virtual environment, package installations, copied build output, private dotenv files, SQLite, media and collected static files are excluded.
- Retained the existing Nginx and systemd deployment design. Limited the pre-certificate HTTP configuration to the health and ACME paths, removed the unrelated host-wide package upgrade and expanded the existing storage preflight to all references.
- Scoped document detail reads by ownership and publication, retained administrator access and enforced the personal upload and update restrictions. Added a document-detail regression test.
- Added a production settings check for an outbound email provider. The existing guard against publishing with a development signing key still applies.

## External prerequisites recorded before SSH access

1. In EC2 in `ap-southeast-1`, verify the instance is running and owns the stated Elastic IP. Check TCP 22 from the workstation's current public IP (`152.59.119.192/32` during the attempts) and public TCP 80 and 443 on the Morpheus instance. If the working manual SSH session uses a VPN or bastion, supply that route. TCP timeouts did not establish which network control caused the failure.
2. Identify the existing private production dotenv file or export it locally to `/home/areeb/morpheus-aws/application.env` with mode 0600. It should carry the existing signing key, Neon connection, mail provider and verified sender, Gemini configuration and any existing remote storage settings. Share only its path.
3. In the authoritative DNS zone for `weareeb.tech`, add an A record with host `morpheus` and value `13.215.85.186`. Certificate issuance requires public reachability on port 80.

