from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .sync import (
    DEFAULT_ALLOWLIST,
    DEFAULT_BLOCKLIST,
    SYSTEM_PLUGIN_DIRS,
    USER_PLUGIN_DIRS,
    apply_plan,
    compare_profile_to_blocklist,
    compute_plan,
    compute_profile_preview,
    format_apply_summary,
    is_root,
    list_bundles,
    parse_profile,
    read_blocklist,
    restore_all,
    write_apply_report,
)


def _print(s: str) -> None:
    sys.stdout.write(s + "\n")


def _print_apply_result(result, unmatched: int | None = None) -> int:
    """Print a short counted summary; full detail goes to a report file.

    Routine conflicts never print as a wall of paths. Errors still list
    individually because those need action. Returns 1 if any bundle
    errored.
    """
    report_path = None
    try:
        report_path = write_apply_report(result, unmatched=unmatched)
    except OSError as exc:
        _print(f"The detail report could not be written: {exc}")
    _print(format_apply_summary(result, unmatched=unmatched,
                                report_path=report_path))
    return 1 if result.errors else 0


def sudo_reexec_if_needed(argv: list[str]) -> None:
    if is_root():
        return
    # Re-enter as a module, not as the cli.py file path in argv[0]:
    # running cli.py as a plain script breaks its relative imports.
    # -E preserves PYTHONPATH, so the elevated copy is the same code.
    os.execvp(
        "sudo",
        ["sudo", "-E", sys.executable, "-m", "uad_au_sync.cli", *argv[1:]],
    )


def parse_formats(raw: str) -> set[str]:
    s = raw.strip().lower()
    if s in ("all", "*"):
        return {"au", "vst", "vst3", "aax"}

    parts = [p.strip() for p in s.split(",") if p.strip()]
    out: set[str] = set()
    for p in parts:
        if p not in {"au", "vst", "vst3", "aax"}:
            raise SystemExit(f"Unknown format: {p}")
        out.add(p)
    return out


def iter_roots(*, formats: set[str], scope: str) -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    if scope in ("system", "both"):
        roots.extend([(f, SYSTEM_PLUGIN_DIRS[f]) for f in sorted(formats)])
    if scope in ("user", "both"):
        roots.extend([(f, USER_PLUGIN_DIRS[f]) for f in sorted(formats)])
    return roots


def cmd_print_installed(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)

    for fmt, enabled_dir in iter_roots(formats=formats, scope=args.scope):
        disabled_dir = enabled_dir.parent / f"{enabled_dir.name} (Disabled UA)"

        _print(f"[{fmt}] enabled: {enabled_dir}")
        enabled = list_bundles(enabled_dir, fmt=fmt)
        _print(f"  count: {len(enabled)}")

        _print(f"[{fmt}] disabled: {disabled_dir}")
        disabled = list_bundles(disabled_dir, fmt=fmt)
        _print(f"  count: {len(disabled)}")
        _print("")

    return 0


def _write_if_missing(path: Path, contents: str, *, force: bool) -> bool:
    if path.exists() and not force:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return True


def cmd_init(args: argparse.Namespace) -> int:
    config_dir = Path(args.config_dir).expanduser()
    blocklist = config_dir / "blocklist.txt"
    allowlist = config_dir / "allowlist.txt"

    blocklist_contents = (
        "# uad-au-sync blocklist\n"
        "#\n"
        "# Default mode is: keep everything except demos\n"
        "# Put demo-only plugins (or anything you never want showing up in Logic) here.\n"
        "# One entry per line. Use either:\n"
        "#   - Full bundle file name (recommended): UAD Oxford Limiter.component\n"
        "#   - Or base name: Oxford Limiter\n"
        "\n"
    )

    allowlist_contents = (
        "# uad-au-sync allowlist (strict mode)\n"
        "#\n"
        "# Only the items listed here remain enabled; everything else UAD gets moved out.\n"
        "# One entry per line; same format rules as blocklist.\n"
        "\n"
    )

    wrote_block = _write_if_missing(blocklist, blocklist_contents, force=args.force)
    wrote_allow = False
    if args.with_allowlist:
        wrote_allow = _write_if_missing(allowlist, allowlist_contents, force=args.force)

    if wrote_block:
        _print(f"Wrote: {blocklist}")
    else:
        _print(f"Exists (no change): {blocklist}")

    if args.with_allowlist:
        if wrote_allow:
            _print(f"Wrote: {allowlist}")
        else:
            _print(f"Exists (no change): {allowlist}")

    _print("\nNext: edit blocklist.txt, then run: uad-au-sync sync --dry-run")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)

    plan = compute_plan(
        mode=args.mode,
        formats=formats,
        scope=args.scope,
        allowlist_path=Path(args.allowlist).expanduser(),
        blocklist_path=Path(args.blocklist).expanduser(),
    )

    _print(f"Mode: {args.mode}")
    _print(f"Scope: {args.scope}")
    _print(f"Formats: {', '.join(sorted(formats))}")

    _print("")
    _print(f"To enable: {len(plan.to_enable)}")
    for a in plan.to_enable:
        _print(f"  + [{a.format}] {a.rel_path}")

    _print("")
    _print(f"To disable: {len(plan.to_disable)}")
    for a in plan.to_disable:
        _print(f"  - [{a.format}] {a.rel_path}")

    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)

    # Only escalate if we are going to apply changes outside the
    # user's own plug-in folders.
    if not args.dry_run and args.scope != "user":
        sudo_reexec_if_needed(sys.argv)

    plan = compute_plan(
        mode=args.mode,
        formats=formats,
        scope=args.scope,
        allowlist_path=Path(args.allowlist).expanduser(),
        blocklist_path=Path(args.blocklist).expanduser(),
    )

    if args.dry_run:
        _print("DRY-RUN (no changes will be made)")
        _print(f"Would enable: {len(plan.to_enable)}")
        _print(f"Would disable: {len(plan.to_disable)}")
        _print("\nRun without --dry-run to apply.")
        return 0

    result = apply_plan(
        plan=plan,
        clear_caches=args.clear_caches,
        restart_services=args.restart_services,
    )
    rc = _print_apply_result(result)
    _print("Done. Reopen Logic Pro and rescan if needed.")
    return rc


