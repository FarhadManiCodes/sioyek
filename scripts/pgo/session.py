import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

from build import ROOT, WORK, output, power, require

TRAIN = {
    "ddia": (673, "replication"), "evans": (730, "elliptic"), "boas": (930, "laplace"),
    "bryant": (1122, "cache"), "strogatz": (616, "bifurcation"),
    "axler": (408, "eigenvalue"), "hexe": (32, ""),
}
TEST = {
    "bau": (376, "orthogonal"), "kreyszig": (706, "banach"),
    "rauber": (563, "thread"), "iceberg": (409, "snapshot"), "christmas": (32, ""),
}
PREFS = """num_cached_pages 7
startup_commands toggle_visual_scroll
smartcase_search 1
wheel_zoom_on_cursor 1
should_highlight_unselected_search 1
check_for_updates_on_startup 0
flat_toc 1
sliced_rendering 0
"""
# 100 sequences. Switches are last so searches stay with their assigned book.
TASKS = {
    "ddia": "wkts" * 5 + "zhbdd",
    "evans": "wkts" * 3 + "zhb",
    "boas": "wkts" * 3 + "zhb",
    "bryant": "wkts" * 3 + "zhd",
    "strogatz": "tstswktswh",
    "axler": "tstswktskb",
    "hexe": "wkzwkzwkzz",
}
NEXT = {"ddia": ["axler", "evans"], "bryant": ["boas"]}


def preflight():
    paths = json.loads(Path(__file__).with_name("books.json").read_text())
    books = {}
    for name, (pages, _) in (TRAIN | TEST).items():
        path = Path(paths[name]).expanduser().resolve(strict=True)
        require(int(output("mutool", "show", path, "trailer/Root/Pages/Count")) == pages,
                f"Wrong edition of {name}")
        books[name] = path
    require(len(set(books.values())) == 12, "Overlapping books")
    for tool in "gcc g++ make cmake pkg-config ldd readelf strings git".split():
        require(shutil.which(tool), f"Missing {tool}")
    output("pkg-config", "--exists", "Qt6Test", "Qt6QuickWidgets", "Qt6Svg",
           "Qt6OpenGLWidgets", "sqlite3", "harfbuzz", "freetype2", "zlib")
    require(shutil.disk_usage(ROOT).free > 10 * 2**30, "Need 10 GiB disk")
    memory = Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]
    require(int(memory) > 16 * 2**20, "Need 16 GiB available memory")
    require((Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]).is_socket(),
            "Need Wayland")
    require(all(line.startswith(" ") for line in subprocess.check_output(
        ["git", "submodule", "status"], cwd=ROOT, text=True).splitlines()), "Check submodules")
    print("Validated 12 PDFs and dependencies", flush=True)
    print("Power profile", power(), flush=True)
    return books


def memory(pid):
    fields = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()[1:]:
        key, value, *_ = line.split()
        fields[key.rstrip(":")] = int(value)
    return dict(rss=fields["Rss"], pss=fields["Pss"],
                private=fields["Private_Clean"] + fields["Private_Dirty"])


