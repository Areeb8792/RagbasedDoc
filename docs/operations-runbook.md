# Morpheus — Production Operations Runbook

## 1. Host & Access Topology
- **EC2 Instance:** `i-03790b9801357020b` (`t3.small`, `ap-southeast-1`, Ubuntu)
- **Access Method:** AWS SSM Session Manager only (`ssh morpheus-ssm`, `--cli-connect-timeout 2` when DNS64 returns unreachable IPv6 hops). Public port `22` is closed to the internet.
- **Secret Storage:** `/etc/morpheus/application.env` (`0640 root:morpheus`), `/etc/morpheus/migration.env` (`0600 root:root`), `/etc/morpheus/runtime.env` (`0644 root:root`, non-secret runtime defaults).

## 2. Services & Resource Limits
| Unit | Purpose | Limits / Notes |
|---|---|---|
| `morpheus.service` | Gunicorn (`1` worker, `6` threads, `127.0.0.1:8000`) | `MemoryHigh=950M`, `MemoryMax=1200M`, `TasksMax=64` |
| `morpheus-celery.service` | Celery (`--concurrency=1 --max-tasks-per-child=25 --time-limit=240`) | `MemoryHigh=600M`, `MemoryMax=850M`, `TasksMax=32` |
| `redis-server.service` | Loopback broker + rate-limit cache (`127.0.0.1:6379`) | Password-authenticated |
| `nginx.service` | HTTPS termination (`TLSv1.2/1.3`), rate/body limits, SPA static | `server_tokens off`, `limit_conn 30` |
| `morpheus-maintenance.timer` | Daily `flushexpiredtokens` + `cleanup_auth_state` | `OnCalendar=daily`, `Persistent=true` |
| `certbot.timer` | Automatic Let's Encrypt renewal for `morpheus.weareeb.tech` | Valid through `2027-03-05` |

## 3. Standard Operational Tasks
- **Check Live Status:**
  ```bash
  MORPHEUS_TRANSPORT=ssm bash deploy/aws/deploy.sh --status
  ```
- **Inspect Logs:**
  ```bash
  ssh morpheus-ssm "sudo journalctl --namespace=morpheus -u morpheus -u morpheus-celery -n 100 --no-pager"
  ```
- **Deploy Reviewed Release:**
  ```bash
  MORPHEUS_TRANSPORT=ssm bash deploy/aws/deploy.sh --dry-run
  MORPHEUS_TRANSPORT=ssm bash deploy/aws/deploy.sh --migrate
  ```
- **Prune Old Releases (keep active + 1 rollback release):**
  Each release venv is ~1.9 GB; monitor `df -h /` and remove older unused directories in `/opt/morpheus/releases/` once a new release is verified stable.
- **Boundary Rule:** Never modify Algions (`ALG-eCom` / Neon `raspy-lab-77234033`) or unrelated AWS resources from Morpheus deployment procedures.
