import asyncio
import threading

import pulsectl

from async3status.base import Module

class Volume(Module):
    """
    PulseAudio volume module using pulsectl.

    Example config:

    modules:
      - type: volume
        icon: "🔊"
        icon_muted: "🔇"
        muted_color: "gray"
    """

    async def run(self):
        cfg = self.config
        icon = cfg.get("icon", "🔊")
        icon_muted = cfg.get("icon_muted", "🔇")
        muted_color = cfg.get("muted_color", "gray")

        loop = asyncio.get_running_loop()
        event_queue = asyncio.Queue()

        def pulse_worker():
            try:
                pulse = pulsectl.Pulse("async3status_volume")
                def callback(ev):
                    loop.call_soon_threadsafe(event_queue.put_nowait, True)
                pulse.event_mask_set("sink", "server")
                pulse.event_callback_set(callback)
                pulse.event_listen()
            except Exception as e:
                # The main loop turns this into a failure like any other.
                loop.call_soon_threadsafe(event_queue.put_nowait, e)

        threading.Thread(target=pulse_worker, daemon=True).start()

        # main loop
        pulse = pulsectl.Pulse("async3status_volume")
        while True:
            try:
                default_sink_name = pulse.server_info().default_sink_name
                sink = pulse.get_sink_by_name(default_sink_name)
            except pulsectl.PulseIndexError:
                # The default sink vanished between server_info() and the
                # lookup (e.g. auto_null during a device flap). Unknown
                # volume is a steady state, not an error: keep showing a
                # question mark and wait for the audio stack to report a
                # change, with a timeout as a safety net if it never does.
                self.update(f"{icon} ?")
                try:
                    await asyncio.wait_for(
                        event_queue.get(),
                        timeout=self.config.get("retry_interval", 5),
                    )
                except asyncio.TimeoutError:
                    pass
                continue
            vol = int(round(sink.volume.value_flat * 100))
            text = f"{icon_muted} <span foreground='{muted_color}'>{vol}%</span>" if sink.mute else f"{icon} {vol}%"
            self.update(text)
            event = await event_queue.get()
            if isinstance(event, Exception):
                raise event
