"""Prepare and launch isolated local clients using the installed game engine."""
import argparse
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import subprocess
import time

from start import DEFAULT, SOURCE


def paths(game, index, dashboard=False):
    if not 1 <= index <= 8:
        raise ValueError("Choose a worker from 1 to 8.")
    label = f"arena-{index:02d}" if dashboard else f"worker-{index:02d}"
    return game / "BrotatoAI" / label, Path(os.environ["APPDATA"]) / "BrotatoAI" / label, (27860 if dashboard else 27841) + index


def prepare(game, index, dashboard=False):
    folder, profile, port = paths(game, index, dashboard)
    original = game / "Brotato.pck"
    if not original.is_file() or not (game / "Brotato.exe").is_file():
        raise ValueError(f"No Brotato installation in {game}")
    if folder.resolve() != game.resolve() / "BrotatoAI" / folder.name:
        raise ValueError("Unexpected client directory redirection.")
    if profile.resolve() != Path(os.environ["APPDATA"]).resolve() / "BrotatoAI" / folder.name:
        raise ValueError("Unexpected profile directory redirection.")
    folder.mkdir(parents=True, exist_ok=True)
    pack = folder / "Brotato.pck"
    # Steam may replace the pack while older hard links still point at its previous file.
    if pack.exists() and not pack.samefile(original):
        pack = folder / f"Brotato-{original.stat().st_ino:x}.pck"
    if not pack.exists():
        os.link(original, pack)
    if not pack.samefile(original):
        raise ValueError("The worker link conflicts with another file. Check the isolated client directory.")
    script = folder / "mod_main.gd"
    code = (SOURCE / "mod_main.gd").read_text(encoding="utf-8")
    if code.count("const PORT = 27841") != 1 or code.count("func _ready():") != 1:
        raise ValueError("Worker template has changed. Check port assignment before launch.")
    code = code.replace("const PORT = 27841", f"const PORT = {port}")
    code = code.replace("func _ready():", f'''func _ready():
    if OS.get_user_data_dir().replace("\\\\", "/").get_file() != "{folder.name}":
        push_error("Unexpected training data folder")
        get_tree().quit()
        return
    OS.set_window_title("BrotatoAI - {folder.name}")
    print("[BrotatoAI] Isolated worker {index} PID ", OS.get_process_id())''')
    if dashboard:
        code = code.replace("func apply_command(line, now):", "func apply_command(line, now):\n    if dashboard_message(line):\n        return")
        code = code.replace("    receive_commands(now)", "    receive_commands(now)\n    dashboard_tick()")
        code = code.replace("    if status != StreamPeerTCP.STATUS_CONNECTED:", "    if status != StreamPeerTCP.STATUS_CONNECTED:\n        dashboard_tick()")
        code = code.replace("        Engine.time_scale = speed", "        Engine.time_scale = speed\n        sample_ms = int(round(100.0 / speed))")
        code = code.replace("if interval < PERIOD_MS and", "if hold_until == 0 and")
        code = code.replace("    data.arena_id = arena_id", "    data.dashboard_worker = " + str(index) + "\n    data.arena_id = arena_id")
        # Only isolated dashboard clients may follow the game into the shop.
        code = code.replace('run.get("current_wave") != 1', 'run.get("current_wave") < 1')
        code = code.replace("if training and not reset_pending and (not valid_run()",
                            "if training and not reset_pending and not between_waves() and (not valid_run()")
        code = code.replace("        training_gold = 0", "        begin_arena()\n        training_gold = 0")
        code = code.replace("    data.arena_id = arena_id", "    build_frame(data)\n    data.arena_id = arena_id")
        code = code.replace('    var enemies = spawner.get("enemies")\n    if typeof(enemies) == TYPE_ARRAY:',
                            '    watch_trees(spawner)\n    var enemies = spawner.get("enemies")\n    if typeof(enemies) == TYPE_ARRAY:')
        code = code.replace("hold_until = now + 10000", "hold_until = now + 35000")
        code = code.replace('    progress.reset_and_save_new_run_state()\n    get_node("/root/RunData").reset(true)',
                            "    if not dashboard_reset(progress):\n        return")
        code += "\n" + Path(__file__).with_name("dashboard_worker.gd").read_text(encoding="utf-8")
    config = (f'[application]\nconfig/use_custom_user_dir=true\n'
              f'config/custom_user_dir_name="BrotatoAI/{folder.name}"\n'
              f'[autoload]\nBrotatoAI="*{script.as_posix()}"\n')
    files = {folder / "steam_appid.txt": "1942280", script: code, folder / "remote_movement.gd": (SOURCE / "remote_movement.gd").read_text(),
             folder / "override.cfg": config}
    if dashboard:
        import hashlib
        code_name = "dashboard-" + hashlib.sha256(code.encode()).hexdigest()[:12] + ".gd"
        generated = folder / code_name
        files[generated] = files.pop(script)
        cfg = folder / "override.cfg"
        files[cfg] = config.replace(script.name, code_name)
        if cfg.exists() and cfg.read_text() != files[cfg]:
            import re
            prior = cfg.read_text(encoding="utf-8")
            match = re.search(r"dashboard-[a-f0-9]{12}\.gd", prior)
            if match and prior == config.replace(script.name, match.group()):
                cfg.write_text(files[cfg], encoding="utf-8")
    for path, content in files.items():
        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise ValueError(f"Existing worker file differs: {path}")
    for path, content in files.items():
        if not path.exists():
            with path.open("x", encoding="utf-8", newline="\n") as out:
                out.write(content)
    return pack


