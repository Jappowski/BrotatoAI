"""Isolated local clients sharing one PPO policy. Never use the main game port."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
from statistics import mean
import threading
import traceback

import numpy as np
from stable_baselines3.common.callbacks import BaseCallback
from stable_baselines3.common.vec_env import DummyVecEnv
import torch

from brotato_env import RICH, LEGACY, ARMED, AWARE, ENHANCED
from arena_ppo import ArenaPPO
from build_policy import BuildPolicy
from training import outcome, reward
from ppo import LiveEnv, Progress, PPO, save, checkpoint_steps

ROOT = Path("runs/parallel")


class ArenaGroup(DummyVecEnv):
    """Use one persistent socket thread per game, including Windows power requests."""
    def __init__(self, views, logs):
        envs = [LiveEnv(p, log) for p, log in zip(views, logs)]
        for idx, env in enumerate(envs):
            env.address = ("127.0.0.1", 27842 + idx)
            if hasattr(views[idx], "job"):
                env.address = ("127.0.0.1", 27860 + views[idx].job["index"])
                env.job = views[idx].job
        super().__init__([lambda e=e: e for e in envs])
        self.threads = [ThreadPoolExecutor(1) for _ in envs]
        self.views = views
        self.stop = views[0].stop
        self.pending = {}
        self.closed = False
        self.combined_history = ()
        self.completed = 0
        self.samples = 0
        self.speed_log = None
        self.previous_speed = None
        self.rollout = 0
        self.held = False

    def both(self, operation):
        jobs = {thread.submit(operation, i, env): i
                for i, (thread, env) in enumerate(zip(self.threads, self.envs))}
        results = [None] * self.num_envs
        for future in as_completed(jobs):
            try:
                results[jobs[future]] = future.result()
            except BaseException:
                self.stop.set()
                raise
        return results

    def sync(self, hold):
        return np.stack(self.both(lambda _, env: env.encode(env.session.hold(hold))))

    def reset(self):
        ready = [threading.Event() for _ in self.envs]

        def prepare(i, env):
            _, info = env.reset(seed=self._seeds[i])
            if hasattr(env, "job") and not env.job.get("starter_mode") and env.session.setup != env.job["setup"]:
                raise RuntimeError(f"Worker {i+1} loaded {env.session.setup} instead of the selected setup.")
            self.reset_infos[i] = info
            env.session.hold(True)
            env.progress.status = "Waiting for other worker"
            ready[i].set()
            # Renew the temporary pause while the other player selects a loadout.
            while not self.stop.is_set():
                if all(flag.is_set() for flag in ready):
                    break
                row = next(env.session.stream)
                if not row.get("training") or not row.get("ppo_hold"):
                    raise RuntimeError(f"Worker {i+1} left training during setup.")
                if row["ms"] - env.session.frame["ms"] > 5000:
                    env.session.hold(False)
                    env.session.hold(True)
                    env.progress.status = "Waiting for other worker"
            if self.stop.is_set():
                raise InterruptedError()
            return env.session.setup

        setups = self.both(prepare)
        if not getattr(self.envs[0], "job", {}).get("starter_mode") and any(s != setups[0] for s in setups):
            raise RuntimeError("Choose the same character, weapon and danger on all clients.")
        self._reset_seeds()
        self._reset_options()
        return self.sync(False)

    def update_speed(self):
        speed = self.views[0].job["tempo"][0]
        if self.speed_log is not None and speed != self.previous_speed:
            print(json.dumps({"combined_step": self.samples, "speed": speed}), file=self.speed_log, flush=True)
            self.previous_speed = speed
        for env in self.envs:
            env.session.speed = speed
            env.progress.speed = speed

    def completed_wave(self, i):
        view = self.views[i]
        self.completed += 1
        self.combined_history = (*self.combined_history[-49:], view.history[-1])
        self.views[0].combined = (self.combined_history, self.completed)
        self.views[0].metrics = (*getattr(self.views[0], "metrics", ()), view.last_result)

    def resume_active(self, observations):
        jobs = {i: thread.submit(env.session.hold, False)
                for i, (thread, env) in enumerate(zip(self.threads, self.envs)) if i not in self.pending}
        for i, future in jobs.items():
            observations[i] = self.envs[i].encode(future.result())

    def step_wait(self):
        results = self.both(lambda i, env: env.step(self.actions[i]))
        obs, rewards, dones, infos = [], [], [], []
        for state, score, ended, truncated, info in results:
            obs.append(state)
            rewards.append(score)
            dones.append(ended or truncated)
            info["TimeLimit.truncated"] = truncated and not ended
            if ended or truncated:
                info["terminal_observation"] = state
            infos.append(info)
        self.samples += self.num_envs
        for p in self.views:
            p.total_steps = self.samples
        boundary = self.samples % self.rollout == 0
        if any(dones) or boundary:
            def wait_or_reset(i, env):
                if not dones[i]:
                    # A second arena may finish after step() but before the hold acknowledgement.
                    prior = env.session.frame
                    row = env.session.hold(True, allow_terminal=True)
                    if not outcome(row):
                        return env.encode(row)
                    delta = reward(prior, row)
                    rewards[i] += delta
                    env.progress.score += delta
                    dones[i] = True
                    infos[i].update(frame=row, outcome=outcome(row), terminal_observation=env.encode(row))
                    env.finish(infos[i])
                _, self.reset_infos[i] = env.reset()
                return env.encode(env.session.hold(True))
            obs = self.both(wait_or_reset)
            self.held = boundary
            if not boundary:
                obs = self.sync(False)
        for done, view in zip(dones, self.views):
            if done:
                self.completed += 1
                self.combined_history = (*self.combined_history[-49:], view.history[-1])
        self.views[0].combined = (self.combined_history, self.completed)
        return np.stack(obs), np.array(rewards, np.float32), np.array(dones, bool), infos

    def close(self):
        if self.closed:
            return
        self.closed = True
        for env in self.envs:
            if hasattr(env, "job"):
                env.job["closing"] = True
        def release(_, env):
            try:
                env.close()
            finally:
                env.progress.awake.end()
        try:
            self.both(release)
        finally:
            for thread in self.threads:
                thread.shutdown()


def checkpoint(model, folder, name, group):
    save(model, folder, name)
    if hasattr(group, "policy"):
        group.policy.save(folder / name)


class SharedUpdates(BaseCallback):
    def __init__(self, group, folder):
        super().__init__()
        self.group = group
        self.folder = folder
        self.best = float("-inf")
        self.waiting = False
        self.bucket = None
        self.recent = []

    def _on_step(self):
        for done, view in zip(self.locals["dones"], self.group.views):
            if done and view.history:
                self.recent.append(view.history[-1])
                self.recent = self.recent[-10:]
        return not self.group.stop.is_set()

    def record_change(self):
        if getattr(self, "epochs_before", None) is None:
            return
        metrics = self.model.logger.name_to_value
        row = dict(step=self.num_timesteps, approx_kl=float(metrics["train/approx_kl"]),
                   clip_fraction=float(metrics["train/clip_fraction"]),
                   epochs=self.model._n_updates - self.epochs_before,
                   rate=float(self.model.policy.optimizer.param_groups[0]["lr"]))
        with (self.folder/"updates.jsonl").open("a", encoding="utf-8") as log:
            print(json.dumps(row), file=log)
        self.epochs_before = None

    def _on_training_end(self):
        self.record_change()

    def _on_rollout_end(self):
        if self.group.experiment:
            self.epochs_before = self.model._n_updates
        if not self.group.held:
            raise RuntimeError("Missing synchronized rollout boundary.")
        self.waiting = True
        for p in self.group.views:
            p.status = "Updating shared PPO"
        if self.recent:
            score = mean(self.recent)
            self.logger.record("arena/mean_reward_10", score)
            if score > self.best:
                checkpoint(self.model, self.folder, "best.zip", self.group)
                self.best = score

    def _on_rollout_start(self):
        if self.waiting:
            self.record_change()
            checkpoint(self.model, self.folder, "latest.zip", self.group)
            if self.num_timesteps // 5000 != self.bucket:
                checkpoint(self.model, self.folder, f"step-{self.num_timesteps}.zip", self.group)
            self.group.resume_active(self.model._last_obs)
            self.waiting = False
            self.group.held = False
        self.bucket = self.num_timesteps // 5000
        for p in self.group.views:
            p.updates = self.model._n_updates // self.model.n_epochs


def migrate(old, new):
    """Preserve both networks and Adam moments, zeroing only additional input columns."""
    def expanded(value, template):
        if value.shape == template.shape:
            return value
        if value.ndim != 2 or value.shape[0] != template.shape[0] or value.shape[1] >= template.shape[1]:
            raise ValueError("Incompatible checkpoint architecture.")
        return torch.nn.functional.pad(value, (0, template.shape[1] - value.shape[1]))

    target = new.policy.state_dict()
    new.policy.load_state_dict({k: expanded(v, target[k]) for k, v in old.policy.state_dict().items()})
    optimizer = old.policy.optimizer.state_dict()
    for group, dest in zip(optimizer["param_groups"], new.policy.optimizer.param_groups):
        for index, parameter in zip(group["params"], dest["params"]):
            state = optimizer["state"].get(index, {})
            for key, tensor in state.items():
                if isinstance(tensor, torch.Tensor) and tensor.ndim:
                    state[key] = expanded(tensor, parameter)
    new.policy.optimizer.load_state_dict(optimizer)
    new.num_timesteps = old.num_timesteps
    new._n_updates = old._n_updates
    return new


def train(args, views, folder):
    torch.set_num_threads(1)
    folder.mkdir(parents=True, exist_ok=getattr(args, "restarting", False))
    tb = str(folder / "tensorboard")
    experiment = getattr(args, "experiment", None)
    algorithm = ArenaPPO if hasattr(views[0], "job") else PPO
    model = algorithm.load(args.resume, device="cpu", tensorboard_log=tb) if args.resume else None
    source_size = model.observation_space.shape[0] if model else RICH
    adaptive = algorithm is ArenaPPO and getattr(args, "adaptive", not experiment)
    size = getattr(args, "input_size", ENHANCED) if adaptive else ARMED if algorithm is ArenaPPO else source_size
    if source_size not in (LEGACY, RICH, ARMED, AWARE, ENHANCED):
        raise ValueError("Unsupported model inputs.")
    offset = model.num_timesteps if model else 0
    for p in views:
        p.path = folder
        p.features = size
        p.offset = p.checkpoint = offset
        p.source = args.resume.stem if model else "New"
        p.updates = model._n_updates // model.n_epochs if model else 0
        p.goal = p.target = offset + args.steps
        p.status = "Waiting for Brotato"
    (folder/"session.json").write_text(json.dumps(dict(goal=offset+args.steps, speed=args.speed,
        workers=len(views), practice_from=getattr(args, "practice_from", 0),
        starter=getattr(args, "starter", "Fixed"), waves=getattr(args, "waves", 1), inputs=size, loadout=getattr(args, "setup", None), source=str(args.resume) if model else None), indent=2))
    print("Parallel run:", folder.resolve())
    with ExitStack() as stack:
        mode = "a" if getattr(args, "restarting", False) else "x"
        logs = [stack.enter_context((folder/f"worker-{i:02d}.jsonl").open(mode, encoding="utf-8")) for i in range(1, len(views)+1)]
        group = ArenaGroup(views, logs)
        stack.callback(group.close)
        if hasattr(views[0], "job"):
            group.policy = BuildPolicy(folder, args.resume, adaptive=adaptive, effect_aware=size == ENHANCED,
                                       frozen=bool(experiment) and not getattr(args, "learn_shop", False))
            for view in views:
                view.job["policy"] = group.policy
                if adaptive and getattr(args, "starter", "Fixed") != "Fixed":
                    view.job["starter_mode"] = args.starter
                view.job["movement_log"] = folder / f"movement-{view.job['index']}.jsonl"
            group.speed_log = stack.enter_context((folder/"speed.jsonl").open(mode, encoding="utf-8"))
        if model is not None and size == source_size:
            if experiment:
                model = algorithm.load(args.resume, env=group, device="cpu", tensorboard_log=tb,
                                       seed=args.seed, verbose=0, **experiment)
            elif model.n_envs != group.num_envs:
                # Preserve the selected checkpoint's rollout budget across worker counts.
                total = model.n_steps * model.n_envs
                per_worker, batch = total // len(views), model.batch_size
                if len(views) == 3:
                    per_worker, batch = (340, 60) if total >= 1000 else (170, 30)
                elif model.n_envs == 3:
                    total, batch = (1000, 100) if total >= 1000 else (500, 50)
                    per_worker = total // len(views)
                model = algorithm.load(args.resume, env=group, device="cpu", tensorboard_log=tb,
                                       n_steps=per_worker, batch_size=batch)
            else:
                model.set_env(group)
        else:
            options = dict(experiment, seed=args.seed) if experiment else dict(
                n_steps={1: 500, 2: 250, 3: 170, 4: 125}[len(views)],
                batch_size=30 if len(views)==3 else 50, learning_rate=0.0003)
            if adaptive and not experiment:
                options.update(n_steps={1:1000, 2:500, 3:340, 4:250}[len(views)],
                               batch_size=60 if len(views)==3 else 100, learning_rate=.0001,
                               target_kl=.03, n_epochs=5)
            fresh = algorithm("MlpPolicy", group, device="cpu", tensorboard_log=tb, verbose=0 if experiment else 1,
                              **options)
            model = migrate(model, fresh) if model is not None else fresh
        group.experiment = experiment
        group.rollout = model.n_steps * group.num_envs
        try:
            model.learn(args.steps, callback=SharedUpdates(group, folder), reset_num_timesteps=not args.resume)
        finally:
            group.close()
            for p in views:
                p.updates = model._n_updates // model.n_epochs
            if group.samples:
                checkpoint(model, folder, "latest.zip", group)


def worker(args, views):
    folder = ROOT / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    reason = None
    trace = None
    try:
        train(args, views, folder)
    except (InterruptedError, KeyboardInterrupt) as exc:
        reason = str(exc) or "Interrupted"
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        trace = traceback.format_exc()
        traceback.print_exc()
    first = views[0]
    saved = None
    if (folder / "latest.zip").is_file():
        try:
            saved = checkpoint_steps(folder / "latest.zip")
        except Exception as exc:
            reason = f"Checkpoint verification failed: {exc}"
            trace = traceback.format_exc()
    if trace:
        status = "Interrupted"
    elif reason or first.stop.is_set():
        status = "Stopped"
    elif saved is None or saved < first.target:
        status = "Interrupted"
        reason = "The saved checkpoint did not reach the target."
    else:
        status = "Finished"
    report = dict(status=status, saved=saved, target=first.target, reason=reason, traceback=trace,
                  arenas=[dict(worker=i, steps=p.steps, phase=p.status,
                               **{k: p.latest[1].get(k) for k in ("wave", "ms", "seq", "paused", "mode",
                                   "training_error", "control_ready", "wave_ended", "ppo_hold")})
                          for i, p in enumerate(views, 1) if p.latest])
    if folder.is_dir():
        try:
            (folder / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        except OSError:
            traceback.print_exc()
    for p in views:
        p.saved = saved
        p.status = status
        p.error = reason if status == "Interrupted" else None
        p.done.set()


def make_views(args):
    views = [Progress(args) for _ in range(getattr(args, "workers", 2))]
    for p in views[1:]:
        p.stop = views[0].stop
    return views


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=100000)
    parser.add_argument("--speed", type=float, default=2)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--no-view", action="store_true")
    parser.set_defaults(watch=None)
    args = parser.parse_args()
    if args.steps < 1 or not 1 <= args.speed <= 3:
        parser.error("Use positive steps and a parallel speed between 1 and 3.")
    views = make_views(args)
    if args.no_view:
        worker(args, views)
        return
    import tkinter as tk
    from ppo_view import TrainingMonitor
    root = tk.Tk()
    index = 0

    def restart():
        nonlocal views, thread
        thread.join()
        path = views[0].path
        if path and (path/"latest.zip").exists():
            args.resume = path/"latest.zip"
            args.steps = max(1, views[0].goal-checkpoint_steps(args.resume))
        views = make_views(args)
        monitor.feed = views[index]
        monitor.last = None
        thread = threading.Thread(target=worker, args=(args, views))
        thread.start()

    monitor = TrainingMonitor(root, views[0], restart)
    root.title("BrotatoAI / Shared PPO / Worker 1")
    root.geometry("1160x800")
    root.minsize(1100, 700)

    def switch():
        nonlocal index
        index = 1-index
        monitor.feed = views[index]
        monitor.last = None
        root.title(f"BrotatoAI / Shared PPO / Worker {index+1}")

    button = tk.Button(root, text="Switch worker", command=switch, relief="flat")
    button.place(x=322, y=18, width=126, height=28)
    def show_pair():
        states = []
        for i, p in enumerate(views, 1):
            if p.done.is_set():
                status = p.status
            elif not p.latest:
                status = "Connecting"
            elif p.latest[1].get("ppo_hold"):
                status = "Holding"
            elif p.latest[1].get("training"):
                status = "Active"
            else:
                status = "Ready for Ctrl+Shift+T"
            states.append(f"W{i}: {status}")
        root.title(f"BrotatoAI / Shared PPO / Viewing {index+1}     " + "     ".join(states))
        root.after(300, show_pair)

    show_pair()
    thread = threading.Thread(target=worker, args=(args, views))
    thread.start()
    try:
        root.mainloop()
    finally:
        views[0].stop.set()
        thread.join()


if __name__ == "__main__":
    main()
