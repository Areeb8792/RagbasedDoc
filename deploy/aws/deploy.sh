#!/usr/bin/env bash
# Safe, repeatable deployment & rollback wrapper for Morpheus on AWS EC2.
# Supports both direct SSH and AWS SSM Session Manager (MORPHEUS_TRANSPORT=auto|ssh|ssm).
# Reuses stage-release.sh, stage-on-host.sh, and activate-release.sh.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  deploy.sh [--dry-run] [--migrate]
  deploy.sh --rollback [REVISION]
  deploy.sh --status

Environment:
  MORPHEUS_TRANSPORT=auto|ssh|ssm   Transport selection (default: auto; prefers SSM when Online)
  MORPHEUS_AWS_REGION=ap-southeast-1
  MORPHEUS_SSH_KEY=$HOME/Downloads/morpheus.pem

Options:
  --dry-run          Validate repo, SSH/SSM, EC2 state, and build local archive without touching EC2.
  --migrate          Apply pending Django migrations on the staged release before activation.
  --rollback [REV]   Switch /opt/morpheus/current back to REVISION (or latest other staged release).
  --status           Inspect active release, staged releases, systemd status, and HTTPS health.
  -h, --help         Show this help.
EOF
}

KIT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(git -C "$KIT_DIR" rev-parse --show-toplevel 2>/dev/null || printf '%s' "/home/areeb/my_personal/djangoProject")
INSTANCE_ID="i-03790b9801357020b"
REGION="${MORPHEUS_AWS_REGION:-ap-southeast-1}"
TRANSPORT="${MORPHEUS_TRANSPORT:-auto}"
DOMAIN="morpheus.weareeb.tech"
SSH_KEY="${MORPHEUS_SSH_KEY:-$HOME/Downloads/morpheus.pem}"
AWS_BIN="${MORPHEUS_AWS_BIN:-$(command -v aws || echo "$HOME/.local/bin/aws")}"

MODE="deploy"
DO_MIGRATE=false
ROLLBACK_REV=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            MODE="dry-run"
            shift
            ;;
        --migrate)
            DO_MIGRATE=true
            shift
            ;;
        --rollback)
            MODE="rollback"
            if [[ $# -gt 1 && ! $2 =~ ^- ]]; then
                ROLLBACK_REV="$2"
                shift
            fi
            shift
            ;;
        --status)
            MODE="status"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

[[ -f "$SSH_KEY" ]] || { echo "Missing SSH key: $SSH_KEY" >&2; exit 1; }
[[ -x "$KIT_DIR/stage-release.sh" ]] || { echo "Missing executable $KIT_DIR/stage-release.sh" >&2; exit 1; }

USE_SSM=false
if [[ "$TRANSPORT" == "ssm" ]]; then
    USE_SSM=true
elif [[ "$TRANSPORT" == "auto" && -x "$AWS_BIN" ]] && command -v session-manager-plugin >/dev/null 2>&1; then
    if [[ "$( "$AWS_BIN" ssm describe-instance-information --region "$REGION" --cli-connect-timeout 2 --cli-read-timeout 10 --filters "Key=InstanceIds,Values=$INSTANCE_ID" --query 'InstanceInformationList[0].PingStatus' --output text 2>/dev/null || true )" == "Online" ]]; then
        USE_SSM=true
    fi
fi

if [[ "$USE_SSM" == true ]]; then
    HOST="ubuntu@$INSTANCE_ID"
    SSH_OPTS=(-F /dev/null -o StrictHostKeyChecking=accept-new -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=35 -o "ProxyCommand=$AWS_BIN ssm start-session --region $REGION --cli-connect-timeout 2 --cli-read-timeout 10 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p")
    ACTIVE_TRANSPORT="ssm"
else
    HOST="ubuntu@13.215.85.186"
    SSH_OPTS=(-F /dev/null -o StrictHostKeyChecking=yes -4 -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10)
    ACTIVE_TRANSPORT="ssh"
fi

check_ec2_identity() {
    echo "Connecting via $ACTIVE_TRANSPORT ($HOST)..."
    ssh "${SSH_OPTS[@]}" "$HOST" "test \"\$(cat /sys/devices/virtual/dmi/id/board_asset_tag)\" = $INSTANCE_ID"
}

verify_public_https() {
    local attempt health_json
    for attempt in {1..10}; do
        if health_json=$(curl -fsS --max-time 5 "https://$DOMAIN/api/v1/health/" 2>/dev/null) &&
           printf '%s' "$health_json" | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "healthy")' 2>/dev/null &&
           curl -fsS --max-time 5 "https://$DOMAIN/" | grep -q 'id="root"'; then
            echo "Public HTTPS check passed: $health_json"
            return 0
        fi
        sleep 2
    done
    return 1
}

