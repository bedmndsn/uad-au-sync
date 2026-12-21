"""Graphical front end for uad-au-sync.

Privacy, stated plainly because the profile file deserves it: the exported
UADSystemProfile.txt contains hardware identifiers in its header. This GUI
ignores that header completely -- the parser only recognises plug-in
authorization lines -- and the profile is never uploaded, logged, copied,
or stored anywhere by this tool. It is read from the path you choose, in
memory, on this computer only.

The GUI is built on Tkinter from the Python standard library, so it adds
no third-party dependency. That keeps universal Intel+ARM packaging
straightforward: build with a universal2 Python (the python.org macOS
installer is universal2 and bundles Tk) and PyInstaller
``--target-arch universal2``, and one app runs natively on both
architectures. Drag-and-drop uses the optional ``tkinterdnd2`` package
when it is installed; without it, the drop zone is click-to-choose and
the Desktop auto-check still works.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

from .sync import (
    ProfilePreview,
    available_formats,
    compute_profile_preview,
    is_admin,
    is_root,
    parse_profile,
    windows_elevate_and_wait,
)

IS_WINDOWS = sys.platform.startswith("win")
# No Audio Units on Windows; Windows support is experimental.
FORMATS = available_formats()
FORMAT_LABELS = {"au": "AU", "vst": "VST", "vst3": "VST3", "aax": "AAX"}
SCOPES = ("both", "system", "user")
SCOPE_LABELS = {
    "both": "Both system and user folders",
    "system": "System folder only",
    "user": "User folder only",
}
PROFILE_FILENAME = "UADSystemProfile.txt"

EXPORT_STEPS = (
    "1. Connect and power on your UAD hardware.\n"
    "2. Open UAD Meter & Control Panel and open the Control Panel window.\n"
    "3. Go to the System Info section.\n"
    "4. Click \"Save Detailed System Profile\".\n"
    "5. Save it to your Desktop as UADSystemProfile.txt, then come back "
    "here -- this window checks the Desktop automatically. You can also "
    "drag the saved file onto the box below, or click the box to choose it."
)

PRIVACY_NOTE = (
    "Your profile stays on this computer. The header of the file, "
    "which contains hardware identifiers, is ignored completely, and "
    "the profile is never uploaded or logged."
)

WINDOWS_EXPERIMENTAL_NOTE = (
    "Windows support is experimental and has not been tested on real "
    "Windows hardware yet. Preview first, keep a backup of your "
    "plug-in folders, and please report what happens through a GitHub "
    "issue so it can be fixed."
)


def cap_result_text(text: str, max_lines: int = 30) -> str:
    """Cap what the result dialog shows, whatever the CLI printed.

    Bulk routine outcomes belong in the report file the summary names,
    never as a wall of paths in the window. This is a backstop: the CLI
    already prints a short summary, and only actionable errors list
    individually.
    """
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    shown = "\n".join(lines[:max_lines])
    return (
        shown
        + f"\n\n... and {len(lines) - max_lines} more line(s) in the "
        "report file named above."
    )

def result_dialog_size(text: str, screen_width: int, screen_height: int) -> tuple[int, int]:
    """Size for the result dialog: fits content, capped to the screen.

    The dialog never grows past most of the display, so its OK button
    stays on screen at any result size, including a 255-conflict sync
    on a small display. Longer text scrolls inside the dialog instead
    of pushing the button off screen, which is what a plain message
    box did with the old wall of quarantine paths.
    """
    lines = text.splitlines() or [""]
    longest = max(len(line) for line in lines)
    # Rough character cell; exact metrics vary, the caps are what matter.
    width = min(max(420, longest * 7 + 48), max(320, int(screen_width * 0.85)))
    wrapped = sum(max(1, -(-len(line) // 90)) for line in lines)
    height = min(max(180, wrapped * 18 + 110), max(220, int(screen_height * 0.8)))
    return width, height

def desktop_profile_path(home: Path | None = None) -> Path:
    """Where UAD Control Panel exports land by default."""
    return (home or Path.home()) / "Desktop" / PROFILE_FILENAME


def find_desktop_profile(home: Path | None = None) -> Path | None:
    path = desktop_profile_path(home)
    return path if path.is_file() else None


def parse_drop_data(data: str) -> Path | None:
    """Extract the first file path from a drag-and-drop payload.

    Tk drag-and-drop delivers paths space-separated, with braces around
    any path containing spaces, e.g. ``{/Users/me/My File.txt}``.
    """
    data = data.strip()
    if not data:
        return None
    # Windows drag-and-drop may deliver one unbraced path with spaces.
    if len(data) > 2 and data[1] == ":" and data[2] in "\\/":
        return Path(data)
    if data.startswith("{"):
        end = data.find("}")
        if end == -1:
            return None
        return Path(data[1:end])
    return Path(data.split()[0])


def preview_rows(preview: ProfilePreview) -> dict[str, list[str]]:
    """Flatten a preview into display rows, one list per GUI tab."""
    def bundle_rows(bundles) -> list[str]:
        return [f"[{FORMAT_LABELS[b.format]}] {b.rel_path}" for b in bundles]

    def action_rows(actions) -> list[str]:
        return [f"[{FORMAT_LABELS[a.format]}] {a.rel_path}" for a in actions]

    return {
        "kept": bundle_rows(preview.kept_authorized),
        "would_disable": action_rows(preview.plan.to_disable),
        "would_reenable": action_rows(preview.plan.to_enable),
        "unmatched": bundle_rows(preview.kept_unmatched)
        + [f"[profile] {e.name}: {e.status}" for e in preview.unmatched_profile],
    }


def package_parent() -> Path:
    """Directory that contains the ``uad_au_sync`` package this GUI loaded.

    In a source checkout this is the project's ``src`` folder; in an
    installed copy it is site-packages. Either way it is the code beside
    this file, never whatever older copy a stale install left behind.
    """
    return Path(__file__).resolve().parent.parent


def cli_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for the CLI subprocess, pinned to this package.

    A fresh interpreter does not inherit the ``sys.path`` entry the
    launcher added for the GUI process, so without this pin
    ``-m uad_au_sync.cli`` resolves an older installed copy of the
    package, which is how the GUI once called a CLI that had never
    heard of ``profile-sync``. Putting this package's parent first on
    PYTHONPATH makes the subprocess run the exact code the GUI ships
    with, and a stale installed console script can never shadow it.
    """
    env = dict(os.environ if base is None else base)
    parent = str(package_parent())
    existing = env.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p and p != parent]
    env["PYTHONPATH"] = os.pathsep.join([parent, *parts])
    return env


