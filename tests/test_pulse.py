"""
Tests for the pulse (BLE heart rate) module.

Covers the BLE Heart Rate Measurement parser and the Pango renderer.
The full run() loop requires a real BLE device and is not tested here.
"""

import pytest

from async3status.modules.pulse import Pulse


class TestParseHr:
    """Tests for Pulse._parse_hr (BLE HR Measurement characteristic)."""

    def test_uint8_hr_no_flags(self):
        # flags=0x00: uint8 HR, no sensor contact, no EE, no RR
        data = bytes([0x00, 72])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert contact is None
        assert rrs == []

    def test_uint16_hr(self):
        # flags=0x01: uint16 HR
        data = bytes([0x01, 0xC8, 0x00])  # 200
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 200
        assert contact is None
        assert rrs == []

    def test_uint16_hr_large_value(self):
        data = bytes([0x01, 0xFF, 0x0F])  # 4095
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 4095

    def test_sensor_contact_supported_detected(self):
        # sensor contact bits = 0b10 (supported, not detected)
        data = bytes([0x04, 72])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert contact is False

    def test_sensor_contact_supported_detected_true(self):
        # sensor contact bits = 0b11 (supported, detected)
        data = bytes([0x06, 72])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert contact is True

    def test_sensor_contact_not_supported(self):
        # sensor contact bits = 0b00 (not supported)
        data = bytes([0x00, 72])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert contact is None

    def test_energy_expended(self):
        # flags=0x08: energy expended present
        data = bytes([0x08, 72, 0x64, 0x00])  # EE=100
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert rrs == []

    def test_rr_intervals(self):
        # flags=0x10: RR present, uint8 HR
        # RR value 0x0400 = 1024 -> 1.0 second
        data = bytes([0x10, 72, 0x00, 0x04])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert len(rrs) == 1
        assert rrs[0] == pytest.approx(1.0)

    def test_multiple_rr_intervals(self):
        # flags=0x10: RR present, two intervals
        # 0x00 0x04 = 1024 -> 1.0s, 0x00 0x08 = 2048 -> 2.0s
        data = bytes([0x10, 72, 0x00, 0x04, 0x00, 0x08])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 72
        assert len(rrs) == 2
        assert rrs[0] == pytest.approx(1.0)
        assert rrs[1] == pytest.approx(2.0)

    def test_all_flags_combined(self):
        # flags=0x1F: uint16 HR, sensor contact detected, EE, RR
        # HR=150 (0x96 0x00), EE=50 (0x32 0x00), RR=768 (0x00 0x03) -> 0.75s
        data = bytes([0x1F, 0x96, 0x00, 0x32, 0x00, 0x00, 0x03])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 150
        assert contact is True
        assert len(rrs) == 1
        assert rrs[0] == pytest.approx(0.75)

    def test_rr_with_uint16_hr(self):
        # flags=0x11: uint16 HR + RR
        data = bytes([0x11, 0x96, 0x00, 0x00, 0x04])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert hr == 150
        assert len(rrs) == 1
        assert rrs[0] == pytest.approx(1.0)

    def test_rr_value_sub_resolution(self):
        # RR = 512 -> 0.5 seconds
        data = bytes([0x10, 72, 0x00, 0x02])
        hr, contact, rrs = Pulse._parse_hr(data)
        assert rrs[0] == pytest.approx(0.5)


class TestRender:
    """Tests for Pulse._render (Pango markup output)."""

    def _make_module(self, mock_bar, **overrides):
        config = {"type": "pulse"}
        config.update(overrides)
        return Pulse(mock_bar, config)

    def test_connected_normal_hr(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        m._contact = True
        assert m._render() == "♥ 72"

    def test_connected_no_threshold_uses_plain(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160)
        m._hr = 140
        m._contact = True
        assert m._render() == "♥ 140"

    def test_high_hr_above_threshold_colored(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160, high_hr_color="red")
        m._hr = 170
        m._contact = True
        assert "foreground='red'" in m._render()
        assert "170" in m._render()

    def test_high_hr_at_threshold_not_colored(self, mock_bar):
        m = self._make_module(mock_bar, high_hr_threshold=160)
        m._hr = 160
        m._contact = True
        assert m._render() == "♥ 160"

    def test_contact_lost(self, mock_bar):
        m = self._make_module(mock_bar, no_contact_color="orange")
        m._hr = 72
        m._contact = False
        rendered = m._render()
        assert "foreground='orange'" in rendered
        assert "--" in rendered

    def test_disconnected(self, mock_bar):
        m = self._make_module(mock_bar, disconnected_color="gray")
        m._hr = None
        m._contact = None
        rendered = m._render()
        assert "foreground='gray'" in rendered
        assert "--" in rendered

    def test_custom_icon(self, mock_bar):
        m = self._make_module(mock_bar, icon="HR")
        m._hr = 72
        m._contact = True
        assert m._render().startswith("HR ")

    def test_show_rr_intervals(self, mock_bar):
        m = self._make_module(mock_bar, show_rr=True)
        m._hr = 72
        m._contact = True
        m._rrs = [1.0, 0.5]
        rendered = m._render()
        # RR shown in milliseconds inside parentheses
        assert "(1000 500)" in rendered

    def test_show_rr_disabled_by_default(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        m._contact = True
        m._rrs = [1.0]
        assert "(" not in m._render()

    def test_hr_present_contact_none_renders_hr(self, mock_bar):
        # contact=None (not supported) should still show the HR
        m = self._make_module(mock_bar)
        m._hr = 72
        m._contact = None
        assert m._render() == "♥ 72"

    def test_custom_colors_high_hr(self, mock_bar):
        m = self._make_module(
            mock_bar, high_hr_threshold=100, high_hr_color="#FF00FF"
        )
        m._hr = 120
        m._contact = True
        rendered = m._render()
        assert "foreground='#FF00FF'" in rendered

    def test_update_calls_bar_notify(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        m._contact = True
        mock_bar.update_event.clear()
        m.update(m._render())
        assert mock_bar.update_event.is_set()
        assert m.block["full_text"] == "♥ 72"
        assert m.block["markup"] == "pango"

    def test_update_dedup_no_notify_on_unchanged(self, mock_bar):
        m = self._make_module(mock_bar)
        m._hr = 72
        m._contact = True
        m.update(m._render())
        mock_bar.update_event.clear()
        m.update(m._render())
        assert not mock_bar.update_event.is_set()

    def test_busy_state_shows_busy(self, mock_bar):
        m = self._make_module(mock_bar, busy_color="orange")
        m._busy = True
        rendered = m._render()
        assert "busy" in rendered
        assert "foreground='orange'" in rendered

    def test_busy_overrides_disconnected(self, mock_bar):
        m = self._make_module(mock_bar)
        m._busy = True
        m._hr = None
        # busy should take priority over disconnected
        assert "busy" in m._render()

    def test_not_busy_shows_disconnected(self, mock_bar):
        m = self._make_module(mock_bar)
        m._busy = False
        m._hr = None
        assert "--" in m._render()
        assert "busy" not in m._render()
