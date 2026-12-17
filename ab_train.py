"""Run two independent PPO trials from the same trusted dashboard checkpoint."""
import argparse
from datetime import datetime
import functools
import hashlib
import json
import multiprocessing as mp
from pathlib import Path
import secrets
import time
import traceback

from clients import launch_dashboard

SETUP = ("character_well_rounded", "weapon_smg_1", 3)
CONFIGS = {
    "A": dict(learning_rate=0.0003, n_epochs=10, batch_size=50, n_steps=250, target_kl=None),
    "B": dict(learning_rate=0.0001, n_epochs=5, batch_size=100, n_steps=500, target_kl=0.03),
}


def job(index, speed, policy=None):
    task = dict(index=index, key=secrets.token_hex(24), setup=SETUP, waves=5,
                tempo=[speed], policy=policy, deadline=time.monotonic()+90)
    task["launch"] = functools.partial(launch_dashboard, index, task)
    return task


def trial(arm, root, source, steps, speed, seed, stop):
    from parallel import train, make_views, checkpoint_steps
    args = argparse.Namespace(resume=source, speed=speed, workers=2, setup=SETUP, waves=5,
                              steps=steps, seed=seed, experiment=CONFIGS[arm], watch=None)
    views = make_views(args)
    for index, view in enumerate(views, 1 if arm == "A" else 3):
        view.stop = stop
        view.job = job(index, speed)
    folder = root / arm
    try:
        train(args, views, folder)
        if checkpoint_steps(folder/"latest.zip") != checkpoint_steps(source) + steps:
            raise RuntimeError("Incomplete trial")
    except BaseException:
        stop.set()
        (root/f"{arm}-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise


def train_pair(source, steps, speed, seed):
    from ppo import checkpoint_steps
    import zipfile
    from weapon_math import ARMED
    with zipfile.ZipFile(source) as archive:
        if json.loads(archive.read("data"))["observation_space"]["_shape"] != [ARMED]:
            raise ValueError(f"Choose a {ARMED}-input dashboard checkpoint.")
    if steps < 1000 or steps % 1000:
        raise ValueError("Steps per variant must be a positive multiple of 1000.")
    shop = source.with_suffix(".build.json")
    config = dict(source=str(source.resolve()), start=checkpoint_steps(source),
                  sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  shop_sha256=hashlib.sha256(shop.read_bytes()).hexdigest(),
                  settings=CONFIGS, steps=steps, speed=speed, seed=seed, setup=SETUP, waves=5)
    root = Path("runs/ab") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    root.mkdir(parents=True)
    (root/"experiment.json").write_text(json.dumps(config, indent=2))
    print("Experiment:", root, flush=True)
    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    children = []
    try:
        for arm in CONFIGS:
            child = ctx.Process(target=trial, args=(arm, root, source, steps, speed, seed, stop))
            child.start()
            children.append(child)
        while any(p.is_alive() for p in children):
            if any(p.exitcode not in (0, None) for p in children):
                stop.set()
            time.sleep(0.5)
    finally:
        stop.set()
        for child in children:
            child.join()
    if any(p.exitcode for p in children):
        raise RuntimeError(f"Trial interrupted. See logs under {root}.")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--steps", type=int, default=10000)
    parser.add_argument("--speed", type=float, default=3)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not 1 <= args.speed <= 10:
        parser.error("Choose speed from 1 to 10.")
    train_pair(args.source, args.steps, args.speed, args.seed)


if __name__ == "__main__":
    main()
