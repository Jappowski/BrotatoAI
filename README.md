# BrotatoAI 0.1.2

BrotatoAI streams player and enemy positions, health, and wave information to a local Python receiver. It reads game state without controlling the character or changing save files.

## Quick start

You need Python 3.10 or later. The receiver uses only the standard library.

1. For a first installation, close Brotato and extract the entire project archive.
2. Run `Start.cmd`. The default game folder is `E:\Program Files (x86)\Steam\steamapps\common\Brotato`. For another location, run `python start.py "D:\Games\Brotato"` from the project folder instead.
3. Launch Brotato through Steam. The console should show `Connected. Start a wave.` in the menu.
4. Start a wave and compare the console with the health bar. Move to check the coordinates and watch the enemy count change.

Press Ctrl+C to stop the receiver. To restart it while the game is running, run `Start.cmd` again. The mod reconnects automatically.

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

The mod connects to TCP port 27841 on 127.0.0.1 and sends up to 20 newline-delimited UTF-8 JSON objects per second. It accepts no commands. The console refreshes up to five times per second and displays player one and the nearest enemy. The recording includes all transmitted units.

| Field | Meaning |
| --- | --- |
| `seq`, `ms` | Sample number and milliseconds since engine startup |
| `paused` | Whether the scene tree is paused |
| `wave`, `time_left` | Wave number and seconds remaining when available |
| `state` | One of `menu`, `waiting`, `wave`, or `missing_units`. Do not use this field alone to detect episode completion. |
| `players`, `enemies` | Lists of units with an instance ID (`id`), global coordinates (`x`, `y`), and health (`hp`, `max_hp`). Unavailable health values are `null`. |

## Development

The 0.1.2 installer reads the source files directly. The optional 0.1.1 mod ZIP is for loaders that support local archives. After editing GDScript, run `python build.py` to refresh the ZIP, move the previous installed mod folder outside the game directory, then run `Start.cmd` and restart Brotato.

Run these checks from the project folder.

    python -B -m unittest discover -s tests
    python -B check_godot.py "C:\Tools\Godot_v3.6.1-stable_win64.exe"

The second check needs a free port and a separate Godot 3.6.1 executable. It runs a test scene with a player and three enemies, including one dead enemy. It requires no game files.
