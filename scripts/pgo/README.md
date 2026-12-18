# Local GCC profile-guided optimization

Use this checkout on the target Ryzen laptop with the normal build dependencies,
Qt Test, Python 3.11+, local mutool, AC power and a visible Wayland session.
Keep the desktop idle and the same monitor, scale and power mode throughout.

Create an ignored `scripts/pgo/books.json` object mapping the names below to
local PDF filenames. Absolute paths and paths beginning with ~/ work. Check the
page counts in session.py when changing editions.

| Training | Validation |
| --- | --- |
| ddia (Kleppmann) | bau (Trefethen and Bau) |
| evans | kreyszig |
| boas | rauber |
| bryant | iceberg |
| strogatz | christmas (Baeten) |
| axler | |
| hexe (Baeten) | |

Run from the checkout with a clean, committed personal branch.

```sh
python3 scripts/pgo/test_workflow.py
python3 scripts/pgo/run.py check
python3 scripts/pgo/run.py evaluate
```

Evaluation clears the prior .pgo directory. Preserve reports elsewhere first
if needed. Each build uses the same absolute object paths with fresh objects,
disables ccache and selects bundled MuPDF archives via OUT and SIOYEK_MUPDF_DIR.
The driver builds use Qt Test. The candidate reuses the optimized archives and
rebuilds Sioyek with the driver off. No mutool install or system changes occur.
The app sees read-only PDF copies, temporary XDG data and an isolated instance.
The minimal preferences omit custom commands, sync paths and network actions.
Flat TOC and unsliced rendering allow deterministic selector and texture checks.

Inspect .pgo/report.json and the per-book JSON files locally. They contain
private measurements and document metadata. The first pair warms up each
workload. Order alternates for five measured pairs, increasing to nine when
the CPU, settled private memory or render margin exceeds three percentage points.
Each process starts with fresh application caches. System caches can be warm.
Timings in milliseconds include startup through the first exact texture frame,
scroll frame intervals, render median and p95, TOC and search operations.
The driver checks Qt frame swaps, not physical display presentation. Missed
intervals are estimated from screen refresh. Search latency starts at submission
after indexing. Absent queries have no first-result time. The illustrated
books have no outline and use visual tasks. CPU includes process shutdown.
RSS high water comes from wait4. Private and proportional memory peaks are
sampled every 50 ms from smaps_rollup in KiB. Settled samples precede shutdown.

Improvement is the mean paired saving divided by the baseline mean. The margin
uses 2.776 standard errors of paired differences (conservative for 5–9 pairs).
The aggregate averages book percentages and margins. CPU and settled private
memory are the primary measures. One must improve by at least 3% beyond its
margin, the other must stay within noise or improve, and no individual metric
may regress by more than 5% beyond its margin. Inspect noisy or zero baselines
manually. Treat uncertain results as a reason to keep the current binary.

After explicit review and approval, use `python3 scripts/pgo/run.py install`
and confirm interactively. The verified backup lives beside the installed
binary under rollback/pre-pgo. Use `python3 scripts/pgo/run.py rollback`
to restore it. Both replacements use a temporary file on the destination
filesystem and atomic rename. Restart existing windows to use the replacement.
`python3 scripts/pgo/run.py clean` removes .pgo including reports, candidate,
profiles and logs. It preserves the backup and books.json.
