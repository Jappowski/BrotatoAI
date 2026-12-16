from pathlib import Path
import hashlib
import sys
from receiver import serve, error_message

DEFAULT = Path(r"E:\Program Files (x86)\Steam\steamapps\common\Brotato")
PACKAGE = Path(__file__).with_name("Konrad-BrotatoAI.zip")
SOURCE = PACKAGE.parent / "mods-unpacked" / PACKAGE.stem
OLD_HASH = "b09fb2537a02f312821f11342c874314827fe78d0d8556883c374143031157f2"


def install(game):
    if not (game / "Brotato.exe").is_file():
        raise ValueError(f"Could not find Brotato.exe in {game}")
    target = game / "mods-unpacked" / SOURCE.name
    cfg = game / "override.cfg"
    script = (target / "mod_main.gd").resolve().as_posix()
    config = ('; BrotatoAI 0.1.2\n[autoload]\nBrotatoAI="*' + script + '"\n').encode()
    if cfg.exists() and cfg.read_bytes() != config:
        raise ValueError(f"Found an existing configuration at {cfg}. No changes were made.")
    legacy = game / "mods" / PACKAGE.name
    backup = legacy.with_suffix(".zip.disabled")
    files = {target / name: (SOURCE / name).read_bytes()
             for name in ("manifest.json", "mod_main.gd")}
    for path, content in files.items():
        if path.exists() and path.read_bytes() != content:
            raise ValueError(f"Found a different version of {path}. Move it outside mods-unpacked before installing.")
    if legacy.exists():
        if hashlib.sha256(legacy.read_bytes()).hexdigest() != OLD_HASH or backup.exists():
            raise ValueError(f"Move {legacy} outside the mods folder to avoid loading the mod twice.")
    target.mkdir(parents=True, exist_ok=True)
    for path, content in files.items():
        if not path.exists():
            with path.open("xb") as file:
                file.write(content)
    if legacy.exists():
        legacy.rename(backup)
    if not cfg.exists():
        with cfg.open("xb") as file:
            file.write(config)
    return target


if __name__ == "__main__":
    try:
        print("Mod:", install(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT))
        if "--install-only" not in sys.argv:
            print("If you just installed or updated the mod, restart Brotato through Steam.")
            serve()
    except KeyboardInterrupt:
        print()
    except (OSError, ValueError) as error:
        raise SystemExit(error_message(error))
