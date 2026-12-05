#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 && $(cat /sys/devices/virtual/dmi/id/board_asset_tag) == i-03790b9801357020b ]]
domain=morpheus.weareeb.tech
ip=13.215.85.186
# Run after verifying the site over its Elastic IP.
if ! dig +short A "$domain" @1.1.1.1 | grep -Fxq "$ip"; then
    echo 'The public A answer does not include the Elastic IP.' >&2
    exit 1
fi
curl -fsS -H "Host: $domain" "http://127.0.0.1:8000/api/v1/health/" >/dev/null
contact=(--register-unsafely-without-email)
if [[ -n ${1:-} ]]; then contact=(--email "$1"); fi
certbot certonly --non-interactive --agree-tos "${contact[@]}" --webroot -w /var/www/morpheus-acme \
    --cert-name "$domain" -d "$domain" --keep-until-expiring
site=/etc/nginx/sites-available/morpheus
base=/opt/morpheus/current/nginx-site.conf
[[ -f "$base" && $(readlink -f /etc/nginx/sites-enabled/morpheus) == "$site" ]]
tmp=$(mktemp)
backup=$(mktemp)
trap 'rm -f -- "$tmp" "$backup"' EXIT
cp "$site" "$backup"
{
    cat <<'NGINX'
server {
    listen 80;
    server_name 13.215.85.186 morpheus.weareeb.tech;
    location ^~ /.well-known/acme-challenge/ { root /var/www/morpheus-acme; }
    location / { return 301 https://morpheus.weareeb.tech$request_uri; }
}
NGINX
    sed -e 's/listen 80;/listen 443 ssl;/' \
        -e 's/server_name 13.215.85.186 morpheus.weareeb.tech;/server_name morpheus.weareeb.tech;/' \
        -e '/listen 443 ssl;/a\    ssl_certificate /etc/letsencrypt/live/morpheus.weareeb.tech/fullchain.pem;\n    ssl_certificate_key /etc/letsencrypt/live/morpheus.weareeb.tech/privkey.pem;\n    ssl_protocols TLSv1.2 TLSv1.3;' "$base"
} > "$tmp"
install -m 0644 "$tmp" "$site"
if ! nginx -t || ! systemctl reload nginx; then
    install -m 0644 "$backup" "$site"
    nginx -t && systemctl reload nginx
    exit 1
fi
hook=/etc/letsencrypt/renewal-hooks/deploy/50-morpheus-nginx
install -d -m 755 "$(dirname "$hook")"
cat > "$hook" <<'HOOK'
#!/bin/sh
set -eu
[ "$RENEWED_LINEAGE" = /etc/letsencrypt/live/morpheus.weareeb.tech ] || exit 0
nginx -t
systemctl reload nginx
HOOK
chmod 755 "$hook"
systemctl enable --now certbot.timer
certbot renew --cert-name "$domain" --dry-run
curl --fail --silent --show-error "https://$domain/api/v1/health/" >/dev/null
