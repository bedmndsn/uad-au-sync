# uad-au-sync

Keep your DAW's plug-in list clean by disabling the Universal Audio (UAD)
demo plug-ins you do not own, so hosts like Logic Pro only show the ones
you are actually authorized for.

macOS is the tested platform. Windows support is **experimental**: it is
built and unit-tested in CI, but it has not been tested on real Windows
hardware yet. See the Windows section below before using it there.

Universal Audio installs every UAD plug-in, and the ones you have not
bought show up as demos in every plug-in menu. This tool moves the demo
bundles out of the plug-in folders into a sibling folder with
`(Disabled UA)` in its name, then clears the AudioUnit caches and
restarts AU registration so hosts stop listing them. Nothing is deleted,
and everything can be moved back with the restore command.

The tool can decide what is a demo in two ways. The recommended way uses
your own exported UAD system profile, so authorized plug-ins are kept
and demos are disabled without a hand-built list. The older way uses a
blocklist or allowlist text file that you maintain yourself.

## The GUI (recommended)

The easiest way to start it is to double-click **Start UAD Sync.command**
in this folder. It finds a Python 3 that includes Tkinter and opens the
window, with no Terminal command to type. If macOS blocks it the first
time because it was downloaded, right-click the file, choose Open, and
confirm once.

From a source checkout in Terminal, the equivalent is:

```sh
python3 uad-au-sync-gui.py
```

The window walks you through exporting your system profile. In short,
you connect and power on your UAD hardware, open UAD Meter & Control
Panel, go to the System Info section, click "Save Detailed System
Profile", and save the file to your Desktop as `UADSystemProfile.txt`.
The window checks the Desktop automatically, and you can also drag the
saved file onto the window or click to choose it.

Once a profile is loaded, you pick the plug-in formats (AU, VST, VST3,
AAX) and whether to cover the system folders, your user folders, or
both. The preview shows exactly what would be disabled, what would be
re-enabled, and what would be left alone, before anything moves. A sync
only runs after you confirm it, and the restore button moves everything
back.

Your profile stays on your computer. The header of the exported file, which
contains hardware identifiers, is ignored completely: the parser only
recognises plug-in authorization lines. The profile is never uploaded,
logged, copied, or stored anywhere by this tool. It is read from the
path you choose, in memory, on your computer only.

A few safety rules are built in. Matching tries an exact name first,
then known aliases, then a prefix match, then a fuzzy match, and ties
prefer "authorized", so a guess can never disable a plug-in you own.
A bundle with no matching profile entry is left alone. If a destination
already holds a bundle with the same name, the duplicate is quarantined
under a `.uad-au-sync-conflicts/` folder instead of being deleted or
nested inside the existing bundle, and one problem bundle never aborts
the rest of the run. Re-running a sync after an interruption safely
completes what is left.

The interface is plain Tkinter from the Python standard library. It is
a bit industrial, but it works, and it adds no third-party dependency.
Drag-and-drop uses the optional `tkinterdnd2` package when it is
installed; without it, the drop zone is click-to-choose and the Desktop
auto-check still works.

## Windows (experimental)

Windows support is experimental and untested on real Windows hardware.
The maintainer has no Windows machine, so the Windows build is produced
by GitHub Actions on a Windows runner and the logic is covered by unit
tests using fake plug-in folders. That is not the same as a person
running it against a real UAD install, so please treat the first run
carefully: use the preview, check every bundle it plans to move, and
keep a backup of your plug-in folders. If you try it, please open a
GitHub issue saying what worked, what did not, your Windows version,
and which formats you synced. Tester feedback is how this stops being
experimental.

Download `uad-au-sync-gui-windows-experimental.zip` from the latest
release, unzip it, and double-click
`uad-au-sync-gui-windows-experimental.exe`. The exe is not code-signed,
so Windows SmartScreen will probably warn on first launch: click
"More info", then "Run anyway". Export your profile the same way as on
macOS, from UAD Meter & Control Panel, and save it to your Desktop as
`UADSystemProfile.txt`.

