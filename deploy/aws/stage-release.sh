#!/usr/bin/env bash
# Run on the SSH-authorized (or SSM-authorized) workstation with the reviewed Morpheus working tree.
set -euo pipefail
umask 022
[[ $# == 1 || ( $# == 2 && $2 == --build-only ) ]] || { echo "Usage: $0 CHECKOUT [--build-only]" >&2; exit 2; }
kit=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$1" rev-parse --show-toplevel)
[[ -f "$repo/backend/accounts/services/otp_service.py" && -f "$repo/frontend/src/pages/auth/VerifyEmailPage.jsx" ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/src" "$tmp/bundle"
# Git supplies candidate names only. Read their current contents from disk.
git -C "$repo" ls-files -z --cached --others --exclude-standard -- backend frontend |
    rsync -r --ignore-missing-args --from0 --files-from=- \
        --exclude='.env*' --exclude='*.sqlite3*' --exclude='*.pem' --exclude='*.key' \
        --exclude='**/__pycache__/***' --exclude='**/node_modules/***' --exclude='**/venv/***' --exclude='**/.venv/***' \
        --exclude='**/media/***' --exclude='**/staticfiles/***' --exclude='**/dist/***' "$repo/" "$tmp/src/"
find "$tmp/src" -type d -exec chmod 755 {} +
find "$tmp/src" -type f -exec chmod 644 {} +
# Production runtime data and dotenv files never belong in a release archive.
if find "$tmp/src" -type f \( -name '.env*' ! -name '*.example' -o -name '*.pem' -o -name '*.key' -o -name '*.sqlite3' -o -path '*/media/*' ! -name '.gitkeep' \) -print -quit | grep -q .; then
    echo 'The source archive includes private configuration or runtime data. Staging stopped.' >&2; exit 1
fi
ensure_compatible_node_in_path() {
    node_ok() {
        local bin="$1" v maj min
        [[ -x "$bin" ]] || return 1
        v=$("$bin" -v 2>/dev/null || true)
        [[ $v =~ ^v([0-9]+)\.([0-9]+)\. ]] || return 1
        maj=${BASH_REMATCH[1]}
        min=${BASH_REMATCH[2]}
        (( (maj == 20 && min >= 19) || maj >= 22 ))
    }
    local cur="" dir
    cur=$(command -v node || true)
    if [[ -n "$cur" ]] && node_ok "$cur"; then
        return 0
    fi
    for dir in "$HOME"/.nvm/versions/node/*/bin /usr/local/bin /usr/bin; do
        if [[ -x "$dir/node" && -x "$dir/npm" ]] && node_ok "$dir/node"; then
            export PATH="$dir:$PATH"
            return 0
        fi
    done
    echo "Node.js >=20.19.0 or >=22.0.0 with npm is required to build the frontend (found: ${cur:-none})." >&2
    exit 1
}

(
    ensure_compatible_node_in_path
    cd "$tmp/src/frontend"
    npm ci --no-audit --no-fund
    VITE_API_URL=/api/v1 npm run build
)
mv "$tmp/src/backend" "$tmp/bundle/backend"
mkdir "$tmp/bundle/frontend"
mv "$tmp/src/frontend/dist" "$tmp/bundle/frontend/dist"
cp "$kit"/{stage-on-host.sh,preflight.py,wsgi_ec2.py,settings_ec2.py,runtime.env,morpheus.service,morpheus-celery.service,morpheus-maintenance.service,morpheus-maintenance.timer,nginx-site.conf,nginx-ratelimit.conf,journald.conf} "$tmp/bundle/"
rev=$(tar -C "$tmp/bundle" --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf - . | sha256sum | cut -c1-40)
printf '%s\n' "$rev" > "$tmp/bundle/REVISION"
git -C "$repo" rev-parse HEAD > "$tmp/bundle/GIT_COMMIT" 2>/dev/null || echo "unknown" > "$tmp/bundle/GIT_COMMIT"
echo "Working-tree release: $rev (git=$(cat "$tmp/bundle/GIT_COMMIT"))"
if [[ ${2:-} == --build-only ]]; then
    install -d -m 700 "$kit/releases"
    archive=$(mktemp "$kit/releases/.candidate.XXXXXXXX")
    trap 'rm -rf -- "$tmp"; rm -f -- "$archive"' EXIT
    tar -czf "$archive" -C "$tmp/bundle" .
    mv -T "$archive" "$kit/releases/$rev.tar.gz"
    echo "Local candidate: $kit/releases/$rev.tar.gz"
    exit
fi

instance_id="i-03790b9801357020b"
region="${MORPHEUS_AWS_REGION:-ap-southeast-1}"
transport="${MORPHEUS_TRANSPORT:-auto}"
ssh_key="${MORPHEUS_SSH_KEY:-$HOME/Downloads/morpheus.pem}"
aws_bin="${MORPHEUS_AWS_BIN:-$(command -v aws || echo "$HOME/.local/bin/aws")}"

use_ssm=false
if [[ "$transport" == "ssm" ]]; then
    use_ssm=true
elif [[ "$transport" == "auto" && -x "$aws_bin" ]] && command -v session-manager-plugin >/dev/null 2>&1; then
    if [[ "$( "$aws_bin" ssm describe-instance-information --region "$region" --cli-connect-timeout 2 --cli-read-timeout 10 --filters "Key=InstanceIds,Values=$instance_id" --query 'InstanceInformationList[0].PingStatus' --output text 2>/dev/null || true )" == "Online" ]]; then
        use_ssm=true
    fi
fi

if [[ "$use_ssm" == true ]]; then
    host="ubuntu@$instance_id"
    ssh_opts=(-F /dev/null -o StrictHostKeyChecking=accept-new -i "$ssh_key" -o BatchMode=yes -o ConnectTimeout=35 -o "ProxyCommand=$aws_bin ssm start-session --region $region --cli-connect-timeout 2 --cli-read-timeout 10 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p")
else
    host="ubuntu@13.215.85.186"
    ssh_opts=(-F /dev/null -o StrictHostKeyChecking=yes -4 -i "$ssh_key" -o BatchMode=yes -o ConnectTimeout=10)
fi

# Check identity before transferring source.
ssh "${ssh_opts[@]}" "$host" "test \"\$(cat /sys/devices/virtual/dmi/id/board_asset_tag)\" = $instance_id"
remote=$(ssh "${ssh_opts[@]}" "$host" 'mktemp -d /tmp/morpheus-release.XXXXXXXX')
[[ $remote =~ ^/tmp/morpheus-release\.[[:alnum:]]+$ ]]
tar -C "$tmp/bundle" -cf - . | ssh "${ssh_opts[@]}" "$host" "tar -xf - -C '$remote'"
ssh "${ssh_opts[@]}" "$host" "bash '$remote/stage-on-host.sh'"
