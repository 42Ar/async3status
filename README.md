# async3status

**async3status** is an **asyncio-based, event-driven i3/sway status bar framework**.  
It allows you to write **extensible Python modules** that can update the bar in response to:
- timers (periodic updates)  
- sockets / file descriptors  
- IPC events

It is a lightweight replacement for `py3status` with **full async support**.

## Features

- **Event-driven**: Modules update in response to file changes, sockets, D-Bus signals, and timers - no wasteful polling
- **Wake detection**: Automatic refresh after system suspend via D-Bus (`wake: false` disables it)
- **Modular**: Easy to add, remove, or customize modules
- **IPC support**: Control modules at runtime via Unix socket
- **Pango markup**: Full support for colors and formatting

## Requirements

- Python 3.8+
- i3 or sway

## Installation

```bash
git clone https://github.com/yourusername/async3status.git
cd async3status
pip install -e .
```

### Optional Dependencies

- **dbus-fast**: Required for wake detection after suspend
  ```bash
  pip install dbus-fast
  ```
- **bleak**: Required for the `pulse` (BLE heart rate) module
  ```bash
  pip install bleak
  ```

## Configuration

Create `~/.config/async3status/config.yaml`:

```yaml
modules:
  - type: clock
    format: "%Y-%m-%d %H:%M:%S"

  - type: battery
    battery_path: "/sys/class/power_supply/BAT0"

  - type: volume

  - type: backlight
    path: "/sys/class/backlight/intel_backlight"

  - type: disk
    path: "/"
    format: "💾 {free:.0f}{unit}"

  - type: watch
    path: "/tmp/status.txt"
    relative_time: true
```

Top-level options (siblings of `modules:`):

| Option   | Default | Description                                        |
|----------|---------|----------------------------------------------------|
| `wake`   | `true`  | D-Bus suspend/wake listener; `false` disables it. With the listener disabled, a missing `dbus-fast` is never a problem |
| `socket` | `$XDG_RUNTIME_DIR/async3status.sock` | Path of the IPC Unix socket |

## i3/sway Integration

Add to your i3 or sway config:

```
bar {
    status_command /path/to/async3status/src/async3status/main.py
}
```

Reload with `i3-msg reload` or `swaymsg reload`.

## Modules

### clock

Displays current time with automatic interval detection based on format string.

| Option   | Default        | Description                    |
|----------|----------------|--------------------------------|
| `format` | `"%H:%M:%S"`   | strftime format string         |

The refresh interval is automatically determined from the format (e.g., `%S` = every second, `%M` = every minute).

### battery

Battery monitoring with ACPI event support.

| Option              | Default                              | Description                         |
|---------------------|--------------------------------------|-------------------------------------|
| `battery_path`      | `/sys/class/power_supply/BAT0`       | Path to battery sysfs directory     |
| `refresh`           | `60`                                 | Fallback refresh interval (seconds) |
| `background_red_on` | `10`                                 | Show red background below this %    |
| `background_red_color` | `#CC0000`                          | Color of the low-battery background |
| `background_blink_interval` | `1`                          | Blink red background interval (seconds), `0` disables |
| `display_current`   | `false`                              | Show current draw in amps           |
| `icon_plug`         | `🔌`                                 | Icon when charging                  |
| `icon_battery`      | `🔋`                                 | Icon when discharging               |
| `text_colors`       | (gradient)                           | Colors by battery percentage        |

### volume

PulseAudio/PipeWire volume display with real-time event updates.

While the default sink is temporarily unavailable (e.g. during an audio
device change), the module shows `icon ?` and waits for the audio stack to
report a change instead of failing; it re-checks on its own after
`retry_interval` as a safety net if no event ever arrives.

| Option        | Default  | Description               |
|---------------|----------|---------------------------|
| `icon`        | `🔊`     | Icon when unmuted         |
| `icon_muted`  | `🔇`     | Icon when muted           |
| `muted_color` | `gray`   | Text color when muted     |
| `retry_interval` | `5`   | Wait for the next audio event before re-checking the default sink (seconds) |

### backlight

Screen brightness with inotify-based updates.

| Option           | Default                             | Description                    |
|------------------|-------------------------------------|--------------------------------|
| `path`           | `/sys/class/backlight/intel_backlight` | Backlight sysfs directory   |
| `icon`           | `💡`                                | Display icon                   |
| `retry_interval` | `5`                                 | Retry interval if file missing |

### disk

Filesystem usage display.

| Option    | Default              | Description                              |
|-----------|----------------------|------------------------------------------|
| `path`    | `/`                  | Filesystem path to monitor               |
| `unit`    | `GB`                 | Unit: B, KB, MB, GB, TB, KiB, MiB, GiB, TiB |
| `refresh` | `60`                 | Refresh interval (seconds)               |
| `format`  | `💾 {free:.0f}{unit}` | Format string with `{free}`, `{used}`, `{total}`, `{percent}` |