def running(folder):
    # A title check also finds clients started before the PID marker was introduced.
    user = ctypes.WinDLL("user32")
    title = f"BrotatoAI - {folder.name}"
    if user.FindWindowW(None, title):
        return True
    marker = folder / "client.pid"
    if not marker.exists():
        return False
    pid = int(marker.read_text())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) != 0
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


@contextmanager
def launching(index):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, f"Local\\BrotatoAI-Launcher-{index}")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:
            raise RuntimeError(f"Worker {index} is already starting.")
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def launch(game, index, prepare_only=False):
    folder, profile, port = paths(game, index)
    with launching(index):
        if running(folder):
            print(f"{folder.name} is already running. TCP {port}")
            return
        pack = prepare(game, index)
        print(f"Profile: {profile} | TCP {port}", flush=True)
        if prepare_only:
            return
        process = subprocess.Popen([str(game / "Brotato.exe"), "--main-pack", str(pack),
                                    "--windowed", "--resolution", "960x540"], cwd=folder)
        print(f"Started PID {process.pid}", flush=True)
        (folder / "client.pid").write_text(str(process.pid))
        log = profile / "logs" / "godot.log"
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError(f"Client exited during startup (code {process.returncode}). Check Steam and the worker log.")
            if log.exists():
                text = log.read_text(encoding="utf-8", errors="replace")
                if "steam_is_owned: True" in text and ctypes.windll.user32.FindWindowW(None, f"BrotatoAI - {folder.name}"):
                    print(f"{folder.name} is ready.")
                    return
            time.sleep(0.25)
        raise RuntimeError("Startup unconfirmed. Check the client window before continuing.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=int, nargs="+", choices=range(1, 9))
    parser.add_argument("--game", type=Path, default=DEFAULT)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    for index in dict.fromkeys(args.index):
        launch(args.game.resolve(), index, args.prepare_only)


def launch_dashboard(index, job, game=DEFAULT):
    folder, profile, port = paths(game, index, True)
    with launching(100 + index):
        if running(folder):
            raise RuntimeError(f"Close the existing {folder.name} before starting a new session.")
        pack = prepare(game, index, True)
        character, weapon, danger = job["setup"]
        env = dict(os.environ, BROTATOAI_KEY=job["key"], BROTATOAI_CHARACTER=character,
                   BROTATOAI_WEAPON=weapon, BROTATOAI_DANGER=str(danger),
                   BROTATOAI_STARTERS="1" if job.get("starter_mode") else "0")
        process = subprocess.Popen([str(game / "Brotato.exe"), "--main-pack", str(pack),
                                    "--windowed", "--resolution", "800x450"], cwd=folder, env=env)
        (folder / "client.pid").write_text(str(process.pid))
        return process


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc))
