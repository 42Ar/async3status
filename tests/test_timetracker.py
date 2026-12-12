"""
Tests for the timetracker module.
"""

import ast
import asyncio
import inspect
import json
import time
from pathlib import Path

import pytest

from async3status.modules.timetracker import Timetracker


HOUR = 3600


@pytest.fixture
def make_module(mock_bar, tmp_path):
    """Factory creating Timetracker modules sharing one state file."""
    state_file = tmp_path / "state" / "worktime.json"

    def _make(**overrides):
        config = {
            "type": "timetracker",
            "name": "worktime",
            "state_file": str(state_file),
            **overrides,
        }
        return Timetracker(mock_bar, config)

    _make.state_file = state_file
    return _make


class TestStatePair:
    """The balance and the time it was accrued at move as one value."""

    def test_written_in_one_place_and_always_together(self):
        """Structural guard: tick() is the only mutator of the state.

        Walks the module's own source so a future edit that assigns to
        self.balance, self.accrued_at or self.working somewhere else fails
        here.
        """
        source = inspect.getsource(Timetracker)
        tree = ast.parse(source).body[0]
        functions = [n for n in tree.body
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        # The walk must see every method, async ones included
        assert {f.name for f in functions} == {
            name for name, value in vars(Timetracker).items() if callable(value)
        }

        writers = {}
        for func in functions:
            for node in ast.walk(func):
                if isinstance(node, ast.Assign):
                    targets = node.targets
                elif isinstance(node, ast.AugAssign):
                    targets = [node.target]
                else:
                    continue
                for target in targets:
                    parts = target.elts if isinstance(target, ast.Tuple) else [target]
                    for part in parts:
                        if (isinstance(part, ast.Attribute)
                                and isinstance(part.value, ast.Name)
                                and part.value.id == "self"
                                and part.attr in ("balance", "accrued_at", "working")):
                            writers.setdefault(func.name, set()).add(part.attr)

        state = {"balance", "accrued_at", "working"}
        assert set(writers) == {"__post_init__", "tick"}
        for name, written in writers.items():
            assert written == state, f"{name} writes only {written}"

    def test_adjusting_also_settles_the_elapsed_time(self, make_module):
        """An adjustment cannot be used to skip accounting for time."""
        module = make_module(hours_per_day=24)  # 1 credit second per second
        module.accrued_at -= 100
        module.tick(adjust=50)
        assert module.balance == pytest.approx(150, abs=1)
        assert module.accrued_at == pytest.approx(time.time(), abs=1)

    def test_absolute_discards_the_accrual_but_still_moves_the_clock(self, make_module):
        module = make_module(hours_per_day=24)
        module.accrued_at -= 100
        module.tick(absolute=42)
        assert module.balance == 42
        assert module.accrued_at == pytest.approx(time.time(), abs=1)
        # The 100 skipped seconds are gone for good, not billed later
        module.tick()
        assert module.balance == pytest.approx(42, abs=1)

    async def test_ipc_adjustments_go_through_the_pair(self, make_module):
        """add/sub/set settle elapsed time in the same step."""
        module = make_module(hours_per_day=24)
        module.accrued_at -= 60
        await module.handle_ipc("add 1h")
        assert module.balance == pytest.approx(HOUR + 60, abs=2)

        module.accrued_at -= 60
        await module.handle_ipc("set 0")
        assert module.balance == pytest.approx(0, abs=1)


class TestAccrual:
    """Balance accounting."""

    def test_starts_at_zero(self, make_module):
        module = make_module()
        assert module.balance == 0.0
        assert module.working is False

    def test_idle_accrues_configured_average(self, make_module):
        """An hour clocked out credits hours_per_day/24 of work owed."""
        module = make_module(hours_per_day=8)
        module.accrued_at -= HOUR
        module.tick()
        assert module.balance == pytest.approx(HOUR * 8 / 24, abs=1)

    def test_working_still_accrues_but_subtracts_more(self, make_module):
        """While working the credit keeps growing, the 1x subtraction just wins."""
        module = make_module(hours_per_day=8)
        module.tick(working=True)
        module.accrued_at -= HOUR
        module.tick()
        # +20 min accrued, -60 min worked
        assert module.balance == pytest.approx(HOUR * 8 / 24 - HOUR, abs=1)

    def test_average_worktime_is_break_even(self, make_module):
        """Working exactly hours_per_day per day leaves the balance unchanged."""
        module = make_module(hours_per_day=8)
        # 16h clocked out
        module.accrued_at -= 16 * HOUR
        module.tick()
        # 8h working
        module.tick(working=True)
        module.accrued_at -= 8 * HOUR
        module.tick()
        assert module.balance == pytest.approx(0, abs=1)

    def test_invalid_hours_per_day_raises(self, make_module):
        with pytest.raises(ValueError, match="hours_per_day"):
            make_module(hours_per_day=25)

    def test_backwards_clock_jump_raises(self, make_module):
        """Negative elapsed time is an internal error, not something to clamp."""
        module = make_module(hours_per_day=8)
        module.balance = 100.0
        module.accrued_at = time.time() + HOUR  # clock jumped backwards
        with pytest.raises(RuntimeError, match="clock jumped"):
            module.tick()
        assert module.balance == 100.0  # untouched
        assert not make_module.state_file.exists()  # nothing written


class TestSuspend:
    """Sleep is counted as clocked-out time: the session ends, the idle
    accrual covers the gap."""

    async def test_wake_clocks_out_and_accrues_the_gap_as_idle(self, make_module):
        """The session ends with the sleep; the gap is not billed as work."""
        module = make_module(hours_per_day=8)
        module.tick(working=True)
        module.accrued_at -= 8 * HOUR  # awake tail plus sleep, one gap now
        await module.on_wake()
        assert module.working is False
        # the whole gap settled at the clocked-out rate: 8h * 8/24
        assert module.balance == pytest.approx(8 * HOUR * 8 / 24, abs=1)

    async def test_wake_while_already_clocked_out(self, make_module):
        module = make_module(hours_per_day=8)
        module.tick()
        module.accrued_at -= 24 * HOUR
        await module.on_wake()
        assert module.working is False
        assert module.balance == pytest.approx(8 * HOUR, abs=1)

    def test_only_the_wake_clocks_out(self, make_module):
        """A long gap on its own does not end the session."""
        module = make_module(hours_per_day=8)
        module.tick(working=True)
        module.accrued_at -= 8 * HOUR
        module.tick()
        assert module.working is True
        assert module.balance == pytest.approx(8 * HOUR * 8 / 24 - 8 * HOUR, abs=1)

    async def test_wake_clocks_out_before_the_gap_is_accrued(self, make_module):
        """The clock-out precedes the accrual, so the gap is idle time."""
        module = make_module(hours_per_day=24)  # 1 credit second per second
        module.tick(working=True)
        module.accrued_at -= 4 * HOUR
        await module.on_wake()
        assert module.working is False
        # billed at the clocked-out rate (+4h), not the working one (-4h)
        assert module.balance == pytest.approx(4 * HOUR, abs=1)

    async def test_toggle_settles_at_the_old_rate(self, make_module):
        """Without a sleep the gap up to the button press is work time."""
        module = make_module(hours_per_day=8)
        module.tick(working=True)
        module.accrued_at -= HOUR
        await module.handle_ipc("toggle")
        assert module.working is False
        assert module.balance == pytest.approx(HOUR * 8 / 24 - HOUR, abs=1)

    def test_sleep_in_downtime_is_idle_time_too(self, make_module):
        """Sleep while the bar is not running is the same clocked-out time."""
        state_file = make_module.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            "balance": 0.0,
            "accrued_at": time.time() - 24 * HOUR,
        }))
        module = make_module(hours_per_day=8)
        module.tick()
        assert module.balance == pytest.approx(8 * HOUR, abs=2)


