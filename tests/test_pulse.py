"""
Tests for the pulse (BLE heart rate) module.

Covers the BLE Heart Rate Measurement parser, the Pango renderer, and the
heart rate logger. The full run() loop requires a real BLE device and is
not tested here.
"""

import asyncio
import gzip
import json
import os

from async3status.modules.pulse import Pulse, _HeartRateLogger


class TestParseHr:
    """Tests for Pulse._parse_hr (BLE HR Measurement characteristic)."""

    def test_uint8_hr_no_flags(self):
        # flags=0x00: uint8 HR
        assert Pulse._parse_hr(bytes([0x00, 72])) == 72

    def test_uint16_hr(self):
        # flags=0x01: uint16 HR
        assert Pulse._parse_hr(bytes([0x01, 0xC8, 0x00])) == 200

    def test_uint16_hr_large_value(self):
        assert Pulse._parse_hr(bytes([0x01, 0xFF, 0x0F])) == 4095

    def test_other_flags_ignored(self):
        # flags with sensor contact / energy expended / RR bits set must
        # not affect the parsed heart rate.
        assert Pulse._parse_hr(bytes([0x1E, 72, 0x64, 0x00, 0x00, 0x04])) == 72

    def test_rr_trailing_bytes_ignored_uint16_hr(self):
        # flags=0x11: uint16 HR followed by RR interval bytes
        assert Pulse._parse_hr(bytes([0x11, 0x96, 0x00, 0x00, 0x04])) == 150


class TestRender:
    """Tests for Pulse._render (Pango markup output)."""

    def _make_module(self, mock_bar, **overrides):
        config = {"type": "pulse"}
        config.update(overrides)
        return Pulse(mock_bar, config)

    def test_connected_normal_hr(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        assert m._render() == "♥ 72"

    def test_connected_no_threshold_uses_plain(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160)
        m._hr = 140
        assert m._render() == "♥ 140"

    def test_high_hr_above_threshold_colored(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160, high_hr_color="red")
        m._hr = 170
        assert "foreground='red'" in m._render()
        assert "170" in m._render()

    def test_high_hr_at_threshold_not_colored(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160)
        m._hr = 160
        assert m._render() == "♥ 160"

    def test_disconnected(self, mock_bar):
        m = self._make_module(mock_bar, disconnected_color="gray")
        m._hr = None
        rendered = m._render()
        assert "foreground='gray'" in rendered
        assert "--" in rendered

    def test_custom_icon(self, mock_bar):
        m = self._make_module(mock_bar, icon="HR")
        m._hr = 72
        assert m._render().startswith("HR ")

    def test_custom_colors_high_hr(self, mock_bar):
        m = self._make_module(
            mock_bar, high_hr_threshold=100, high_hr_color="#FF00FF"
        )
        m._hr = 120
        rendered = m._render()
        assert "foreground='#FF00FF'" in rendered

    def test_update_calls_bar_notify(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        mock_bar.update_event.clear()
        m.update(m._render())
        assert mock_bar.update_event.is_set()
        assert m.block["full_text"] == "♥ 72"
        assert m.block["markup"] == "pango"

    def test_update_dedup_no_notify_on_unchanged(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        m.update(m._render())
        mock_bar.update_event.clear()
        m.update(m._render())
        assert not mock_bar.update_event.is_set()


class TestHeartRateLogger:
    """Tests for _HeartRateLogger (rotating gzip JSONL output)."""

    @staticmethod
    async def _drain(logger, readings):
        """Run the logger, submit readings, and stop it cleanly."""
        task = asyncio.create_task(logger.run())
        # Let the writer task start consuming before submitting.
        await asyncio.sleep(0.02)
        for timestamp, bpm in readings:
            logger.submit(timestamp, bpm)
        # Give the writer time to drain the queue.
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    @staticmethod
    def _read_all(directory):
        """Return all logged records across files, in chronological order."""
        files = sorted(
            directory.glob("*.jsonl.gz"), key=os.path.getmtime
        )
        records = []
        for path in files:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                records.extend(json.loads(line) for line in fh)
        return files, records

    async def test_writes_records_as_jsonl(self, tmp_path):
        logger = _HeartRateLogger(tmp_path, max_lines=100)
        await self._drain(logger, [(1000.0, 60), (1001.0, 61)])
        files, records = self._read_all(tmp_path)
        assert len(files) == 1
        assert records == [
            {"t": 1000.0, "bpm": 60},
            {"t": 1001.0, "bpm": 61},
        ]

    async def test_filename_pattern(self, tmp_path):
        logger = _HeartRateLogger(tmp_path, max_lines=100)
        await self._drain(logger, [(1000.0, 60)])
        files, _ = self._read_all(tmp_path)
        assert len(files) == 1
        name = files[0].name
        assert name.startswith("hr-")
        assert name.endswith(".jsonl.gz")

    async def test_rotation_at_threshold(self, tmp_path):
        logger = _HeartRateLogger(tmp_path, max_lines=3)
        readings = [(1000.0 + i, 60 + i) for i in range(7)]
        await self._drain(logger, readings)
        files, records = self._read_all(tmp_path)
        # 7 readings with max 3 per file -> 3 files (3 + 3 + 1).
        assert len(files) == 3
        assert [r["bpm"] for r in records] == [60, 61, 62, 63, 64, 65, 66]

    async def test_rotated_files_have_unique_names(self, tmp_path):
        logger = _HeartRateLogger(tmp_path, max_lines=1)
        await self._drain(logger, [(1000.0, 60), (1001.0, 61), (1002.0, 62)])
        files, records = self._read_all(tmp_path)
        # Rapid rotation within the same second must not collide or merge.
        assert len(files) == 3
        assert len({f.name for f in files}) == 3
        assert [r["bpm"] for r in records] == [60, 61, 62]

    async def test_creates_directory(self, tmp_path):
        target = tmp_path / "nested" / "pulse"
        logger = _HeartRateLogger(target, max_lines=100)
        await self._drain(logger, [(1000.0, 60)])
        assert target.is_dir()
        _, records = self._read_all(target)
        assert records == [{"t": 1000.0, "bpm": 60}]