There is no Audio Units on Windows, so the formats are VST2, VST3, and
AAX, in Universal Audio's documented locations: VST3 under
`C:\Program Files\Common Files\VST3` (DSP plug-ins in its
`Universal Audio` subfolder, native UADx alongside), VST2 under
`C:\Program Files\Steinberg\VstPlugins\Universal Audio`, and AAX
under `C:\Program Files\Common Files\Avid\Audio\Plug-Ins`.
Disabled bundles move to a sibling folder with `(Disabled UA)` in its
name, exactly as on macOS, and Restore moves them back. Moving bundles
under Program Files needs administrator rights, so Windows shows a User
Account Control prompt when you sync or restore system folders; if you
decline it, nothing moves and the tool tells you to right-click and
choose "Run as administrator". Previewing never needs elevation.


## Install

Option A is the standalone single file. Copy `uad-au-sync.py` anywhere
on your `PATH`, or run `./scripts/install-standalone.sh` to install it
into `~/bin` as `uad-au-sync`. The standalone file is the command-line
tool only, with no GUI.

Option B is installing from this folder:

```sh
./scripts/install-local.sh
# or equivalently:
python3 -m pip install --user .
```

That provides two commands, `uad-au-sync` and `uad-au-sync-gui`. If the
commands are not found afterwards, make sure your Python user scripts
directory is on `PATH`.

Option C is pipx from git, once you have a clone:

```sh
brew install pipx
pipx ensurepath
pipx install git+https://github.com/bedmndsn/uad-au-sync
```

## Command line

Preview what your profile says, without moving anything:

```sh
uad-au-sync profile-preview ~/Desktop/UADSystemProfile.txt --formats all --scope both
```

Apply it. The `--yes` flag is the confirmation step, and without it the
command refuses to move bundles:

```sh
uad-au-sync profile-sync ~/Desktop/UADSystemProfile.txt --formats all --scope both --yes
```

Undo everything this tool moved:

```sh
uad-au-sync restore --formats all --scope both
```

By default the tool only targets AU in the system folders, because that
is what Logic Pro uses. Use `--formats au,vst,vst3,aax` or
`--formats all` for other formats, and `--scope user` or `--scope both`
if your plug-ins live in user-level folders under `~/Library`. Moving
bundles under `/Library` prompts for an administrator password, and
preview commands never prompt. Close Logic, Pro Tools, and other hosts
before syncing.

The standalone file takes the same commands:

```sh
python3 ./uad-au-sync.py profile-preview ~/Desktop/UADSystemProfile.txt
```

### Blocklist mode

If you would rather not use a profile, `uad-au-sync init` creates
`~/.config/uad-au/blocklist.txt`, and `plan` and `sync` work from that
list. One entry per line, either a full bundle name such as
`UAD Oxford Limiter.component` or a base name such as
`Oxford Limiter`. Names are normalized so an entry matches across AU,
VST, VST3, and AAX, including the mono VST variants whose names end in
`(m)`. The `config/` folder has examples, including a starter demo
list in `config/blocklist.uad-demos.txt`. Add `--mode allowlist` to
keep only the plug-ins listed in `~/.config/uad-au/allowlist.txt`
instead.

```sh
uad-au-sync init
uad-au-sync plan --formats all
uad-au-sync sync --formats all
uad-au-sync print-installed --formats all
```

## Notes

- Only bundles whose names start with `UAD ` or `UADx ` are ever
  touched.
- Disabled bundles are moved, never deleted, and `restore` moves them
  back. Duplicate bundles found in the way are quarantined under
  `.uad-au-sync-conflicts/` next to the plug-in folder, also never
  deleted.
- Bulk results are reported as a counted summary plus a report file
  with the per-item detail, rather than a wall of paths.
- This is an unofficial community tool. It is not affiliated with or
  endorsed by Universal Audio. Use it at your own risk, and keep a
  backup of your plug-in folders if that makes you more comfortable.

## Development

The test suite uses only the standard library:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

See `PACKAGING.md` for the universal Intel and Apple silicon build plan
and the Windows experimental build. After changing `sync.py` or `cli.py`,
regenerate the standalone file with `python3 scripts/build-standalone.py`.

## License

MIT. See `LICENSE`.
