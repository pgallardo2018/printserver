#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

if (( EUID != 0 || $# > 1 )); then
    echo "Uso: sudo ./install.sh ['usb://Zebra/...']" >&2
    exit 1
fi

base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
app=/usr/local/lib/zebra-printserver
state=/var/lib/zebra-printserver
config=/etc/zebra-printserver.conf

apt-get update
apt-get install -y cups avahi-daemon python3
systemctl enable --now cups.service avahi-daemon.service

uri="${1:-}"
devices="$(lpinfo -v)"
mapfile -t zebra_uris < <(awk 'tolower($2) ~ /^usb:\/\/zebra/ {print $2}' <<< "$devices" | sort -u)
if [[ -n "$uri" ]]; then
    if ! printf '%s\n' "${zebra_uris[@]}" | grep -Fxq -- "$uri"; then
        echo "La URI indicada no coincide con una Zebra USB detectada por CUPS." >&2
        exit 1
    fi
elif (( ${#zebra_uris[@]} == 1 )); then
    uri="${zebra_uris[0]}"
elif (( ${#zebra_uris[@]} == 0 )); then
    echo "No se detectó una Zebra USB. Enciéndela, revisa el cable y vuelve a ejecutar el instalador." >&2
    exit 1
else
    printf 'Se detectó más de una Zebra. Ejecuta sudo ./install.sh pasando una de estas URI:\n' >&2
    printf '  %s\n' "${zebra_uris[@]}" >&2
    exit 1
fi

if [[ ! -f "$state/managed-queue" ]] && lpstat -p zebra >/dev/null 2>&1; then
    echo "Ya existe una cola zebra que este instalador no creó; no se modificó." >&2
    exit 1
fi

install -d -m 0755 "$state" "$app"
touch "$state/managed-queue"
if ! lpadmin -p zebra -E -v "$uri" -m raw -o printer-is-shared=true -o job-sheets-default=none,none; then
    echo "CUPS no pudo crear la cola RAW. Se requiere CUPS 2.4 con soporte de colas RAW." >&2
    exit 1
fi
cupsctl --share-printers

install -m 0644 "$base/zebra_printserver.py" "$base/test-label.zpl" "$app/"
if [[ ! -e "$config" ]]; then
    install -m 0600 "$base/zebra-printserver.conf" "$config"
fi
install -m 0644 "$base/zebra-printserver.service" /etc/systemd/system/zebra-printserver.service
systemctl daemon-reload
systemctl enable zebra-printserver.service
systemctl restart zebra-printserver.service

echo "Cola RAW zebra creada y compartida. Prueba con curl -f -X POST http://localhost:8080/test (puerto de fábrica)."
