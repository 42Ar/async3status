"""
duration.py

Parsing of human-written durations, shared by modules that take a duration
as a config value or IPC argument.
"""

import re

# "1h30m15s", with any part optional and an optional leading sign.
_UNIT_PATTERN = re.compile(
    r"^(?P<sign>[-+])?"
    r"(?:(?P<hours>\d+(?:\.\d+)?)h)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)m)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)s)?$",
    re.IGNORECASE,
)

# "1:30" meaning one hour and thirty minutes.
_CLOCK_PATTERN = re.compile(r"^(?P<sign>[-+])?(?P<hours>\d+):(?P<minutes>\d{1,2})$")


def parse_duration(text):
    """Parse a duration into seconds.

    Accepted forms, each with an optional leading ``-`` or ``+``:

    - unit suffixes, any subset in order: ``1h``, ``90m``, ``45s``, ``1h30m15s``
    - clock notation: ``1:30`` (one hour thirty)
    - a bare number, interpreted as hours: ``2``, ``0.5``

    Returns the duration in seconds as a float, or None if the input cannot
    be parsed.
    """
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text:
        return None

    match = _CLOCK_PATTERN.match(text)
    if match:
        total = float(match.group("hours")) * 3600 + float(match.group("minutes")) * 60
        return -total if match.group("sign") == "-" else total

    match = _UNIT_PATTERN.match(text)
    if match and any(match.group(k) for k in ("hours", "minutes", "seconds")):
        total = (
            float(match.group("hours") or 0) * 3600
            + float(match.group("minutes") or 0) * 60
            + float(match.group("seconds") or 0)
        )
        return -total if match.group("sign") == "-" else total

    try:
        return float(text) * 3600  # bare number means hours
    except ValueError:
        return None
