from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

try:
    import pwd
except ImportError:  # Windows has no pwd module.
    pwd = None  # type: ignore[assignment]

DEFAULT_ALLOWLIST = Path("~/.config/uad-au/allowlist.txt").expanduser()
DEFAULT_BLOCKLIST = Path("~/.config/uad-au/blocklist.txt").expanduser()

KNOWN_PLUGIN_EXTS = (".component", ".vst", ".vst3", ".aaxplugin", ".dll")
TARGET_BUNDLE_PREFIXES = ("UAD ", "UADx ")

# Bundle extensions per format. Windows VST2 plug-ins are plain .dll
# files and Windows VST3 plug-ins may be a folder or a single file, so
# listing must consider files as well as bundle directories.
FORMAT_EXTS: dict[str, tuple[str, ...]] = {
    "au": (".component",),
    "vst": (".vst", ".dll"),
    "vst3": (".vst3",),
    "aax": (".aaxplugin",),
}
# Primary extension per format (kept for compatibility).
FORMAT_EXT: dict[str, str] = {
    "au": ".component",
    "vst": ".dll" if sys.platform.startswith("win") else ".vst",
    "vst3": ".vst3",
    "aax": ".aaxplugin",
}

MACOS_FORMATS = ("au", "vst", "vst3", "aax")
# There is no Audio Units on Windows.
WINDOWS_FORMATS = ("vst", "vst3", "aax")


def available_formats(platform: str | None = None) -> tuple[str, ...]:
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        return WINDOWS_FORMATS
    return MACOS_FORMATS


def plugin_dirs(
    platform: str | None = None,
    scope: str = "system",
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> dict[str, Path]:
    """Plug-in folders for a platform and scope ("system" or "user").

    Platform and environment are injectable so Windows paths can be
    tested on any host. Windows locations follow Universal Audio's
    documented defaults: VST3 under Common Files\\VST3 (DSP plug-ins in
    its "Universal Audio" subfolder, native UADx alongside), VST2 under
    Steinberg\\VstPlugins\\Universal Audio, AAX under
    Common Files\\Avid\\Audio\\Plug-Ins. There is no AU on Windows, and
    the only standard per-user folder is the VST3 user folder under
    LocalAppData. Windows support is experimental and untested on real
    Windows hardware.
    """
    platform = sys.platform if platform is None else platform
    env = os.environ if environ is None else environ
    if platform.startswith("win"):
        # PureWindowsPath so the paths render correctly in tests on a
        # non-Windows host; on Windows itself Path is WindowsPath.
        make = Path if sys.platform.startswith("win") else PureWindowsPath
        if scope == "system":
            program_files = make(env.get("ProgramFiles") or r"C:\Program Files")
            common = program_files / "Common Files"
            return {
                "vst": program_files / "Steinberg" / "VstPlugins" / "Universal Audio",
                "vst3": common / "VST3",
                "aax": common / "Avid" / "Audio" / "Plug-Ins",
            }
        local_app_data = env.get("LOCALAPPDATA")
        if not local_app_data:
            return {}
        return {"vst3": make(local_app_data) / "Programs" / "Common" / "VST3"}
    if platform == "darwin":
        if scope == "system":
            return {
                "au": Path("/Library/Audio/Plug-Ins/Components"),
                "vst": Path("/Library/Audio/Plug-Ins/VST"),
                "vst3": Path("/Library/Audio/Plug-Ins/VST3"),
                "aax": Path("/Library/Application Support/Avid/Audio/Plug-Ins"),
            }
        base = home or Path.home()
        return {
            "au": base / "Library/Audio/Plug-Ins/Components",
            "vst": base / "Library/Audio/Plug-Ins/VST",
            "vst3": base / "Library/Audio/Plug-Ins/VST3",
            "aax": base / "Library/Application Support/Avid/Audio/Plug-Ins",
        }
    return {}


def plugin_roots(
    formats: set[str],
    scope: str,
    platform: str | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> list[tuple[str, Path]]:
    """(format, enabled folder) pairs for a scope, skipping formats the
    platform does not have (for example AU on Windows)."""
    if scope not in ("system", "user", "both"):
        raise ValueError(f"Unknown scope: {scope}")
    roots: list[tuple[str, Path]] = []
    for one_scope in ("system", "user"):
        if scope in (one_scope, "both"):
            dirs = plugin_dirs(platform, one_scope, environ, home)
            roots.extend((f, dirs[f]) for f in sorted(formats) if f in dirs)
    return roots


# Current-platform roots, kept under their original names.
SYSTEM_PLUGIN_DIRS: dict[str, Path] = plugin_dirs(scope="system")
USER_PLUGIN_DIRS: dict[str, Path] = plugin_dirs(scope="user")


def is_admin(platform: str | None = None) -> bool:
    """True when this process can write system plug-in folders.

    macOS: running as root (sudo or the administrator dialog).
    Windows: the process token is elevated (Run as administrator).
    """
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


def is_root() -> bool:
    return is_admin()


def windows_elevate_and_wait(executable: str, parameters: str) -> int | None:
    """Relaunch a command elevated via the Windows UAC prompt and wait.

    Returns the elevated process exit code, or None when elevation was
    declined or could not start. Windows only; never silently fails --
    callers must tell the user to Run as administrator on None.
    """
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    see_mask_nocloseprocess = 0x00000040
    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = see_mask_nocloseprocess
    info.lpVerb = "runas"
    info.lpFile = executable
    info.lpParameters = parameters
    info.nShow = 1  # SW_SHOWNORMAL
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):  # type: ignore[attr-defined]
        return None
    if not info.hProcess:
        return None
    try:
        ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)  # type: ignore[attr-defined]
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))  # type: ignore[attr-defined]
        return int(code.value)
    finally:
        ctypes.windll.kernel32.CloseHandle(info.hProcess)  # type: ignore[attr-defined]


