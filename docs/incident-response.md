# Morpheus — Incident Response Playbook

## 1. Suspected Token, Secret, or Account Compromise
1. **Preserve Evidence Read-Only First:**
   - Capture rotated Nginx access logs (`/var/log/nginx/access.log*`), EC2 systemd logs (`journalctl --namespace=morpheus -u morpheus -u morpheus-celery --since "<window>"`), and `audit_auditlog` rows in Neon before mutating records.
2. **Rotate Signing Keys & Revoke All Sessions:**
   - Connect via AWS SSM (`ssh morpheus-ssm`), back up `/etc/morpheus/application.env` (`chmod 0600`), and generate fresh 64+ character CSPRNG secrets for `SECRET_KEY`, `JWT_SIGNING_KEY`, and `OTP_HMAC_SECRET`.
   - Revoke all active sessions, tokens, and pending challenges:
     ```bash
     sudo /usr/local/sbin/morpheus-manage shell -c "
     from accounts.models import User, AuthSession, EmailVerificationChallenge, PasswordResetToken
     from django.db.models import F
     from django.utils import timezone
     now = timezone.now()
     User.objects.update(token_version=F('token_version') + 1)
     AuthSession.objects.filter(revoked_at__isnull=True).update(revoked_at=now, revoked_reason='incident_rotation')
     EmailVerificationChallenge.objects.filter(consumed_at__isnull=True).update(consumed_at=now)
     PasswordResetToken.objects.filter(consumed_at__isnull=True).update(consumed_at=now)
     "
     sudo systemctl restart morpheus morpheus-celery
     ```
   - Never restore compromised keys from an older `.env` backup during rollback.
3. **Database Compromises / Unintended Mutations:**
   - Use Neon PITR or recovery branches (`br-dark-band-bizle1ym`, LSN `0/3BC3D98` pre-Phase-4 baseline) to inspect and restore clean state without touching unrelated Neon projects (such as `ALG-eCom` / `raspy-lab-77234033`).

## 2. Canonical Administrator Lockout Recovery
- Public self-service password reset is intentionally blocked for `admin`.
- Recovery requires authorized AWS SSM host access and executing `sudo /usr/local/sbin/morpheus-manage recover_admin_access` (followed by fresh password + live email OTP verification).

## 3. Abuse / DoS Mitigation
- Check active Nginx limits in `/etc/nginx/conf.d/morpheus_ratelimit.conf` and fail-closed Redis status (`sudo systemctl status redis-server`).
- Inspect top offending IPs via `awk '{print $1}' /var/log/nginx/access.log | sort | uniq -c | sort -nr | head -n 20` and temporarily tighten Nginx `rate=` or AWS NACL rules if a distributed flood occurs.
