"""Paired retrieval comparisons with Canon's deterministic bootstrap settings."""

import random
from statistics import mean, median

BOOTSTRAP_SAMPLES = 2000
BOOTSTRAP_SEED = 20260101


def paired_bootstrap_ci(diffs: list[float], samples: int = BOOTSTRAP_SAMPLES,
                        seed: int = BOOTSTRAP_SEED) -> tuple[float, float] | None:
    if not diffs:
        return None
    rng = random.Random(seed)
    estimates = sorted(mean(diffs[rng.randrange(len(diffs))] for _ in diffs) for _ in range(samples))
    return round(estimates[int(0.05 * samples)], 4), round(estimates[int(0.95 * samples) - 1], 4)


def compare_runs(baseline: list[dict], candidate: list[dict], metric: str = "correctness") -> dict:
    left, right = {row["item_id"]: row for row in baseline}, {row["item_id"]: row for row in candidate}
    if left.keys() != right.keys():
        raise ValueError("Paired comparison requires the same item ids")
    pairs = [(left[key], right[key]) for key in sorted(left)]
    diffs = [b[metric] - a[metric] for a, b in pairs if a.get(metric) is not None and b.get(metric) is not None]
    latencies = [a["latency_seconds"] for a, _ in pairs if a.get("latency_seconds") is not None]
    other_latencies = [b["latency_seconds"] for _, b in pairs if b.get("latency_seconds") is not None]
    base_median = median(latencies) if latencies else None
    latency_change = ((median(other_latencies) - base_median) / base_median * 100
                      if base_median else None)
    interval = paired_bootstrap_ci(diffs)
    return {"metric": metric, "paired_items": len(diffs), "mean_delta": round(mean(diffs), 4) if diffs else None,
            "ci90": interval, "latency_median_pct_change": round(latency_change, 2) if latency_change is not None else None,
            "uncertain": interval is not None and interval[0] <= 0 <= interval[1]}


def validate_run_compatibility(baseline: dict, candidate: dict) -> None:
    """Reject comparisons that change the benchmark, judge, prompt, corpus, or index."""
    identity = ("dataset_hash", "config_version", "corpus_version", "index_version", "judge_model")
    if any(not baseline.get(field) or not candidate.get(field) for field in identity):
        raise ValueError("Evaluation runs are missing dataset, config, judge, corpus, or index identity")
    if any(baseline.get(field) != candidate.get(field) for field in identity):
        raise ValueError("Evaluation runs have incompatible dataset, config, judge, corpus, or index versions")
