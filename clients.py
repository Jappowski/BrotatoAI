"""Prepare and launch isolated local clients using the installed game engine."""
import argparse
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import subprocess
import time

from start import DEFAULT, SOURCE


def paths(game, index):
    if not 1 <= index <= 8:
        raise ValueError("Choose a worker from 1 to 8.")
    label = f"worker-{index:02d}"
    return game / "BrotatoAI" / label, Path(os.environ["APPDATA"]) / "BrotatoAI" / label, 27841 + index


def prepare(game, index):
    folder, profile, port = paths(game, index)
    original = game / "Brotato.pck"
    if not original.is_file() or not (game / "Brotato.exe").is_file():
        raise ValueError(f"No Brotato installation in {game}")
    if folder.resolve() != game.resolve() / "BrotatoAI" / folder.name:
        raise ValueError("Unexpected client directory redirection.")
    if profile.resolve() != Path(os.environ["APPDATA"]).resolve() / "BrotatoAI" / folder.name:
        raise ValueError("Unexpected profile directory redirection.")
    folder.mkdir(parents=True, exist_ok=True)
    pack = folder / "Brotato.pck"
    if not pack.exists():
        os.link(original, pack)
    if not pack.samefile(original):
        raise ValueError("The game pack changed. Remove only the old worker link before retrying.")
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
    config = (f'[application]\nconfig/use_custom_user_dir=true\n'
              f'config/custom_user_dir_name="BrotatoAI/{folder.name}"\n'
              f'[autoload]\nBrotatoAI="*{script.as_posix()}"\n')
    files = {folder / "steam_appid.txt": "1942280", script: code, folder / "remote_movement.gd": (SOURCE / "remote_movement.gd").read_text(),
             folder / "override.cfg": config}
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


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc))
