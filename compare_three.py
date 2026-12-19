"""Rotate three frozen versions of B over four isolated arenas."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
import traceback

from ab_eval import run_frozen
from ab_train import SETUP
from build_policy import BuildPolicy
from weapon_math import ARMED
from threats import AWARE
from weapon_effects import ENHANCED


def hashes(paths):
    return [hashlib.sha256(f.read_bytes()).hexdigest() for p in paths
            for f in (p, p.with_suffix(".build.json"))]


def run(root, config):
    import torch
    from stable_baselines3 import PPO
    torch.set_num_threads(1)
    paths = list(map(Path, config["sources"]))
    if hashes(paths) != config["hashes"]:
        raise ValueError("A source checkpoint changed.")
    models, shops = {}, {}
    for arm, path, width in zip("ABC", paths, [ARMED, AWARE, ENHANCED]):
        model = PPO.load(path, device="cpu")
        if model.observation_space.shape != (width,):
            raise ValueError(f"{arm} requires {width} movement inputs.")
        models[arm] = model
        shops[arm] = BuildPolicy(root/"eval", path, frozen=True, adaptive=arm != "A",
                                 effect_aware=arm == "C")
        print(arm, model.num_timesteps, width, flush=True)
    if config.get("shared_shop"):
        # One frozen object and identical starter on every arena. No exploration or learning.
        shops = dict.fromkeys(models, shops["C"])
        print("Movement comparison with frozen shop C and fixed SMG", flush=True)
    run_frozen(root, config, models, shops, config["runs"])


def main():
    import msvcrt
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--models", nargs=3, type=Path, metavar=("FRESH", "ADAPTIVE", "EFFECTS"))
    args.add_argument("--resume", type=Path)
    parser.add_argument("--shared-shop", action="store_true", help="Freeze shop C and start all models with SMG")
    options = parser.parse_args()
    if options.shared_shop and options.resume:
        parser.error("Resume uses the saved shop mode.")
    if options.resume:
        root = options.resume
        config = json.loads((root/"experiment.json").read_text())
    else:
        config = dict(sources=[str(p.resolve()) for p in options.models], hashes=hashes(options.models),
                      waves=20, runs=20, speed=3, setup=SETUP, shared_shop=options.shared_shop, labels=["Fresh", "Adaptive", "Effects"])
        root = Path("runs/comparisons") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        (root/"eval").mkdir(parents=True)
        (root/"experiment.json").write_text(json.dumps(config, indent=2))
    print(root, flush=True)

    def status(phase):
        tmp = root/"status.tmp"
        tmp.write_text(json.dumps(dict(phase=phase, time=time.time())))
        tmp.replace(root/"status.json")

    with (root/"active.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        (root/"stop.request").unlink(missing_ok=True)
        status("Evaluating")
        try:
            run(root, config)
        except BaseException:
            (root/"error.log").write_text(traceback.format_exc())
            status("Interrupted")
            raise
        status("Finished")


if __name__ == "__main__":
    main()
