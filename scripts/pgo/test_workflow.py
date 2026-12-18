from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build
import run
from report import aggregate, compare, stats
from session import NEXT, TASKS, TEST, TRAIN


class WorkflowTests(unittest.TestCase):
    def test_schedule(self):
        self.assertEqual(list(map(len, TASKS.values())), [25, 15, 15, 15, 10, 10, 10])
        self.assertEqual(Counter("".join(TASKS.values())),
                         dict(w=20, k=20, t=20, s=20, z=8, h=5, b=4, d=3))
        self.assertEqual(TRAIN.keys(), TASKS.keys())
        self.assertFalse(TEST.keys() & TRAIN.keys())
        for book, targets in NEXT.items():
            self.assertEqual(TASKS[book].count("d"), len(targets))
            self.assertTrue(set(targets) <= TRAIN.keys())

    def test_decision(self):
        def recommend(cpu, memory, other):
            result = dict(cpu=stats([100]*5, cpu), settled_private=stats([100]*5, memory),
                          search=stats([100]*5, other))
            return aggregate({"fixture": result})["recommendation"]

        same = [100]*5
        self.assertEqual(recommend([96]*5, same, same), "review for install")
        self.assertEqual(recommend(same, [98]*5, same), "retain")
        self.assertEqual(recommend([90, 110, 90, 100, 90], same, same), "retain")
        self.assertEqual(recommend([94]*5, same, [106]*5), "retain")
        self.assertEqual(recommend([94]*5, [102]*5, same), "retain")

    def test_missing_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            profile = data / "required.gcda"
            with patch.object(build, "DATA", data), patch.object(build, "output", return_value=str(profile)):
                with self.assertRaisesRegex(RuntimeError, "Missing"):
                    build.profile_manifest()
                profile.write_bytes(b"fixture")
                self.assertEqual(build.profile_manifest(), {profile})
                (data / "stale.gcda").write_bytes(b"invalid")
                with self.assertRaisesRegex(RuntimeError, "unexpected"):
                    build.profile_manifest()

    def test_correctness(self):
        with self.assertRaisesRegex(RuntimeError, "checks"):
            compare([({"geometry": [], "checks": [1]}, {"geometry": [], "checks": [2]})])

    def test_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            live = Path(tmp) / "live"
            backup = Path(tmp) / "backup"
            live.write_bytes(b"new")
            backup.write_bytes(b"old")
            backup.chmod(0o700)
            with patch.multiple(run, LIVE=live, BACKUP=backup):
                checksum = backup.with_suffix(".sha256")
                checksum.write_text("invalid")
                with self.assertRaises(RuntimeError):
                    run.rollback()
                self.assertEqual(live.read_bytes(), b"new")
                checksum.write_text(run.digest(backup))
                run.rollback()
                self.assertEqual(live.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
