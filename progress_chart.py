"""Read local policy metadata without loading model weights."""
import json
from pathlib import Path
import zipfile
from statistics import mean

from weapon_math import ARMED
from threats import AWARE
from weapon_effects import ENHANCED

FRESH = f"From scratch  /  {ENHANCED} inputs"


def models(root=Path("runs")):
    choices = {FRESH: None}
    found = []
    for group in ("parallel", "ppo", "ab"):
        pattern = "*/[AB]/latest.zip" if group == "ab" else "*/*.zip"
        for path in (root/group).glob(pattern):
            if group == "ab" and not (path.parent.parent/"summary.json").is_file():
                continue
            if path.stem not in ("latest", "best") and not path.stem.startswith("step-"):
                continue
            try:
                with zipfile.ZipFile(path) as archive:
                    meta = json.loads(archive.read("data"))
                size = int(meta["observation_space"]["_shape"][0])
                count = int(meta["num_timesteps"])
                if size not in (167, 391, ARMED, AWARE, ENHANCED):
                    continue
                stamp = path.parent.name
                kind = path.stem if path.stem in ("latest", "best") else "snapshot"
                label = f"{count:,} steps  /  {size} inputs  /  {kind}  /  {stamp[4:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}"
                if group == "ab":
                    variant = "A Original" if path.parent.name == "A" else "B Lower rate"
                    settings = path.parent.parent / "experiment.json"
                    if settings.exists() and json.loads(settings.read_text()).get("transfer"):
                        variant = "A Continued" if path.parent.name == "A" else "B Fresh"
                    if settings.exists() and json.loads(settings.read_text()).get("adaptive"):
                        variant = "B Reference" if path.parent.name == "A" else "B Adaptive"
                    stamp = path.parent.parent.name
                    label = f"{variant}  /  {count:,} steps  /  {stamp[4:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}"
                found.append((path.stat().st_mtime_ns, label, path))
            except (OSError, KeyError, ValueError, IndexError, TypeError, zipfile.BadZipFile):
                continue
    for _, label, path in sorted(found, reverse=True):
        choices[label if label not in choices else f"{label} {path.parent.name}"] = path
    return choices


METRICS = {"Reward": "reward", "Survival %": "outcome", "Damage taken": "damage_taken",
           "Trees cut": "trees_destroyed", "Near wall %": "wall_pct"}


def series(records, metric, wave="All", scope="All"):
    key = METRICS[metric]
    rows = [r for r in records if (wave == "All" or r.get("wave") == int(wave))
            and (scope == "All" or bool(r.get("practice")) == (scope == "Practice"))
            and r.get(key) is not None]
    values = tuple(100 * (r[key] == "cleared") if key == "outcome" else float(r[key]) for r in rows[-50:])
    return values, len(rows)


def recent_rewards(root=Path("runs/parallel")):
    return series(recent_records(root), "Reward")


def recent_records(root=Path("runs/parallel")):
    for folder in sorted(root.glob("*"), reverse=True):
        entries = []
        for path in sorted(folder.glob("worker-*.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    row = json.loads(line)
                    row["reward"] = float(row["reward"])
                    entries.append((int(row.get("completed", row["step"])), path.name, row))
                except (KeyError, ValueError, TypeError):
                    continue
        if entries:
            return tuple(value for _, _, value in sorted(entries, key=lambda x: x[:2]))
    return ()


def moving_average(values):
    return [mean(values[max(0, i-9):i+1]) for i in range(len(values))]
