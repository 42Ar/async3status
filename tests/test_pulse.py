"""
Tests for the pulse (BLE heart rate) module.

Covers the BLE Heart Rate Measurement parser and the Pango renderer.
The full run() loop requires a real BLE device and is not tested here.
"""

from async3status.modules.pulse import Pulse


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
        assert "busy" not in m._render()