def cmd_profile_sync(args: argparse.Namespace) -> int:
    """Apply the profile preview plan. Requires explicit --yes."""
    formats = parse_formats(args.formats)
    profile = parse_profile(Path(args.profile).expanduser())
    preview = compute_profile_preview(profile=profile, formats=formats, scope=args.scope)
    _print(f"Profile: {len(profile.entries)} plug-ins "
           f"({len(profile.authorized)} authorized, {len(profile.demo)} demo)")
    _print("The profile is read locally only; its header is ignored and it is never uploaded or logged.")
    _print(f"Would disable: {len(preview.plan.to_disable)}")
    _print(f"Would re-enable: {len(preview.plan.to_enable)}")
    _print(f"Unmatched, left alone: {len(preview.kept_unmatched)}")
    if not args.yes:
        _print("Refusing to move anything without --yes. Run profile-preview to review first.")
        return 2
    result = apply_plan(plan=preview.plan, clear_caches=args.clear_caches,
                        restart_services=args.restart_services)
    rc = _print_apply_result(result, unmatched=len(preview.kept_unmatched))
    _print("Done. Reopen your DAW and rescan if needed.")
    return rc


def cmd_restore(args: argparse.Namespace) -> int:
    formats = parse_formats(args.formats)

    if not args.dry_run and args.scope != "user":
        sudo_reexec_if_needed(sys.argv)

    plan = restore_all(formats=formats, scope=args.scope)

    if args.dry_run:
        _print("DRY-RUN (no changes will be made)")
        _print(f"Would restore: {len(plan.to_enable)}")
        _print("\nRun without --dry-run to apply.")
        return 0

    result = apply_plan(plan=plan, clear_caches=args.clear_caches, restart_services=args.restart_services)
    rc = _print_apply_result(result)
    _print("Done. (Restored everything from Disabled folders.)")
    return rc