def login_username() -> str:
    """Return the non-root user whose caches should be cleared.

    If running under sudo, we prefer SUDO_USER.
    """
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        return sudo_user
    username = os.environ.get("USER") or os.environ.get("USERNAME")
    if username:
        return username
    if pwd is not None and hasattr(os, "getuid"):
        return pwd.getpwuid(os.getuid()).pw_name
    return Path.home().name


def home_dir_for_user(username: str) -> Path:
    if pwd is not None:
        try:
            return Path(pwd.getpwnam(username).pw_dir)
        except KeyError:
            pass
    return Path.home()


def disabled_dir_for(enabled_dir: Path) -> Path:
    return enabled_dir.parent / f"{enabled_dir.name} (Disabled UA)"


def normalize_key(name: str) -> str:
    """Normalize a plugin label/filename to a canonical key.

    This is used to match entries from blocklist/allowlist to actual bundle names.

    Examples:
    - "UAD Oxford Limiter.component" -> "oxford limiter"
    - "Oxford_Limiter.vst3" -> "oxford limiter"

    Notes:
    - UAD VST often ships a "UAD Mono" variant whose bundle name ends in "(m)".
      We treat "(m)" as the same plugin for matching purposes.
    """

    s = name.strip()

    # Strip common bundle extensions.
    for ext in KNOWN_PLUGIN_EXTS:
        if s.lower().endswith(ext):
            s = s[: -len(ext)]
            break

    # UAD mono VST bundles typically end with "(m)" before the extension.
    # Treat those as the same plugin name for allow/block matching.
    s = re.sub(r"\s*\(m\)\s*$", "", s, flags=re.IGNORECASE)
    # Windows bundles sometimes carry an architecture suffix, e.g.
    # "UAD Fairchild 670 (64-bit).dll" or "... x64.vst3".
    s = re.sub(r"\s*\((?:64-bit|x64|win64)\)\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[ _-]+(?:x64|win64|64-bit)\s*$", "", s, flags=re.IGNORECASE)

    # Strip common vendor prefixes.
    for prefix in ("uad ", "uadx ", "universal audio "):
        if s.lower().startswith(prefix):
            s = s[len(prefix) :]
            break

    s = s.lower()
    s = s.replace("_", " ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _read_key_list(path: Path, label: str) -> set[str]:
    if not path.exists():
        raise FileNotFoundError(
            f"{label} not found: {path}\n"
            "Create it with one entry per line. You can use either:\n"
            "  - Full bundle file name (recommended), e.g. 'UAD Oxford Limiter.component'\n"
            "  - Or base name: 'Oxford Limiter'\n"
        )

    keys: set[str] = set()
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        keys.add(normalize_key(line))

    return keys


def read_allowlist(path: Path) -> set[str]:
    return _read_key_list(path, "Allow list")


def read_blocklist(path: Path) -> set[str]:
    return _read_key_list(path, "Block list")


@dataclass(frozen=True)
class Bundle:
    format: str
    root_dir: Path
    rel_path: Path

    @property
    def name(self) -> str:
        return self.rel_path.name

    @property
    def key(self) -> str:
        return normalize_key(self.name)


def _is_target_bundle_name(name: str, exts: tuple[str, ...]) -> bool:
    lower = name.lower()
    if not any(lower.endswith(ext) for ext in exts):
        return False
    # Only target UA bundles; prefix check is case-insensitive because
    # Windows bundle naming is less consistent than macOS.
    return lower.startswith(tuple(p.lower() for p in TARGET_BUNDLE_PREFIXES))


def list_bundles(root_dir: Path, *, fmt: str) -> list[Bundle]:
    """Recursively list plugin bundles under root_dir.

    Bundles may be directories (macOS .component/.vst3, Windows .vst3
    and .aaxplugin folders) or plain files (Windows VST2 .dll, some
    Windows .vst3). We must *not* descend into bundle directories
    themselves, otherwise walking becomes slow and can produce
    duplicate/incorrect matches.
    """
    exts = FORMAT_EXTS[fmt]

    if not root_dir.exists():
        return []

    out: list[Bundle] = []

    for dirpath, dirnames, filenames in os.walk(root_dir, topdown=True):
        keep: list[str] = []
        for d in dirnames:
            if d == ".uad-au-sync-conflicts":
                continue  # quarantined duplicates are never installed bundles
            if any(d.lower().endswith(ext) for ext in exts):
                if _is_target_bundle_name(d, exts):
                    p = Path(dirpath) / d
                    out.append(Bundle(format=fmt, root_dir=root_dir, rel_path=p.relative_to(root_dir)))
                # Always prune bundle dirs regardless of prefix.
            else:
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            if _is_target_bundle_name(f, exts):
                p = Path(dirpath) / f
                out.append(Bundle(format=fmt, root_dir=root_dir, rel_path=p.relative_to(root_dir)))

    return sorted(out, key=lambda b: str(b.rel_path).lower())


@dataclass(frozen=True)
class MoveAction:
    src_root: Path
    dst_root: Path
    rel_path: Path
    format: str

    @property
    def bundle_name(self) -> str:
        return self.rel_path.name


@dataclass(frozen=True)
class Plan:
    to_enable: list[MoveAction]
    to_disable: list[MoveAction]

    def touches_format(self, fmt: str) -> bool:
        return any(a.format == fmt for a in (self.to_enable + self.to_disable))


def compute_plan(
    *,
    mode: str,
    formats: set[str],
    scope: str,
    allowlist_path: Path,
    blocklist_path: Path,
) -> Plan:
    """Compute which plugin bundles to move in/out of the host plugin dirs."""

    if mode not in ("except-demos", "allowlist"):
        raise ValueError(f"Unknown mode: {mode}")

    if scope not in ("system", "user", "both"):
        raise ValueError(f"Unknown scope: {scope}")

    if mode == "allowlist":
        allow_keys = read_allowlist(allowlist_path)
        block_keys: set[str] = set()
    else:
        block_keys = read_blocklist(blocklist_path)
        allow_keys = set()

    roots = plugin_roots(formats, scope)

    to_enable: list[MoveAction] = []
    to_disable: list[MoveAction] = []

    for fmt, enabled_dir in roots:
        disabled_dir = disabled_dir_for(enabled_dir)

        enabled_bundles = list_bundles(enabled_dir, fmt=fmt)
        disabled_bundles = list_bundles(disabled_dir, fmt=fmt)

        if mode == "except-demos":
            # Disable anything whose key is in the blocklist.
            for b in enabled_bundles:
                if b.key in block_keys:
                    to_disable.append(
                        MoveAction(src_root=enabled_dir, dst_root=disabled_dir, rel_path=b.rel_path, format=fmt)
                    )

            # Re-enable anything previously disabled by this tool that is no longer blocked.
            for b in disabled_bundles:
                if b.key not in block_keys:
                    to_enable.append(
                        MoveAction(src_root=disabled_dir, dst_root=enabled_dir, rel_path=b.rel_path, format=fmt)
                    )
        else:
            # Strict allowlist.
            for b in enabled_bundles:
                if b.key not in allow_keys:
                    to_disable.append(
                        MoveAction(src_root=enabled_dir, dst_root=disabled_dir, rel_path=b.rel_path, format=fmt)
                    )
            for b in disabled_bundles:
                if b.key in allow_keys:
                    to_enable.append(
                        MoveAction(src_root=disabled_dir, dst_root=enabled_dir, rel_path=b.rel_path, format=fmt)
                    )

    # Keep output stable.
    to_enable = sorted(to_enable, key=lambda a: (a.format, a.bundle_name.lower()))
    to_disable = sorted(to_disable, key=lambda a: (a.format, a.bundle_name.lower()))

    return Plan(to_enable=to_enable, to_disable=to_disable)


@dataclass
class MoveResult:
    """Outcome of one bundle move.

    status is "moved", "conflict" (destination already existed; the
    duplicate source copy was quarantined, never deleted and never
    nested into the destination), or "skipped" (source already gone,
    so the desired end state was already reached).
    """

    status: str
    src: Path
    dst: Path
    quarantined: list[Path]
    detail: str = ""


@dataclass
class ApplyResult:
    """Collected outcome of apply_plan; one bad bundle never aborts the rest."""

    moved: list[MoveResult]
    conflicts: list[MoveResult]
    skipped: list[MoveResult]
    errors: list[tuple[MoveAction, str]]

# --- Result reporting ---------------------------------------------------
# Bulk routine outcomes get a counted summary plus a report file, never
# a wall of paths in the UI. Only actionable errors list individually.

def default_report_path(now=None, platform: str | None = None,
                        environ: dict[str, str] | None = None,
                        home: Path | None = None) -> Path:
    """Where the full per-bundle report goes, in the login user's logs.

    Resolved through SUDO_USER so a sync elevated for system folders
    still writes the report where the user can open it. Windows uses
    LocalAppData, macOS ~/Library/Logs, other platforms XDG state.
    """
    from datetime import datetime

    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    platform = sys.platform if platform is None else platform
    env = os.environ if environ is None else environ
    if home is None:
        try:
            home = home_dir_for_user(login_username())
        except Exception:
            home = Path.home()
    name = f"uad-au-sync-report-{stamp}.txt"
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA")
        base = Path(local) if local else home / "AppData" / "Local"
        return base / "uad-au-sync" / "logs" / name
    if platform == "darwin":
        return home / "Library" / "Logs" / "uad-au-sync" / name
    state = env.get("XDG_STATE_HOME")
    base = Path(state) if state else home / ".local" / "state"
    return base / "uad-au-sync" / name


def format_apply_report(result, unmatched: int | None = None) -> str:
    """Full per-bundle detail. This goes in the report file, not the UI."""
    lines = [
        "uad-au-sync result report",
        f"Moved: {len(result.moved)}",
        f"Conflicts quarantined: {len(result.conflicts)}",
        f"Skipped: {len(result.skipped)}",
        f"Errors: {len(result.errors)}",
    ]
    if unmatched is not None:
        lines.append(f"Unmatched, left alone: {unmatched}")
    lines += ["", "Moved bundles:"]
    lines += [f"  {m.src} -> {m.dst}" for m in result.moved] or ["  (none)"]
    lines += ["", "Conflicts (duplicate already at destination, quarantined, nothing deleted):"]
    if result.conflicts:
        for c in result.conflicts:
            lines.append(f"  ! {c.dst}")
            lines += [f"    quarantined duplicate: {q}" for q in c.quarantined]
    else:
        lines.append("  (none)")
    lines += ["", "Skipped (already in desired state):"]
    lines += [f"  {s.dst}" for s in result.skipped] or ["  (none)"]
    lines += ["", "Errors:"]
    lines += [f"  x [{a.format}] {a.rel_path}: {msg}" for a, msg in result.errors] or ["  (none)"]
    return "\n".join(lines) + "\n"


def write_apply_report(result, unmatched: int | None = None,
                       report_path: Path | None = None) -> Path:
    """Write the full detail report and return its path."""
    path = Path(report_path) if report_path is not None else default_report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_apply_report(result, unmatched=unmatched), encoding="utf-8")
    return path