class TestRendering:
    """Output text."""

    def test_idle_icon_and_positive_balance(self, make_module):
        module = make_module()
        module.balance = 90 * 60  # 1:30 owed
        assert module.render() == "⏸ +1:30"

    def test_working_icon_and_negative_balance(self, make_module):
        module = make_module()
        module.tick(working=True)
        module.balance = -(90 * 60)  # 1:30 overtime
        assert module.render() == "▶ -1:30"

    def test_no_markup_by_default(self, make_module):
        """Output is plain text unless a color is configured explicitly."""
        module = make_module()
        for balance in (0, 3600, -3600):
            module.balance = balance
            assert "<span" not in module.render()

    def test_colors_are_opt_in(self, make_module):
        module = make_module(positive_color="#FFFFFF", negative_color="#00CC00")
        module.balance = 3600
        assert "<span foreground='#FFFFFF'>" in module.render()
        module.balance = -3600
        assert "<span foreground='#00CC00'>" in module.render()

    def test_icon_changes_on_toggle(self, make_module):
        module = make_module()
        module.tick()
        idle_text = module.block["full_text"]
        module.tick(working=True)
        module.tick()
        assert module.block["full_text"] != idle_text
        assert "▶" in module.block["full_text"]

    def test_custom_format_placeholders(self, make_module):
        module = make_module(format="{sign}{hours}h{minutes:02d}m{seconds:02d}s")
        module.balance = 2 * HOUR + 5 * 60 + 7
        assert module.render() == "+2h05m07s"

    def test_all_placeholders_resolve(self, make_module):
        module = make_module(format="{icon}|{sign}|{hours}|{minutes}|{seconds}")
        module.balance = -(3 * HOUR + 4 * 60 + 5)
        assert module.render() == "⏸|-|3|4|5"

    def test_only_balance_placeholders_exist(self, make_module):
        """Dropped placeholders must fail loudly, not render empty."""
        for dropped in ("balance", "hm", "hms", "total_hours", "session",
                        "session_hm"):
            module = make_module(format="{%s}" % dropped)
            with pytest.raises(KeyError, match=dropped):
                module.render()

    def test_small_negative_balance_truncates_towards_zero(self, make_module):
        module = make_module()
        module.balance = -30
        assert module.render() == "⏸ -0:00"


