import asyncio
import json
import os
import sys
import traceback

import yaml

from async3status.base import Module
from async3status.loader import load_module


class _FailedModule(Module):
    """Placeholder replacing a module that failed or could not be created.

    Commanding it is an error: the module behind it is gone.
    """

    def __post_init__(self):
        self.update("Error")

    async def handle_ipc(self, command):
        raise RuntimeError("this module has failed")


class Bar:

    def __init__(self, config_path):
        with open(config_path) as f:
            cfg = yaml.safe_load(f)
        self.update_event = asyncio.Event()
        self.modules = []
        self.socket_path = cfg.get(
            "socket",
            os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "async3status.sock")
        )
        for mconf in cfg["modules"]:
            self.modules.append(self.build_module(mconf))

    def build_module(self, mconf):
        """Instantiate one module; any failure becomes an 'Error' placeholder."""
        mtype = mconf.get("type", "?")
        name = mconf.get("name", mtype)
        try:
            module_class = load_module(mtype)
            if module_class is None:
                raise ImportError("unknown module type")
            return module_class(self, mconf)
        except Exception as e:
            self.log_error(f"{name}: failed to load module {mtype!r}", e)
            return _FailedModule(self, {"type": mtype, "name": name})

    @staticmethod
    def log_error(message, error):
        """Report a failure on stderr, which i3 copies to its log."""
        print(f"async3status: {message}: {error}", file=sys.stderr)
        traceback.print_exception(
            type(error), error, error.__traceback__, file=sys.stderr
        )
        sys.stderr.flush()

    def report_failure(self, module, context, error):
        """Retire a failed module: log it and swap in an 'Error' placeholder."""
        self.log_error(f"{module.name}: {context} failed", error)
        task = module.task
        if task is not None and task is not asyncio.current_task():
            task.cancel()  # a failed module must not keep running
        if not isinstance(module, _FailedModule):
            self._swap_module(module, _FailedModule(self, {
                "type": module.config["type"], "name": module.name,
            }))

    def _swap_module(self, old, new):
        """Replace a module in place, keeping its position on the bar."""
        for i, module in enumerate(self.modules):
            if module is old:
                self.modules[i] = new
                return

    def notify_update(self):
        self.update_event.set()

    def render(self):
        return [m.block for m in self.modules if m.block is not None]

    async def supervise(self, module):
        """Run one module so that an error stays its own, not the bar's."""
        try:
            await module.run()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.report_failure(module, "run", e)

    async def wake_module(self, module):
        """Refresh one module after wake, containing its failures."""
        try:
            await module.on_wake()
        except Exception as e:
            self.report_failure(module, "on_wake", e)

    async def printer(self):
        while True:
            await self.update_event.wait()
            self.update_event.clear()
            print(json.dumps(self.render()) + ",", flush=True)

    async def ipc_server(self):
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        server = await asyncio.start_unix_server(
            self.handle_client,
            path=self.socket_path
        )
        async with server:
            await server.serve_forever()

    async def handle_client(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return
            parts = line.decode().strip().split(None, 2)
            if len(parts) != 3 or parts[0] != "module":
                writer.write(b"error: usage: module <module_name> <command>\n")
                await writer.drain()
                return
            for mod in self.modules:
                if mod.name == parts[1]:
                    try:
                        await mod.handle_ipc(parts[2])
                    except Exception as e:
                        self.report_failure(mod, f"command {parts[2]!r}", e)
                        writer.write(b"error\n")
                    else:
                        writer.write(b"ok\n")
                    await writer.drain()
                    return
            writer.write(f"error: module '{parts[1]}' not found\n".encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def wake_listener(self):
        """Listen for system wake events via D-Bus and notify modules."""
        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType
        except ImportError:
            from async3status.modules.static import Static
            module = Static(self, {"type": "static", "text": "wake: no dbus-fast", "color": "yellow"})
            self.modules.append(module)
            await module.run()
            return

        try:
            bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            introspection = await bus.introspect(
                "org.freedesktop.login1", "/org/freedesktop/login1"
            )
            proxy = bus.get_proxy_object(
                "org.freedesktop.login1", "/org/freedesktop/login1", introspection
            )
            manager = proxy.get_interface("org.freedesktop.login1.Manager")

            def on_prepare_for_sleep(start):
                if not start:  # Waking up
                    for mod in self.modules:
                        if mod.config.get("on_wake", True):
                            asyncio.create_task(self.wake_module(mod))

            manager.on_prepare_for_sleep(on_prepare_for_sleep)
            await asyncio.Future()  # Run forever
        except Exception as e:
            from async3status.modules.static import Static
            module = Static(self, {"type": "static", "text": f"wake: {type(e).__name__}", "color": "red"})
            self.modules.append(module)
            await module.run()

    async def run(self):
        print(json.dumps({"version": 1}), flush=True)
        print("[", flush=True)
        print("[],", flush=True)
        # Module tasks are deliberately not gathered with the framework
        # tasks below: gather() turns a cancelled child into a cancelled
        # bar, and stopping a failed module's task is exactly that.
        for module in self.modules:
            module.task = asyncio.create_task(self.supervise(module))
        await asyncio.gather(
            asyncio.create_task(self.printer()),
            asyncio.create_task(self.ipc_server()),
            asyncio.create_task(self.wake_listener()),
        )
