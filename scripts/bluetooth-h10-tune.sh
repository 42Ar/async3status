#!/usr/bin/env bash
#
# bluetooth-h10-tune.sh
#
# Tunes BLE connection parameters in /etc/bluetooth/main.conf so that a
# Polar H10 heart-rate sensor maintains a stable, low-latency connection.
#
# These are NOT kernel/driver settings. main.conf is read by the BlueZ
# userspace daemon (bluetoothd). The values below are the connection
# parameters bluetoothd *requests* when a BLE link is set up; they are then
# sent over HCI to the controller and negotiated over the air with the device
# (the peripheral can also request its own update, so these bias rather than
# force the result). They apply globally to BLE connections handled by
# bluetoothd, not per-device -- the H10 is just what motivated the change.
#
# Settings applied:
#   MinConnectionInterval=16  -> 16 x 1.25ms = 20ms  (fastest poll interval)
#   MaxConnectionInterval=40  -> 40 x 1.25ms = 50ms  (slowest poll interval)
#   ConnectionLatency=0       -> peripheral may skip 0 events (lowest latency)
#   ConnectionSupervisionTimeout=500 -> 500 x 10ms = 5s before link dropped
#
# Net effect: the H10 is polled every 20-50ms with no allowed slave latency,
# so heart-rate samples arrive promptly while the 5s timeout tolerates brief
# dropouts before disconnecting.
#
# Run with root privileges (e.g. sudo). Restart bluetooth afterwards and
# reconnect the device for the new parameters to take effect:
#   sudo systemctl restart bluetooth
#
set -euo pipefail

CONF="/etc/bluetooth/main.conf"
MARKER_BEGIN="# async3status-h10 BEGIN"
MARKER_END="# async3status-h10 END"

if [[ $EUID -ne 0 ]]; then
    echo "This script must be run as root (try: sudo $0)" >&2
    exit 1
fi

if [[ ! -f "$CONF" ]]; then
    echo "Config not found: $CONF" >&2
    exit 1
fi

if grep -qF "$MARKER_BEGIN" "$CONF"; then
    echo "H10 tuning block already present in $CONF; nothing to do."
    exit 0
fi

BACKUP="${CONF}.bak.h10.$(date +%Y%m%d-%H%M%S)"
cp -p "$CONF" "$BACKUP"
echo "Backup created: $BACKUP"

cat >> "$CONF" <<EOF
$MARKER_BEGIN
MinConnectionInterval=16
MaxConnectionInterval=40
ConnectionLatency=0
ConnectionSupervisionTimeout=500
$MARKER_END
EOF

echo "Applied H10 tuning block to $CONF"
echo "Restart bluetooth to take effect: sudo systemctl restart bluetooth"
