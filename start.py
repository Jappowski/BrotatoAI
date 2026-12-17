from pathlib import Path
import argparse
import hashlib
import os
import tempfile
from receiver import serve, error_message

DEFAULT = Path(r"E:\Program Files (x86)\Steam\steamapps\common\Brotato")
SOURCE = Path(__file__).resolve().parent / "mods-unpacked" / "Konrad-BrotatoAI"
OLD_HASH = "b09fb2537a02f312821f11342c874314827fe78d0d8556883c374143031157f2"


PREVIOUS = {
    "mod_main.gd": "547551038eefce814b367be4715d616bd8b5e9292eccf487b78eb9eb6f94280e",
    "manifest.json": "0f88496196707d80ae5ea8bc69e1276410a488ef7fd5739969f3f512992491b1",
}


V020 = {
    "mod_main.gd": "83e5a28ec0a8fe1397859e2a1f693c03ce4054765b16d8cbde115f72698895fe",
    "manifest.json": "c110d0c9b229718b874e847c07681094c457ee2f1bfe52872b103f8d87ea47e5",
}


V030 = {
    "mod_main.gd": "3672830c1cd704ed2541d4272585fb181e696b1ba57bf029fadf6cbb951dbb9e",
    "manifest.json": "e60ea1837ae072dc0a9d604a0e3564018dec6cd48492d2cc5368315da96338e2",
}


V031 = {
    "mod_main.gd": "f0c3084cee8be779ea23a8ad1fac6324cbda544903115d0fcef272e2b9489b95",
    "manifest.json": "3c43bfa6f7bbd91240d0cd65ec45461aa3a770c837be7e30ab47fbe1d9317265",
}


V040 = {
    "mod_main.gd": "4bc1534cb945b3aa4626fe240113c2a034b842ecd419069dc93459577d8e1536",
    "manifest.json": "c25b515fac9136416c98e391325e0eac70f623f3c8b1d46deaf9dbfd64fd73c7",
}


V050 = {
    "mod_main.gd": "ebd3f739480041742a01155437911ef691ebde2101589ee5aa88a57d612d8ea6",
    "manifest.json": "2be7a5dfaa5ee52941b42dc166dccea744fd57105a7ccf154f8cff86e6556a18",
}


def install(game):
    if not (game / "Brotato.exe").is_file():
        raise ValueError(f"Could not find Brotato.exe in {game}")
    target = game / "mods-unpacked" / SOURCE.name
    cfg = game / "override.cfg"
    script = (target / "mod_main.gd").resolve().as_posix()
    config = ('; BrotatoAI 0.1.2\n[autoload]\nBrotatoAI="*' + script + '"\n').encode()
    previous = [config.replace(b"0.1.2", v) for v in (b"0.1.2", b"0.2.0", b"0.3.0", b"0.3.1", b"0.4.0", b"0.5.0", b"0.6.0")]
    config = previous[-1]
    if cfg.exists() and cfg.read_bytes() not in previous:
        raise ValueError(f"Found an existing configuration at {cfg}. No changes were made.")
    legacy = game / "mods" / f"{SOURCE.name}.zip"
    backup = legacy.with_suffix(".zip.disabled")
    files = {target / name: (SOURCE / name).read_bytes()
             for name in ("manifest.json", "remote_movement.gd", "mod_main.gd")}
    for path, content in files.items():
        if not path.exists() or path.read_bytes() == content:
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() not in (PREVIOUS.get(path.name), V020.get(path.name), V030.get(path.name), V031.get(path.name), V040.get(path.name), V050.get(path.name)):
            raise ValueError(f"Found a different version of {path}. Move it outside mods-unpacked before installing.")
    if legacy.exists():
        if hashlib.sha256(legacy.read_bytes()).hexdigest() != OLD_HASH or backup.exists():
            raise ValueError(f"Move {legacy} outside the mods folder to avoid loading the mod twice.")
    files[cfg] = config
    target.mkdir(parents=True, exist_ok=True)
    for path, content in files.items():
        if path.exists() and path.read_bytes() == content:
            continue
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            file.write(content)
        try:
            os.replace(file.name, path)
        finally:
            Path(file.name).unlink(missing_ok=True)
    if legacy.exists():
        legacy.rename(backup)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Install BrotatoAI and start telemetry.")
    parser.add_argument("game", type=Path, nargs="?", default=DEFAULT, help="Brotato folder")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--install-only", action="store_true", help="Install without starting the receiver")
    modes.add_argument("--movement-test", action="store_true", help="Run the square and circle test")
    args = parser.parse_args()
    try:
        print("Mod:", install(args.game))
        if not args.install_only:
            print("If you just installed or updated the mod, restart Brotato through Steam.")
            if args.movement_test:
                import movement_test
                with movement_test.connect() as game:
                    movement_test.run(game)
            else:
                serve()
    except KeyboardInterrupt:
        print()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(error_message(error))
