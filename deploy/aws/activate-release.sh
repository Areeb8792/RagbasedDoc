#!/usr/bin/env bash
set -Eeuo pipefail
[[ $EUID == 0 && $(cat /sys/devices/virtual/dmi/id/board_asset_tag) == i-03790b9801357020b ]]
[[ $# == 1 && $1 =~ ^[0-9a-f]{40}$ ]]
rev=$1
if [[ $rev == cc90cbd0d2c034ed652ef422c56993166e560fb1 || $rev == 055bd76481b53b412fe014cff2fb576e250d1cb7 ]]; then
    echo 'Refusing activation of pre-hardening / vulnerable revision without mandatory MFA and RBAC controls.' >&2
    exit 1
fi
exec 9>/run/lock/morpheus-activate.lock
flock -n 9
release=/opt/morpheus/releases/$rev
current=/opt/morpheus/current
[[ -f "$release/STAGED" ]] || { echo 'Stage and verify the candidate first.' >&2; exit 1; }
for required_ctrl in \
    "$release/backend/accounts/migrations/0004_exclusive_admin_mfa_and_sessions.py" \
    "$release/backend/documents/migrations/0005_document_stored_file_and_chunk_nullability.py" \
    "$release/backend/documents/migrations/0006_enable_postgresql_rls_policies.py" \
    "$release/backend/accounts/throttles.py" \
    "$release/backend/config/rls.py"; do
    [[ -f "$required_ctrl" ]] || {
        echo "Refusing rollback/activation of $rev: missing mandatory security control $(basename "$required_ctrl")." >&2
        exit 1
    }
done
cd "$release/backend"
set -a
. "$release/runtime.env"
set +a
sudo -u morpheus env DJANGO_SETTINGS_MODULE="$DJANGO_SETTINGS_MODULE" DEBUG=False MEDIA_ROOT="$MEDIA_ROOT" \
    "$release/venv/bin/python" manage.py migrate --check || {
    echo 'Check the pending migration plan against the existing schema before applying it.' >&2; exit 1;
}
old=$(readlink "$current" || true)
[[ ! -e "$current" || -L "$current" ]]
if [[ -z $old ]] && ss -lntH 'sport = :8000' | grep -q .; then
    echo 'Port 8000 already has a listener. Inspect before activating.' >&2; exit 1
fi
site=/etc/nginx/sites-available/morpheus
link=/etc/nginx/sites-enabled/morpheus
[[ ! -e "$link" || $(readlink -f "$link") == "$site" ]]
activate_files() {
    local rel=$1
    install -m 0644 "$rel/morpheus.service" /etc/systemd/system/morpheus.service
    if [[ -f "$rel/morpheus-celery.service" ]]; then
        install -m 0644 "$rel/morpheus-celery.service" /etc/systemd/system/morpheus-celery.service
    fi
    if [[ -f "$rel/morpheus-maintenance.service" && -f "$rel/morpheus-maintenance.timer" ]]; then
        install -m 0644 "$rel/morpheus-maintenance.service" /etc/systemd/system/morpheus-maintenance.service
        install -m 0644 "$rel/morpheus-maintenance.timer" /etc/systemd/system/morpheus-maintenance.timer
    fi
    if [[ -f "$rel/nginx-ratelimit.conf" ]]; then
        install -m 0644 "$rel/nginx-ratelimit.conf" /etc/nginx/conf.d/morpheus_ratelimit.conf
    fi
    install -m 0644 "$rel/runtime.env" /etc/morpheus/runtime.env
    install -d /etc/systemd/journald@morpheus.conf.d
    install -m 0644 "$rel/journald.conf" /etc/systemd/journald@morpheus.conf.d/limits.conf
    ln -sfnT "$rel" /opt/morpheus/.next
    mv -Tf /opt/morpheus/.next "$current"
    systemctl daemon-reload
    systemctl restart morpheus
    if [[ -f /etc/systemd/system/morpheus-celery.service ]] && grep -q '^CELERY_BROKER_URL=' /etc/morpheus/application.env 2>/dev/null; then
        systemctl enable morpheus-celery >/dev/null 2>&1 || true
        systemctl restart morpheus-celery
    fi
    if [[ -f /etc/systemd/system/morpheus-maintenance.timer ]]; then
        systemctl enable --now morpheus-maintenance.timer >/dev/null 2>&1 || true
    fi
}
ready() {
    for attempt in {1..40}; do
        if curl -fsS --max-time 3 http://127.0.0.1:8000/api/v1/health/ 2>/dev/null | \
                python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "healthy")' 2>/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}
# Enable the public site only after the backend reports healthy.
new_link=false
rollback() {
    trap - ERR
    set +e
    if [[ $new_link == true ]]; then rm -f -- "$link" "$site"; nginx -t && systemctl reload nginx; fi
    if [[ -n $old ]]; then activate_files "$old"; else systemctl stop morpheus; rm -f "$current"; fi
    echo 'Activation failed. Inspect journalctl --namespace=morpheus -u morpheus.' >&2
}
trap rollback ERR
activate_files "$release"
ready
# A configured HTTPS site survives release changes.
if [[ ! -e $link ]]; then
    [[ ! -e $site ]] || { echo 'Review existing Morpheus Nginx site before enabling it.' >&2; false; }
    cat > "$site" <<'NGINX'
server {
    listen 80;
    server_name 13.215.85.186 morpheus.weareeb.tech;
    location ^~ /.well-known/acme-challenge/ { root /var/www/morpheus-acme; }
    location = /api/v1/health/ {
        limit_except GET { deny all; }
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_pass_request_headers off;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
    }
    location / { return 503; }
}
NGINX
    ln -s "$site" "$link"
    new_link=true
fi
nginx -t
systemctl reload nginx
systemctl enable morpheus
trap - ERR
echo "Active release: $rev"
