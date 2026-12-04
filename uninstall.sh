#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

if (( EUID != 0 || $# != 0 )); then
    echo "Uso: sudo ./uninstall.sh" >&2
    exit 1
fi

unit=/etc/systemd/system/zebra-printserver.service
marker=/var/lib/zebra-printserver/managed-queue
if [[ -f "$unit" ]]; then
    systemctl disable --now zebra-printserver.service
    rm -- "$unit"
    systemctl daemon-reload
fi
if [[ -f "$marker" ]]; then
    systemctl start cups.service
    if lpstat -p zebra >/dev/null 2>&1; then
        lpadmin -x zebra
    fi
    rm -- "$marker"
    rmdir /var/lib/zebra-printserver
fi
rm -f -- /usr/local/lib/zebra-printserver/{zebra_printserver.py,test-label.zpl}
if [[ -d /usr/local/lib/zebra-printserver ]]; then
    rmdir /usr/local/lib/zebra-printserver
fi
echo "Desinstalado. Se conservan /etc/zebra-printserver.conf, CUPS, Avahi y los ajustes globales de CUPS."
