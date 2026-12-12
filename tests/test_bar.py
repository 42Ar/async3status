"""
Tests for failure handling in the bar: a broken module is reported on
stderr and shown as "Error", but never takes the bar down.
"""

import asyncio

import pytest

from async3status.bar import Bar, _FailedModule
from async3status.base import Module


class Boom(Module):
    """Fails on its first tick."""

    async def run(self):
        raise RuntimeError("something went wrong")


class Healthy(Module):
    """Keeps running and handles every hook."""

    def __post_init__(self):
        self.update("healthy")

    async def run(self):
        await asyncio.Event().wait()

    async def handle_ipc(self, command):
        self.update(f"got {command}")

    async def on_wake(self):
        self.update("woken")


class Hostile(Module):
    """Fails in every hook."""

    async def run(self):
        self.update("hostile")
        await asyncio.Event().wait()

    async def handle_ipc(self, command):
        raise KeyError("nonexistent")

    async def on_wake(self):
        raise RuntimeError("wake failed")


class DieOnCall(Healthy):
    """Healthy run loop, but fails when driven through ipc or wake."""

    async def handle_ipc(self, command):
        raise RuntimeError("ipc failed")

    async def on_wake(self):
        raise RuntimeError("wake failed")


@pytest.fixture
def bar(tmp_path):
    """A Bar instance without reading a config file."""
    bar = Bar.__new__(Bar)
    bar.update_event = asyncio.Event()
    bar.modules = []
    bar.socket_path = str(tmp_path / "test.sock")
    return bar


def add(bar, cls, name):
    module = cls(bar, {"type": name, "name": name})
    bar.modules.append(module)
    return module


def placeholder_for(bar, name):
    """The module currently answering to `name` on the bar."""
    (module,) = [m for m in bar.modules if m.name == name]
    return module


def assert_replaced(bar, name):
    """The module named `name` is gone; a placeholder answers in its place."""
    replacement = placeholder_for(bar, name)
    assert isinstance(replacement, _FailedModule)
    assert replacement.block["full_text"] == "Error"
    return replacement


class TestLogError:
    def test_message_and_error_go_to_stderr(self, capsys):
        try:
            raise ValueError("the cause")
        except ValueError as e:
            Bar.log_error("something broke", e)
        err = capsys.readouterr().err
        assert "async3status: something broke: the cause" in err
        assert "ValueError: the cause" in err
        assert "Traceback" in err


class TestBuildModule:
    def test_unknown_type_becomes_error_placeholder(self, bar, capsys):
        module = bar.build_module({"type": "nosuchmod"})
        assert module.name == "nosuchmod"
        assert module.block["full_text"] == "Error"
        assert "nosuchmod" in capsys.readouterr().err

    def test_constructor_failure_becomes_error_placeholder(self, bar, capsys):
        module = bar.build_module({
            "type": "timetracker", "name": "worktime", "hours_per_day": 25,
        })
        assert module.name == "worktime"
        assert module.block["full_text"] == "Error"
        assert "worktime" in capsys.readouterr().err

    def test_working_module_is_returned_as_is(self, bar):
        from async3status.modules.static import Static

        module = bar.build_module({"type": "static", "text": "hi"})
        assert isinstance(module, Static)

    def test_placeholder_name_is_addressable_over_ipc(self, bar):
        module = bar.build_module({"type": "timetracker", "name": "worktime",
                                   "hours_per_day": 25})
        assert module.name == "worktime"  # not a generic "static"


class TestSupervise:
    async def test_run_failure_shows_error_and_is_contained(self, bar, capsys):
        add(bar, Boom, "boom")
        await bar.supervise(bar.modules[0])  # returns instead of raising
        assert_replaced(bar, "boom")
        err = capsys.readouterr().err
        assert "boom: run failed" in err
        assert "RuntimeError: something went wrong" in err
        assert bar.update_event.is_set()

    async def test_failed_module_is_replaced_by_a_placeholder(self, bar):
        boom = add(bar, Boom, "boom")
        healthy = add(bar, Healthy, "healthy")
        tasks = [asyncio.create_task(bar.supervise(m)) for m in bar.modules]
        for m, task in zip(bar.modules, tasks):
            m.task = task
        await asyncio.wait_for(tasks[0], timeout=1.0)

        assert bar.modules[0] is not boom
        assert isinstance(bar.modules[0], _FailedModule)
        assert bar.modules[0].name == "boom"      # same name, same position
        assert bar.modules[0].block["full_text"] == "Error"
        assert bar.modules[1] is healthy          # neighbours untouched
        assert boom.task.done()                   # nothing left running

    async def test_cancellation_is_not_swallowed(self, bar):
        module = add(bar, Healthy, "healthy")
        task = asyncio.create_task(bar.supervise(module))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert module.block["full_text"] == "healthy"  # no error block

    async def test_other_modules_keep_running(self, bar):
        add(bar, Boom, "boom")
        healthy = add(bar, Healthy, "healthy")
        tasks = [asyncio.create_task(bar.supervise(m)) for m in bar.modules]
        await asyncio.wait_for(tasks[0], timeout=1.0)
        assert healthy.block["full_text"] == "healthy"
        assert not tasks[1].done()
        tasks[1].cancel()