def cli_command(*args: str) -> list[str]:
    """Command that runs this package's CLI with the current interpreter.

    Always the current interpreter plus the module, never the bare
    ``uad-au-sync`` console script, which may be an older install.
    Pair with :func:`cli_env` so the module resolves to this package.
    """
    if getattr(sys, "frozen", False):
        # Packaged app: the executable re-enters itself in CLI mode.
        return [sys.executable, "--cli", *args]
    return [sys.executable, "-m", "uad_au_sync.cli", *args]


def windows_elevated_cli_command(args: list[str], output_path: Path) -> tuple[str, str]:
    """(executable, parameters) for an elevated Windows CLI run.

    The elevated copy runs under cmd.exe with output redirected to a
    file, because a UAC-elevated process cannot pipe its output back
    to this unelevated GUI. The GUI reads the file after it exits.
    """
    import subprocess

    inner = subprocess.list2cmdline(cli_command(*args))
    command = f'"{inner} > {subprocess.list2cmdline([str(output_path)])} 2>&1"'
    return "cmd.exe", f"/c {command}"


def run_cli(args: list[str], *, scope: str) -> subprocess.CompletedProcess:
    """Run a CLI subcommand, asking for admin rights when needed.

    Moving bundles in system plug-in folders needs administrator
    privileges. On macOS that is AppleScript's administrator prompt.
    On Windows (experimental) it is the UAC prompt, with the elevated
    copy's output redirected to a temp file this GUI then reads; if
    elevation is declined the result says to Run as administrator
    instead of failing silently. User-scope work runs directly.
    """
    cmd = cli_command(*args)
    env = cli_env()
    if scope == "user" or is_root():
        return subprocess.run(cmd, capture_output=True, text=True, env=env)
    if IS_WINDOWS:
        import tempfile

        # The elevated process inherits this environment, so the
        # PYTHONPATH pin must be visible here, not only in env.
        os.environ["PYTHONPATH"] = env["PYTHONPATH"]
        with tempfile.NamedTemporaryFile(
            prefix="uad-au-sync-", suffix=".log", delete=False
        ) as handle:
            output_path = Path(handle.name)
        try:
            executable, parameters = windows_elevated_cli_command(
                args, output_path
            )
            code = windows_elevate_and_wait(executable, parameters)
            output = ""
            if output_path.exists():
                output = output_path.read_text(errors="replace")
            if code is None:
                return subprocess.CompletedProcess(
                    cmd, 2, stdout=output,
                    stderr=(
                        "Administrator rights are needed to move plug-ins "
                        "under Program Files, and elevation was declined "
                        "or could not start. Right-click the program and "
                        "choose \"Run as administrator\", then try again. "
                        "Nothing was moved."
                    ),
                )
            return subprocess.CompletedProcess(
                cmd, code, stdout=output, stderr=""
            )
        finally:
            output_path.unlink(missing_ok=True)
    # The administrator shell starts with a clean environment, so the
    # PYTHONPATH pin has to ride inside the shell command itself.
    shell_cmd = "PYTHONPATH={} {}".format(
        shlex.quote(env["PYTHONPATH"]),
        " ".join(shlex.quote(part) for part in cmd),
    )
    script = (
        "do shell script "
        + _applescript_string(shell_cmd)
        + " with administrator privileges"
    )
    return subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True
    )


