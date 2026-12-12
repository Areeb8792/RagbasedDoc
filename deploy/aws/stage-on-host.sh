#!/usr/bin/env bash
set -euo pipefail
umask 022
[[ $# == 0 || ( $# == 1 && $1 == --prepare-only ) ]] || exit 2
[[ $(cat /sys/devices/virtual/dmi/id/board_asset_tag) == i-03790b9801357020b ]]
src=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $src =~ ^/tmp/morpheus-release\.[[:alnum:]]+$ ]]
trap 'rm -rf -- "$src"' EXIT
rev=$(cat "$src/REVISION")
[[ $rev =~ ^[0-9a-f]{40}$ ]]
# Never replace an active release. A successfully staged revision can be reused.
release=/opt/morpheus/releases/$rev
exec 9>"$HOME/.morpheus-stage.lock"
flock -n 9
if [[ -f "$release/STAGED" ]]; then
    echo "Already staged at $release"
    exit
fi
if [[ ! -f "$release/DEPENDENCIES_READY" ]]; then
    [[ ! -e "$release" ]] || { echo "Inspect incomplete candidate at $release." >&2; exit 1; }
    sudo install -d -m 755 -o ubuntu -g ubuntu "$release"
    cleanup() {
        rm -rf -- "$src"
        if [[ ! -f "$release/DEPENDENCIES_READY" && $(readlink -f /opt/morpheus/current || true) != "$release" ]]; then
            sudo rm -rf -- "$release"
        fi
    }
    trap cleanup EXIT
    cp -R "$src/backend" "$src/frontend" "$release/"
    cp "$src"/{REVISION,preflight.py,wsgi_ec2.py,settings_ec2.py,runtime.env,morpheus.service,morpheus-celery.service,morpheus-maintenance.service,morpheus-maintenance.timer,nginx-site.conf,nginx-ratelimit.conf,journald.conf} "$release/"
    [[ -f "$src/GIT_COMMIT" ]] && cp "$src/GIT_COMMIT" "$release/GIT_COMMIT" || true
    # Use release-local settings during checks and at runtime.
    mv "$release/settings_ec2.py" "$release/wsgi_ec2.py" "$release/backend/"
    ln -s /etc/morpheus/application.env "$release/backend/.env"
    python3 -m venv "$release/venv"
    "$release/venv/bin/pip" -q install --no-cache-dir --upgrade "pip>=26.2" "setuptools>=84.1.0"
    "$release/venv/bin/pip" -q install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
    "$release/venv/bin/pip" -q install --no-cache-dir -r "$release/backend/requirements.txt"
    "$release/venv/bin/pip" check
    sudo chown -R --no-dereference root:root "$release"
    sudo touch "$release/DEPENDENCIES_READY"
fi
if [[ ${1:-} == --prepare-only ]]; then
    echo "Dependencies installed for $rev."
    exit
fi
sudo test -s /etc/morpheus/application.env || { echo 'Missing /etc/morpheus/application.env' >&2; exit 1; }
# collectstatic writes only inside the candidate, preflight reads the existing DB and storage.
cd "$release/backend"
sudo install -d -m 0755 "$release/backend/staticfiles"
sudo chown morpheus:morpheus "$release/backend/staticfiles"
set -a
. "$release/runtime.env"
set +a
as_app=(sudo -u morpheus -- env DJANGO_SETTINGS_MODULE="$DJANGO_SETTINGS_MODULE" DEBUG=False PYTHONDONTWRITEBYTECODE=1
    HF_HOME="$HF_HOME" MEDIA_ROOT="$MEDIA_ROOT" OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false)
"${as_app[@]}" "$release/venv/bin/python" manage.py collectstatic --noinput --verbosity 0
"${as_app[@]}" "$release/venv/bin/python" manage.py check --deploy
"${as_app[@]}" "$release/venv/bin/python" manage.py shell -c "exec(open('../preflight.py').read())"
"${as_app[@]}" "$release/venv/bin/python" manage.py migrate --plan
sudo chown -R --no-dereference root:root "$release"
sudo touch "$release/STAGED"
echo "Candidate staged at $release. Migrations and public activation are separate."
