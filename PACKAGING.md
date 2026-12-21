# Packaging

The goal is one downloadable app that runs natively on both Intel and
Apple silicon Macs, so nobody has to pick the right download for their
machine.

## Why this is straightforward here

The GUI is Tkinter from the Python standard library and the rest of the
tool is standard library only, so there are no compiled third-party
dependencies to fatten. The one optional extra, `tkinterdnd2` for
drag-and-drop, is not required: without it the drop zone is
click-to-choose and the Desktop auto-check still works. Leave it out of
the packaged app unless a universal2 wheel is confirmed, because a
single-architecture extension would break the universal build.

## Build plan (PyInstaller, universal2)

1. Install a universal2 Python from python.org. The macOS installer
   there is universal2 and bundles Tk, which the GUI needs. A
   Homebrew or pyenv Python is usually single-architecture, so do not
   build the release with one of those.
2. Confirm the interpreter really is universal2 before building:

   ```sh
   python3 -c "import platform; print(platform.machine())"
   file "$(python3 -c 'import sys; print(sys.executable)')"
   ```

   The `file` output should list both `x86_64` and `arm64`.
3. Install PyInstaller into that Python and build the GUI as a
   windowed app with the universal2 target architecture:

   ```sh
   python3 -m pip install pyinstaller
   python3 -m PyInstaller --windowed --target-arch universal2 --paths src \
     --name uad-au-sync-gui uad-au-sync-gui.py
   ```

   The `--paths src` is required: the launcher inserts `src/` onto
   `sys.path` at *runtime*, which PyInstaller's static analysis never
   sees, so without it the `uad_au_sync` package is left out of the
   bundle and the frozen app crashes on launch with
   `ModuleNotFoundError: No module named 'uad_au_sync'`.

   PyInstaller refuses `--target-arch universal2` unless the Python
   and every bundled binary are universal2, which is the check that
   keeps a single-architecture build from slipping out.
4. Verify the result is fat before shipping it:

   ```sh
   file dist/uad-au-sync-gui.app/Contents/MacOS/uad-au-sync-gui
   lipo -archs dist/uad-au-sync-gui.app/Contents/MacOS/uad-au-sync-gui
   ```

   `lipo -archs` should print both `x86_64` and `arm64`.
5. The command-line tool ships as the standalone `uad-au-sync.py`
   script and through the package entry points, so it needs no
   separate binary build. If a CLI binary is ever wanted, build it the
   same way with `--target-arch universal2` and no `--windowed`.

## Intel test step (required before publish)

A universal2 build that was only ever launched on Apple silicon has
not been tested on Intel. Before any release is published:

1. Copy the built `uad-au-sync-gui.app` to an Intel Mac (the
   maintainer's test machine is a 2018 13-inch MacBook Pro on
   macOS 14.8.7).
2. Confirm it launches natively, with no Rosetta prompt and no
   "not supported on this Mac" dialog. Activity Monitor should show
   the process kind as Intel.
3. Run the full flow there: load a profile from the Desktop, check
   the preview tabs, cancel at the confirm step once to prove nothing
   moves, then run a real sync and a restore.
4. Only publish after that pass, and note the tested macOS version in
   the release notes.

## Signing and notarization

An unsigned app downloaded from GitHub will hit Gatekeeper on first
launch, and users will have to right-click and choose Open. That is
acceptable for a first release if the release notes say so plainly.
Proper signing and notarization need an Apple Developer ID, so that is
a deliberate later step, not a blocker for publishing the source.

## Windows experimental build

Windows support is experimental and untested on real Windows hardware.
There is no Windows test machine available to the maintainer, so the
exe is built by GitHub Actions (`.github/workflows/windows-build.yml`)
on a `windows-latest` runner: the full test suite runs on Windows,
macOS, and Linux, then PyInstaller builds a windowed onefile exe:

```bat
python -m PyInstaller --windowed --onefile --paths src ^
  --name uad-au-sync-gui-windows-experimental uad-au-sync-gui.py
```

The `--paths src` flag is required for the same reason as the macOS
build above. The workflow uploads the zipped exe as a build artifact
on every push, and attaches it to the GitHub release when a `v*` tag
is pushed. The exe is not code-signed, so SmartScreen warns on first
launch ("More info", then "Run anyway"); signing needs a Windows code
signing certificate and is a deliberate later step. Do not remove the
experimental label until a Windows user has confirmed a real sync and
restore against a real UAD install and reported back through an issue.
