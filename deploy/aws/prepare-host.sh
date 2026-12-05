#!/usr/bin/env bash
set -euo pipefail
die() { echo "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || die 'Run using sudo.'
# On EC2 Nitro the board asset tag is the instance ID.
[[ $(cat /sys/devices/virtual/dmi/id/board_asset_tag) == i-03790b9801357020b ]] || die 'Instance ID mismatch.'
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || die 'Expected Ubuntu 24.04.'
exec 9>/run/lock/morpheus-setup.lock
flock -n 9 || die 'Another Morpheus setup is running.'
hostname
nproc
free -h
df -h /
swapon --show
ss -lnt
systemctl list-units --type=service --state=running --no-pager --no-legend
# Account for configured but currently inactive swap before allocating another file.
swapon --all
min_swap=$((2 * 1024 * 1024 * 1024))
total_swap=$(swapon --noheadings --bytes --show=SIZE | awk '{s+=$1} END {printf "%.0f",s}')
swap_path=/swapfile-morpheus
if (( total_swap < min_swap - 4096 )); then
    if [[ ! -e $swap_path && ! -L $swap_path ]]; then
        (( $(df --output=avail -B1 / | tail -1) > min_swap + 1073741824 )) || die 'Insufficient free space to allocate swap.'
        temp_swap=$(mktemp /.morpheus-swap.XXXXXX)
        trap 'rm -f -- "$temp_swap"' EXIT
        chmod 600 "$temp_swap"
        fallocate -l "$min_swap" "$temp_swap"
        mkswap "$temp_swap" >/dev/null
        ln -- "$temp_swap" "$swap_path"
        rm -- "$temp_swap"
        trap - EXIT
    fi
    [[ -f $swap_path && ! -L $swap_path && $(stat -c %u "$swap_path") == 0 ]] || die 'Unexpected existing swap path.'
    [[ $(blkid -p -s TYPE -o value "$swap_path") == swap ]] || die 'Existing file is not formatted swap.'
    chmod 600 "$swap_path"
    if ! swapon --noheadings --raw --show=NAME | grep -Fxq "$swap_path"; then swapon "$swap_path"; fi
fi
# Preserve active file-backed swap across boot, including an existing /swapfile.
while read -r path kind; do
    [[ $kind == file ]] || continue
    chmod 600 "$path"
    if ! findmnt --fstab --evaluate -rn --types swap -o SOURCE | grep -Fxq "$path"; then
        printf '%s none swap sw 0 0\n' "$path" >> /etc/fstab
    fi
done < <(swapon --noheadings --raw --show=NAME,TYPE)
printf 'vm.swappiness=10\n' > /etc/sysctl.d/99-morpheus-swap.conf
sysctl -p /etc/sysctl.d/99-morpheus-swap.conf
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
apt-get update -q
apt-get install -y --no-install-recommends ca-certificates curl rsync python3-venv nginx certbot dnsutils
if ! id morpheus >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/morpheus --shell /usr/sbin/nologin morpheus
fi
install -d -m 0750 -o root -g morpheus /etc/morpheus
install -d -m 0750 -o morpheus -g morpheus /var/lib/morpheus /var/lib/morpheus/media /var/lib/morpheus/models
install -d -m 0755 /opt/morpheus /opt/morpheus/releases /var/www/morpheus-acme
actual_swap=$(swapon --noheadings --bytes --show=SIZE | awk '{s+=$1} END {printf "%.0f",s}')
# A Linux swap area reserves a header page.
(( actual_swap >= min_swap - 4096 )) || die 'Active swap is smaller than requested.'
systemctl daemon-reload
systemctl enable --now nginx certbot.timer
nginx -t
systemctl is-active nginx certbot.timer
free -h
swapon --show
df -h /