class TestIPC:
    async def test_toggle(self, make_module):
        module = make_module()
        await module.handle_ipc("toggle")
        assert module.working is True
        await module.handle_ipc("toggle")
        assert module.working is False

    async def test_start_stop_are_idempotent(self, make_module):
        module = make_module()
        await module.handle_ipc("start")
        await module.handle_ipc("start")
        assert module.working is True
        await module.handle_ipc("stop")
        await module.handle_ipc("stop")
        assert module.working is False

    async def test_add_sub_set(self, make_module):
        module = make_module()
        await module.handle_ipc("add 1h30m")
        assert module.balance == pytest.approx(5400, abs=1)
        await module.handle_ipc("sub 30m")
        assert module.balance == pytest.approx(3600, abs=1)
        await module.handle_ipc("set -2h")
        assert module.balance == pytest.approx(-7200, abs=1)

    async def test_reset(self, make_module):
        module = make_module()
        module.balance = 12345.0
        await module.handle_ipc("reset")
        assert module.balance == pytest.approx(0, abs=1)

    async def test_invalid_argument_is_ignored(self, make_module):
        module = make_module()
        module.balance = 500.0
        await module.handle_ipc("add nonsense")
        assert module.balance == pytest.approx(500.0, abs=1)

    async def test_unknown_command_still_redraws(self, make_module):
        module = make_module()
        await module.handle_ipc("frobnicate")
        assert module.block is not None

    async def test_empty_command_is_safe(self, make_module):
        module = make_module()
        await module.handle_ipc("")
        assert module.working is False


