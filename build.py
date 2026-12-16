from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parent
name = "Konrad-BrotatoAI"
with ZipFile(root / (name + ".zip"), "w", ZIP_DEFLATED) as archive:
    for filename in ("manifest.json", "remote_movement.gd", "mod_main.gd"):
        path = root / "mods-unpacked" / name / filename
        archive.write(path, path.relative_to(root))
