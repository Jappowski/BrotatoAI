"""Evaluate two frozen dashboard movement policies across four rotating arenas."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from ab_live import publish
import hashlib
import json
from pathlib import Path
from statistics import mean, median
import threading

from ab_train import job, SETUP


def assignment(index, run, arms="AB"):
    return arms[(index - 1 + run) % len(arms)]


def records(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def evaluate(index, folder, count, speed, models, shops, stop, waves, shared_shop=False):
    from ppo import LiveEnv, Progress
    from training import RefreshMovement
    from weapon_math import ARMED
    progress = Progress(argparse.Namespace(watch=True, episodes=count, speed=speed))
    progress.features = ARMED
    progress.stop = stop
    progress.job = job(index, speed, waves=waves)
    adaptive = getattr(shops["B"], "adaptive", None) is not None
    if adaptive and not shared_shop:
        progress.job["starter_mode"] = "Fixed"
    progress.job["movement_log"] = folder / f"movement-{index}.jsonl"
    path = folder / f"runs-{index}.jsonl"
    arms = tuple(models)
    completed = records(path)
    for n, row in enumerate(completed):
        if (row["arena"], row["run"], row["arm"]) != (index, n+1, assignment(index, n, arms)):
            raise ValueError("Saved evaluation order does not match the requested models.")
    if len(completed) > count:
        raise ValueError("This evaluation already has more runs than requested.")
    if len(completed) >= count:
        return
    try:
        with publish(folder.parent, [progress]), (folder/f"waves-{index}.jsonl").open("a") as log, LiveEnv(progress, log) as env:
            env.address = ("127.0.0.1", 27860 + index)
            env.job = progress.job
            for n in range(len(completed), count):
                if (folder.parent/"stop.request").exists():
                    raise InterruptedError("Evaluation stopped.")
                arm = assignment(index, n, arms)
                model = models[arm]
                progress.job["policy"] = shops[arm]
                if adaptive and not shared_shop:
                    progress.job["starter_mode"] = "AI" if arm != "A" else "Fixed"
                if adaptive or shared_shop:
                    progress.features = env.size = model.observation_space.shape[0]
                progress.job.update(variant=arm, run=n+1, runs=count, recent=(), shop=())
                progress.checkpoint = model.num_timesteps
                trial = dict(arm=arm, arena=index, run=n+1, waves=0, damage=0, earned=0, trees=0)
                for wave in range(1, waves+1):
                    progress.job["wave"] = wave
                    obs, info = env.reset()
                    expected = (SETUP[0], progress.job.get("starter", SETUP[1]), SETUP[2])
                    trial["weapon"] = expected[1]
                    if env.session.setup != expected or info["frame"]["wave"] != wave:
                        raise RuntimeError(f"Arena {index}: wrong wave or setup.")
                    start = info["frame"]["gold"]
                    while True:
                        action, _ = model.predict(obs, deterministic=True)
                        try:
                            obs, _, ended, truncated, info = env.step(action)
                        except RefreshMovement:
                            obs = env.encode(env.session.frame)
                            continue
                        if truncated:
                            raise RuntimeError("Truncated evaluation.")
                        if ended:
                            break
                    row = info["frame"]
                    trial["damage"] += row["damage_taken"]
                    trial["earned"] += row["gold"] - start
                    trial["trees"] += row["trees_destroyed"]
                    if info["outcome"] != "cleared":
                        break
                    trial["waves"] += 1
                with path.open("a") as output:
                    print(json.dumps(trial), file=output)
                print(index, n+1, arm, trial["waves"], flush=True)
    finally:
        progress.awake.end()


def summary(root, arms="AB"):
    limit = json.loads((root/"experiment.json").read_text())["waves"]
    trials = [r for i in range(1, 5) for r in records(root/"eval"/f"runs-{i}.jsonl")]
    result = {}
    for arm in arms:
        updates = records(root/arm/"updates.jsonl")
        runs = [r for r in trials if r["arm"] == arm]
        if not runs:
            continue
        kl = [r["approx_kl"] for r in updates if r.get("approx_kl") is not None]
        result[arm] = dict(runs=len(runs), wins=sum(r["waves"] == limit for r in runs),
                           median_approx_kl=median(kl) if kl else None, kl_samples=len(kl),
                           max_approx_kl=max(kl, default=None),
                           clip_fraction=mean(r["clip_fraction"] for r in updates) if updates else None,
                           epochs=sum(r["epochs"] for r in updates),
                           **{key: mean(r[key] for r in runs) for key in ("waves", "damage", "earned", "trees")})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--runs", type=int, default=20, help="Full attempts per variant, a multiple of four")
    args = parser.parse_args()
    if args.runs < 4 or args.runs % 4:
        parser.error("Choose a positive multiple of four.")
    compare(args.root, args.runs)


def compare(root, count):
    import torch
    from stable_baselines3 import PPO
    from build_policy import BuildPolicy
    from weapon_math import ARMED
    from threats import AWARE
    from weapon_effects import ENHANCED
    config = json.loads((root/"experiment.json").read_text())
    folder = root/"eval"
    folder.mkdir(exist_ok=True)
    torch.set_num_threads(1)
    models = {}
    for arm in "AB":
        path = root/arm/"latest.zip"
        model = PPO.load(path, device="cpu")
        steps = 0 if config.get("adaptive") and arm == "A" else config["steps"]
        size = ARMED
        if config.get("adaptive"):
            size = config.get("candidate_width", AWARE) if arm == "B" else config.get("source_width", ARMED)
        if model.num_timesteps != config.get("starts", {}).get(arm, config["start"]) + steps or model.observation_space.shape != (size,):
            raise ValueError(f"{arm}: wrong checkpoint or incomplete trial.")
        models[arm] = model
    source = Path(config["source"])
    if hashlib.sha256(source.with_suffix(".build.json").read_bytes()).hexdigest() != config["shop_sha256"]:
        raise ValueError("The reference build policy changed.")
    shops = {}
    for arm in "AB":
        checkpoint = root/arm/"latest.zip" if config.get("transfer") else source
        if not checkpoint.with_suffix(".build.json").exists():
            raise ValueError(f"{arm}: missing build policy.")
        size = models[arm].observation_space.shape[0]
        shops[arm] = BuildPolicy(folder, checkpoint, frozen=True, adaptive=size in (AWARE, ENHANCED),
                                 effect_aware=size == ENHANCED)
    run_frozen(root, config, models, shops, count)


def run_frozen(root, config, models, shops, count):
    if count <= 0 or count % 4:
        raise ValueError("Choose a positive multiple of four attempts per variant.")
    folder = root/"eval"
    stop = threading.Event()
    with ThreadPoolExecutor(4) as pool:
        tasks = [pool.submit(evaluate, i, folder, count*len(models)//4, config["speed"], models, shops, stop, config["waves"],
                             config.get("shared_shop", False))
                 for i in range(1, 5)]
        try:
            for task in as_completed(tasks):
                task.result()
        finally:
            stop.set()
    result = summary(root, models)
    if set(result) != set(models) or any(r["runs"] != count for r in result.values()):
        raise RuntimeError("Incomplete comparison.")
    (root/"summary.json").write_text(json.dumps(result, indent=2))
    print(result)


if __name__ == "__main__":
    main()