def format_apply_summary(result, unmatched: int | None = None,
                         report_path: Path | None = None,
                         example_limit: int = 3) -> str:
    """Short plain summary for the GUI and CLI.

    Counts reconcile with the plan: moved plus conflicts plus skipped
    plus errors is every planned bundle move. At most a few example
    conflict paths show; the rest live in the report file. Errors list
    individually because those need action.
    """
    moved = len(result.moved)
    conflicts = len(result.conflicts)
    skipped = len(result.skipped)
    errors = len(result.errors)
    planned = moved + conflicts + skipped + errors
    sentences = [
        f"{moved} bundle(s) moved, {conflicts} duplicate bundle(s) were "
        f"already at their destination and their extra copies were "
        f"quarantined with nothing deleted, {skipped} bundle(s) were "
        f"skipped because they were already in the desired state, and "
        f"there {'was 1 error' if errors == 1 else f'were {errors} errors'}.",
        f"That accounts for all {planned} planned bundle move(s).",
    ]
    if unmatched is not None:
        sentences.append(f"{unmatched} unmatched bundle(s) were left alone.")
    examples = [str(c.dst) for c in result.conflicts[:example_limit]]
    if examples:
        shown = "; ".join(examples)
        extra = conflicts - len(examples)
        tail = f", and {extra} more like them" if extra > 0 else ""
        sentences.append(f"For example: {shown}{tail}.")
    if report_path is not None:
        sentences.append(
            f"The full per-bundle detail is in the report at {report_path}."
        )
    text = " ".join(sentences)
    if result.errors:
        text += "\nThese errors need action:"
        for action, message in result.errors:
            text += f"\n  x [{action.format}] {action.rel_path}: {message}"
    return text



