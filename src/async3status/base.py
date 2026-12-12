"""
base.py

Defines the base class for all modules in the async3status framework.
Each module should inherit from Module and implement the async run() method.
"""

from __future__ import annotations

import asyncio

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from async3status.bar import Bar


@dataclass
class Module:
    """
    Base class for all status bar modules in async3status.

    Attributes:
        bar (Bar): Reference to the parent Bar object.
        config (dict): Configuration dictionary for the module.
        block (dict | None): The current JSON block that represents the
            module output. None until the module first calls update(); a
            module whose block is None is skipped (not rendered) by the bar.
        task (asyncio.Task | None): The task running run(), created by the
            bar when it starts. None before that and after the module
            failed or was replaced.
    """

    bar: Bar
    config: dict
    block: dict | None = None
    task: asyncio.Task | None = None

    @property
    def name(self):
        return self.config.get("name", self.config["type"])

    def __post_init__(self):
        pass

    def update(self, text, markup="pango"):
        block = {"name": self.name, "full_text": text, "markup": markup}
        if block != self.block:
            self.block = block
            self.bar.notify_update()

    def clear(self):
        """Clear the module's output so it is skipped (not rendered) by the bar."""
        if self.block is not None:
            self.block = None
            self.bar.notify_update()

    async def handle_ipc(self, command: str):
        """
        Handle an ipc command send via async3status control socket to this module.
        """
        pass

    async def on_wake(self):
        """
        Called when the system wakes from suspend.
        Override in subclasses to refresh state after wake.
        """
        pass

    async def run(self):
        """
        Run the module's main loop.

        This method should contain an asynchronous loop that calls
        self.update(new_text) whenever the output changes.

        Example pattern:

            async def run(self):
                while True:
                    self.update("new text")
                    await asyncio.sleep(interval)
        """
