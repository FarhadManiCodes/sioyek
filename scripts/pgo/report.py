import math
from statistics import median, stdev, mean

from build import require


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1]


def summarize(run):
    result = {k: v for k, v in run.items() if isinstance(v, (int, float))}
    result.update({k: median(v) for k, v in run["metrics"].items()})
    result["render_p95"] = percentile(run["metrics"]["render"], .95)
    intervals = run["intervals"]
    require(len(intervals) >= 2, "Missing frame samples")
    result["frame"] = median(intervals)
    result["frame_p95"] = percentile(intervals, .95)
    budget = 1000 / run["geometry"][-1]
    result["missed"] = sum(max(0, round(t / budget) - 1) for t in intervals)
    return result


def compare(pairs):
    rows = []
    for a, b in pairs:
        for field in ("geometry", "checks", "profile"):
            require(a[field] == b[field], f"Mismatch in {field}")
        left, right = summarize(a), summarize(b)
        require(left.keys() == right.keys(), "Incomplete metrics")
        rows.append((left, right))
    require(all(a.keys() == rows[0][0].keys() for a, _ in rows), "Inconsistent samples")
    return {key: stats([a[key] for a, _ in rows], [b[key] for _, b in rows])
            for key in rows[0][0]}


def stats(a, b):
    # Positive means improvement. For zero baselines report absolute changes only.
    delta = [x - y for x, y in zip(a, b)]
    scale = mean(a)
    margin = 2.776 * stdev(delta) / math.sqrt(len(delta))
    return dict(baseline=scale, optimized=mean(b), pairs=len(a),
                improvement=100 * mean(delta) / scale if scale else None,
                margin=100 * margin / scale if scale else None,
                absolute=mean(delta), absolute_margin=margin,
                baseline_sd=stdev(a), optimized_sd=stdev(b))


def aggregate(books):
    # Equal weight per book, with per-book uncertainty combined conservatively.
    summary = {}
    regressions = []
    for name, result in books.items():
        for key, row in result.items():
            value = row["improvement"]
            if value is None:
                if row["absolute"] < -row["absolute_margin"]:
                    regressions.append([name, key])
                continue
            summary.setdefault(key, []).append(row)
            if value < -5 and value < -row["margin"]:
                regressions.append([name, key])
    totals = {key: {k: mean(r[k] for r in rows) for k in ("improvement", "margin")}
              for key, rows in summary.items()}
    priorities = [totals[key] for key in ("cpu", "settled_private")]
    gain = any(r["improvement"] >= 3 and r["improvement"] > r["margin"] for r in priorities)
    safe = all(r["improvement"] >= -r["margin"] for r in priorities)
    return dict(aggregate=totals, regressions=regressions,
                recommendation="review for install" if gain and safe and not regressions else "retain")