def _lexists(path: Path) -> bool:
    return os.path.lexists(path)


def _quarantine(item: Path, conflict_root: Path, rel_path: Path) -> Path:
    """Move item aside under conflict_root, preserving it byte for byte.

    The quarantined name gets a ".conflict-N" suffix after the bundle
    extension, so hosts and list_bundles never mistake it for an
    installed bundle. Nothing is ever overwritten or deleted.
    """
    base = conflict_root / ".uad-au-sync-conflicts" / rel_path
    n = 1
    while True:
        target = base.with_name(f"{base.name}.conflict-{n}")
        if not _lexists(target):
            break
        n += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(item), str(target))
    return target


def move_bundle(
    src_root: Path,
    dst_root: Path,
    rel_path: Path,
    conflict_root: Path | None = None,
) -> MoveResult:
    """Move one bundle from src_root to dst_root, idempotently.

    Semantics, chosen to be least destructive and safe to re-run after
    a partial sync:

    - Source missing: already in the desired state (or never there);
      report "skipped" and change nothing.
    - Destination missing: plain move to the exact destination path.
    - Destination already exists while the source also exists (a
      duplicate, e.g. a UAD update reinstalled an enabled copy of a
      bundle already in the disabled folder): never nest the source
      inside the destination -- shutil.move does exactly that when the
      destination is an existing directory, which is how the
      "Destination path ... already exists" crash happened. Instead
      the destination copy stays as the canonical one and the source
      duplicate is quarantined under conflict_root (the disabled side,
      so the desired enabled/disabled end state still holds) with a
      ".conflict-N" suffix. Nothing is deleted, so a version skew
      between the copies loses no data. A same-named bundle already
      nested inside the destination by an earlier buggy move is
      quarantined the same way, restoring the destination bundle.
    """
    src = src_root / rel_path
    dst = dst_root / rel_path
    if conflict_root is None:
        conflict_root = dst_root

    if src == dst or not _lexists(src):
        detail = "source already gone; desired state already reached"
        return MoveResult(status="skipped", src=src, dst=dst, quarantined=[], detail=detail)

    if not _lexists(dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return MoveResult(status="moved", src=src, dst=dst, quarantined=[])

    quarantined: list[Path] = []
    if dst.is_dir() and not dst.is_symlink():
        nested = dst / rel_path.name
        if _lexists(nested):
            quarantined.append(_quarantine(nested, conflict_root, rel_path))
    quarantined.append(_quarantine(src, conflict_root, rel_path))
    return MoveResult(
        status="conflict",
        src=src,
        dst=dst,
        quarantined=quarantined,
        detail="destination already existed; duplicate copy quarantined, nothing deleted",
    )


def clear_au_caches(user_home: Path) -> None:
    cache_files = [
        user_home / "Library/Caches/AudioUnitCache/com.apple.audiounits.cache",
        user_home / "Library/Preferences/com.apple.audio.AudioComponentCache.plist",
    ]

    for f in cache_files:
        if f.exists():
            try:
                f.unlink()
            except Exception:
                pass


def restart_au_services() -> None:
    procs = [
        "AudioComponentRegistrar",
        "AUHostingService",
        "AUHostingServiceXPC_arrow",
    ]

    for proc in procs:
        subprocess.run(["killall", "-9", proc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply_plan(
    *,
    plan: Plan,
    clear_caches: bool,
    restart_services: bool,
) -> ApplyResult:
    """Apply a plan, collecting per-bundle outcomes instead of aborting.

    Re-running after a partial sync is safe: bundles already moved are
    skipped, duplicates already at their destination are quarantined
    as conflicts, and one failing bundle is recorded as an error while
    the rest still apply.
    """
    result = ApplyResult(moved=[], conflicts=[], skipped=[], errors=[])

    def _run(action: MoveAction, conflict_root: Path) -> None:
        try:
            outcome = move_bundle(
                action.src_root, action.dst_root, action.rel_path,
                conflict_root=conflict_root,
            )
        except Exception as exc:  # keep going; report at the end
            result.errors.append((action, f"{type(exc).__name__}: {exc}"))
            return
        getattr(result, {"moved": "moved", "conflict": "conflicts", "skipped": "skipped"}[outcome.status]).append(outcome)

    # Enable first. Duplicates are quarantined on the disabled side
    # (the source root here) so the enabled copy stays canonical.
    for a in plan.to_enable:
        _run(a, a.src_root)

    # Then disable. Duplicates are quarantined on the disabled side
    # (the destination root here) so nothing demo stays enabled.
    for a in plan.to_disable:
        _run(a, a.dst_root)

    # AU caches/services only exist on macOS.
    if sys.platform == "darwin" and plan.touches_format("au") and clear_caches:
        user = login_username()
        user_home = home_dir_for_user(user)
        clear_au_caches(user_home)

    if sys.platform == "darwin" and plan.touches_format("au") and restart_services:
        restart_au_services()

    return result


def restore_all(*, formats: set[str], scope: str) -> Plan:
    """Return a plan that moves all bundles from disabled dirs back to enabled dirs."""

    if scope not in ("system", "user", "both"):
        raise ValueError(f"Unknown scope: {scope}")

    roots = plugin_roots(formats, scope)

    to_enable: list[MoveAction] = []
    for fmt, enabled_dir in roots:
        disabled_dir = disabled_dir_for(enabled_dir)
        for b in list_bundles(disabled_dir, fmt=fmt):
            to_enable.append(MoveAction(src_root=disabled_dir, dst_root=enabled_dir, rel_path=b.rel_path, format=fmt))

    to_enable = sorted(to_enable, key=lambda a: (a.format, a.bundle_name.lower()))
    return Plan(to_enable=to_enable, to_disable=[])

# --- UADSystemProfile.txt parsing -------------------------------------------
#
# The profile exported from UAD Meter & Control Panel contains hardware
# identifiers in its header. This parser therefore only recognises lines in
# the authorizations list -- "UAD <Name>: <status>" where <status> is an
# authorization/demo status -- and ignores everything else in the file.
# The file is read locally only; nothing from it is uploaded or logged.

_PROFILE_LINE_RE = re.compile(
    r"^\s*(UADx?\s+.+?)\s*:\s*(Authorized\b.*|Demo\b.*)\s*$",
    re.IGNORECASE,
)


# --- Collection / fuzzy matching --------------------------------------------
# Profile entries often carry a collection or marketing name while the
# installed bundles carry component names (e.g. the profile lists a limiter
# collection, the bundles are its individual revisions). The alias table
# below maps known component bundle keys to the profile key that governs
# them. It is curated data, checked against a real preview run; anything
# not listed here falls through to the conservative fuzzy matcher, and
# anything still unmatched is left alone.
#
# Safety: exact matches win first, then this curated table, then prefix,
# then fuzzy. Fuzzy ties prefer an authorized entry, so a fuzzy guess can
# never disable something the profile says is authorized.

COLLECTION_ALIASES: dict[str, str] = {
    # Ampeg bass amps: bundle squashes the model, profile spells it out.
    "ampeg svt3pro": "ampeg svt 3 pro bass amplifier",
    "ampeg svtvr": "ampeg svt vr bass amplifier",
    "ampeg svtvr classic": "ampeg svt vr classic bass amplifier",
    # API 500-series EQ collection members.
    "api 550a": "api 500 eq collection",
    "api 560": "api 500 eq collection",
    "auto tune realtime x": "antares auto tune realtime x",
    # Variant bundles governed by the base plug-in entry.
    "bx digital v2 mono": "bx digital v2",
    "bx digital v3 mix": "bx digital v3",
    "harrison 32c se": "harrison 32c",
    "hitsville eq mastering": "hitsville eq",
    "manley massive passive mst": "manley massive passive",
    "neve 1073se legacy": "neve 1073 legacy",
    "neve 1081se": "neve 1081",
    "neve 31102se": "neve 31102",
    "tonelux tilt live": "tonelux tilt",
    # Master/mix component pairs under one collection entry.
    "dangerous bax eq master": "dangerous bax eq collection",
    "dangerous bax eq mix": "dangerous bax eq collection",
    "elysia alpha master": "elysia alpha compressor",
    "elysia alpha mix": "elysia alpha compressor",
    "elysia karacter master": "elysia karacter stereo saturator",
    "elysia karacter mix": "elysia karacter stereo saturator",
    # Empirical Labs: profile carries the EL model codes.
    "empirical labs distressor": "empirical labs el8 distressor compressor",
    "empirical labs fatso jr": "empirical labs el7 fatso compressor",
    "empirical labs fatso sr": "empirical labs el7 fatso compressor",
    # ENGL: bundle prefixes the model number with E.
    "engl e646 vs": "engl 646 vs guitar amplifier",
    "engl e765 rt": "engl 765 rt guitar amplifier",
    "fairchild 660": "fairchild tube limiter collection",
    "friedman be100": "friedman amplifiers collection",
    "friedman ds40": "friedman amplifiers collection",
    "la 6176 channel strip": "la 6176 signature channel strip",
    "maag eq4 ms": "maag audio eq4 ms",
    "manley reference mic preamp": "manley reference microphone preamplifier",
    "mdweq5 3b": "massenburg designworks mdweq5 eq",
    "mdweq5 5b": "massenburg designworks mdweq5 eq",
    "moog multimode filter se": "moog multimode legacy filter",
    "moog multimode filter xl": "moog multimode legacy filter",
    # Neve dynamics collection members; 33609 has its own entry.
    "neve 2254 e": "neve dynamics collection",
    "neve 2254 e dual": "neve dynamics collection",
    "neve 33609 c": "neve 33609 stereo limiter compressor",
    "neve 33609se": "neve 33609 stereo limiter compressor",
    # Microphone collections (180 = the 180-degree variants).
    "ocean way mic collection": "ocean way microphone collection",
    "ocean way mic collection 180": "ocean way microphone collection",
    "putnam mic collection": "putnam microphone collection",
    "putnam mic collection 180": "putnam microphone collection",
    "oto biscuit 8 bit effects": "oto biscuit 8 bit filter effects",
    # Precision Mix Rack members (other Precision plug-ins have own entries).
    "precision channel strip": "precision mix rack collection",
    "precision delay mod": "precision mix rack collection",
    "precision delay mod l": "precision mix rack collection",
    "precision reflection engine": "precision mix rack collection",
    # Pultec collection members only. EQP-1A / EQP-1A Legacy / Pultec-Pro
    # Legacy have their own authorized entries and must never alias here.
    "pultec hlf 3c": "pultec passive eq collection",
    "pultec meq 5": "pultec passive eq collection",
    "shadow hills class a mastering comp": "shadow hills mastering compressor class a",
    # SSL: profile inserts the 4000 series number.
    "ssl e channel strip": "ssl 4000 e channel strip collection",
    "ssl e channel strip legacy": "ssl 4000 e legacy channel strip",
    "ssl g bus compressor": "ssl 4000 g bus compressor collection",
    "ssl g bus compressor legacy": "ssl 4000 g legacy bus compressor",
    # Teletronix leveler collection members (LA-2A Legacy is separate).
    "teletronix la 2": "teletronix la 2a leveler collection",
    "teletronix la 2a gray": "teletronix la 2a leveler collection",
    "teletronix la 2a silver": "teletronix la 2a leveler collection",
    "tube tech me 1b": "tube tech eq collection",
    "tube tech pe 1c": "tube tech eq collection",
    # 1176 limiter collection revisions (LN/SE Legacy are separate).
    "ua 1176 rev a": "ua 1176 limiter collection",
    "ua 1176ae": "ua 1176 limiter collection",
    "ua 1176ln rev e": "ua 1176 limiter collection",
    "ua 175 b": "ua 175b and 176 tube compressor collection",
    "ua 176": "ua 175b and 176 tube compressor collection",
}

# Descriptor words that appear in marketing names but not bundle names
# (or vice versa). Dropped only for fuzzy comparison, never for exact keys.
_FUZZY_DROP = {
    "collection", "amplifier", "amplifiers", "bass", "guitar", "signature",
    "stereo", "saturator", "compressor", "limiter", "filter", "effects",
    "audio", "antares", "massenburg", "designworks", "and",
}
# Trailing variant suffixes dropped for fuzzy comparison. "classic" is
# deliberately absent: it distinguishes authorized from demo variants.
_FUZZY_SUFFIX = {"se", "mono", "master", "mix", "ms", "xl", "live", "mst"}
_FUZZY_EXPAND = {"mic": "microphone", "comp": "compressor", "mst": "mastering"}


def _fuzzy_tokens(key: str) -> frozenset[str]:
    """Token set for fuzzy comparison: split letter/digit boundaries
    (svt3pro -> svt 3 pro, 1073se -> 1073 se), expand abbreviations,
    drop marketing descriptors and trailing variant suffixes."""
    tokens: list[str] = []
    for raw in key.split():
        tokens.extend(re.findall(r"[a-z]+|[0-9]+", raw))
    tokens = [_FUZZY_EXPAND.get(t, t) for t in tokens]
    while tokens and tokens[-1] in _FUZZY_SUFFIX:
        tokens.pop()
    return frozenset(t for t in tokens if t not in _FUZZY_DROP)


def _fuzzy_match(entries, bundle_key: str):
    """Conservative fuzzy fallback. Requires token-set equality or a
    strong subset relationship; ties prefer authorized entries so a
    fuzzy guess can never disable an authorized plug-in."""
    bundle_tokens = _fuzzy_tokens(bundle_key)
    if len(bundle_tokens) < 2:
        return None
    scored = []
    for entry in entries:
        entry_tokens = _fuzzy_tokens(entry.key)
        if not entry_tokens:
            continue
        shared = len(bundle_tokens & entry_tokens)
        if shared == 0:
            continue
        smaller = min(len(bundle_tokens), len(entry_tokens))
        larger = max(len(bundle_tokens), len(entry_tokens))
        if shared == smaller and smaller / larger >= 0.66:
            scored.append((shared / larger, entry))
    if not scored:
        return None
    best = max(score for score, _ in scored)
    winners = [e for score, e in scored if score == best]
    authorized = [e for e in winners if e.authorized]
    pool = authorized or winners
    return max(pool, key=lambda e: len(e.key))


@dataclass(frozen=True)
class ProfileEntry:
    name: str  # display name as written in the profile, e.g. "UAD Oxford Limiter V2"
    status: str  # raw status text, e.g. "Authorized for all devices"

    @property
    def key(self) -> str:
        return normalize_key(self.name)

    @property
    def authorized(self) -> bool:
        return self.status.lower().startswith("authorized")


@dataclass(frozen=True)
class Profile:
    entries: tuple[ProfileEntry, ...]

    @property
    def authorized(self) -> dict[str, ProfileEntry]:
        return {e.key: e for e in self.entries if e.authorized}

    @property
    def demo(self) -> dict[str, ProfileEntry]:
        return {e.key: e for e in self.entries if not e.authorized}

    @property
    def authorized_keys(self) -> set[str]:
        return set(self.authorized)

    @property
    def demo_keys(self) -> set[str]:
        return set(self.demo)

    def match(self, bundle_key: str) -> ProfileEntry | None:
        """Match a bundle/blocklist key to a profile entry.

        Order: exact key, curated collection/variant alias, word-boundary
        prefix in either direction (profile names are long marketing
        names, bundle names are short), then a conservative fuzzy token
        match. Anything still unmatched returns None and is left alone.
        """
        by_key = {e.key: e for e in self.entries}
        if bundle_key in by_key:
            return by_key[bundle_key]
        alias = COLLECTION_ALIASES.get(bundle_key)
        if alias is not None:
            resolved = self._match_without_alias(alias, by_key)
            if resolved is not None:
                return resolved
        return self._match_without_alias(bundle_key, by_key)

    def _match_without_alias(self, bundle_key, by_key):
        if bundle_key in by_key:
            return by_key[bundle_key]
        candidates = [
            e
            for e in self.entries
            if e.key.startswith(bundle_key + " ") or bundle_key.startswith(e.key + " ")
        ]
        if candidates:
            # Longest candidate wins; authorized breaks a length tie so a
            # prefix guess never disables an authorized plug-in.
            return max(candidates, key=lambda e: (len(e.key), e.authorized))
        return _fuzzy_match(self.entries, bundle_key)


def parse_profile_text(text: str) -> Profile:
    """Parse the authorizations list from UADSystemProfile.txt contents.

    Only lines with a recognised authorization/demo status are kept; the
    header (hardware identifiers, versions, dates) never matches.
    """
    entries: dict[str, ProfileEntry] = {}
    for line in text.splitlines():
        m = _PROFILE_LINE_RE.match(line)
        if not m:
            continue
        entry = ProfileEntry(name=m.group(1).strip(), status=m.group(2).strip())
        entries[entry.key] = entry
    if not entries:
        raise ValueError(
            "No plug-in authorizations found. Is this a UADSystemProfile.txt "
            "exported from UAD Meter & Control Panel?"
        )
    return Profile(entries=tuple(sorted(entries.values(), key=lambda e: e.key)))


def parse_profile(path: Path) -> Profile:
    if not path.exists():
        raise FileNotFoundError(f"Profile not found: {path}")
    return parse_profile_text(path.read_text(errors="replace"))


@dataclass(frozen=True)
class ProfilePreview:
    """Dry-run matching result. Building this never moves anything."""

    plan: Plan  # reuse of the existing move plan (enable authorized / disable demo)
    kept_authorized: list[Bundle]  # enabled bundles matched as authorized
    kept_unmatched: list[Bundle]  # enabled bundles with no profile match (left alone)
    staying_disabled: list[Bundle]  # disabled bundles matched as demo (left alone)
    unmatched_profile: list[ProfileEntry]  # profile entries no bundle matched


def compute_profile_preview(
    *,
    profile: Profile,
    formats: set[str],
    scope: str,
    roots: list[tuple[str, Path]] | None = None,
) -> ProfilePreview:
    """Match installed bundles against a profile. Dry-run only.

    Authorized bundles are kept (or re-enabled if previously disabled),
    demo bundles are planned for disabling, and unmatched bundles are
    never touched -- they are reported so a human can decide.
    """
    if scope not in ("system", "user", "both"):
        raise ValueError(f"Unknown scope: {scope}")

    if roots is None:
        roots = plugin_roots(formats, scope)

    to_enable: list[MoveAction] = []
    to_disable: list[MoveAction] = []
    kept_authorized: list[Bundle] = []
    kept_unmatched: list[Bundle] = []
    staying_disabled: list[Bundle] = []
    matched_keys: set[str] = set()

    for fmt, enabled_dir in roots:
        disabled_dir = disabled_dir_for(enabled_dir)
        for b in list_bundles(enabled_dir, fmt=fmt):
            entry = profile.match(b.key)
            if entry is None:
                kept_unmatched.append(b)
            elif entry.authorized:
                matched_keys.add(entry.key)
                kept_authorized.append(b)
            else:
                matched_keys.add(entry.key)
                to_disable.append(
                    MoveAction(src_root=enabled_dir, dst_root=disabled_dir, rel_path=b.rel_path, format=fmt)
                )
        for b in list_bundles(disabled_dir, fmt=fmt):
            entry = profile.match(b.key)
            if entry is None:
                continue
            matched_keys.add(entry.key)
            if entry.authorized:
                to_enable.append(
                    MoveAction(src_root=disabled_dir, dst_root=enabled_dir, rel_path=b.rel_path, format=fmt)
                )
            else:
                staying_disabled.append(b)

    sort_key = lambda a: (a.format, a.bundle_name.lower())  # noqa: E731
    plan = Plan(
        to_enable=sorted(to_enable, key=sort_key),
        to_disable=sorted(to_disable, key=sort_key),
    )
    unmatched_profile = [e for e in profile.entries if e.key not in matched_keys]
    return ProfilePreview(
        plan=plan,
        kept_authorized=kept_authorized,
        kept_unmatched=kept_unmatched,
        staying_disabled=staying_disabled,
        unmatched_profile=unmatched_profile,
    )


def compare_profile_to_blocklist(
    profile: Profile, blocklist_keys: set[str]
) -> dict[str, list[str]]:
    """Compare profile demo entries against an existing demo blocklist.

    Returns display names in three buckets: demo entries the blocklist
    already covers, demo entries it misses, and blocklist entries that do
    not match any demo entry (stale, renamed, or actually authorized).
    """
    covered: list[str] = []
    missed: list[str] = []
    matched_block: set[str] = set()
    # Resolve each blocklist key through the full matcher (aliases and
    # fuzzy included) so collection members count as covering their entry.
    covered_keys: set[str] = set()
    for bk in blocklist_keys:
        entry = profile.match(bk)
        if entry is not None and not entry.authorized:
            covered_keys.add(entry.key)
            matched_block.add(bk)
    for entry in profile.entries:
        if entry.authorized:
            continue
        if entry.key in covered_keys:
            covered.append(entry.name)
        else:
            missed.append(entry.name)
    extra = sorted(blocklist_keys - matched_block)
    return {
        "demo_covered_by_blocklist": sorted(covered),
        "demo_missing_from_blocklist": sorted(missed),
        "blocklist_not_matching_demo": extra,
    }