def session(binary, books, name, tasks, extra=()):
    profile = power()
    print(binary.name, name, tasks, flush=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        home = Path(tmp)
        app = home / "sioyek"
        shutil.copy2(binary, app)
        for asset in ("keys.config", "prefs.config"):
            shutil.copyfile(ROOT / "pdf_viewer" / asset, home / asset)
        shutil.copytree(ROOT / "pdf_viewer/shaders", home / "shaders")
        for folder in (home, home / ".config/sioyek"):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "prefs_user.config").write_text(PREFS)
        files = []
        for book in [name, *extra]:
            path = home / (book + ".pdf")
            shutil.copyfile(books[book], path)
            path.chmod(0o400)
            files.append(str(path))
        term = (TRAIN | TEST)[name][1]
        env = {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "WAYLAND_DISPLAY")}
        env.update(HOME=tmp, XDG_CONFIG_HOME=tmp + "/.config", XDG_CACHE_HOME=tmp + "/.cache",
                   XDG_DATA_HOME=tmp + "/.local/share", XDG_STATE_HOME=tmp + "/.local/state",
                   XDG_CONFIG_DIRS=tmp, QT_QPA_PLATFORM="wayland", LANG="C.UTF-8",
                   PATH="/usr/bin", PGO_TERMS=",".join(["the", term, "qzxvabsent"] * 2),
                   PGO_TASKS=tasks, PGO_NEXT="|".join(files[1:]))
        log = WORK / f"{binary.name}-{name}.log"
        samples = []
        with log.open("w") as stream:
            start = time.monotonic()
            env["PGO_START"] = str(start * 1000)
            with subprocess.Popen([app, "--instance-name", uuid.uuid4().hex, files[0]],
                                  env=env, cwd=home, stdout=stream, stderr=subprocess.STDOUT) as proc:
                try:
                    while True:
                        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
                        if pid:
                            proc.returncode = os.waitstatus_to_exitcode(status)
                            break
                        require(power() == profile, "Power profile changed")
                        require(time.monotonic() - start < 600, "Session timeout")
                        try:
                            samples.append(memory(proc.pid))
                        except (ProcessLookupError, FileNotFoundError, KeyError):
                            pass
                        time.sleep(.05)
                except BaseException:
                    proc.kill()
                    raise
        result = home / "result.json"
        require(proc.returncode == 0 and result.exists() and samples, f"Incomplete run ({proc.returncode}), see {log}")
        require("profiling error" not in log.read_text(errors="replace"), "Profile write error")
        data = json.loads(result.read_text())
        data["cpu"] = (usage.ru_utime + usage.ru_stime) * 1000
        data["profile"] = profile
        for key in samples[0]:
            data["peak_" + key] = max(row[key] for row in samples)
            data["settled_" + key] = samples[-min(8, len(samples))][key]
        data["peak_rss"] = usage.ru_maxrss
        return data


def train(books):
    require(not (WORK / "profiles").exists(), "Start training with fresh profiles")
    for name, tasks in TASKS.items():
        session(WORK / "generate", books, name, tasks, NEXT.get(name, []))


def verify_candidate(binary):
    """Use Sioyek's own IPC and framebuffer command without linking Qt Test."""
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        home = Path(tmp)
        app = home / "sioyek"
        shutil.copy2(binary, app)
        for asset in ("keys.config", "prefs.config"):
            shutil.copyfile(ROOT / "pdf_viewer" / asset, home / asset)
        shutil.copytree(ROOT / "pdf_viewer/shaders", home / "shaders")
        pdf = home / "tutorial.pdf"
        shutil.copyfile(ROOT / "tutorial.pdf", pdf)
        image = home / "frame.png"
        env = dict(HOME=tmp, PATH="/usr/bin", LANG="C.UTF-8", XDG_CONFIG_DIRS=tmp,
                   QT_QPA_PLATFORM="wayland", XDG_RUNTIME_DIR=os.environ["XDG_RUNTIME_DIR"],
                   WAYLAND_DISPLAY=os.environ["WAYLAND_DISPLAY"])
        args = [app, "--instance-name", uuid.uuid4().hex]
        with (WORK / "wayland.log").open("w") as log:
            options = dict(env=env, cwd=home, stdout=log, stderr=subprocess.STDOUT)
            with subprocess.Popen([*args, pdf], **options) as proc:
                try:
                    time.sleep(2)
                    require(proc.poll() is None, "Candidate failed to launch")
                    for command in (f"framebuffer_screenshot({image})", "quit"):
                        subprocess.run([*args, "--execute-command", command], check=True,
                                       timeout=15, **options)
                        if command != "quit":
                            for _ in range(100):
                                if image.exists() and image.stat().st_size:
                                    break
                                time.sleep(.05)
                    require(proc.wait(timeout=15) == 0, "Candidate failed to close")
                    require(image.read_bytes().startswith(b"\x89PNG") and image.stat().st_size > 8192,
                            "Candidate framebuffer check failed")
                finally:
                    if proc.poll() is None:
                        proc.kill()
