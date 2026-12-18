import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / ".pgo"
MU = WORK / "mu"
APP = WORK / "app"
DATA = WORK / "profiles"
FLAGS = "-march=znver4 -O3 -flto=auto -pipe -fno-plt"
POWER = Path("/sys/class/power_supply/AC/online")
PROFILE = Path("/sys/firmware/acpi/platform_profile")
JOBS = str(min(12, os.cpu_count()))


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def output(*args):
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()


def power():
    require(POWER.read_text().strip() == "1", "Connect AC power")
    return PROFILE.read_text().strip()


def command(log, *args):
    power()
    print("Running", *args[:3], flush=True)
    env = dict(os.environ, CCACHE_DISABLE="1", LC_ALL="C", CC="gcc", CXX="g++")
    with subprocess.Popen(args, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                          start_new_session=True) as proc:
        try:
            while proc.poll() is None:
                power()
                time.sleep(1)
        except BaseException:
            os.killpg(proc.pid, 15)
            raise
        require(proc.returncode == 0, f"Build failed, see {log.name}")


def build(stage):
    production = stage == "candidate"
    flags = FLAGS
    if stage == "generate":
        flags += f" -fprofile-generate={DATA} -fprofile-update=atomic"
    if stage in ("optimized", "candidate"):
        require(any(DATA.rglob("*.gcda")), "No profiles")
        flags += f" -fprofile-use={DATA} -fprofile-partial-training -Werror=coverage-mismatch"
    WORK.mkdir(mode=0o700, exist_ok=True)
    log = WORK / (stage + ".log")
    with log.open("w") as stream:
        if not production:
            if MU.exists():
                shutil.rmtree(MU)
            command(stream, "make", "-C", "mupdf", "-j" + JOBS, "OUT=" + str(MU),
                    "XCFLAGS=" + flags, "USE_SYSTEM_HARFBUZZ=yes", "USE_SYSTEM_FREETYPE=yes",
                    "USE_SYSTEM_ZLIB=yes", "HAVE_X11=no", "HAVE_GLUT=no",
                    *(MU / f"libmupdf{suffix}.a" for suffix in ("", "-third", "-threads")))
        if APP.exists():
            shutil.rmtree(APP)
        command(stream, "cmake", "-S", ".", "-B", APP, "-DCMAKE_BUILD_TYPE=Release",
                "-DSIOYEK_NO_TTS=ON", "-DSIOYEK_MUPDF_DIR=" + str(MU),
                "-DSIOYEK_PGO_DRIVER=" + ("OFF" if production else "ON"),
                "-DCMAKE_C_FLAGS=" + flags, "-DCMAKE_CXX_FLAGS=" + flags)
        command(stream, "cmake", "--build", APP, "-j" + JOBS)
    commands = (APP / "compile_commands.json").read_text()
    require(flags in commands and "-fvisibility=hidden" in commands, "Unexpected compiler flags")
    require(("driver.cpp" in commands) != production, "Incorrect driver configuration")
    binary = WORK / stage
    shutil.copy2(APP / "sioyek", binary)
    libs = output("ldd", binary)
    require(not re.search("TextToSpeech|libmupdf|not found", libs), "Unexpected linkage")
    require(("libQt6Test" in libs) != production, "Incorrect Qt Test linkage")
    require("RUNPATH" not in output("readelf", "-d", binary), "Unexpected runpath")
    return binary


def diagnostics(stage):
    def warnings(name):
        lines = (WORK / (name + ".log")).read_text(errors="replace").splitlines()
        return {s.split("warning: ", 1)[1] for s in lines if "warning: " in s}

    current = warnings(stage)
    if stage == "baseline":
        allowed = ("[-Wdeprecated-declarations]", "[-Wreturn-type]", "[-Wunused-result]",
                   "[-Woverflow]", "[-Wstringop-overflow=]", "unknown escape sequence",
                   "is valid for C++/ObjC++ but not for C")
        new = {s for s in current if not any(pattern in s for pattern in allowed)}
    else:
        new = current - warnings("baseline")
    if stage == "optimized":
        # GCC also compiles archive members never pulled into the executable.
        # Only those may lack counters. Check every linked counter path first.
        expected = profile_manifest()
        unused = set()
        for warning in new:
            match = re.fullmatch(r"'(.+\.gcda)' profile count data file not found \[-Wmissing-profile\]", warning)
            if match:
                path = Path(match.group(1))
                if path.is_relative_to(DATA / MU.relative_to("/")) and path not in expected:
                    unused.add(warning)
        print(len(unused), "unprofiled archive objects outside the training executable")
        new -= unused
    require(not new, f"Review {stage} diagnostics: {sorted(new)[:4]}")


def profile_manifest():
    # GCC embeds each output filename in the instrumented executable.
    expected = {Path(s) for s in output("strings", WORK / "generate").splitlines()
                if s.startswith(str(DATA) + "/") and s.endswith(".gcda")}
    actual = {file for file in DATA.rglob("*.gcda") if file.stat().st_size}
    require(expected and actual == expected,
            f"Missing or unexpected profiles: {len(expected ^ actual)}")
    return expected


def verify_profiles():
    profiles = profile_manifest()
    for pattern in ("main_widget.cpp", "pdf_renderer.cpp", "pdf-page", "thirdparty"):
        require(any(pattern in str(file.relative_to(DATA)) for file in profiles), f"Missing {pattern} profile")
    print(len(profiles), "profile files", flush=True)
