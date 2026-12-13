#!/usr/bin/env bash
# Lets phones of the home network reach the launcher (Settings > Cast from the phone).
#   cast-firewall.sh allow|remove        as root
# Being found (UDP 1900) is allowed by ufw from the start; firewalld needs it too.
set -euo pipefail

PORT=48010
NETWORKS=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16)

case "${1:-}" in
    allow|remove) ;;
    *) echo "Usage: $0 allow|remove" >&2; exit 2 ;;
esac

if command -v ufw >/dev/null && grep -qi '^ENABLED=yes' "${UFW_CONF:-/etc/ufw/ufw.conf}" 2>/dev/null; then
    for net in "${NETWORKS[@]}"; do
        if [ "$1" = allow ]; then
            ufw allow proto tcp from "$net" to any port "$PORT"
        else
            ufw delete allow proto tcp from "$net" to any port "$PORT" || true
        fi
    done
fi

if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    [ "$1" = allow ] && change=add || change=remove
    for net in "${NETWORKS[@]}"; do
        for where in "tcp $PORT" "udp 1900"; do
            read -r protocol port <<< "$where"
            rule="rule family=\"ipv4\" source address=\"$net\" port port=\"$port\" protocol=\"$protocol\" accept"
            firewall-cmd --permanent "--$change-rich-rule=$rule"
        done
    done
    firewall-cmd --reload
fi