def cmd_profile_preview(args: argparse.Namespace) -> int:
    """Dry-run preview from an exported UADSystemProfile.txt. Never moves anything."""
    formats = parse_formats(args.formats)
    profile = parse_profile(Path(args.profile).expanduser())
    preview = compute_profile_preview(profile=profile, formats=formats, scope=args.scope)

    _print(f"Profile: {len(profile.entries)} plug-ins "
           f"({len(profile.authorized)} authorized, {len(profile.demo)} demo)")
    _print("The profile is read locally only; its header is ignored.")
    _print("")
    _print(f"Authorized, kept enabled: {len(preview.kept_authorized)}")
    for b in preview.kept_authorized:
        _print(f"  = [{b.format}] {b.rel_path}")
    _print(f"Demo, would disable: {len(preview.plan.to_disable)}")
    for a in preview.plan.to_disable:
        _print(f"  - [{a.format}] {a.rel_path}")
    _print(f"Authorized, would re-enable: {len(preview.plan.to_enable)}")
    for a in preview.plan.to_enable:
        _print(f"  + [{a.format}] {a.rel_path}")
    _print(f"Demo, already disabled: {len(preview.staying_disabled)}")
    _print(f"Installed but unmatched (left alone): {len(preview.kept_unmatched)}")
    for b in preview.kept_unmatched:
        _print(f"  ? [{b.format}] {b.rel_path}")
    _print(f"In profile but no bundle found: {len(preview.unmatched_profile)}")
    for e in preview.unmatched_profile:
        _print(f"  ? {e.name}: {e.status}")

    if args.blocklist:
        block_keys = read_blocklist(Path(args.blocklist).expanduser())
        cmp = compare_profile_to_blocklist(profile, block_keys)
        _print("")
        _print(f"Blocklist comparison ({len(block_keys)} entries):")
        _print(f"  Demo covered by blocklist: {len(cmp['demo_covered_by_blocklist'])}")
        _print(f"  Demo missing from blocklist: {len(cmp['demo_missing_from_blocklist'])}")
        for name in cmp["demo_missing_from_blocklist"]:
            _print(f"    missing: {name}")
        _print(f"  Blocklist entries not matching a demo: {len(cmp['blocklist_not_matching_demo'])}")
        for key in cmp["blocklist_not_matching_demo"]:
            _print(f"    extra: {key}")

    _print("")
    _print("DRY-RUN preview only -- nothing was moved.")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import main as gui_main

    return gui_main([args.profile] if args.profile else [])


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="uad-au-sync")
    sub = p.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--formats",
        default="au",
        help="Comma-separated list: au,vst,vst3,aax or 'all' (default: au)",
    )
    common.add_argument(
        "--scope",
        choices=["system", "user", "both"],
        default="system",
        help="Where to look for plugins (default: system)",
    )

    s_list = sub.add_parser("print-installed", parents=[common], help="Print enabled/disabled plugin bundle counts")
    s_list.set_defaults(fn=cmd_print_installed)

    s_init = sub.add_parser("init", help="Create ~/.config/uad-au/blocklist.txt (and optionally allowlist.txt)")
    s_init.add_argument(
        "--config-dir",
        default=str(Path("~/.config/uad-au").expanduser()),
        help="Directory for blocklist/allowlist files",
    )
    s_init.add_argument("--with-allowlist", action="store_true", help="Also create allowlist.txt")
    s_init.add_argument("--force", action="store_true", help="Overwrite existing files")
    s_init.set_defaults(fn=cmd_init)

    s_plan = sub.add_parser("plan", parents=[common], help="Show what would change without doing it")
    s_plan.add_argument(
        "--mode",
        choices=["except-demos", "allowlist"],
        default="except-demos",
        help="'except-demos' disables items in blocklist; 'allowlist' keeps only items in allowlist",
    )
    s_plan.add_argument("--blocklist", default=str(DEFAULT_BLOCKLIST), help="Path to blocklist.txt")
    s_plan.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST), help="Path to allowlist.txt")
    s_plan.set_defaults(fn=cmd_plan)

    s_sync = sub.add_parser("sync", parents=[common], help="Disable demo plugins by moving bundles out of plugin folders")
    s_sync.add_argument(
        "--mode",
        choices=["except-demos", "allowlist"],
        default="except-demos",
        help="'except-demos' disables items in blocklist; 'allowlist' keeps only items in allowlist",
    )
    s_sync.add_argument("--blocklist", default=str(DEFAULT_BLOCKLIST), help="Path to blocklist.txt")
    s_sync.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST), help="Path to allowlist.txt")
    s_sync.add_argument("--dry-run", action="store_true", help="Print summary without moving anything (no sudo prompt)")
    s_sync.add_argument("--no-clear-caches", dest="clear_caches", action="store_false", help="Do not remove AU cache files")
    s_sync.add_argument("--no-restart-services", dest="restart_services", action="store_false", help="Do not restart AU services")
    s_sync.set_defaults(clear_caches=True, restart_services=True, fn=cmd_sync)

    s_profile = sub.add_parser(
        "profile-preview",
        parents=[common],
        help="Preview authorized/demo matching from an exported UADSystemProfile.txt (dry-run only)",
    )
    s_profile.add_argument("profile", help="Path to UADSystemProfile.txt exported from UAD Meter & Control Panel")
    s_profile.add_argument(
        "--blocklist",
        default=None,
        help="Optional existing demo blocklist to compare against the profile",
    )
    s_profile.set_defaults(fn=cmd_profile_preview)


    s_psync = sub.add_parser(
        "profile-sync",
        parents=[common],
        help="Apply the profile preview: disable demos, re-enable authorized (requires --yes)",
    )
    s_psync.add_argument("profile", help="Path to UADSystemProfile.txt exported from UAD Meter & Control Panel")
    s_psync.add_argument("--yes", action="store_true", help="Confirm moving bundles")
    s_psync.add_argument("--no-clear-caches", dest="clear_caches", action="store_false", help="Do not remove AU cache files")
    s_psync.add_argument("--no-restart-services", dest="restart_services", action="store_false", help="Do not restart AU services")
    s_psync.set_defaults(clear_caches=True, restart_services=True, fn=cmd_profile_sync)

    s_gui = sub.add_parser("gui", help="Open the graphical interface")
    s_gui.add_argument("profile", nargs="?", default=None,
                       help="Optional UADSystemProfile.txt to load at startup")
    s_gui.set_defaults(fn=cmd_gui)

    s_restore = sub.add_parser("restore", parents=[common], help="Move everything back from Disabled folders")
    s_restore.add_argument("--dry-run", action="store_true", help="Print summary without moving anything (no sudo prompt)")
    s_restore.add_argument("--no-clear-caches", dest="clear_caches", action="store_false", help="Do not remove AU cache files")
    s_restore.add_argument("--no-restart-services", dest="restart_services", action="store_false", help="Do not restart AU services")
    s_restore.set_defaults(clear_caches=True, restart_services=True, fn=cmd_restore)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
