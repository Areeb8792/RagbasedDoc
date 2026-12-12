# Morpheus — Production Rollback Plan

## 1. Verified Release & Backup Inventory
- **Current Hardened Release:** `afeba0bd4152950b955818f3b9376fb40ecd9ba0` (`bbbf176280649420a9fe1951de5f306066b9769e`)
- **Verified Staged Rollback Targets on EC2:**
  - Primary rollback target: `df02238181ed4cd22a73cafb804cc959aa3161f4` (pre-Phase-4 active release)
  - Secondary rollback target: `60fb06630e5c88f8ba26a764ef2c45ed7dd18c69` (passes `activate-release.sh` security floor)
- **Protected Off-Host & EC2 Configuration Backups:**
  - `/etc/morpheus/application.env.bak.20261212` (`0600 root:root` on EC2; retain rotated signing keys—never revert to leaked keys)
  - `/etc/nginx/sites-available/morpheus.bak.20261212` (previous HTTPS Nginx config on EC2)
- **Neon PostgreSQL Recovery Points:**
  - Pre-Phase-4 zero-compute branch: `pre-phase4-hardening-20261212` (`br-dark-band-bizle1ym`, parent LSN `0/3BC3D98`)
  - Manual snapshot: `pre-admin-mfa-consolidation-2026-12-05` (`snap-little-heart-bidq9dii`)

## 2. Activation Conditions & Security Floor
Initiate rollback if:
- `https://morpheus.weareeb.tech/api/v1/health/` fails non-`200` checks after activation, OR
- Critical user/admin login, document ingestion, or RAG SSE streaming exhibits sustained `5xx` errors.

`deploy/aws/activate-release.sh` enforces a strict security floor blocking rollback to pre-hardening revisions (`cc90cbd`, `055bd76`) or any release lacking `0004_exclusive_admin_mfa_and_sessions.py`, `throttles.py`, and `rls.py`.

## 3. Rollback Commands
### Application Release Rollback (EC2 via SSM)
```bash
MORPHEUS_TRANSPORT=ssm bash deploy/aws/deploy.sh --rollback df02238181ed4cd22a73cafb804cc959aa3161f4
```
### Nginx Configuration Rollback (EC2 via SSM)
```bash
ssh morpheus-ssm "sudo cp -p /etc/nginx/sites-available/morpheus.bak.20261212 /etc/nginx/sites-available/morpheus && sudo nginx -t && sudo systemctl reload nginx"
```
### Database Migration Rollback Strategy
The `token_blacklist` and `accounts.0006` additions are additive and backward-compatible with `df022381` when `JWT_SIGNING_KEY` stays present in `application.env`. If schema reversal is ever required, prefer restoring/promoting Neon branch `br-dark-band-bizle1ym` or reversing `token_blacklist zero` cleanly under `migration.env` (`morpheus_migrator`).
