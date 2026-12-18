"""Local Sioyek PGO experiment. See README.md before running."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from build import WORK, build, diagnostics, output, power, require, verify_profiles
from report import compare, aggregate, summarize
from session import TEST, preflight, session, train, verify_candidate

LIVE = Path.home() / ".local/share/sioyek/sioyek"
BACKUP = LIVE.with_name("rollback") / "pre-pgo"
REPORT = WORK / "report.json"
CANDIDATE = WORK / "candidate"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision():
    require(output("git", "branch", "--show-current") == "personal", "Use personal")
    require(not output("git", "status", "--porcelain"), "Commit changes first")
    return [output("git", "rev-parse", "HEAD"), output("gcc", "--version").splitlines()[0]]


def cool(profile):
    sensor = next(p.parent / "temp1_input" for p in Path("/sys/class/hwmon").glob("*/name")
                  if p.read_text().strip() == "k10temp")
    time.sleep(30)
    for _ in range(120):
        require(power() == profile, "Power profile changed")
        if int(sensor.read_text()) < 60000:
            return
        time.sleep(5)
    raise RuntimeError("CPU has not cooled below 60 C")


def benchmark(books, profile):
    results = {}
    geometry = None
    for name in TEST:
        tasks = "wkzwkzwkz" if name == "christmas" else "wktzskwtszsb"
        if name in ("bau", "rauber", "iceberg"):
            tasks += "h"
        pairs = []
        for i in range(10):
            for attempt in range(3):
                require(power() == profile, "Power profile changed")
                try:
                    pair = {}
                    for stage in (["baseline", "optimized"] if i % 2 == 0 else ["optimized", "baseline"]):
                        run = session(WORK / stage, books, name, tasks)
                        geometry = geometry or run["geometry"]
                        require(run["geometry"] == geometry and run["profile"] == profile,
                                "Display or power changed")
                        summarize(run)
                        pair[stage] = run
                    break
                except RuntimeError as err:
                    print(err, flush=True)
                    if attempt == 2:
                        raise
            a, b = pair["baseline"], pair["optimized"]
            if a["checks"] != b["checks"]:
                (WORK / "mismatch.json").write_text(json.dumps(pair))
                raise RuntimeError(f"Different outputs for {name}, see mismatch.json")
            if i == 0:
                continue
            pairs.append((a, b))
            (WORK / f"{name}.json").write_text(json.dumps(pairs))
            if i >= 5:
                rows = compare(pairs)
                if max(rows[k]["margin"] for k in ("cpu", "settled_private", "render")) <= 3:
                    break
        results[name] = compare(pairs)
    return dict(books=results, geometry=geometry, profile=profile, **aggregate(results))


def evaluate():
    source = revision()
    books = preflight()
    profile = power()
    clean()
    for stage in ("baseline", "generate", "optimized", "candidate"):
        build(stage)
        diagnostics(stage)
        if stage == "generate":
            train(books)
            verify_profiles()
    validate(source, books, profile)


def validate(source, books, profile):
    verify_candidate(CANDIDATE)
    cool(profile)
    report = benchmark(books, profile)
    require(source == revision(), "Source changed during evaluation")
    report.update(source=source, sha256=digest(CANDIDATE))
    REPORT.write_text(json.dumps(report, indent=2))
    print(report["recommendation"], REPORT)


def replace(source, target, expected):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        stage = Path(tmp.name)
    try:
        shutil.copy2(source, stage)
        require(digest(stage) == expected and os.access(stage, os.X_OK), "Copy verification failed")
        os.replace(stage, target)
    finally:
        stage.unlink(missing_ok=True)


def rollback():
    replace(BACKUP, LIVE, BACKUP.with_suffix(".sha256").read_text())


def install():
    report = json.loads(REPORT.read_text())
    require(report["source"] == revision() and digest(CANDIDATE) == report["sha256"],
            "Stale evaluation")
    require(report["recommendation"] == "review for install", "Retain the installed build")
    print(REPORT, report["aggregate"])
    require(input("Type INSTALL to approve replacement after review > ") == "INSTALL", "Cancelled")
    original = digest(LIVE)
    require(original != report["sha256"], "Already installed")
    replace(LIVE, BACKUP, original)
    BACKUP.with_suffix(".sha256").write_text(original)
    replace(CANDIDATE, LIVE, report["sha256"])
    try:
        output(Path.home() / ".local/bin/sioyek", "--help")
        require("TextToSpeech" not in output("ldd", LIVE), "Unexpected TTS")
    except BaseException:
        rollback()
        raise


def clean():
    if WORK.exists():
        shutil.rmtree(WORK)


def main():
    os.umask(0o077)
    actions = dict(check=preflight, evaluate=evaluate, install=install, rollback=rollback, clean=clean)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    args = parser.parse_args()
    with Path(__file__).open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        actions[args.action]()


if __name__ == "__main__":
    main()
