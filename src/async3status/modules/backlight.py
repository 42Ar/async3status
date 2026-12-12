import asyncio
import os

from asyncinotify import Inotify, Mask

from async3status.base import Module


class Backlight(Module):
    """
    Backlight module that automatically updates when the brightness
    file in /sys/class/backlight changes.
    """

    async def run(self):
        cfg = self.config
        icon = cfg.get("icon", "💡")
        path = cfg.get("path", "/sys/class/backlight/intel_backlight")
        retry_interval = cfg.get("retry_interval", 5)

        brightness_file = os.path.join(path, "brightness")
        max_file = os.path.join(path, "max_brightness")

        def get_text():
            with open(brightness_file, "r") as f:
                cur = int(f.read().strip())
            with open(max_file, "r") as f:
                maxv = int(f.read().strip())
            return f"{icon} {int(cur / maxv * 100)}%"

        # Watch brightness file - retry if it doesn't exist
        while True:
            try:
                inotify = Inotify()
                inotify.add_watch(brightness_file, Mask.MODIFY)
                self.update(get_text())
                async for event in inotify:
                    if event.mask & Mask.MODIFY:
                        self.update(get_text())
            except FileNotFoundError:
                self.update(f"{icon} no backlight")
                await asyncio.sleep(retry_interval)