class TestIPC:
    async def send(self, bar, line):
        server = asyncio.create_task(bar.ipc_server())
        await asyncio.sleep(0.05)
        try:
            reader, writer = await asyncio.open_unix_connection(bar.socket_path)
            writer.write(line.encode() + b"\n")
            await writer.drain()
            writer.write_eof()
            response = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            writer.close()
            await writer.wait_closed()
            return response.decode()
        finally:
            server.cancel()
            try:
                await server
            except asyncio.CancelledError:
                pass

    async def test_failing_command_answers_error_and_replaces_module(self, bar, capsys):
        add(bar, Hostile, "hostile")
        assert await self.send(bar, "module hostile explode") == "error\n"
        assert_replaced(bar, "hostile")
        assert "hostile: command 'explode' failed" in capsys.readouterr().err

    async def test_failing_command_stops_the_module(self, bar):
        add(bar, DieOnCall, "dier")
        module = bar.modules[0]
        task = module.task = asyncio.create_task(bar.supervise(module))
        await asyncio.sleep(0.01)  # let the run loop start
        assert await self.send(bar, "module dier ping") == "error\n"
        await asyncio.sleep(0.01)  # let the cancellation land
        assert task.done()
        assert_replaced(bar, "dier")

    async def test_commands_to_a_failed_module_are_refused(self, bar, capsys):
        add(bar, DieOnCall, "dier")
        module = bar.modules[0]
        task = module.task = asyncio.create_task(bar.supervise(module))
        await asyncio.sleep(0.01)

        assert await self.send(bar, "module dier ping") == "error\n"  # kills it
        assert isinstance(placeholder_for(bar, "dier"), _FailedModule)

        # the placeholder answers in its place, and its answer is still an error
        assert await self.send(bar, "module dier ping") == "error\n"
        assert isinstance(placeholder_for(bar, "dier"), _FailedModule)
        assert "dier: command 'ping' failed: this module has failed" \
            in capsys.readouterr().err

    async def test_run_failure_does_not_need_cancellation(self, bar):
        """The run-failure path ends its own task; no self-cancel weirdness."""
        add(bar, Boom, "boom")
        module = bar.modules[0]
        task = module.task = asyncio.create_task(bar.supervise(module))
        await asyncio.wait_for(task, timeout=1.0)
        assert_replaced(bar, "boom")

    async def test_failing_command_leaves_the_bar_alive(self, bar):
        add(bar, Hostile, "hostile")
        healthy = add(bar, Healthy, "healthy")
        await self.send(bar, "module hostile explode")
        assert await self.send(bar, "module healthy ping") == "ok\n"
        assert healthy.block["full_text"] == "got ping"

    async def test_successful_command_still_acknowledged(self, bar):
        add(bar, Healthy, "healthy")
        assert await self.send(bar, "module healthy ping") == "ok\n"


class TestWake:
    async def test_failing_on_wake_is_contained(self, bar, capsys):
        add(bar, Hostile, "hostile")
        healthy = add(bar, Healthy, "healthy")
        await asyncio.gather(*(bar.wake_module(m) for m in bar.modules))
        assert_replaced(bar, "hostile")
        assert healthy.block["full_text"] == "woken"
        assert "hostile: on_wake failed" in capsys.readouterr().err

    async def test_failing_on_wake_stops_the_module(self, bar):
        add(bar, DieOnCall, "dier")
        module = bar.modules[0]
        task = module.task = asyncio.create_task(bar.supervise(module))
        await asyncio.sleep(0.01)  # let the run loop start
        await bar.wake_module(bar.modules[0])
        await asyncio.sleep(0.01)  # let the cancellation land
        assert task.done()
        assert_replaced(bar, "dier")


class TestEndToEnd:
    async def test_crashing_module_does_not_kill_the_bar(self, tmp_path, capsys):
        """The regression this is all about, through the real entry point."""
        config = tmp_path / "config.yaml"
        config.write_text(f"""
socket: {tmp_path}/sock
modules:
  - type: static
    text: healthy
  - type: timetracker
    name: worktime
    state_file: {tmp_path}/state.json
    format: "{{nonexistent}}"
""")
        bar = Bar(str(config))
        task = asyncio.create_task(bar.run())
        try:
            await asyncio.sleep(0.2)
            assert not task.done(), "the bar died with the module"
            blocks = {b["name"]: b["full_text"] for b in bar.render()}
            assert "healthy" in blocks["static"]
            assert blocks["worktime"] == "Error"
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        err = capsys.readouterr().err
        assert "worktime: run failed" in err
        assert "Traceback" in err
