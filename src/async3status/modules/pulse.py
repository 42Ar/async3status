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
    from bleak.backends.device import BLEDevice
except ImportError:
    BleakClient = None
    BleakScanner = None
    BLEDevice = None

try:
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus
except ImportError:
    MessageBus = None
    BusType = None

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
    - disconnected_color (str): Pango color for the "--" shown when
        disconnected or not yet receiving data.
        Default: "gray"
    - high_hr_threshold (int): BPM above which the heart rate is highlighted.
        0 disables.
        Default: 0
    - high_hr_color (str): Pango color for high heart rate.
        Default: "red"
    - reconnect_interval (int): Seconds between reconnect attempts.
        Default: 3
    - scan_timeout (int): Seconds to scan for the device. Only used when
        the device is not already known to BlueZ; an already-connected
        device (e.g. after a bar restart) is reused directly without
        scanning.
        Default: 5
    - connect_timeout (int): Seconds to wait for connection and GATT service
        resolution. Must comfortably exceed the time the sensor needs to
        connect and resolve services; a Polar H10 typically needs ~14s, so
        the default leaves headroom.
        Default: 30
    - stale_timeout (int): Seconds without data before forcing reconnect.
        Default: 10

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
        self.high_hr_threshold = cfg.get("high_hr_threshold", 0)
        self.high_hr_color = cfg.get("high_hr_color", "red")
        self.reconnect_interval = cfg.get("reconnect_interval", 3)
        self.scan_timeout = cfg.get("scan_timeout", 5)
        self.connect_timeout = cfg.get("connect_timeout", 30)
        self.stale_timeout = cfg.get("stale_timeout", 10)

        self._hr = None
        self._last_data_time = 0.0
        self._force_reconnect = False

    @staticmethod
    def _parse_hr(data):
        """Parse the heart rate (BPM) from a BLE Heart Rate Measurement value.

        Bit 0 of the flags byte selects a uint16 (set) or uint8 (clear)
        heart rate field; the remaining fields of the characteristic are
        not used.
        """
        if data[0] & 0x01:
            return int.from_bytes(data[1:3], "little")
        return data[1]

    def _render(self):
        """Build the display string with Pango markup.

        Only two states are ever shown: the icon with the heart rate when
        connected and receiving data, otherwise the icon with "--".
        """
        if self._hr is not None:
            if self.high_hr_threshold and self._hr > self.high_hr_threshold:
                return f"{self.icon} <span foreground='{self.high_hr_color}'>{self._hr}</span>"
            return f"{self.icon} {self._hr}"
        return f"{self.icon} <span foreground='{self.disconnected_color}'>--</span>"

    def _do_update(self):
        """Called via call_soon_threadsafe from the BLE notification callback."""
        self.update(self._render())

    def _show_disconnected(self):
        """Clear the heart rate and render the disconnected state."""
        self._hr = None
        self.update(self._render())

    async def _device_from_bluez(self):
        """Return a BLEDevice built from BlueZ's existing record, or None.

        After a bar restart BlueZ keeps the sensor connected (BLE links to
        bonded devices are kept alive), so it stops advertising and a scan
        can no longer find it. BlueZ still exposes the device via its
        ObjectManager though, and bleak can connect straight to that device
        path (skipping discovery) and re-subscribe to notifications on the
        existing connection. This looks the device up by address and
        returns a ready-to-connect BLEDevice.

        No-op (returns None) if dbus-fast is unavailable or no address is
        configured.
        """
        if MessageBus is None or not self.address:
            return None

        mac = self.address.upper()
        bus = None
        device = None
        try:
            bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            intro = await bus.introspect("org.bluez", "/")
            root = bus.get_proxy_object("org.bluez", "/", intro)
            manager = root.get_interface("org.freedesktop.DBus.ObjectManager")
            objects = await manager.call_get_managed_objects()

            for path, ifaces in objects.items():
                dev = ifaces.get("org.bluez.Device1")
                if not dev:
                    continue
                addr = dev.get("Address")
                if not addr or addr.value.upper() != mac:
                    continue
                props = {k: v.value for k, v in dev.items()}
                device = BLEDevice(
                    self.address, props.get("Name"),
                    {"path": path, "props": props},
                )
                break
        except Exception:
            device = None
        finally:
            if bus is not None:
                try:
                    bus.disconnect()
                except Exception:
                    pass
        return device

    async def _find_device(self):
        """Return a BLEDevice ready to connect, or None if not found.

        Prefer BlueZ's existing record for the device (see
        _device_from_bluez): it works whether the device is advertising or
        already connected, and lets bleak connect without a scan. Fall back
        to an active scan only when BlueZ doesn't know the device yet, or
        when scanning by name (no address configured).
        """
        try:
            device = await self._device_from_bluez()
            if device is not None:
                return device

            if self.address:
                return await BleakScanner.find_device_by_address(
                    self.address, timeout=self.scan_timeout
                )

            name_lower = self.device_name.lower()

            def predicate(candidate, advertisement_data):
                name = candidate.name or advertisement_data.local_name or ""
                return name_lower in name.lower()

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
                    self._hr = self._parse_hr(data)
                except Exception:
                    return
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
        # Render the disconnected state immediately so the bar always has a
        # valid block, even before the first scan (or if bleak is missing).
        self._show_disconnected()

        if BleakClient is None:
            return

        while True:
            device = await self._find_device()
            if device is None:
                self._show_disconnected()
                await asyncio.sleep(self.reconnect_interval)
                continue

            try:
                await self._connect_and_stream(device)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

            self._show_disconnected()
            await asyncio.sleep(self.reconnect_interval)
