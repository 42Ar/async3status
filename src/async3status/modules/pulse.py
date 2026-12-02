"""
pulse.py

Live heart rate from a Polar H10 (or any BLE heart rate sensor) via the
standard Bluetooth Heart Rate Profile.
"""

import asyncio
import time

from async3status.base import Module

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    BleakClient = None
    BleakScanner = None

HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"


class Pulse(Module):
    """
    Displays live heart rate from a Polar H10 or any BLE HR sensor.

    Connects via the standard Bluetooth Heart Rate Profile and subscribes
    to heart rate measurement notifications. Automatically reconnects on
    disconnect or stale data.

    Configuration:

    - address (str): BLE MAC address of the device. If omitted, scans for
        a device whose name contains device_name.
        Default: None (scan by name)
    - device_name (str): Name to scan for when no address is configured.
        Default: "Polar H10"
    - icon (str): Icon prefix.
        Default: "♥"
    - disconnected_color (str): Pango color when disconnected/searching.
        Default: "gray"
    - no_contact_color (str): Pango color when sensor contact is lost.
        Default: "orange"
    - high_hr_threshold (int): BPM above which the heart rate is highlighted.
        0 disables.
        Default: 0
    - high_hr_color (str): Pango color for high heart rate.
        Default: "red"
    - busy_color (str): Pango color when device is busy (connected elsewhere).
        Default: "orange"
    - reconnect_interval (int): Seconds between reconnect attempts.
        Default: 3
    - scan_timeout (int): Seconds to scan for the device.
        Default: 5
    - connect_timeout (int): Seconds to wait for connection and GATT service
        resolution. Must comfortably exceed the time the sensor needs to
        connect and resolve services; a Polar H10 typically needs ~14s, so
        the default leaves headroom.
        Default: 30
    - stale_timeout (int): Seconds without data before forcing reconnect.
        Default: 10
    - show_rr (bool): Show RR intervals in milliseconds.
        Default: false

    Example:

        modules:
          - type: pulse
            address: "A1:B2:C3:D4:E5:F6"
            high_hr_threshold: 160
    """

    def __post_init__(self):
        cfg = self.config
        self.address = cfg.get("address")
        self.device_name = cfg.get("device_name", "Polar H10")
        self.icon = cfg.get("icon", "♥")
        self.disconnected_color = cfg.get("disconnected_color", "gray")
        self.no_contact_color = cfg.get("no_contact_color", "orange")
        self.high_hr_threshold = cfg.get("high_hr_threshold", 0)
        self.high_hr_color = cfg.get("high_hr_color", "red")
        self.busy_color = cfg.get("busy_color", "orange")
        self.reconnect_interval = cfg.get("reconnect_interval", 3)
        self.scan_timeout = cfg.get("scan_timeout", 5)
        self.connect_timeout = cfg.get("connect_timeout", 30)
        self.stale_timeout = cfg.get("stale_timeout", 10)
        self.show_rr = cfg.get("show_rr", False)

        self._hr = None
        self._contact = None
        self._rrs = []
        self._last_data_time = 0.0
        self._force_reconnect = False
        self._busy = False

    @staticmethod
    def _parse_hr(data):
        """
        Parse a BLE Heart Rate Measurement characteristic value.

        Returns (hr, contact, rr_intervals) where:
        - hr: int heart rate in BPM
        - contact: True/False if sensor contact supported, None if not
        - rr_intervals: list of float RR intervals in seconds
        """
        flags = data[0]
        hr_uint16 = flags & 0x01
        sensor_contact = (flags >> 1) & 0x03
        energy_expended = flags & 0x08
        rr_present = flags & 0x10

        idx = 1
        if hr_uint16:
            hr = int.from_bytes(data[idx:idx + 2], "little")
            idx += 2
        else:
            hr = data[idx]
            idx += 1

        contact = None
        if sensor_contact in (0b10, 0b11):
            contact = bool(sensor_contact & 0x01)

        if energy_expended:
            idx += 2

        rr_intervals = []
        if rr_present:
            while idx + 2 <= len(data):
                rr = int.from_bytes(data[idx:idx + 2], "little")
                rr_intervals.append(rr / 1024.0)
                idx += 2

        return hr, contact, rr_intervals

    def _render(self):
        """Build the display string with Pango markup."""
        if self._hr is not None and self._contact is not False:
            if self.high_hr_threshold and self._hr > self.high_hr_threshold:
                text = f"{self.icon} <span foreground='{self.high_hr_color}'>{self._hr}</span>"
            else:
                text = f"{self.icon} {self._hr}"
            if self.show_rr and self._rrs:
                rr_str = " ".join(f"{rr * 1000:.0f}" for rr in self._rrs)
                text += f" <span foreground='{self.disconnected_color}'>({rr_str})</span>"
            return text
        elif self._busy:
            return f"{self.icon} <span foreground='{self.busy_color}'>busy</span>"
        elif self._contact is False:
            return f"{self.icon} <span foreground='{self.no_contact_color}'>--</span>"
        else:
            return f"{self.icon} <span foreground='{self.disconnected_color}'>--</span>"

    def _do_update(self):
        """Called via call_soon_threadsafe from the BLE notification callback."""
        self.update(self._render())

    async def _find_device(self):
        """Return a BLEDevice or address string, or None.

        When an address is configured, return it directly for an instant
        connect without scanning. Otherwise scan by name.
        """
        if self.address:
            return self.address

        name_lower = self.device_name.lower()

        def predicate(device, advertisement_data):
            name = device.name or advertisement_data.local_name or ""
            return name_lower in name.lower()

        try:
            return await BleakScanner.find_device_by_filter(
                predicate, timeout=self.scan_timeout
            )
        except Exception:
            return None

    async def on_wake(self):
        """Force reconnection after system wake."""
        self._force_reconnect = True

    async def _connect_and_stream(self, device):
        """Connect to device, subscribe to HR notifications, stream until disconnect.

        Returns normally when the connection drops or stale timeout fires.
        Raises on errors that should trigger a full reconnect cycle.
        """
        async with BleakClient(device, timeout=self.connect_timeout) as client:
            loop = asyncio.get_running_loop()
            self._force_reconnect = False
            self._last_data_time = time.time()

            def on_hr(characteristic, data):
                try:
                    hr, contact, rrs = self._parse_hr(data)
                except Exception:
                    return
                self._hr = hr
                self._contact = contact
                self._rrs = rrs
                self._last_data_time = time.time()
                loop.call_soon_threadsafe(self._do_update)

            await client.start_notify(HR_MEASUREMENT_UUID, on_hr)

            while client.is_connected and not self._force_reconnect:
                await asyncio.sleep(1)
                if self._hr is not None and \
                        (time.time() - self._last_data_time) > self.stale_timeout:
                    break

            try:
                await client.stop_notify(HR_MEASUREMENT_UUID)
            except Exception:
                pass

    async def run(self):
        if BleakClient is None:
            self.update(f"{self.icon} <span foreground='red'>no bleak</span>")
            return

        while True:
            device = await self._find_device()
            if device is None:
                self._hr = None
                self._busy = False
                self.update(self._render())
                await asyncio.sleep(self.reconnect_interval)
                continue

            self._hr = None
            self._contact = None
            self._busy = False
            self.update(self._render())

            try:
                await self._connect_and_stream(device)
                self._busy = False
            except asyncio.CancelledError:
                raise
            except Exception as e:
                err = str(e).lower()
                if "discover services" in err or "device disconnected" in err:
                    self._busy = True
                else:
                    self._busy = False

            self._hr = None
            self.update(self._render())
            await asyncio.sleep(self.reconnect_interval)