### watch

Displays file contents with optional relative timestamps.

| Option          | Default | Description                              |
|-----------------|---------|------------------------------------------|
| `path`          | (required) | File to watch                         |
| `format`        | `{}`    | Format string (`{}` = file contents)     |
| `strip`         | `true`  | Strip whitespace from contents           |
| `refresh`       | `null`  | Optional polling interval (seconds)      |
| `relative_time` | `false` | Replace ISO timestamps with relative (T-3h) |
| `timezone`      | `local` | Timezone of timestamps in the file: `local`, `utc`, or an IANA name (e.g. `Europe/Berlin`) |

Relative time format: `T-0m` (< 1 min), `T-5m` (minutes), `T-3h` (hours), `T-2d` (days), `T-1w` (weeks).
Timestamps without an offset are interpreted in `timezone`; use `timezone: utc` when the watched file contains UTC timestamps. Invalid values raise an error at startup.

### gateway

Shows the default network gateway interface.

| Option             | Default | Description                                      |
|--------------------|---------|--------------------------------------------------|
| `refresh`          | `5`     | Refresh interval (seconds)                       |
| `known_gateways`   | `[]`    | List of known interface names (e.g. `["wlp0s20f3"]`) |
| `unknown_color`    | `red`   | Pango color when interface is not in known_gateways |

### dunst

Notification pause state indicator.

| Option        | Default | Description             |
|---------------|---------|-------------------------|
| `paused_icon` | `🔕`    | Icon when paused        |
| `active_icon` | `🔔`    | Icon when active        |

Update via IPC: `async3cmd module dunst update`

### timetracker

Flex-time / overtime tracker. A balance of *time still to work* grows
continuously at `hours_per_day` per day (i.e. `hours_per_day / 24` per
wall-clock hour), around the clock. While clocked in, real time is
subtracted at 1x *in addition* to the credit that keeps accruing, so the
effective rate while working is `hours_per_day / 24 - 1` per hour.

With the default 8 hours per day the balance drops by 40 minutes per hour
worked and rises by 20 minutes per hour not worked, so working exactly the
configured average leaves it unchanged over time:

- `+1:30` — 1h30 of work owed
- `-1:30` — 1h30 of overtime

| Option            | Default            | Description                                                 |
|-------------------|--------------------|-------------------------------------------------------------|
| `hours_per_day`   | `8`                | Average worktime per day                                    |
| `state_file`      | (see below)        | Where the balance is persisted                              |
| `interval`        | `30`               | Redraw and save interval (seconds)                          |
| `format`          | `{icon} {sign}{hours}:{minutes:02d}` | Output format                             |
| `working_icon`    | `▶`                | Icon while clocked in                                       |
| `idle_icon`       | `⏸`                | Icon while clocked out                                      |
| `positive_color`  | (none)             | Pango color when work is owed; uncolored when unset         |
| `negative_color`  | (none)             | Pango color when in overtime; uncolored when unset          |

Format placeholders, all describing the current balance: `{icon}`, `{sign}`,
`{hours}`, `{minutes}`, `{seconds}`. The last three are the parts of the
absolute balance, truncated towards zero, so a balance of `-0:00:30` reads as
`-0:00` and never `-1:00`. Standard format specs apply, e.g.
`{minutes:02d}`.

```yaml
modules:
  - type: timetracker
    name: worktime
    hours_per_day: 8
    format: "{icon} {sign}{hours}:{minutes:02d}:{seconds:02d}"
```

IPC commands:

```bash
async3cmd module worktime toggle     # clock in / out, icon changes
async3cmd module worktime start
async3cmd module worktime stop
async3cmd module worktime reset      # balance back to zero
async3cmd module worktime add 1h30m  # increase work owed
async3cmd module worktime sub 45m    # decrease work owed
async3cmd module worktime set -2h    # set balance absolutely
async3cmd module worktime update     # refresh and flush state
```

Durations accept `1h30m`, `90m`, `45s`, `1:30`, a bare number of hours
(`1.5`), and a leading `-`/`+`.

Since async3status does not implement i3bar click events, bind the toggle
in your i3/sway config instead:

```
bindsym $mod+t exec --no-startup-id async3cmd module worktime toggle
```

**State.** The balance is persisted to
`$XDG_STATE_HOME/async3status/<name>.json` (default
`~/.local/state/async3status/<name>.json`), and that is the whole state:

```json
{"balance": 1331.52, "accrued_at": 1797031189.042117}
```