class TestPersistence:
    async def test_balance_survives_restart(self, make_module):
        module = make_module()
        await module.handle_ipc("add 2h")
        assert make_module().balance == pytest.approx(2 * HOUR, abs=2)

    async def test_restart_comes_up_clocked_out(self, make_module):
        """Clocking in is deliberately not persisted."""
        module = make_module()
        await module.handle_ipc("start")
        assert module.working is True

        restored = make_module()
        assert restored.working is False

    def test_atomic_write_leaves_no_temp_file(self, make_module):
        module = make_module()
        module.tick()
        assert make_module.state_file.exists()
        assert not Path(str(make_module.state_file) + ".tmp").exists()

    def test_state_file_holds_the_balance_and_its_timestamp(self, make_module):
        module = make_module(hours_per_day=7)
        module.balance = 600.0
        module.tick()
        state = json.loads(make_module.state_file.read_text())
        assert set(state) == {"balance", "accrued_at"}
        assert state["balance"] == pytest.approx(600.0, abs=1)
        assert state["accrued_at"] == pytest.approx(time.time(), abs=2)

        module.tick(working=True)
        module.tick()
        assert set(json.loads(make_module.state_file.read_text())) == {
            "balance", "accrued_at",
        }

    def test_file_matches_what_is_displayed(self, make_module):
        """The headline invariant: the file is the number on the bar."""
        module = make_module(hours_per_day=8, format="{sign}{hours}:{minutes:02d}")
        for balance in (0.0, 4 * HOUR, -(2 * HOUR + 30 * 60)):
            module.balance = balance
            module.accrued_at -= 5  # some time for the tick to settle
            module.tick()

            stored = json.loads(make_module.state_file.read_text())["balance"]
            assert stored == module.balance  # bit for bit, not just close
            # Rendering the stored value reproduces the bar text exactly
            module.balance = stored
            assert module.render() == module.block["full_text"]

    def test_missing_state_file_starts_clean(self, make_module):
        module = make_module()
        assert module.balance == 0.0
        assert not make_module.state_file.exists()

    def test_immediate_restart_resumes_the_saved_balance(self, make_module):
        module = make_module(hours_per_day=8)
        module.balance = 4321.5
        module.tick()
        assert make_module(hours_per_day=8).balance == pytest.approx(4321.5, abs=1)

    def test_construction_does_not_touch_the_file(self, make_module):
        """Reading is pure; the first tick is what accrues and writes."""
        state_file = make_module.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        before = json.dumps({"balance": 0.0, "accrued_at": time.time() - 24 * HOUR})
        state_file.write_text(before)

        module = make_module(hours_per_day=8)
        assert module.balance == 0.0                 # not yet accrued
        assert state_file.read_text() == before      # not yet written

        module.tick()
        assert module.balance == pytest.approx(8 * HOUR, abs=2)

    def test_downtime_is_credited_as_idle_time(self, make_module):
        """A day powered off accrues a day's worth of work owed."""
        state_file = make_module.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            "balance": 0.0,
            "accrued_at": time.time() - 24 * HOUR,
        }))
        module = make_module(hours_per_day=8)
        module.tick()
        assert module.balance == pytest.approx(8 * HOUR, abs=2)
        assert module.working is False  # never resumed as working

    def test_future_timestamp_raises_on_the_first_tick(self, make_module):
        """A stored time in the future means the clock went backwards."""
        state_file = make_module.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            "balance": 100.0,
            "accrued_at": time.time() + 10 * HOUR,
        }))
        module = make_module()
        with pytest.raises(RuntimeError, match="clock jumped"):
            module.tick()

    def test_file_holds_what_the_tracker_holds(self, make_module):
        """Memory, file and reload agree bit for bit, no rounding anywhere."""
        module = make_module(hours_per_day=3.6455779)
        module.tick()
        module.accrued_at -= 37.123
        module.tick()
        state = json.loads(make_module.state_file.read_text())
        assert state["balance"] == module.balance
        assert state["accrued_at"] == module.accrued_at

    @pytest.mark.parametrize("content,expected", [
        ("{not json", ValueError),                            # JSONDecodeError
        ("[]", TypeError),
        ("42", TypeError),
        ("{}", KeyError),                                     # no balance
        ('{"balance": 1.0}', KeyError),                       # no accrued_at
        ('{"balance": null, "accrued_at": 1.0}', TypeError),
        ('{"balance": "abc", "accrued_at": 1.0}', ValueError),
        ('{"balance": 1.0, "accrued_at": "soon"}', ValueError),
    ])
    def test_unusable_state_file_raises(self, make_module, content, expected):
        """Garbage in the state file is an error, not something to paper over.

        The file is left exactly as found, so the balance can be recovered
        by hand instead of being silently reset to zero.
        """
        state_file = make_module.state_file
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(content)
        with pytest.raises(expected):
            make_module()
        assert state_file.read_text() == content

    def test_default_state_path_uses_xdg_state_home(self, mock_bar, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdgstate"))
        module = Timetracker(mock_bar, {"type": "timetracker", "name": "worktime"})
        assert module.state_file == tmp_path / "xdgstate" / "async3status" / "worktime.json"


class TestRunLoop:
    async def test_run_updates_block_and_saves(self, make_module, mock_bar, run_module):
        module = make_module(interval=0.01)
        async with run_module(module):
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
        assert module.block["full_text"]
        assert make_module.state_file.exists()

    async def test_every_tick_rewrites_the_file(self, make_module, run_module):
        """Each tick stores the value it just put on the bar."""
        module = make_module(interval=0.01, hours_per_day=24)
        seen = set()
        async with run_module(module):
            for _ in range(5):
                await asyncio.sleep(0.03)
                seen.add(json.loads(make_module.state_file.read_text())["balance"])
        assert len(seen) >= 3  # the stored balance follows the display

    def test_default_interval_is_30s(self, make_module):
        assert make_module().interval == 30

    async def test_run_keeps_refreshing(self, make_module, mock_bar, run_module):
        """Balance keeps moving while the loop runs (24h/day => 1s per second)."""
        module = make_module(interval=0.01, hours_per_day=24)
        async with run_module(module):
            await asyncio.wait_for(mock_bar.update_event.wait(), timeout=1.0)
            await asyncio.sleep(0.1)
            assert module.balance > 0.05

    async def test_on_wake_catches_up(self, make_module):
        module = make_module(hours_per_day=24)
        module.accrued_at -= 300
        await module.on_wake()
        assert module.balance == pytest.approx(300, abs=1)
        assert module.block is not None
