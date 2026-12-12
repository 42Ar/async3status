"""
Tests for the shared duration parser.
"""

import pytest

from async3status.duration import parse_duration


HOUR = 3600


class TestUnitSuffixes:
    @pytest.mark.parametrize("text,expected", [
        ("1h", HOUR),
        ("1h30m", 5400),
        ("90m", 5400),
        ("45s", 45),
        ("1h30m15s", 5415),
        ("1.5h", 5400),
        ("0.25h", 900),
        ("1H30M", 5400),
    ])
    def test_valid(self, text, expected):
        assert parse_duration(text) == pytest.approx(expected)


class TestClockNotation:
    @pytest.mark.parametrize("text,expected", [
        ("1:30", 5400),
        ("0:05", 300),
        ("12:00", 12 * HOUR),
        ("100:30", 100 * HOUR + 1800),
    ])
    def test_valid(self, text, expected):
        assert parse_duration(text) == pytest.approx(expected)

    @pytest.mark.parametrize("text", ["1:300", "1:", ":30", "1:2:3"])
    def test_invalid(self, text):
        assert parse_duration(text) is None


class TestBareNumbers:
    @pytest.mark.parametrize("text,expected", [
        ("2", 2 * HOUR),
        ("0.5", 1800),
        ("0", 0),
        ("-1", -HOUR),
    ])
    def test_interpreted_as_hours(self, text, expected):
        assert parse_duration(text) == pytest.approx(expected)


class TestSigns:
    @pytest.mark.parametrize("text,expected", [
        ("-2h", -2 * HOUR),
        ("+30m", 1800),
        ("-1:30", -5400),
        ("+1:30", 5400),
        ("-1h30m", -5400),
    ])
    def test_sign_applies_to_whole_duration(self, text, expected):
        assert parse_duration(text) == pytest.approx(expected)


class TestWhitespaceAndInvalid:
    def test_surrounding_whitespace_is_stripped(self):
        assert parse_duration("  1h30m  ") == pytest.approx(5400)

    @pytest.mark.parametrize("text", [
        "", "   ", "abc", "1x", "+", "-", "h", "m", "1h2", "30m 15s", "1,5h",
    ])
    def test_invalid_returns_none(self, text):
        assert parse_duration(text) is None

    @pytest.mark.parametrize("value", [None, 90, 1.5, [], {"h": 1}])
    def test_non_string_returns_none(self, value):
        assert parse_duration(value) is None
