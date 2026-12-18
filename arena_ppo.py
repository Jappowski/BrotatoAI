"""On-policy PPO collection for arenas with different amounts of shopping time."""
from concurrent.futures import FIRST_COMPLETED, wait

import numpy as np
import torch
from stable_baselines3 import PPO

from training import RefreshMovement, outcome, reward


def pack(buffer, paths, bootstrap):
    """Compute GAE per arena before flattening into SB3's fixed minibatch layout."""
    cursor = 0
    for path, tail in zip(paths, bootstrap):
        advantage = 0.0
        cursor += len(path)
        for offset, (obs, action, score, start, done, value, logp) in enumerate(reversed(path), 1):
            slot = divmod(cursor - offset, buffer.n_envs)
            if done:
                tail = advantage = 0.0
            delta = score + buffer.gamma * tail - value
            advantage = delta + buffer.gamma * buffer.gae_lambda * advantage
            buffer.observations[slot] = obs
            buffer.actions[slot] = action
            buffer.rewards[slot] = score
            buffer.episode_starts[slot] = start
            buffer.values[slot] = value
            buffer.log_probs[slot] = logp
            buffer.advantages[slot] = advantage
            buffer.returns[slot] = advantage + value
            tail = value
    if cursor != buffer.buffer_size * buffer.n_envs:
        raise RuntimeError("Incomplete movement rollout.")
    buffer.full = True


def reset_and_hold(env):
    env.reset()
    env.session.hold(True)


def pause(env):
    """Include a possible terminal event between the final action and HOLD."""
    prior = env.session.frame
    row = env.session.hold(True, allow_terminal=True)
    if not outcome(row):
        return env.encode(row), 0.0, False
    extra = reward(prior, row)
    env.progress.score += extra
    env.finish(dict(frame=row, outcome=outcome(row)))
    return env.encode(row), extra, True


class ArenaPPO(PPO):
    """Only arenas with a movement observation contribute to the current batch."""

    @torch.no_grad()
    def collect_rollouts(self, env, callback, rollout_buffer, n_rollout_steps):
        self.policy.set_training_mode(False)
        # A resumed session can end between ordinary rollout boundaries.
        capacity = n_rollout_steps * env.num_envs
        remaining = min(capacity, getattr(self, "_total_timesteps", self.num_timesteps + capacity) - self.num_timesteps)
        rollout_buffer.n_envs = 1 if remaining < capacity else env.num_envs
        rollout_buffer.buffer_size = remaining // rollout_buffer.n_envs
        rollout_buffer.reset()
        callback.on_rollout_start()
        paths = [[] for _ in env.envs]
        pending = env.pending

        def submit(i, fn, *args):
            def run():
                try:
                    return fn(env.envs[i], *args)
                except (InterruptedError, RefreshMovement):
                    raise
                except Exception as exc:
                    index = getattr(env.envs[i], "job", {}).get("index", i + 1)
                    raise RuntimeError(f"Arena {index}: {exc}") from exc
            return env.threads[i].submit(run)

        def finish(i):
            env.completed_wave(i)
            pending[i] = submit(i, reset_and_hold)

        while remaining:
            if env.stop.is_set():
                return False
            if len(pending) == env.num_envs:
                wait(pending.values(), return_when=FIRST_COMPLETED)
            active = [i for i in range(env.num_envs) if i not in pending]
            for i, future in list(pending.items()):
                if future.done() and len(active) < remaining:
                    future.result()
                    self._last_obs[i] = submit(i, lambda e: e.encode(e.session.hold(False))).result()
                    del pending[i]
                    active.append(i)
            active = active[:remaining]
            env.update_speed()
            batch = self._last_obs[active]
            actions, values, logp = self.policy(torch.as_tensor(batch, device=self.device))
            raw = actions.cpu().numpy()
            commands = np.clip(raw, self.action_space.low, self.action_space.high)
            jobs = {i: submit(i, lambda e, a: e.step(a), a) for i, a in zip(active, commands)}
            dones = np.zeros(env.num_envs, dtype=bool)
            for j, (i, future) in enumerate(jobs.items()):
                try:
                    obs, score, done, truncated, info = future.result()
                except RefreshMovement:
                    # Bootstrap the last valid transition before the telemetry gap.
                    # Never train on an unconfirmed action or connect GAE across the gap.
                    if paths[i] and not paths[i][-1][4]:
                        paths[i][-1][2] += rollout_buffer.gamma * values[j].item()
                        paths[i][-1][4] = True
                    worker = env.envs[i]
                    self._last_obs[i] = worker.encode(worker.session.frame)
                    self._last_episode_starts[i] = True
                    continue
                if truncated:
                    raise RuntimeError("Unexpected time limit in a live arena.")
                paths[i].append([batch[j], raw[j], score, self._last_episode_starts[i],
                                 done, values[j].item(), logp[j].item()])
                self._last_obs[i] = obs
                self._last_episode_starts[i] = dones[i] = done
                if done:
                    finish(i)
                remaining -= 1
                self.num_timesteps += 1
                env.samples += 1
            for view in env.views:
                view.total_steps = env.samples
            if not remaining:
                holds = {i: submit(i, pause) for i in range(env.num_envs) if i not in pending}
                for i, future in holds.items():
                    obs, extra, done = future.result()
                    self._last_obs[i] = obs
                    if done:
                        if paths[i] and not paths[i][-1][4]:
                            paths[i][-1][2] += extra
                            paths[i][-1][4] = True
                        self._last_episode_starts[i] = dones[i] = True
                        finish(i)
                env.held = True
            callback.update_locals(dict(dones=dones))
            if not callback.on_step():
                return False
        tail = self.policy.predict_values(torch.as_tensor(self._last_obs, device=self.device))
        pack(rollout_buffer, paths, tail.flatten().tolist())
        callback.on_rollout_end()
        return True