def _applescript_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class UadSyncGui:
    """Tkinter window: export guide, profile picker, preview, sync."""

    def __init__(self, root, initial_profile: Path | None = None) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.root = root
        self.profile_path: Path | None = None
        self.preview: ProfilePreview | None = None

        root.title("UAD Plug-in Sync (Windows experimental)" if IS_WINDOWS else "UAD Plug-in Sync")
        root.minsize(760, 620)

        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text="Keep only the UAD plug-ins you own in your DAW list.",
            font=("TkDefaultFont", 14, "bold"),
        ).pack(anchor="w")
        ttk.Label(frame, text=PRIVACY_NOTE, wraplength=720).pack(
            anchor="w", pady=(4, 12)
        )
        if IS_WINDOWS:
            ttk.Label(
                frame, text=WINDOWS_EXPERIMENTAL_NOTE, wraplength=720
            ).pack(anchor="w", pady=(0, 12))

        guide = ttk.LabelFrame(frame, text="Step 1: export your profile", padding=10)
        guide.pack(fill="x")
        ttk.Label(guide, text=EXPORT_STEPS, wraplength=700, justify="left").pack(
            anchor="w"
        )

        self.drop_label = tk.Label(
            frame,
            text="Drop UADSystemProfile.txt here, or click to choose it",
            relief="groove",
            borderwidth=2,
            height=3,
            wraplength=700,
        )
        self.drop_label.pack(fill="x", pady=12)
        self.drop_label.bind("<Button-1>", lambda _e: self.choose_profile())
        self._enable_drag_drop()

        self.profile_status = ttk.Label(frame, text="No profile loaded yet.")
        self.profile_status.pack(anchor="w")

        options = ttk.LabelFrame(frame, text="Step 2: choose formats and folders", padding=10)
        options.pack(fill="x", pady=12)

        self.format_vars = {}
        format_row = ttk.Frame(options)
        format_row.pack(anchor="w")
        ttk.Label(format_row, text="Formats:").pack(side="left", padx=(0, 8))
        for fmt in FORMATS:
            var = tk.BooleanVar(value=True)
            self.format_vars[fmt] = var
            ttk.Checkbutton(
                format_row,
                text=FORMAT_LABELS[fmt],
                variable=var,
                command=self.refresh_preview,
            ).pack(side="left", padx=4)

        scope_row = ttk.Frame(options)
        scope_row.pack(anchor="w", pady=(8, 0))
        ttk.Label(scope_row, text="Folders:").pack(side="left", padx=(0, 8))
        self.scope_var = tk.StringVar(value="both")
        for scope in SCOPES:
            ttk.Radiobutton(
                scope_row,
                text=SCOPE_LABELS[scope],
                value=scope,
                variable=self.scope_var,
                command=self.refresh_preview,
            ).pack(side="left", padx=4)

        ttk.Label(
            frame,
            text="Step 3: review the preview. Nothing moves until you confirm the sync.",
        ).pack(anchor="w")
        self.summary = ttk.Label(frame, text="")
        self.summary.pack(anchor="w", pady=(2, 6))

        notebook = ttk.Notebook(frame)
        notebook.pack(fill="both", expand=True)
        self.tab_lists = {}
        for key, title in (
            ("kept", "Kept (authorized)"),
            ("would_disable", "Would disable (demo)"),
            ("would_reenable", "Would re-enable"),
            ("unmatched", "Unmatched (left alone)"),
        ):
            tab = ttk.Frame(notebook)
            listbox = tk.Listbox(tab, font=("TkFixedFont", 11))
            scrollbar = ttk.Scrollbar(tab, orient="vertical", command=listbox.yview)
            listbox.configure(yscrollcommand=scrollbar.set)
            listbox.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            notebook.add(tab, text=title)
            self.tab_lists[key] = listbox

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(12, 0))
        self.sync_button = ttk.Button(
            buttons, text="Sync now", command=self.confirm_sync, state="disabled"
        )
        self.sync_button.pack(side="right")
        ttk.Button(buttons, text="Restore everything", command=self.confirm_restore).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(buttons, text="Re-check Desktop", command=self.check_desktop).pack(
            side="left"
        )

        if initial_profile is not None:
            self.load_profile(initial_profile)
        else:
            self.check_desktop()

    # -- profile loading -------------------------------------------------

    def _enable_drag_drop(self) -> None:
        try:
            from tkinterdnd2 import DND_FILES
        except ImportError:
            return  # Click-to-choose and Desktop auto-check still work.
        self.drop_label.drop_target_register(DND_FILES)
        self.drop_label.dnd_bind("<<Drop>>", self._on_drop)

    def _on_drop(self, event) -> None:
        path = parse_drop_data(event.data)
        if path is not None:
            self.load_profile(path)

    def choose_profile(self) -> None:
        from tkinter import filedialog

        chosen = filedialog.askopenfilename(
            title="Choose UADSystemProfile.txt",
            initialdir=str(Path.home() / "Desktop"),
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if chosen:
            self.load_profile(Path(chosen))

    def check_desktop(self) -> None:
        found = find_desktop_profile()
        if found is not None:
            self.load_profile(found)
        else:
            self.profile_status.configure(
                text=(
                    f"No {PROFILE_FILENAME} on the Desktop yet. Export it "
                    "with the steps above, then click Re-check Desktop."
                )
            )

    def load_profile(self, path: Path) -> None:
        from tkinter import messagebox

        try:
            profile = parse_profile(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not read that profile", str(exc))
            return
        self.profile_path = path
        self.profile_status.configure(
            text=(
                f"Loaded {path.name}: {len(profile.entries)} plug-ins "
                f"({len(profile.authorized)} authorized, "
                f"{len(profile.demo)} demo). Header ignored."
            )
        )
        self.refresh_preview()

    # -- preview ----------------------------------------------------------

    def selected_formats(self) -> set[str]:
        return {fmt for fmt, var in self.format_vars.items() if var.get()}

    def refresh_preview(self) -> None:
        if self.profile_path is None:
            return
        formats = self.selected_formats()
        if not formats:
            self.summary.configure(text="Pick at least one format to preview.")
            self.sync_button.configure(state="disabled")
            return
        profile = parse_profile(self.profile_path)
        self.preview = compute_profile_preview(
            profile=profile, formats=formats, scope=self.scope_var.get()
        )
        rows = preview_rows(self.preview)
        for key, listbox in self.tab_lists.items():
            listbox.delete(0, "end")
            for row in rows[key]:
                listbox.insert("end", row)
        self.summary.configure(
            text=(
                f"{len(rows['kept'])} kept, "
                f"{len(rows['would_disable'])} would be disabled, "
                f"{len(rows['would_reenable'])} would be re-enabled, "
                f"{len(rows['unmatched'])} unmatched and left alone. "
                "Preview only -- nothing has moved."
            )
        )
        has_work = bool(
            self.preview.plan.to_disable or self.preview.plan.to_enable
        )
        self.sync_button.configure(state="normal" if has_work else "disabled")

    # -- actions ------------------------------------------------------------

    def confirm_sync(self) -> None:
        from tkinter import messagebox

        if self.profile_path is None or self.preview is None:
            return
        disable = len(self.preview.plan.to_disable)
        enable = len(self.preview.plan.to_enable)
        scope = self.scope_var.get()
        if scope == "user":
            admin_note = ""
        elif IS_WINDOWS:
            admin_note = (
                "\n\nWindows will show a User Account Control prompt, "
                "because system plug-in folders under Program Files are "
                "included."
            )
        else:
            admin_note = (
                "\n\nmacOS will ask for your administrator password, "
                "because system plug-in folders are included."
            )
        if not messagebox.askyesno(
            "Confirm sync",
            f"Disable {disable} demo bundle(s) and re-enable {enable} "
            f"authorized bundle(s)?\n\nDisabled bundles move to a "
            f"\"(Disabled UA)\" folder beside the originals, and Restore "
            f"everything undoes this.{admin_note}",
        ):
            return
        result = run_cli(
            [
                "profile-sync",
                str(self.profile_path),
                "--formats",
                ",".join(sorted(self.selected_formats())),
                "--scope",
                scope,
                "--yes",
            ],
            scope=scope,
        )
        self._report_result(result, "Sync")
        self.refresh_preview()

    def confirm_restore(self) -> None:
        from tkinter import messagebox

        formats = self.selected_formats()
        if not formats:
            messagebox.showinfo("Restore", "Pick at least one format first.")
            return
        scope = self.scope_var.get()
        if not messagebox.askyesno(
            "Confirm restore",
            "Move every bundle in the \"(Disabled UA)\" folders back to "
            "its original plug-in folder for the selected formats?",
        ):
            return
        result = run_cli(
            [
                "restore",
                "--formats",
                ",".join(sorted(formats)),
                "--scope",
                scope,
            ],
            scope=scope,
        )
        self._report_result(result, "Restore")
        self.refresh_preview()

    def _report_result(self, result: subprocess.CompletedProcess, label: str) -> None:
        output = cap_result_text((result.stdout or "").strip())
        error = cap_result_text((result.stderr or "").strip())
        if result.returncode == 0:
            title = f"{label} complete"
            body = output or f"{label} finished. Reopen your DAW and rescan if needed."
        else:
            title = f"{label} did not finish"
            body = error or output or f"{label} exited with code {result.returncode}."
        self._show_result_dialog(title, body)

    def _show_result_dialog(self, title: str, body: str) -> None:
        """Result dialog sized to content with a capped height.

        A plain message box grows with its text and pushed the OK
        button off screen on a 255-conflict result. Here the button
        row packs first at the bottom and never moves, the text area
        scrolls, and the window is capped to the display.
        """
        import tkinter as tk
        from tkinter import ttk

        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        width, height = result_dialog_size(
            body, dialog.winfo_screenwidth(), dialog.winfo_screenheight()
        )
        dialog.geometry(f"{width}x{height}")
        dialog.minsize(320, 220)
        dialog.maxsize(
            max(320, int(dialog.winfo_screenwidth() * 0.9)),
            max(220, int(dialog.winfo_screenheight() * 0.85)),
        )

        button_row = ttk.Frame(dialog, padding=(12, 8))
        button_row.pack(side="bottom", fill="x")
        ok = ttk.Button(button_row, text="OK", command=dialog.destroy)
        ok.pack(side="right")
        dialog.bind("<Return>", lambda _e: dialog.destroy())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

        text_frame = ttk.Frame(dialog, padding=(12, 12, 12, 0))
        text_frame.pack(side="top", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical")
        text = tk.Text(
            text_frame, wrap="word", height=8,
            yscrollcommand=scrollbar.set,
        )
        scrollbar.configure(command=text.yview)
        scrollbar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", body)
        text.configure(state="disabled")
        ok.focus_set()
        dialog.grab_set()
        self.root.wait_window(dialog)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--cli":
        from .cli import main as cli_main

        return cli_main(args[1:])

    try:
        import tkinter as tk
    except ImportError:
        sys.stderr.write(
            "Tkinter is not available in this Python. Use a python.org "
            "build, which bundles Tk, or use the uad-au-sync CLI.\n"
        )
        return 1

    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
    except ImportError:
        root = tk.Tk()

    initial = Path(args[0]).expanduser() if args else None
    UadSyncGui(root, initial_profile=initial)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
