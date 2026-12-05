#!/usr/bin/env bash
# Run on the SSH-authorized workstation with the reviewed Morpheus working tree.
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
(
    cd "$tmp/src/frontend"
    npm ci --no-audit --no-fund
    VITE_API_URL=/api/v1 npm run build
)
mv "$tmp/src/backend" "$tmp/bundle/backend"
mkdir "$tmp/bundle/frontend"
mv "$tmp/src/frontend/dist" "$tmp/bundle/frontend/dist"
cp "$kit"/{stage-on-host.sh,preflight.py,wsgi_ec2.py,settings_ec2.py,runtime.env,morpheus.service,nginx-site.conf,journald.conf} "$tmp/bundle/"
rev=$(tar -C "$tmp/bundle" --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf - . | sha256sum | cut -c1-40)
printf '%s\n' "$rev" > "$tmp/bundle/REVISION"
echo "Working-tree release: $rev"
if [[ ${2:-} == --build-only ]]; then
    install -d -m 700 "$kit/releases"
    archive=$(mktemp "$kit/releases/.candidate.XXXXXXXX")
    trap 'rm -rf -- "$tmp"; rm -f -- "$archive"' EXIT
    tar -czf "$archive" -C "$tmp/bundle" .
    mv -T "$archive" "$kit/releases/$rev.tar.gz"
    echo "Local candidate: $kit/releases/$rev.tar.gz"
    exit
fi
host=ubuntu@13.215.85.186
ssh_opts=(-F /dev/null -o StrictHostKeyChecking=yes -4 -i "$HOME/Downloads/morpheus.pem" -o BatchMode=yes -o ConnectTimeout=10)
# Check identity before transferring source.
ssh "${ssh_opts[@]}" "$host" 'test "$(cat /sys/devices/virtual/dmi/id/board_asset_tag)" = i-03790b9801357020b'
remote=$(ssh "${ssh_opts[@]}" "$host" 'mktemp -d /tmp/morpheus-release.XXXXXXXX')
[[ $remote =~ ^/tmp/morpheus-release\.[[:alnum:]]+$ ]]
tar -C "$tmp/bundle" -cf - . | ssh "${ssh_opts[@]}" "$host" "tar -xf - -C '$remote'"
ssh "${ssh_opts[@]}" "$host" "bash '$remote/stage-on-host.sh'"
