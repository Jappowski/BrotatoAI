"""Single-environment PPO training, resume and deterministic playback."""
import argparse
import copy
import zipfile
from awake import Awake
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from statistics import mean

import torch
from stable_baselines3 import PPO
from stable_baselines3.common.callbacks import BaseCallback

from brotato_env import BrotatoEnv, LEGACY, RICH
from motion import Motion

ROOT = Path("runs")
SETUP = ("character", "weapon", "difficulty")


def baseline(frame, speed):
    scores = []
    for path in ROOT.glob("wave1-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                if item["speed"] == speed and all(item[k] == frame[k] for k in SETUP):
                    scores.append(float(item["reward"]))
            except (KeyError, ValueError, TypeError):
                continue
    return mean(scores) if scores else None


def checkpoint_steps(path):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError(f"Damaged checkpoint: {path}")
        return int(json.loads(archive.read("data"))["num_timesteps"])


def recover(args, path=None, goal=None):
    if path is None:
        candidates = sorted((ROOT / "ppo").glob("*/latest.zip"),
                            key=lambda p: p.stat().st_mtime_ns, reverse=True)
        if not candidates:
            raise ValueError("No latest.zip found under runs/ppo.")
        path = candidates[0]
    saved = checkpoint_steps(path)
    config = path.parent / "session.json"
    settings = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    target = goal or settings.get("goal", 100000)
    if saved >= target:
        raise ValueError("Target reached. Use --resume and --steps for additional training.")
    result = copy.copy(args)
    result.resume = path
    result.steps = target - saved
    result.speed = settings.get("speed", args.speed)
    print(f"Restoring {path} at step {saved:,}. Target: {target:,}.")
    return result


class Progress:
    """The monitor reads snapshots here without opening another game socket."""
    def __init__(self, args):
        self.awake = Awake()
        self.offset = 0
        self.features = RICH
        self.updates = 0
        self.motion = {}
        self.source = "New"
        self.checkpoint = 0
        self.goal = None
        self.stop = threading.Event()
        self.done = threading.Event()
        self.status = "Preparing model"
        self.latest = None
        self.request = None
        self.watch = bool(args.watch)
        self.speed = args.speed
        self.target = args.episodes if self.watch else args.steps
        self.steps = self.episodes = 0
        self.score = 0
        self.history = ()
        self.action = (0, 0)
        self.reference = None
        self.error = None
        self.path = None

    def receive(self, row):
        if hasattr(self, "job"):
            if self.job.get("closing"):
                raise InterruptedError()
            if row.get("training") and row.get("control_ready") and "loadout" not in row:
                raise RuntimeError("Weapon telemetry unavailable. Check the arena log.")
            if row.get("dashboard_worker") != self.job["index"]:
                raise RuntimeError("Unexpected client on the dashboard port.")
            if row.get("training_error"):
                raise RuntimeError(row["training_error"])
            if row.get("training"):
                self.job["armed"] = True
            if not self.job.get("armed") and time.monotonic() > self.job["deadline"]:
                raise RuntimeError("Game startup timed out. Check the isolated game log.")
        if self.stop.is_set():
            raise InterruptedError("Stop requested")
        if "ppo_hold" not in row:
            raise RuntimeError("Install mod 0.5.0 and restart Brotato.")
        if self.features == RICH and "trees" not in row:
            raise RuntimeError("Update the mod to 0.6.0 and restart Brotato.")
        if row.get("training"):
            self.awake.begin()
        if not row.get("training"):
            self.status = "Setting up wave" if hasattr(self, "job") else "Wave 1: press Ctrl+Shift+T"
        elif not row.get("ppo_hold"):
            self.status = "Watching PPO" if self.watch else "Collecting experience"
        if row.get("training") and row.get("wave_ended"):
            self.status = "Shopping" if row.get("wave") is None else "Wave complete"
        self.latest = (time.monotonic(), row)


class LiveEnv(BrotatoEnv):
    def __init__(self, progress, log):
        super().__init__(progress.speed, progress.receive, progress.stop, progress.features)
        self.progress = progress
        self.log = log

    def reset(self, **kwargs):
        obs, info = super().reset(**kwargs)
        p = self.progress
        self.motion = Motion(info["frame"])
        self.start_gold = info["frame"]["gold"]
        self.start_hp = (info["frame"].get("stats") or {}).get("stat_max_hp") or 20
        if getattr(self, "job", {}).get("variant"):
            from diagnostics import WaveTrace
            self.trace = WaveTrace(info["frame"], self.session.decisions)
        p.motion = {}
        p.score = 0
        p.action = (0, 0)
        if p.episodes == 0:
            p.reference = baseline(info["frame"], p.speed)
        return obs, info

    def step(self, action):
        p = self.progress
        p.action = tuple(map(float, action))
        obs, score, ended, truncated, info = super().step(action)
        if hasattr(self, "trace"):
            self.trace.observe(self.motion.previous, info["frame"])
        self.motion.update(info["frame"], p.action)
        p.motion = self.motion.summary()
        p.steps += 1
        p.score += score
        if ended:
            self.finish(info)
        return obs, score, ended, truncated, info

    def finish(self, info):
        p = self.progress
        p.episodes += 1
        p.history = (*p.history[-49:], p.score)
        record = {k: info["frame"].get(k) for k in (*SETUP, "wave", "trees_destroyed", "gold", "damage_taken", "kills", "deaths")}
        if hasattr(self, "trace"):
            record.update(arm=self.job["variant"], run=self.job["run"], worker=self.job["index"],
                          build=self.trace.build, hits=self.trace.hits)
        if getattr(self, "job", {}).get("policy"):
            from adaptive import needs
            record["earned"] = record["gold"] - self.start_gold
            self.job["needs"] = needs(record, p.motion, self.start_hp)
            record["practice"] = self.session.practice
            record["retry"] = self.session.repeats
            # A replay trains movement only. The original run already credited the shop.
            if not self.session.practice:
                self.job["policy"].wave_result(self.job["index"], self.session.decisions, record,
                                               info["outcome"], self.job["waves"])
            self.session.decisions.clear()
        record.update(p.motion, policy_update=p.updates, inputs=p.features, checkpoint=p.checkpoint)
        record.update(episode=p.episodes, step=p.steps, outcome=info["outcome"],
                      speed=p.speed, reward=round(p.score, 4))
        record["completed"] = time.time_ns()
        p.last_result = record
        print(json.dumps(record), file=self.log, flush=True)
        label = f"Episode {p.episodes}"
        if hasattr(self, "trace"):
            label = (f"Arena {self.job['index']} | {self.job['variant']} | "
                     f"Run {self.job['run']}/{self.job['runs']} | Wave {record['wave']}/{self.job['waves']}")
        print(f"{label} | {info['outcome']} | reward {p.score:.2f} | step {p.steps}")


def save(model, folder, name):
    temp = folder / "writing.zip"
    model.save(temp)
    os.replace(temp, folder / name)


class Updates(BaseCallback):
    def __init__(self, env, folder):
        super().__init__()
        self.live = env
        self.folder = folder
        self.held = False
        self.best = float("-inf")
        self.last_count = 0
        self.last_bucket = None

    def _on_step(self):
        return not self.live.progress.stop.is_set()

    def _on_rollout_end(self):
        self.live.session.hold(True)
        self.held = True
        p = self.live.progress
        p.status = "Updating PPO"
        if p.episodes > self.last_count:
            self.last_count = p.episodes
            value = mean(p.history[-10:])
            self.logger.record("arena/mean_reward_10", value)
            if p.reference is not None:
                self.logger.record("arena/bot_reward", p.reference)
            if value > self.best:
                save(self.model, self.folder, "best.zip")
                self.best = value

    def _on_rollout_start(self):
        if self.held:
            save(self.model, self.folder, "latest.zip")
            if self.num_timesteps // 5000 != self.last_bucket:
                save(self.model, self.folder, f"step-{self.num_timesteps}.zip")
            row = self.live.session.hold(False)
            self.model._last_obs[0] = self.live.encode(row)
            self.held = False
        self.live.progress.updates = self.model._n_updates // self.model.n_epochs
        self.last_bucket = self.num_timesteps // 5000


def execute(args, progress):
    torch.set_num_threads(1)
    directory = ROOT / ("watch" if args.watch else "ppo") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    directory.mkdir(parents=True)
    progress.path = directory
    print("Session:", directory.resolve())
    source = args.resume or args.watch
    tb = str(directory / "tensorboard")
    model = None
    if source:
        model = PPO.load(source, device="cpu", tensorboard_log=tb)
        progress.features = model.observation_space.shape[0]
        if progress.features not in (LEGACY, RICH):
            raise ValueError("Unsupported observation format")
        progress.updates = model._n_updates // model.n_epochs
        progress.checkpoint = model.num_timesteps
        progress.source = Path(source).stem
    with (directory / "episodes.jsonl").open("x", encoding="utf-8") as log, LiveEnv(progress, log) as env:
        if model is not None:
            model.set_env(env)
        else:
            model = PPO("MlpPolicy", env, device="cpu", n_steps=500, batch_size=50,
                        learning_rate=0.0003, tensorboard_log=tb, verbose=1)
        if not args.watch:
            progress.offset = model.num_timesteps
            progress.goal = progress.offset + args.steps
            progress.target = progress.goal
            (directory / "session.json").write_text(json.dumps({
                "goal": progress.goal, "speed": args.speed, "start": progress.offset, "inputs": progress.features,
                "source": str(source) if source else None
            }, indent=2), encoding="utf-8")
        progress.status = "Waiting for Brotato"
        try:
            if args.watch:
                for _ in range(args.episodes):
                    obs, _ = env.reset()
                    while True:
                        action, _ = model.predict(obs, deterministic=True)
                        obs, _, ended, truncated, _ = env.step(action)
                        if ended or truncated:
                            break
            else:
                model.learn(args.steps, callback=Updates(env, directory),
                            reset_num_timesteps=not args.resume)
                progress.updates = model._n_updates // model.n_epochs
        finally:
            env.close()
            if not args.watch and progress.steps:
                save(model, directory, "latest.zip")
                if model.num_timesteps % 5000 == 0:
                    save(model, directory, f"step-{model.num_timesteps}.zip")


def worker(args, progress):
    try:
        execute(args, progress)
        progress.status = "Stopped" if progress.stop.is_set() else "Finished"
    except (InterruptedError, KeyboardInterrupt):
        progress.status = "Stopped"
    except Exception as error:
        import traceback
        traceback.print_exc()
        progress.error = str(error)
        progress.status = "Stopped - see console"
    finally:
        progress.awake.end()
        if progress.path is not None:
            try:
                (progress.path / "status.json").write_text(json.dumps({
                    "status": progress.status, "error": progress.error,
                    "steps": progress.offset + progress.steps, "episodes": progress.episodes,
                    "ended_at": datetime.now().isoformat()
                }, indent=2), encoding="utf-8")
            except OSError as exc:
                print("Could not save session status:", exc)
        progress.done.set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--recover", action="store_true", help="Continue the most recent local training goal")
    modes.add_argument("--resume", type=Path, help="Local PPO checkpoint to continue")
    modes.add_argument("--watch", type=Path, help="Local PPO checkpoint to play")
    parser.add_argument("--steps", type=int, default=100000)
    parser.add_argument("--episodes", type=int, default=3)
    parser.add_argument("--speed", type=float, default=2)
    parser.add_argument("--no-view", action="store_true")
    args = parser.parse_args()
    if args.steps <= 0 or args.episodes <= 0 or not 1 <= args.speed <= 10:
        parser.error("Choose positive counts and a speed from 1 to 10.")
    if args.recover:
        try:
            args = recover(args)
        except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
            parser.error(str(exc))
    progress = Progress(args)
    if args.no_view:
        worker(args, progress)
    else:
        import tkinter as tk
        from ppo_view import TrainingMonitor
        root = tk.Tk()
        def restart():
            nonlocal args, progress, thread
            if not progress.done.is_set():
                return
            thread.join()
            path = progress.path / "latest.zip" if progress.path else None
            if not progress.watch and path and path.is_file():
                try:
                    args = recover(args, path, progress.goal)
                except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
                    from tkinter import messagebox
                    messagebox.showerror("Cannot resume", str(exc))
                    return
            progress = Progress(args)
            monitor.feed = progress
            monitor.last = None
            thread = threading.Thread(target=worker, args=(args, progress))
            thread.start()

        monitor = TrainingMonitor(root, progress, restart)
        thread = threading.Thread(target=worker, args=(args, progress))
        thread.start()
        try:
            root.mainloop()
        finally:
            progress.stop.set()
            thread.join()
    print(progress.status)
    if progress.error:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
