# Updating / Rebuilding this sioyek checkout

Personal `znver4` Arch/Wayland build. Full build rationale lives in `AGENTS.md`;
this file is just the recurring **pull → rebuild → install** runbook.

## TL;DR (routine update)

```bash
cd ~/Installs/sioyek
git fetch upstream
git log --oneline --no-merges HEAD..upstream/development   # review what's coming
git merge upstream/development          # onto the 'personal' branch

# verify the personal patches survived the merge (see PERSONAL_PATCHES.md):
grep -n "SIOYEK_NO_TTS\|SQLite3::SQLite3\|mupdf/build/release\|target_link_options" CMakeLists.txt
grep -n "SIOYEK_NO_TTS" pdf_viewer/utils.h pdf_viewer/utils.cpp pdf_viewer/main_widget.cpp
grep -n 'global_font_family = "JetBrains Mono"' pdf_viewer/main.cpp
grep -n "embedding.npy\|JetBrainsMono" resources.qrc      # expect NO matches

cmake --build build-cmake -j$(nproc)    # incremental; reconfigures itself if CMakeLists changed
grep -m1 -o -- "-march=znver4 -O3 -flto=auto[^\"]*" build-cmake/compile_commands.json  # flags sanity
cp build-cmake/sioyek ~/.local/share/sioyek/sioyek
```

The wrapper `~/.local/bin/sioyek` exec's `~/.local/share/sioyek/sioyek`, so the
`cp` *is* the install. No `make install`, no sudo.

**The launcher must be a wrapper script, never a symlink.** sioyek finds
`shaders/` and `prefs.config` via `QCoreApplication::applicationDirPath()`, which
since Qt 6.12 returns the *symlink's* directory: with a symlink in `~/.local/bin`
every PDF renders blank (2026-10-08). `~/dotfiles/install.sh` writes the wrapper.

**Rebuild after every `qt6-base` minor upgrade** (6.11 → 6.12, ...), even with
no new commits. `config-drift` (run by `sysup`) warns when the binary's
`qt_version_tag` no longer matches the installed Qt, and when the launcher is a
symlink. Manual check:
`readelf --dyn-syms -W ~/.local/share/sioyek/sioyek | grep -o 'qt_version_tag@Qt_[0-9.]*'; pacman -Q qt6-base`

## When do I actually need to recompile?

Check what changed since the installed binary:

```bash
stat -c '%y' ~/.local/share/sioyek/sioyek          # install time
git log --oneline --after="<that date>" personal    # commits since
git diff --stat <last-built-commit> HEAD -- pdf_viewer/ '*.cpp' '*.h'
```

- Touches `pdf_viewer/**.cpp`/`**.h`, shaders, or `CMakeLists.txt` → **rebuild**.
- Only docs / `.gitignore` / completions / qmake `.pro` → **no rebuild needed**.

## When do I need to rebuild MuPDF too? (the slow part)

Usually **not**. MuPDF is a bundled submodule, built once. Rebuild it only if:

- the `mupdf/` submodule pointer moved (`git submodule status` shows a new rev), or
- `mupdf/build/release/libmupdf.a` is missing.

A `git pull` / merge moves the submodule *pointer* only (`git status` shows
`M mupdf`); the checkout has to be updated by hand, including MuPDF's own
nested `thirdparty/` submodules.

```bash
git submodule update --init --recursive mupdf
cd mupdf
make clean                      # don't mix objects across MuPDF versions
make XCFLAGS="-march=znver4 -O3 -flto=auto -pipe -fno-plt" USE_SYSTEM_HARFBUZZ=yes \
     USE_SYSTEM_FREETYPE=yes USE_SYSTEM_ZLIB=yes HAVE_X11=no HAVE_GLUT=no -j$(nproc)
cd ..
cmake --build build-cmake --clean-first -j$(nproc)   # relink against the new libs
cp mupdf/build/release/mutool ~/.local/bin/mutool    # mutool is a copy, not a link
```

To test a new build before installing it, run it from a scratch folder that also
holds copies of `shaders/`, `prefs.config` and `keys.config` (without them every
page renders blank), with `HOME` pointed there so your database is untouched.

## First-time / from-scratch configure

Only needed if `build-cmake/` doesn't exist or you want to change build options.
The persisted cache already has these; a fresh configure must re-pass them:

```bash
cmake -B build-cmake -DCMAKE_BUILD_TYPE=Release \
      -DSIOYEK_NO_TTS=ON \
      -DCMAKE_CXX_FLAGS="-march=znver4 -O3 -flto=auto -pipe -fno-plt" \
      -DCMAKE_C_FLAGS="-march=znver4 -O3 -flto=auto -pipe -fno-plt"
```

- Pass **both** `CMAKE_CXX_FLAGS` and `CMAKE_C_FLAGS`: sioyek has 3 plain-C files
  (`fzf/fzf.c`, `synctex_parser*.c`) that otherwise build without `-march=znver4`
  (found 2026-11-16 when a from-scratch build following the old recipe did this).
  Check: every sioyek unit in `build-cmake/compile_commands.json` should contain
  `-march=znver4`.
- `SIOYEK_NO_TTS=ON` → drops Qt TextToSpeech; no `qt6-speech` package needed.
  Set `OFF` (and `pacman -S qt6-speech`) if you ever want read-aloud back.
- MuPDF (step above) must already be built before this works.

## Known-benign configure output (ignore)

- `Could NOT find WrapVulkanHeaders` — Qt's optional Vulkan probe; sioyek renders
  via OpenGL, never used.
- (Fixed) SQLite deprecation warning — CMakeLists now uses `SQLite3::SQLite3`.

## Sanity checks after install

```bash
ldd ~/.local/share/sioyek/sioyek | grep -i speech   # expect nothing (TTS off)
~/.local/bin/sioyek --help                          # launches cleanly
```

## Branch notes

- `personal` = your branch; `upstream/development` = where upstream PRs land.
- `upstream/nice_highlights` is the next-major work-in-progress (RHI backend,
  controller refactor, high-quality TTS). Pre-release; pull only after it merges
  into `development`.

## Optional profile-guided build

After a normal update, commit the source on `personal` and follow
[scripts/pgo/README.md](scripts/pgo/README.md) to evaluate a fresh GCC profile.
Only run `python3 scripts/pgo/run.py install` after reviewing the comparison and
approving the candidate. A normal rebuild replaces any installed PGO build.
