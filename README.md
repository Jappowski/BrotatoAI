# BrotatoAI 0.2.0

BrotatoAI streams player and enemy positions, health, and wave information to a local Python receiver. Start.cmd keeps manual control. Optional Python programs can steer a single player without changing save files.

## Quick start

You need Python 3.10 or later. The receiver uses only the standard library.

1. Close Brotato and open the project folder from your Git checkout.
2. Run `Start.cmd`. The default game folder is `E:\Program Files (x86)\Steam\steamapps\common\Brotato`. For another location, run `python start.py "D:\Games\Brotato"` from the project folder instead.
3. Launch Brotato through Steam. The console should show `Connected. Start a wave.` in the menu.
4. Start a wave and compare the console with the health bar. Move to check the coordinates and watch the enemy count change.

Press Ctrl+C to stop the receiver. To restart it while the game is running, run `Start.cmd` again. The mod reconnects automatically.

## Test movement

Close any running receiver. Run `MovementTest.cmd` and restart Brotato after installing an update. Start a single-player wave in an open area. The test starts automatically, moves right, down, left and up for one second each, then follows a circle for four seconds. The game still applies speed, collisions and knockback. The test ends by returning control to you.

Press **F8** in the game to cancel and block further commands until reconnect. Ctrl+C also stops the Python controller. Pausing, losing the player, disconnecting or going 300 ms without a fresh command releases control. Only run trusted local programs on port 27841. The loopback protocol has no authentication.

To try the rule-based controller after installation, stop the receiver and run `python bot.py`. It evaluates 16 directions, penalizes nearby enemies and walls, and favors materials. It stops on pause or at the end of one wave. It cannot predict projectiles. If map bounds or materials are unavailable, it skips those scoring terms.

### In-game verification

Manual testing with Brotato 1.2.0.6 on Steam confirmed that the player followed the square and circle, F8 interrupted a second run, and the rule-based bot moved away from enemies and collected materials. These checks cover single-player movement. Wall avoidance and long-term survival still need separate evaluation.

### Python API

```python
from control import connect

with connect("REMOTE") as game:
    for frame in game.states():
        if frame["control_ready"]:
            game.move(1, 0)  # Right. Positive Y moves down.
```

Send one command per fresh frame. Components range from -1 to 1. Diagonal input is capped at unit length. `game.stop()` requests zero movement. `game.manual()` restores the original movement behavior. The game accepts ASCII lines of the form `seq|mode|x|y` or `MANUAL`. Each command is tied to the player and the sampling time. Modes label the source of the commands. Use `REMOTE` for direct control, `BOT` for rules and `AI` for an external model. No trained model is included.

## Record a session

Stop any running receiver. From the project folder, run `python receiver.py --record wave01.jsonl`. Use a new filename for each session. The file grows until you stop the receiver. Run `python receiver.py` for live output without recording.

## Installation and removal

The installer copies the mod to `mods-unpacked\Konrad-BrotatoAI` and creates `override.cfg` beside `Brotato.exe`. The Godot autoload entry points directly to `mod_main.gd`. The installer preserves unrelated configurations and renames the original 0.1.0 ZIP to end in `.disabled` if it recognizes that package.

To disable telemetry, close the game and rename the installer-created `override.cfg` to `override.cfg.disabled`. Move the installed `Konrad-BrotatoAI` folder out of `mods-unpacked`. Running `Start.cmd` installs the mod again.

## Troubleshooting

- If the receiver keeps waiting, search `%APPDATA%\Brotato\logs\godot.log` for `BrotatoAI` and `SCRIPT ERROR`. If `Telemetry ready` is missing, check the script path in `override.cfg` and restart the game.
- Steam can report that no Workshop mods loaded even when telemetry is working. This setup uses Godot autoload.
- If port 27841 is busy, stop the other receiver before starting a new one.

## Protocol v1

The mod connects to TCP port 27841 on 127.0.0.1 and sends up to 20 newline-delimited UTF-8 JSON objects per second. The same connection carries optional movement commands. The console refreshes up to five times per second and displays player one and the nearest enemy. The recording includes all transmitted units.

| Field | Meaning |
| --- | --- |
| `mode`, `control_ready`, `control_locked` | Current controller, movement availability and F8 lock |
| `materials`, `bounds` | Material positions and optional arena limits [left, top, right, bottom] |
| `seq`, `ms` | Sample number and milliseconds since engine startup |
| `paused` | Whether the scene tree is paused |
| `wave`, `time_left` | Wave number and seconds remaining when available |
| `state` | One of `menu`, `waiting`, `wave`, or `missing_units`. Do not use this field alone to detect episode completion. |
| `players`, `enemies` | Lists of units with an instance ID (`id`), global coordinates (`x`, `y`), and health (`hp`, `max_hp`). Unavailable health values are `null`. |

## Development

The installer reads the files in `mods-unpacked/Konrad-BrotatoAI` directly. After editing GDScript, close Brotato, move the previous installed mod folder outside the game directory, run `Start.cmd` and restart the game.

Keep generated archives, recordings, model weights and local configuration out of Git. Update this README when commands, controls or telemetry change.

Run these checks from the project folder.

    python -B -m unittest discover -s tests
    python -B check_godot.py "C:\Tools\Godot_v3.6.1-stable_win64.exe"

The second check chooses a free loopback port and requires a separate Godot 3.6.1 executable. It runs a test scene with a player and three enemies, including one dead enemy. It requires no game files.