get_active_rev() {
    ssh "${SSH_OPTS[@]}" "$HOST" 'basename "$(readlink -f /opt/morpheus/current 2>/dev/null || true)"'
}

if [[ "$MODE" == "status" ]]; then
    check_ec2_identity
    ssh "${SSH_OPTS[@]}" "$HOST" '
        echo "Active release: $(basename "$(readlink -f /opt/morpheus/current 2>/dev/null || true)")"
        echo "Staged releases:"
        ls -1 /opt/morpheus/releases
        systemctl is-active morpheus nginx certbot.timer
        free -h
        df -h /
    '
    verify_public_https
    exit 0
fi

if [[ "$MODE" == "rollback" ]]; then
    check_ec2_identity
    active_rev=$(get_active_rev)
    if [[ -z "$ROLLBACK_REV" ]]; then
        ROLLBACK_REV=$(ssh "${SSH_OPTS[@]}" "$HOST" "
            for d in \$(ls -1dt /opt/morpheus/releases/*); do
                r=\$(basename \"\$d\")
                if [[ \"\$r\" != \"$active_rev\" && -f \"\$d/STAGED\" && -f \"\$d/backend/accounts/migrations/0004_exclusive_admin_mfa_and_sessions.py\" && -f \"\$d/backend/accounts/throttles.py\" && -f \"\$d/backend/config/rls.py\" ]]; then
                    echo \"\$r\"
                    break
                fi
            done
        ")
    fi
    [[ "$ROLLBACK_REV" =~ ^[0-9a-f]{40}$ ]] || { echo "No valid staged rollback target found (active: $active_rev)." >&2; exit 1; }
    echo "Rolling back from $active_rev to $ROLLBACK_REV ..."
    ssh "${SSH_OPTS[@]}" "$HOST" "sudo bash /home/ubuntu/morpheus-deploy/activate-release.sh '$ROLLBACK_REV'"
    verify_public_https
    echo "Rollback complete: $ROLLBACK_REV"
    exit 0
fi

if [[ "$MODE" == "dry-run" ]]; then
    echo "=== Dry-Run Validation ==="
    check_ec2_identity
    echo "EC2 host identity verified ($INSTANCE_ID)."
    echo "Active EC2 release: $(get_active_rev)"
    MORPHEUS_TRANSPORT="$ACTIVE_TRANSPORT" "$KIT_DIR/stage-release.sh" "$REPO_DIR" --build-only
    ssh "${SSH_OPTS[@]}" "$HOST" '
        sudo morpheus-manage check
        sudo morpheus-manage migrate --check || echo "Pending migrations detected."
        df -h /
        free -h
    '
    verify_public_https
    echo "Dry-run completed without modifying the live EC2 service."
    exit 0
fi

# Standard deploy flow
check_ec2_identity
prev_rev=$(get_active_rev)
echo "Current active release: ${prev_rev:-<none>}"

stage_out=$(MORPHEUS_TRANSPORT="$ACTIVE_TRANSPORT" "$KIT_DIR/stage-release.sh" "$REPO_DIR" | tee /dev/stderr)
new_rev=$(printf '%s\n' "$stage_out" | awk '/^Working-tree release: /{print $3}' | tail -n 1)
[[ "$new_rev" =~ ^[0-9a-f]{40}$ ]] || { echo "Could not parse new release revision." >&2; exit 1; }

if [[ "$new_rev" == "$prev_rev" ]]; then
    echo "Release $new_rev is already active on EC2. Verifying public HTTPS..."
    verify_public_https
    exit 0
fi

if [[ "$DO_MIGRATE" == true ]]; then
    echo "Applying migrations via staged release $new_rev ..."
    ssh "${SSH_OPTS[@]}" "$HOST" "sudo bash -c '
        set -euo pipefail
        rel=/opt/morpheus/releases/$new_rev
        cd \"\$rel/backend\"
        set -a
        . /etc/morpheus/runtime.env
        [[ -f /etc/morpheus/migration.env ]] && . /etc/morpheus/migration.env
        set +a
        MIG_DB=\"\${MIGRATION_DATABASE_URL:-}\"
        if [[ -n \"\$MIG_DB\" ]]; then
            env HOME=/var/lib/morpheus DJANGO_SETTINGS_MODULE=\"\${DJANGO_SETTINGS_MODULE:-settings_ec2}\" DEBUG=False \
                DATABASE_URL=\"\$MIG_DB\" HF_HOME=\"\${HF_HOME:-/var/lib/morpheus/models}\" HF_HUB_OFFLINE=1 \
                MEDIA_ROOT=\"\${MEDIA_ROOT:-/var/lib/morpheus/media}\" PYTHONDONTWRITEBYTECODE=1 \
                \"\$rel/venv/bin/python\" manage.py migrate --noinput
        else
            sudo -u morpheus -- env HOME=/var/lib/morpheus DJANGO_SETTINGS_MODULE=\"\${DJANGO_SETTINGS_MODULE:-settings_ec2}\" DEBUG=False \
                HF_HOME=\"\${HF_HOME:-/var/lib/morpheus/models}\" HF_HUB_OFFLINE=1 MEDIA_ROOT=\"\${MEDIA_ROOT:-/var/lib/morpheus/media}\" \
                \"\$rel/venv/bin/python\" manage.py migrate --noinput
        fi
    '"
else
    if ! ssh "${SSH_OPTS[@]}" "$HOST" "sudo bash -c '
        set -euo pipefail
        rel=/opt/morpheus/releases/$new_rev
        cd \"\$rel/backend\"
        set -a; . /etc/morpheus/runtime.env; set +a
        sudo -u morpheus -- env HOME=/var/lib/morpheus DJANGO_SETTINGS_MODULE=\"\${DJANGO_SETTINGS_MODULE:-settings_ec2}\" DEBUG=False \
            HF_HOME=\"\${HF_HOME:-/var/lib/morpheus/models}\" HF_HUB_OFFLINE=1 MEDIA_ROOT=\"\${MEDIA_ROOT:-/var/lib/morpheus/media}\" \
            \"\$rel/venv/bin/python\" manage.py migrate --check
    '"; then
        echo "Pending migrations detected in $new_rev. Inspect migrate --plan, back up Neon, and re-run with --migrate." >&2
        exit 1
    fi
fi

echo "Activating release $new_rev ..."
ssh "${SSH_OPTS[@]}" "$HOST" "sudo bash /home/ubuntu/morpheus-deploy/activate-release.sh '$new_rev'"

if ! verify_public_https; then
    echo "Public HTTPS verification failed after activating $new_rev!" >&2
    if [[ "$prev_rev" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Attempting automatic rollback to $prev_rev ..." >&2
        ssh "${SSH_OPTS[@]}" "$HOST" "sudo bash /home/ubuntu/morpheus-deploy/activate-release.sh '$prev_rev'"
        verify_public_https || true
    fi
    exit 1
fi

echo "Deployment complete: $new_rev is active and verified at https://$DOMAIN"
