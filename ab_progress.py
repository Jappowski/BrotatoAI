"""Read completed training records without connecting to a game or writing to a run."""
import json
import math
from statistics import mean

from progress_chart import METRICS, moving_average

PPO_METRICS = {"Approx. KL": "approx_kl", "Clip fraction %": "clip_fraction"}


def training_eta(elapsed, steps, groups):
    """Estimate time to the last training target, excluding the later evaluation."""
    if elapsed < 60 or len(groups) != 2:
        return None
    seconds = 0
    for done, current in groups:
        if done >= steps:
            continue
        if current <= 0:
            return None
        seconds = max(seconds, (steps-done)*elapsed/current)
    return math.ceil(seconds/60)


class Log:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.rows = []

    def refresh(self):
        try:
            size = self.path.stat().st_size
            if size == self.offset:
                return False
            with self.path.open("rb") as stream:
                if size < self.offset:
                    self.rows.clear()
                    self.offset = 0
                stream.seek(self.offset)
                while True:
                    line = stream.readline()
                    if not line.endswith(b"\n"):
                        break  # Retry the unfinished line on the next poll.
                    self.offset = stream.tell()
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        self.rows.append(row)
            return True
        except OSError:
            return False


def numeric(row, key):
    value = row.get(key)
    if key == "outcome":
        return 100 * (value == "cleared") if value in ("cleared", "death") else None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value * 100 if key == "clip_fraction" else value
    return None


def summarize(rows, updates, metric, wave, limit):
    filtered = [r for r in rows if wave == "All" or r.get("wave") == int(wave)]
    key = PPO_METRICS.get(metric) or METRICS[metric]
    source = updates if metric in PPO_METRICS else filtered
    values = [v for r in source[-59:] if (v := numeric(r, key)) is not None]
    recent = filtered[-10:]
    def average(field):
        samples = [v for r in recent if (v := numeric(r, field)) is not None]
        return mean(samples) if samples else None

    wins = sum(r.get("wave") == limit and r.get("outcome") == "cleared" for r in rows)
    deaths = sum(r.get("outcome") == "death" for r in rows)
    return dict(points=moving_average(values)[-50:], latest=numeric(filtered[-1], "reward") if filtered else None,
                count=len(filtered), reward=average("reward"), survival=average("outcome"),
                damage=average("damage_taken"), trees=average("trees_destroyed"),
                wall=average("wall_pct"), wins=wins, runs=wins+deaths,
                highest=max((r.get("wave") or 0 for r in rows), default=0), updates=len(updates))


class EvaluationProgress:
    """Count only committed attempts. Wave logs can include abandoned attempts."""
    def __init__(self, folder, arms="AB"):
        self.arms = arms
        self.logs = [Log(folder/"eval"/f"runs-{i}.jsonl") for i in range(1, 5)]
        self.counts = dict.fromkeys(self.arms, 0)
        self.finished = [0] * 4

    def refresh(self):
        counts = dict.fromkeys(self.arms, 0)
        for i, log in enumerate(self.logs):
            log.refresh()
            runs = {r["run"]: r["arm"] for r in log.rows
                    if r.get("arm") in counts and r.get("arena") == i+1 and r.get("run")}
            self.finished[i] = len(runs)
            for arm in runs.values():
                counts[arm] += 1
        self.counts = counts
        return counts


class History:
    def __init__(self, folder, limit):
        self.limit = limit
        self.logs = {arm: [Log(folder/arm/name) for name in
                           ("worker-01.jsonl", "worker-02.jsonl", "updates.jsonl")] for arm in "AB"}
        self.selection = None
        self.stats = {}

    def refresh(self, metric, wave):
        for arm, logs in self.logs.items():
            first, second, updates = logs
            changed = [log.refresh() for log in logs]
            if any(changed) or self.selection != (metric, wave):
                rows = sorted(first.rows + second.rows, key=lambda row: row.get("completed", 0))
                self.stats[arm] = summarize(rows, updates.rows, metric, wave, self.limit)
        self.selection = (metric, wave)
        return self.stats
