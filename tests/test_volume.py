"""
Tests for the volume module's failure behaviour.
"""

import asyncio
from types import SimpleNamespace

import pulsectl
import pytest

from async3status.modules.volume import Volume


class FakePulse:
    """Pulse stand-in: reporting works, event listening dies."""

    def __init__(self, name):
        pass

    def event_mask_set(self, *args):
        pass

    def event_callback_set(self, callback):
        pass

    def event_listen(self):
        raise OSError("event listener died")

    def server_info(self):
        return SimpleNamespace(default_sink_name="default")

    def get_sink_by_name(self, name):
        return SimpleNamespace(mute=False, volume=SimpleNamespace(value_flat=0.42))


class DeadPulse:
    """Pulse stand-in that cannot connect at all."""

    def __init__(self, name):
        raise OSError("connection refused")


class TestVolume:
    async def test_volume_is_displayed(self, mock_bar, monkeypatch):
        monkeypatch.setattr(pulsectl, "Pulse", FakePulse)
        module = Volume(mock_bar, {"type": "volume"})

        task = asyncio.create_task(module.run())
        try:
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        assert module.block["full_text"] == "🔊 42%"

    async def test_event_listener_failure_is_surfaced(self, mock_bar, monkeypatch):
        """The worker thread hands its exception to the main loop."""
        monkeypatch.setattr(pulsectl, "Pulse", FakePulse)
        module = Volume(mock_bar, {"type": "volume"})

        with pytest.raises(OSError, match="event listener died"):
            await asyncio.wait_for(module.run(), timeout=1.0)

    async def test_pulse_connection_failure_is_surfaced(self, mock_bar, monkeypatch):
        monkeypatch.setattr(pulsectl, "Pulse", DeadPulse)
        module = Volume(mock_bar, {"type": "volume"})

        with pytest.raises(OSError, match="connection refused"):
            await asyncio.wait_for(module.run(), timeout=1.0)
