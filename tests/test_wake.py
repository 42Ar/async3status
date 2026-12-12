"""
Tests for the wake event system.
"""

import asyncio
import pytest
from unittest.mock import patch

from async3status.bar import Bar
from async3status.modules.clock import Clock


class TestClockOnWake:
    """Tests for Clock module on_wake functionality."""

    @pytest.fixture
    def clock_module(self, mock_bar):
        config = {"type": "clock", "format": "%H:%M:%S"}
        return Clock(mock_bar, config)

    def test_clock_post_init_sets_format(self, clock_module):
        """Test that __post_init__ sets fmt and interval."""
        assert clock_module.fmt == "%H:%M:%S"
        assert clock_module.interval == 1  # Seconds format -> 1 second interval

    def test_clock_post_init_minute_format(self, mock_bar):
        """Test that minute format sets correct interval."""
        config = {"type": "clock", "format": "%H:%M"}
        clock = Clock(mock_bar, config)
        assert clock.interval == 60  # Minute format -> 60 second interval

    async def test_clock_on_wake_updates_time(self, clock_module, mock_bar):
        """Test that on_wake() updates the clock display."""
        await clock_module.on_wake()

        assert clock_module.block["full_text"] is not None
        assert ":" in clock_module.block["full_text"]  # Time format contains colons
        assert mock_bar.update_event.is_set()


class TestWakeToggle:
    """Wake support is optional: enabled by default, `wake: false` disables it."""

    @pytest.fixture
    def make_bar(self, tmp_path):
        def _make(config_extra=""):
            config = tmp_path / "config.yaml"
            config.write_text(f"socket: {tmp_path}/sock\nmodules: []\n{config_extra}")
            return Bar(str(config))
        return _make

    @staticmethod
    def failing_listener():
        async def wake_listener():
            raise RuntimeError("no dbus-fast")
        return wake_listener

    def test_wake_defaults_to_enabled(self, make_bar):
        assert make_bar().wake is True

    def test_wake_config_option(self, make_bar):
        assert make_bar("wake: false\n").wake is False

    async def test_failing_wake_listener_takes_down_the_bar(self, make_bar):
        """Setup failures are fatal: the bar should not run half-blind."""
        bar = make_bar()  # wake enabled by default
        bar.wake_listener = self.failing_listener()
        task = asyncio.create_task(bar.run())
        with pytest.raises(RuntimeError, match="no dbus-fast"):
            await asyncio.wait_for(task, timeout=1.0)

    async def test_wake_config_disabled_does_not_start_the_listener(self, make_bar):
        bar = make_bar("wake: false\n")
        bar.wake_listener = self.failing_listener()
        task = asyncio.create_task(bar.run())
        try:
            await asyncio.sleep(0.1)
            assert not task.done()
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def test_wake_listener_runs_by_default(self, make_bar):
        bar = make_bar()
        started = asyncio.Event()

        async def wake_listener():
            started.set()
            await asyncio.Future()  # Run forever

        bar.wake_listener = wake_listener
        task = asyncio.create_task(bar.run())
        try:
            await asyncio.wait_for(started.wait(), timeout=1.0)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


class TestIPC:
    """Tests for IPC command handling."""

    @pytest.fixture
    def bar_with_socket(self, tmp_path):
        """Create a minimal Bar instance with a test socket path."""
        from async3status.modules.static import Static

        with patch.object(Bar, '__init__', lambda self, path: None):
            bar = Bar.__new__(Bar)
            bar.modules = []
            bar.update_event = asyncio.Event()
            bar.socket_path = str(tmp_path / "test.sock")

        # Add a test module
        module = Static(bar, {"type": "static", "name": "testmod", "text": "test"})
        bar.modules.append(module)

        return bar

    async def test_ipc_valid_command(self, bar_with_socket):
        """Test that valid IPC command returns 'ok' response."""
        bar = bar_with_socket

        # Start the IPC server
        server_task = asyncio.create_task(bar.ipc_server())
        await asyncio.sleep(0.05)  # Let server start

        try:
            # Connect and send valid command
            reader, writer = await asyncio.open_unix_connection(bar.socket_path)
            writer.write(b"module testmod update\n")
            await writer.drain()
            writer.write_eof()

            # Read response
            response = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            assert response == b"ok\n"

            writer.close()
            await writer.wait_closed()
        finally:
            server_task.cancel()
            try:
                await server_task
            except asyncio.CancelledError:
                pass

    async def test_ipc_invalid_format(self, bar_with_socket):
        """Test that malformed command returns error."""
        bar = bar_with_socket

        # Start the IPC server
        server_task = asyncio.create_task(bar.ipc_server())
        await asyncio.sleep(0.05)

        try:
            reader, writer = await asyncio.open_unix_connection(bar.socket_path)
            writer.write(b"invalid command\n")
            await writer.drain()
            writer.write_eof()

            response = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            assert response.startswith(b"error:")
            assert b"usage:" in response

            writer.close()
            await writer.wait_closed()
        finally:
            server_task.cancel()
            try:
                await server_task
            except asyncio.CancelledError:
                pass

    async def test_ipc_module_not_found(self, bar_with_socket):
        """Test that command to nonexistent module returns error."""
        bar = bar_with_socket

        # Start the IPC server
        server_task = asyncio.create_task(bar.ipc_server())
        await asyncio.sleep(0.05)

        try:
            reader, writer = await asyncio.open_unix_connection(bar.socket_path)
            writer.write(b"module nonexistent update\n")
            await writer.drain()
            writer.write_eof()

            response = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            assert response.startswith(b"error:")
            assert b"nonexistent" in response
            assert b"not found" in response

            writer.close()
            await writer.wait_closed()
        finally:
            server_task.cancel()
            try:
                await server_task
            except asyncio.CancelledError:
                pass

    async def test_ipc_empty_line(self, bar_with_socket):
        """Test that empty line is handled gracefully."""
        bar = bar_with_socket

        # Start the IPC server
        server_task = asyncio.create_task(bar.ipc_server())
        await asyncio.sleep(0.05)

        try:
            reader, writer = await asyncio.open_unix_connection(bar.socket_path)
            writer.write(b"\n")
            await writer.drain()
            writer.write_eof()

            # Should get error response for empty/malformed command
            response = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            assert response.startswith(b"error:")

            writer.close()
            await writer.wait_closed()
        finally:
            server_task.cancel()
            try:
                await server_task
            except asyncio.CancelledError:
                pass
