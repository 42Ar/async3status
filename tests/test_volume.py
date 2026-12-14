"""
Tests for the volume module's failure behaviour.
"""

import asyncio
import time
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


class FlakyPulse:
    """Pulse stand-in whose default sink is missing on the first check.

    State is shared between the worker-thread and main-loop connections,
    so the class attributes are reset by the autouse fixture below.
    """

    callback = None
    first_check = True

    def __init__(self, name):
        pass

    def event_mask_set(self, *args):
        pass

    def event_callback_set(self, callback):
        type(self).callback = callback

    def event_listen(self):
        while True:
            time.sleep(1)

    def server_info(self):
        if self.first_check:
            return SimpleNamespace(default_sink_name="auto_null")
        return SimpleNamespace(default_sink_name="default")

    def get_sink_by_name(self, name):
        if self.first_check:
            self.first_check = False
            raise pulsectl.PulseIndexError(name)
        return SimpleNamespace(mute=False, volume=SimpleNamespace(value_flat=0.42))


@pytest.fixture(autouse=True)
def reset_flaky_pulse():
    FlakyPulse.callback = None
    FlakyPulse.first_check = True
    yield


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

    async def test_missing_sink_shows_question_mark_and_recovers_on_event(
            self, mock_bar, monkeypatch, run_module):
        monkeypatch.setattr(pulsectl, "Pulse", FlakyPulse)
        module = Volume(mock_bar, {"type": "volume"})

        async with run_module(module):
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
            assert module.block["full_text"] == "🔊 ?"

            mock_bar.update_event.clear()
            FlakyPulse.callback(None)
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
            assert module.block["full_text"] == "🔊 42%"

    async def test_missing_sink_recovers_via_timeout(
            self, mock_bar, monkeypatch, run_module):
        monkeypatch.setattr(pulsectl, "Pulse", FlakyPulse)
        module = Volume(mock_bar, {"type": "volume", "retry_interval": 0.05})

        async with run_module(module):
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
            assert module.block["full_text"] == "🔊 ?"

            mock_bar.update_event.clear()
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
            assert module.block["full_text"] == "🔊 42%"
