"""Compare PPO settings or continued training versus a fresh start."""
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


def job(index, speed, policy=None, waves=5):
    task = dict(index=index, key=secrets.token_hex(24), setup=SETUP, waves=waves,
                tempo=[speed], policy=policy, deadline=time.monotonic()+90)
    task["launch"] = functools.partial(launch_dashboard, index, task)
    return task


def settings(source, steps, speed, seed, transfer=False, adaptive=False):
    from ppo import checkpoint_steps
    import zipfile
    from weapon_math import ARMED
    from threats import AWARE
    from weapon_effects import ENHANCED
    with zipfile.ZipFile(source) as archive:
        shape = json.loads(archive.read("data"))["observation_space"]["_shape"]
        allowed = (ARMED, AWARE, ENHANCED) if adaptive else (ARMED,)
        if len(shape) != 1 or shape[0] not in allowed:
            raise ValueError(f"Choose a dashboard checkpoint with one of these input widths: {allowed}")
    if steps < 1000 or steps % 1000 or not 1 <= speed <= 10:
        raise ValueError("Choose a positive multiple of 1000 steps and speed from 1 to 10.")
    start = checkpoint_steps(source)
    shop = source.with_suffix(".build.json")
    return dict(source=str(source.resolve()), start=start, starts=dict(A=start, B=0 if transfer and not adaptive else start),
                adaptive=adaptive, source_width=shape[0], candidate_width=ENHANCED if adaptive else ARMED,
                sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                shop_sha256=hashlib.sha256(shop.read_bytes()).hexdigest(),
                settings={arm: CONFIGS["B" if transfer else arm] for arm in CONFIGS},
                steps=steps, speed=speed, seed=seed, setup=SETUP, waves=10 if transfer else 5,
                transfer=transfer)


def plan(root, arm, config):
    start = config["starts"][arm]
    if config.get("adaptive") and arm == "A":
        return Path(config["source"]), 0
    source = None if config["transfer"] and arm == "B" and not config.get("adaptive") else Path(config["source"])
    target = start + config["steps"]
    latest = root/arm/"latest.zip"
    if latest.exists():
        from ppo import checkpoint_steps
        saved = checkpoint_steps(latest)
        if not start <= saved <= target or not latest.with_suffix(".build.json").exists():
            raise ValueError(f"Invalid checkpoint pair for {arm}.")
        return latest, target - saved
    return source, config["steps"]


def trial(arm, root, config, stop):
    from parallel import train, make_views, checkpoint_steps
    from threats import AWARE
    folder = root / arm
    try:
        source, steps = plan(root, arm, config)
        if not steps:
            if config.get("adaptive") and arm == "A":
                import shutil
                folder.mkdir(exist_ok=True)
                for suffix in (".zip", ".build.json"):
                    shutil.copyfile(source.with_suffix(suffix), folder / ("latest"+suffix))
            return
        args = argparse.Namespace(resume=source, speed=config["speed"], workers=2, setup=SETUP,
                                  waves=config["waves"], steps=steps, seed=config["seed"],
                                  experiment=config["settings"][arm], learn_shop=config["transfer"],
                                  adaptive=bool(config.get("adaptive")), input_size=config.get("candidate_width", AWARE),
                                  starter="AI" if config.get("adaptive") else "Fixed",
                                  restarting=folder.exists(), watch=None)
        views = make_views(args)
        for index, view in enumerate(views, 1 if arm == "A" else 3):
            view.stop = stop
            view.job = job(index, args.speed, waves=args.waves)
        from ab_live import publish
        with publish(root, views):
            train(args, views, folder)
        if checkpoint_steps(folder/"latest.zip") != config["starts"][arm] + config["steps"]:
            raise RuntimeError("Incomplete trial")
    except BaseException:
        stop.set()
        (root/f"{arm}-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise


def train_pair(root, config):
    source = Path(config["source"])
    for path, key in [(source, "sha256"), (source.with_suffix(".build.json"), "shop_sha256")]:
        if hashlib.sha256(path.read_bytes()).hexdigest() != config[key]:
            raise ValueError(f"Source changed: {path.name}")
    print("Experiment:", root, flush=True)
    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    children = []
    try:
        for arm in CONFIGS:
            child = ctx.Process(target=trial, args=(arm, root, config, stop))
            child.start()
            children.append(child)
        while any(p.is_alive() for p in children):
            if any(p.exitcode not in (0, None) for p in children) or (root/"stop.request").exists():
                stop.set()
            time.sleep(0.5)
    finally:
        stop.set()
        for child in children:
            child.join()
    if any(p.exitcode for p in children):
        raise RuntimeError(f"Trial interrupted. See logs under {root}.")


def run(root, config):
    def status(phase):
        tmp = root/"status.tmp"
        tmp.write_text(json.dumps(dict(phase=phase, time=time.time())))
        tmp.replace(root/"status.json")

    (root/"stop.request").unlink(missing_ok=True)
    try:
        status("Training")
        train_pair(root, config)
        if config["runs"]:
            status("Evaluating")
            time.sleep(4)
            from ab_eval import compare
            compare(root, config["runs"])
        status("Finished")
    except BaseException:
        status("Interrupted")
        (root/"error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Checkpoint, or experiment directory with --resume")
    parser.add_argument("--steps", type=int)
    parser.add_argument("--speed", type=float, default=3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--transfer", action="store_true", help="A continues, B starts fresh, both learn shopping")
    parser.add_argument("--adaptive", action="store_true", help="Compare the frozen source against adaptive continuation")
    parser.add_argument("--waves", type=int, choices=range(1, 21), help="Last wave of each attempt")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--runs", type=int, help="Automatic frozen evaluation attempts per variant")
    args = parser.parse_args()
    if args.resume:
        root = args.source
        config = json.loads((root/"experiment.json").read_text())
    else:
        steps = args.steps if args.steps is not None else (250000 if args.transfer else 10000)
        if args.adaptive and args.transfer:
            parser.error("Choose either --adaptive or --transfer.")
        config = settings(args.source, steps, args.speed, args.seed, args.transfer or args.adaptive, args.adaptive)
        if args.waves is not None:
            config["waves"] = args.waves
        config["runs"] = args.runs if args.runs is not None else (20 if args.transfer else 0)
        if config["runs"] < 0 or config["runs"] % 4:
            parser.error("Choose zero or a multiple of four evaluation attempts per variant.")
        root = Path("runs/ab") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        root.mkdir(parents=True)
        (root/"experiment.json").write_text(json.dumps(config, indent=2))
    import msvcrt
    with (root/"active.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        run(root, config)


if __name__ == "__main__":
    main()