The two belong together and are only ever written together: `balance` is the
balance currently on the bar and `accrued_at` is the instant it was accrued to,
both held and stored at full precision — the file holds exactly the values in
the tracker's memory, and a reload resumes from exactly them. One function,
`tick()`, does the accruing, the saving and the bar update, so no stretch of
time can be billed twice or skipped and the file always shows what the bar
shows. Writes are atomic (tmp file + `fsync` + `rename`), so a kill never
leaves a truncated file. Extra keys in the file are ignored, and the timestamp
is also read under its previous name `updated_at`, still written by running
instances of the previous version.

Downtime is accounted for: on the first tick after a start, the time since
`accrued_at` is credited as idle time, so a reboot, a crash or a powered-off
weekend accrues work owed just as if the bar had been running. Only accrual is
replayed, never the 1x subtraction — being clocked in is not persisted, so a
restart (including an i3 restart with `$mod+Shift+r`) comes up clocked out.

**Suspend.** The system sleeping counts as clocked-out time: on the first tick
after waking a running session is automatically clocked out — before the gap is
accrued — so the whole gap since the last tick (the sleep plus at most one
`interval` of awake time before it) is settled at the normal idle rate, exactly
as if the tracker had been clocked out all along. Sleep while async3status is
not running is part of the downtime gap and is credited the same way.

The module does not handle its own internal errors: an `accrued_at` in the
future (a clock that jumped backwards), a state file that cannot be read or
parsed, or a balance that cannot be written all raise, on the principle that a
failed tick should be visible instead of silently wrong.

### syncthing

Overall Syncthing sync state and aggregate completion, driven by the
Syncthing long-poll Event API (waits for changes, no busy polling).

| Option              | Default                 | Description                                   |
|---------------------|-------------------------|-----------------------------------------------|
| `address`           | `http://127.0.0.1:8384` | Syncthing GUI/API base URL                    |
| `apikey_command`    | (none)                  | Command whose stdout is the API key           |
| `apikey`            | (none)                  | API key in plaintext (use `apikey_command`)   |
| `timeout`           | `60`                    | Event long-poll timeout (seconds)             |
| `format`            | `{icon} {pct}`          | Format with `{icon}`, `{state}`, `{pct}`, `{need}` |
| `show_percentage`   | `true`                  | Show the overall completion percentage        |
| `idle_icon`         | `🔄`                    | Icon when idle                                |
| `syncing_icon`      | `🔁`                    | Icon when syncing                             |
| `scanning_icon`     | `🔍`                    | Icon when scanning                            |
| `error_icon`        | `⚠`                     | Icon on error                                 |
| `disconnected_icon` | `❌`                    | Icon when Syncthing is unreachable            |
| `text_color`        | (theme default)         | Pango color for the overall status text       |
| `error_color`       | `red`                   | Pango color on error                          |
| `disconnected_color`| `#aaaaaa`               | Pango color when disconnected                 |
| `per_device`        | `false`                 | Append per-device status after overall status |
| `devices`           | (all)                   | List of device names/ids to show (filter)     |
| `device_format`     | `{icon}{name} {pct}`    | Per-device format (`{icon}`, `{name}`, `{pct}`, `{type}`, `{last_seen}`, `{state}`) |
| `device_separator`  | ` `                     | String joining device entries                 |
| `device_connected_icon`    | `●`              | Icon for a connected device                   |
| `device_disconnected_icon` | `○`              | Icon for a disconnected device                |
| `device_paused_icon`       | `⏸`              | Icon for a paused device                      |
| `connected_color`   | `#3cc63c`               | Pango color for connected devices             |
| `show_device_percentage` | `true`             | `true`/`false`, or `incomplete` (hide at 100%) |
| `last_seen_format`  | `%Y-%m-%dT%H:%M`        | strftime format for `{last_seen}`             |
| `type_labels`       | tcp/relay/quic          | Map connection-type base to a short label     |

The API key is kept out of the config: `apikey_command` is run and its stdout
is used as the `X-API-Key` header, e.g. `apikey_command: "pass show syncthing/apikey"`.

With `per_device: true` the module appends every configured remote device with
a connection icon, connection type (`{type}`), completion percentage, and the
last-seen time (`{last_seen}`). Disconnected devices show only the icon and name.

Force a refresh via IPC: `async3cmd module syncthing update`

### pulse

Live heart rate from a Polar H10 or any BLE heart rate sensor, driven by
Bluetooth Heart Rate Profile notifications (event-driven, no polling).

The module only ever shows two states: the icon with the current heart
rate, or the icon with `--` when disconnected or not yet receiving data.

