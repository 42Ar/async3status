import asyncio
import json
import os
import time
from pathlib import Path

from async3status.base import Module
from async3status.duration import parse_duration


class Timetracker(Module):
    """
    Flex-time / overtime tracker.

    A balance of "time still to work" grows continuously at
    ``hours_per_day`` per day (i.e. ``hours_per_day / 24`` per wall-clock
    hour), around the clock. While the tracker is clocked in, real time is
    subtracted at 1x *in addition* to the credit still accruing, so the
    effective rate while working is::

        hours_per_day / 86400 - 1   (credit seconds per real second)

    With ``hours_per_day: 8`` the balance therefore drops by 40 minutes per
    hour worked and rises by 20 minutes per hour not worked. Working exactly
    the configured average leaves the balance unchanged over time:

    - balance > 0: work owed
    - balance < 0: overtime

    The tracker is toggled over IPC (no mouse click support in the bar, see
    README), and the icon changes while clocked in.

    Accruing, redrawing and storing all happen in ``tick()``, the module's
    only mutator, so the state file always holds exactly the balance that
    is on the bar together with the instant it was accrued to. Downtime is
    therefore credited as idle time on the next start, while a restart
    always comes up clocked out.

    Time the system spends asleep counts as clocked-out time: on the
    first tick after waking, a running session is automatically clocked
    out and the whole gap since the last tick accrues at the idle rate,
    exactly as if the tracker had been clocked out all along. Sleep while
    async3status is not running is part of the downtime gap and is
    credited the same way.

    Problems are not papered over: a state file that cannot be read, a
    balance that cannot be written, a format string with an unknown
    placeholder or a clock that jumped backwards all raise.

    Configuration:

    - hours_per_day (float): Average worktime per day. Default: 8
    - state_file (str): Where to persist the balance.
        Default: "$XDG_STATE_HOME/async3status/<name>.json"
    - interval (float): Redraw and save interval in seconds. Default: 30
    - format (str): Output format.
        Default: "{icon} {sign}{hours}:{minutes:02d}"
        Placeholders, all describing the current balance: {icon}, {sign},
        {hours}, {minutes}, {seconds}. The latter three are the parts of
        the absolute balance, truncated towards zero.
    - working_icon (str): Icon while clocked in. Default: "▶"
    - idle_icon (str): Icon while clocked out. Default: "⏸"
    - positive_color (str): Pango color when work is owed.
        Default: "" (no color)
    - negative_color (str): Pango color when in overtime.
        Default: "" (no color)

    Example:

        modules:
          - type: timetracker
            name: worktime
            hours_per_day: 8
            format: "{icon} {sign}{hours}:{minutes:02d}"

    IPC commands:

        async3cmd module worktime toggle    # clock in / out
        async3cmd module worktime start
        async3cmd module worktime stop
        async3cmd module worktime reset     # balance back to zero
        async3cmd module worktime add 1h30m # increase work owed
        async3cmd module worktime sub 45m   # decrease work owed
        async3cmd module worktime set -2h   # set balance absolutely
        async3cmd module worktime update    # refresh / flush state
    """

    def __post_init__(self):
        cfg = self.config

        hours_per_day = float(cfg.get("hours_per_day", 8))
        if not 0 <= hours_per_day <= 24:
            raise ValueError(
                f"timetracker: hours_per_day must be between 0 and 24, got {hours_per_day}"
            )
        self.hours_per_day = hours_per_day
        # Credit seconds gained per real second, independent of clock-in state.
        self.accrual_rate = hours_per_day * 3600 / 86400

        self.interval = float(cfg.get("interval", 30))
        self.format = cfg.get("format", "{icon} {sign}{hours}:{minutes:02d}")
        self.working_icon = cfg.get("working_icon", "▶")
        self.idle_icon = cfg.get("idle_icon", "⏸")
        # Uncolored by default; set either option to a Pango color to opt in.
        self.positive_color = cfg.get("positive_color", "")
        self.negative_color = cfg.get("negative_color", "")
        self.state_file = Path(cfg.get("state_file") or self._default_state_file())

        # Not persisted: a restart always comes up clocked out.
        self.working = False
        # The balance in seconds of work owed (negative means overtime) and
        # the instant it was accrued to are one value: the balance is only
        # true as of that instant. They are read together here and from
        # then on only ever written together, by tick().
        self.balance, self.accrued_at = self._read_state()

    def _default_state_file(self):
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "state"
        )
        return os.path.join(base, "async3status", f"{self.name}.json")

    def _read_state(self):
        """Read the (balance, accrued at) pair the previous run left behind."""
        try:
            with open(self.state_file, "r") as f:
                state = json.load(f)
        except FileNotFoundError:
            return 0.0, time.time()
        stamp = state["accrued_at"] if "accrued_at" in state else state["updated_at"]
        # "updated_at" is the previous name of the timestamp, still written
        # by running instances of the older code.
        return float(state["balance"]), float(stamp)

    def tick(self, adjust=0.0, absolute=None, working=None, slept=False):
        """Advance the tracker, store it and show it. The only mutator.

        Accrues the time since the last tick, applies the requested
        change, then writes the state file and the bar text. Keeping all
        of that in one place is what guarantees that the file holds
        exactly the balance being displayed, accrued to exactly the
        instant stored next to it.

        - adjust: seconds to add to the balance on top of the accrual.
        - absolute: balance to use instead of the accrued one, for the
          commands that set it outright.
        - working: clock in or out, after accruing at the previous rate.
        - slept: the system was asleep since some point after the last
          tick (on_wake passes this). The session counts as ended by the
          sleep, so the gap accrues at the clocked-out rate and the
          tracker comes up clocked out.
        """
        now = time.time()
        elapsed = now - self.accrued_at
        if elapsed < 0:
            raise RuntimeError(
                f"clock jumped {-elapsed:.3f}s backwards, "
                f"balance of {self.balance}s is newer than now"
            )
        if slept:
            working = False  # the session ended with the sleep

        # The gap settles at the rate that was in force during it: the
        # still-running session, or the clocked-out rate across a sleep.
        rate = self.accrual_rate - 1 if self.working and not slept else self.accrual_rate
        accrued = self.balance + elapsed * rate if absolute is None else absolute
        self.balance = accrued + adjust
        self.accrued_at = now
        if working is not None:
            self.working = working

        # Render before storing so a bad format string cannot leave a
        # balance in the file that was never shown.
        text = self.render()
        tmp = f"{self.state_file}.tmp"
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w") as f:
            json.dump({"balance": self.balance, "accrued_at": self.accrued_at}, f)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_file)
        self.update(text)

    def render(self):
        """Build the output text for the current balance."""
        # Truncate towards zero so a balance of -0:00:30 does not read as -1:00.
        total = int(abs(self.balance))
        text = self.format.format(
            icon=self.working_icon if self.working else self.idle_icon,
            sign="-" if self.balance < 0 else "+",
            hours=total // 3600,
            minutes=(total % 3600) // 60,
            seconds=total % 60,
        )

        color = self.negative_color if self.balance < 0 else self.positive_color
        if color:
            text = f"<span foreground='{color}'>{text}</span>"
        return text

    async def on_wake(self):
        """Clock out and settle the sleep gap as clocked-out time."""
        self.tick(slept=True)

    async def handle_ipc(self, command: str):
        parts = command.split(None, 1)
        if not parts:
            return
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "toggle":
            self.tick(working=not self.working)
        elif cmd in ("start", "in", "clockin"):
            self.tick(working=True)
        elif cmd in ("stop", "out", "clockout"):
            self.tick(working=False)
        elif cmd in ("add", "sub", "set", "reset"):
            # A reset is just setting the balance to zero.
            delta = 0.0 if cmd == "reset" else parse_duration(arg)
            if delta is None:
                return  # not an internal error: the argument was unusable
            if cmd == "add":
                self.tick(adjust=delta)
            elif cmd == "sub":
                self.tick(adjust=-delta)
            else:
                self.tick(absolute=delta)
        else:
            # "update" and anything unknown: publish the current state.
            self.tick()

    async def run(self):
        while True:
            self.tick()
            await asyncio.sleep(self.interval)

