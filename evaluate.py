"""Compare two trusted PPO checkpoints and the rule-based bot on three isolated arenas."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import functools
import json
from pathlib import Path
import secrets
from statistics import mean
import threading
import time

import torch
from stable_baselines3 import PPO
from bot import choose
from brotato_env import LEGACY, RICH, ARMED, AWARE, ENHANCED
from clients import launch_dashboard
from ppo import LiveEnv, Progress


def evaluate_worker(index, args, models, stop, folder):
    p = Progress(args)
    p.stop = stop
    p.features = ENHANCED
    setup = ("character_well_rounded", "weapon_smg_1", 3)
    job = dict(index=index, key=secrets.token_hex(24), setup=setup, deadline=time.monotonic()+90)
    job["launch"] = functools.partial(launch_dashboard, index, job)
    p.job = job
    results = []
    try:
        with (folder/f"worker-{index:02d}.jsonl").open("x", encoding="utf-8") as log, LiveEnv(p, log) as env:
            env.address = ("127.0.0.1", 27860 + index)
            env.job = job
            for n in range(args.episodes):
                label, model = models[(n + index - 1) % len(models)]
                obs, info = env.reset()
                if env.session.setup != setup:
                    raise RuntimeError(f"Unexpected setup on arena {index}: {env.session.setup}")
                p.checkpoint = model.num_timesteps if model else 0
                p.updates = model._n_updates // model.n_epochs if model else 0
                p.features = model.observation_space.shape[0] if model else 0
                previous = (0, 0)
                while True:
                    if model:
                        action, _ = model.predict(obs[:p.features], deterministic=True)
                    else:
                        action = choose(info["frame"], previous)
                        previous = action
                    obs, _, ended, truncated, info = env.step(action)
                    if ended or truncated:
                        break
                row = info["frame"]
                record = {k: row[k] for k in ("kills", "gold", "damage_taken", "deaths", "difficulty")}
                record.update(p.motion, arena=index, episode=n+1, policy=label, outcome=info["outcome"],
                              terminal_speed=row["speed"], speed=args.speed,
                              checkpoint=p.checkpoint, reward=round(p.score, 4))
                results.append(record)
                with (folder/f"scores-{index:02d}.jsonl").open("a", encoding="utf-8") as out:
                    print(json.dumps(record), file=out)
    finally:
        p.awake.end()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--episodes", type=int, default=30, help="Episodes per policy, a multiple of three")
    parser.add_argument("--speed", type=float, default=3)
    args = parser.parse_args()
    if args.episodes < 3 or args.episodes % 3 or not 1 <= args.speed <= 3:
        parser.error("Use a positive multiple of three and speed 1 to 3.")
    args.watch, args.steps = True, 0
    torch.set_num_threads(1)
    models = [("old", PPO.load(args.old, device="cpu")), ("new", PPO.load(args.new, device="cpu")), ("bot", None)]
    for _, model in models[:2]:
        if model.observation_space.shape[0] not in (LEGACY, RICH, ARMED, AWARE, ENHANCED):
            raise ValueError("Unsupported policy")
    folder = Path("runs/evaluation") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print("Evaluation:", folder, flush=True)
    (folder/"config.json").write_text(json.dumps(vars(args), default=str, indent=2))
    stop = threading.Event()
    results = []
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(evaluate_worker, i, args, models, stop, folder) for i in range(1, 4)]
        try:
            for job in as_completed(jobs):
                results.extend(job.result())
        finally:
            stop.set()
    summary = {}
    for label, _ in models:
        group = [r for r in results if r["policy"] == label]
        summary[label] = {k: mean(r[k] for r in group if r[k] is not None)
                          for k in ("reward", "gold", "kills", "wall_pct", "reversals", "damage_taken",
                                    "decisions_per_game_second") if any(r[k] is not None for r in group)}
        summary[label]["cleared"] = sum(r["outcome"] == "cleared" for r in group)
        summary[label]["episodes"] = len(group)
    (folder/"summary.json").write_text(json.dumps(summary, indent=2))
    print(summary)


if __name__ == "__main__":
    main()