| Option               | Default       | Description                                      |
|----------------------|---------------|--------------------------------------------------|
| `address`            | (none)        | BLE MAC address; if omitted, scans by name       |
| `device_name`        | `Polar H10`   | Name to scan for when no address is set          |
| `icon`               | `♥`          | Icon prefix                                      |
| `disconnected_color` | `gray`        | Pango color for the `--` shown when disconnected |
| `high_hr_threshold`  | `0`           | BPM above which the rate is highlighted (`0` disables) |
| `high_hr_color`      | `red`         | Pango color for high heart rate                  |
| `reconnect_interval` | `3`           | Seconds between reconnect attempts               |
| `scan_timeout`       | `5`           | Seconds to scan for the device                   |
| `connect_timeout`    | `30`          | Seconds to wait for connection and GATT resolution |
| `stale_timeout`      | `10`          | Seconds without data before forcing reconnect    |
| `log_dir`            | (none)        | Directory to log readings into; logging off when unset |
| `log_max_lines`      | `3600`        | Readings per log file before rotating            |

Requires the optional `bleak` dependency. `dbus-fast` is also used to
reuse an existing BlueZ connection after a restart (a connected sensor
stops advertising and can't be scanned, but BlueZ keeps the link, so the
module attaches to it directly instead of waiting out a failing scan):

```bash
pip install bleak dbus-fast
# or
pip install -e ".[ble]"
```

The module automatically reconnects after disconnect or system wake.

When `log_dir` is set, every reading is appended to rotating,
gzip-compressed JSONL files named `hr-YYYYmmdd-HHMMSS.jsonl.gz` (one
record per line, `{"t": <unix epoch seconds>, "bpm": <int>}`). The gzip
stream is flushed after each record, so a process kill loses at most the
most recent reading and all complete records stay readable (`zcat` may
warn about a missing end-of-stream marker on a file that was never closed
cleanly — the data before it is intact). A new file is started every
`log_max_lines` readings. Read a file with e.g. `zcat hr-*.jsonl.gz | jq`.

### static

Displays static text.

| Option  | Default | Description |
|---------|---------|-------------|
| `text`  | `ERROR` | Text to display |
| `color` | `red`   | Text color      |

## IPC Commands

Send commands to modules via the Unix socket:

```bash
# Using the helper script
async3cmd module <module_name> <command>

# Or directly with socat
echo "module dunst update" | socat - UNIX-CONNECT:$XDG_RUNTIME_DIR/async3status.sock
```

The socket path defaults to `$XDG_RUNTIME_DIR/async3status.sock`.

## Writing Custom Modules

Create a new file in `src/async3status/modules/`. The class name must be the capitalized filename:

```python
# modules/mymodule.py
import asyncio
from base import Module

class Mymodule(Module):
    """Custom module example."""

    def __post_init__(self):
        # Initialize instance variables from config
        self.refresh = self.config.get("refresh", 10)

    async def on_wake(self):
        # Called when system wakes from suspend
        self.update("Woke up!")

    async def handle_ipc(self, command: str):
        # Handle IPC commands
        if command == "refresh":
            self.update("Refreshed!")

    async def run(self):
        while True:
            self.update("Hello!")
            await asyncio.sleep(self.refresh)
```

Then add to config:

```yaml
modules:
  - type: mymodule
    refresh: 30
```

## Error Handling

A failing module is contained: its traceback goes to stderr (i3 copies it into
its log), and its place on the bar shows the plain text `Error`. A module that
fails anywhere — startup, `run()`, an IPC command or `on_wake()` — is stopped;
it never keeps running in a half-broken state.

- a module whose class cannot be found, whose import fails or whose
  constructor raises is replaced by an `Error` placeholder at startup; the
  rest of the bar starts normally
- an exception escaping `run()` logs and shows `Error`; the module stays
  dead, everything else keeps running
- an exception in `handle_ipc()` answers the IPC client with `error`, logs,
  shows `Error` and stops the module's run loop
- an exception in `on_wake()` logs, shows `Error` and stops the run loop

Modules do not need defensive `try`/`except` around their own logic — raising
is how a problem becomes visible.

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Run from source
cd src/async3status && python main.py
```

## requirements.txt

For pip-based installations without pyproject.toml:

```
PyYAML>=6.0
pulsectl>=23.11.1
asyncinotify
```

Optional:
```
dbus-fast  # for wake detection
```

## pyproject.toml

```toml
[project]
name = "async3status"
version = "0.1.0"
description = "Async event-driven i3/sway status bar framework"
readme = "README.md"
requires-python = ">=3.8"
dependencies = [
    "PyYAML>=6.0",
    "pulsectl>=23.11.1",
    "asyncinotify"
]

[project.optional-dependencies]
dev = [
    "pytest>=7.0",
    "pytest-asyncio>=0.21",
]
wake = [
    "dbus-fast",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"
```

## License

See [LICENSE](LICENSE) for details.
