#!/usr/bin/env python3
"""deck-narrator GUI: a window over the command-line tool.

Every option the CLI has is a control here. The window builds the same command
line you would type and runs it as a separate process (deck-narrator.exe next
to this program in the Windows build, narrate.py from source), streaming its
output into the log pane. So the GUI can't drift from the CLI: it has no
rendering code of its own.

Run:  deck-narrator-gui            (Linux, after setup.sh)
      deck-narrator-gui.cmd        (Windows from source)
      Deck Narrator in the Start menu (Windows installer)
"""

import json
import os
import queue
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import narrate

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
HERE = Path(__file__).resolve().parent
FROZEN = getattr(sys, "frozen", False)
TITLE = "Deck Narrator"

# Every CLI option, and the control that sets it. test/test_gui.py checks this
# against narrate.build_parser(), so a new CLI option fails the tests until the
# GUI has it. "help"/"version" are argparse's own.
COVERED = {
    "deck", "output", "voice", "list_voices", "speed", "pad", "empty_duration",
    "skip_empty", "slides", "no_builds", "build_hold", "show_builds",
    "pronunciations", "device", "show_phonemes", "phonemes", "sample", "keep_temp",
    "update_voices",   # the "Check for new voices" option and button
    "check_pronunciation", "json", "fix_word",   # Check pronunciation and its window
    "renderer",        # Settings: "Draw slides with"
    "add_word",        # Check pronunciation: Use this on a word the dictionary lacks
    "say_as",          # Pronunciation: "Your own voice says ... as ..." Save
    "install_own_voice", "add_voice", "remove_voice",   # Settings: Your own voice
    "remove_own_voice_support",                         # Settings: Your own voice > Remove Chatterbox
    "help", "version",
}


def cli_command():
    """The command that runs the CLI: the sibling .exe when frozen, else narrate.py."""
    if FROZEN:
        exe = Path(sys.executable).with_name("deck-narrator.exe" if IS_WINDOWS else "deck-narrator")
        return [str(exe)]
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":          # the GUI may run windowless; the CLI needs a console Python
        py = py.with_name("python.exe")
    return [str(py), str(HERE / "narrate.py")]


# Brand palette, from the ChatShot app: pastel purple and pink on dark amethyst.
PALETTES = {
    "dark": {"bg": "#1C1526", "panel": "#241B30", "field": "#160F1E", "ink": "#F1E9FA", "muted": "#A996B8",
             "accent": "#C2A0E2", "accent_dim": "#A784C6", "pink": "#FF8FD0", "danger": "#E08BB0",
             "border": "#3A2D4A", "on_accent": "#1C1526"},
    "light": {"bg": "#F6F1FB", "panel": "#FFFCFF", "field": "#FFFFFF", "ink": "#2E1A3D", "muted": "#6E5A80",
              "accent": "#A784C6", "accent_dim": "#8F6DB0", "pink": "#E0559E", "danger": "#C1567F",
              "border": "#D9CCE6", "on_accent": "#FFFBFF"},
}


def system_prefers_dark():
    """Windows: the "app mode" in Settings > Personalization > Colors. Mac: System Settings >
    Appearance. Elsewhere: dark,
    the brand's default. DECK_NARRATOR_THEME=light or dark overrides both."""
    forced = os.environ.get("DECK_NARRATOR_THEME", "").lower()
    if forced in ("light", "dark"):
        return forced == "dark"
    if IS_MAC:   # System Settings > Appearance; the key only exists in Dark mode
        r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True)
        return r.stdout.strip() == "Dark"
    if not IS_WINDOWS:
        return True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return True


def apply_theme(root, dark):
    """Style every ttk widget with the brand palette. Returns the palette."""
    c = PALETTES["dark" if dark else "light"]
    st = ttk.Style(root)
    st.theme_use("clam")              # the one built-in theme whose colors can all be set
    from tkinter import font as tkfont
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
        f = tkfont.nametofont(name)
        if IS_WINDOWS:
            f.configure(family="Segoe UI")
        f.configure(size=13 if IS_MAC else 10)   # Tk on a Mac counts in pixels-ish points
    base = tkfont.nametofont("TkDefaultFont")
    bold = base.copy()
    bold.configure(weight="bold")
    title = base.copy()
    title.configure(size=16, weight="bold")
    root._fonts = (bold, title)       # named fonts vanish when nothing holds them
    root.configure(bg=c["bg"])
    st.configure(".", background=c["bg"], foreground=c["ink"], fieldbackground=c["field"], font=base,
                 bordercolor=c["border"], lightcolor=c["panel"], darkcolor=c["panel"], troughcolor=c["field"],
                 focuscolor=c["accent"], selectbackground=c["accent_dim"], selectforeground=c["on_accent"],
                 insertcolor=c["ink"], arrowcolor=c["accent"])
    st.map(".", foreground=[("disabled", c["muted"])])
    st.configure("TLabelframe", background=c["bg"], bordercolor=c["border"], relief="solid")
    st.configure("TLabelframe.Label", background=c["bg"], foreground=c["accent"], font=bold)
    st.configure("Title.TLabel", foreground=c["accent"], font=title)
    st.configure("Hint.TLabel", foreground=c["muted"])
    st.configure("Link.TButton", background=c["bg"], foreground=c["accent"], bordercolor=c["bg"],
                 lightcolor=c["bg"], darkcolor=c["bg"], padding=(0, 2), font=bold)
    st.map("Link.TButton", background=[("active", c["bg"]), ("pressed", c["bg"])],
           foreground=[("active", c["pink"])])
    st.configure("Warn.TLabel", foreground=c["danger"])
    st.configure("TButton", background=c["panel"], foreground=c["ink"], bordercolor=c["border"], padding=(10, 4))
    st.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["field"]), ("active", c["border"])],
           foreground=[("disabled", c["muted"])])
    st.configure("Accent.TButton", background=c["accent"], foreground=c["on_accent"], bordercolor=c["accent"],
                 font=bold)
    st.map("Accent.TButton", background=[("disabled", c["border"]), ("pressed", c["accent_dim"]), ("active", c["pink"])],
           foreground=[("disabled", c["muted"])])
    for w in ("TEntry", "TSpinbox", "TCombobox"):
        st.configure(w, fieldbackground=c["field"], foreground=c["ink"], insertcolor=c["ink"],
                     bordercolor=c["border"], lightcolor=c["field"], darkcolor=c["field"], padding=3)
        st.map(w, fieldbackground=[("readonly", c["field"]), ("disabled", c["bg"])],
               bordercolor=[("focus", c["accent"])], lightcolor=[("focus", c["accent"])])
    st.map("TCombobox", selectbackground=[("readonly", c["field"])], selectforeground=[("readonly", c["ink"])])
    st.configure("TCheckbutton", background=c["bg"], indicatorbackground=c["field"], indicatormargin=4)
    st.map("TCheckbutton", background=[("active", c["bg"])],
           indicatorbackground=[("selected", c["accent"]), ("!selected", c["field"])],
           indicatorforeground=[("selected", c["on_accent"])])
    st.configure("TNotebook", background=c["bg"], bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"],
                 tabmargins=(0, 2, 0, 0))
    st.configure("TNotebook.Tab", background=c["panel"], foreground=c["muted"], bordercolor=c["border"],
                 lightcolor=c["panel"], darkcolor=c["panel"], padding=(12, 5), font=bold)
    st.map("TNotebook.Tab", background=[("selected", c["bg"]), ("active", c["bg"])],
           foreground=[("selected", c["accent"]), ("active", c["pink"])],
           lightcolor=[("selected", c["accent"])], darkcolor=[("selected", c["bg"])], expand=[("selected", (0, 2, 0, 0))])
    st.configure("Horizontal.TProgressbar", background=c["pink"], troughcolor=c["field"], bordercolor=c["border"],
                 lightcolor=c["pink"], darkcolor=c["pink"])
    st.configure("Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["ink"],
                 bordercolor=c["border"], rowheight=24)
    st.map("Treeview", background=[("selected", c["accent_dim"])], foreground=[("selected", c["on_accent"])])
    st.configure("Treeview.Heading", background=c["panel"], foreground=c["accent"], font=bold, relief="flat")
    st.map("Treeview.Heading", background=[("active", c["panel"])])
    st.configure("Vertical.TScrollbar", background=c["panel"], troughcolor=c["field"], bordercolor=c["border"])
    for opt, val in (("background", c["field"]), ("foreground", c["ink"]),
                     ("selectBackground", c["accent_dim"]), ("selectForeground", c["on_accent"])):
        root.option_add(f"*TCombobox*Listbox.{opt}", val)
    return c


def asset_path(name):
    """A file shipped next to the program (frozen) or in packaging/ (source)."""
    for p in (Path(getattr(sys, "_MEIPASS", HERE)) / name, Path(sys.executable).parent / name, HERE / "packaging" / name):
        if p.exists():
            return p
    return None


def icon_path():
    return asset_path("deck-narrator.ico")


def config_path():
    base = os.environ.get("APPDATA") if IS_WINDOWS else os.environ.get("XDG_CONFIG_HOME")
    base = Path(base) if base else Path.home() / ".config"
    return base / "deck-narrator" / "gui.json"


def voice_label(v):
    if not narrate.is_kokoro_name(v):
        return f"{v}  (your own voice)"
    gender = {"f": "female", "m": "male"}.get(v[1:2], "?")
    return f"{v}  ({narrate.LANG_NAMES.get(v[0], '?')}, {gender})"


def voice_from_label(label):
    return label.split()[0] if label.strip() else narrate.DEFAULT_VOICE


def build_args(f, mode):
    """Form values (a dict) -> CLI arguments for one action. Pure, so it's testable.

    mode: "video", "builds", "check" (pronunciation), "phonemes" (whole deck), "phonemes_text", "sample",
    and for your own voice "install_own_voice", "add_voice" (own_voice_name, own_voice_file), "remove_voice",
    "remove_own_voice_support", and "say_as" (say_word, say_text) for the dictionary.
    Raises ValueError with a user-facing message when something required is missing.
    """
    if mode == "install_own_voice":
        return ["--install-own-voice"]
    if mode == "remove_own_voice_support":
        return ["--remove-own-voice-support"]
    if mode == "add_voice":
        name = f.get("own_voice_name", "").strip().lower()
        if not narrate.OWN_NAME.fullmatch(name) or narrate.is_kokoro_name(name) or name == "default":
            raise ValueError("A voice name is up to 32 lowercase letters, digits, - or _, like mike or jane-doe.")
        if not f.get("own_voice_file"):
            raise ValueError("Choose a recording (.wav, .flac, .mp3) or a voice pack (.zip).")
        return ["--add-voice", name, f["own_voice_file"]]
    if mode == "remove_voice":
        if not f.get("own_voice_name"):
            raise ValueError("Choose one of your own voices to remove.")
        return ["--remove-voice", f["own_voice_name"]]
    if mode == "say_as":
        word, text = f.get("say_word", "").strip(), f.get("say_text", "").strip()
        if not word or not text:
            raise ValueError("Type the word, and how your own voice should say it (like Ent as Ennt).")
        return (["--pronunciations", f["pronunciations"]] if f.get("pronunciations") else []) + ["--say-as", word, text]
    args = ["--voice", f["voice"], "--device", f["device"]]
    if f.get("pronunciations"):
        args += ["--pronunciations", f["pronunciations"]]

    if mode == "phonemes_text":
        if not f.get("phonemes_text", "").strip():
            raise ValueError("Type a word or phrase to see its phonemes.")
        return args + ["--phonemes", f["phonemes_text"]]
    if mode == "sample":
        if not f.get("sample_text", "").strip():
            raise ValueError("Type something for the voice to say.")
        return args + ["--speed", f["speed"], "--sample", f["sample_text"], "-o", f["sample_out"]]

    if not f.get("deck"):
        raise ValueError("Choose a PowerPoint deck (.pptx) first.")
    args = [f["deck"]] + args
    if f.get("slides", "").strip():
        args += ["--slides", f["slides"].replace(" ", "")]
    if f.get("no_builds"):
        args.append("--no-builds")
    if mode == "builds":
        return args + ["--show-builds"]
    if mode == "phonemes":
        return args + ["--show-phonemes"]
    if mode == "check":
        return args + ["--check-pronunciation", "--json"]

    if f.get("output"):
        args += ["-o", f["output"]]
    args += ["--speed", f["speed"], "--pad", f["pad"], "--empty-duration", f["empty_duration"],
             "--build-hold", f["build_hold"], "--renderer", f.get("renderer") or "auto"]
    if f.get("skip_empty"):
        args.append("--skip-empty")
    if f.get("keep_temp"):
        args.append("--keep-temp")
    return args


def refresh_path():
    """Windows: reload PATH from the registry, as a new terminal would see it."""
    import winreg
    parts = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    if parts:
        os.environ["PATH"] = ";".join(parts)


RELEASES_API = "https://api.github.com/repos/mikesimone/deck-narrator/releases/latest"
RELEASES_PAGE = "https://github.com/mikesimone/deck-narrator/releases/latest"
TIP_JAR = "https://ko-fi.com/gcbapps"


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])


def update_from_release(release, current):
    """The newer installer in a GitHub releases/latest answer, as {version, url, sha256,
    size}, or None when it isn't newer than current or has no MSI."""
    tag = release.get("tag_name") or ""
    if not version_tuple(tag) or version_tuple(tag) <= version_tuple(current):
        return None
    msi = next((a for a in release.get("assets") or [] if a.get("name", "").endswith("-x64.msi")), None)
    if not msi:
        return None
    digest = msi.get("digest") or ""
    return {"version": tag.lstrip("v"), "url": msi.get("browser_download_url"), "size": msi.get("size") or 0,
            "sha256": digest[len("sha256:"):] if digest.startswith("sha256:") else None}


def installed_by_msi():
    """True for the copy the Windows installer put in Program Files (the one an update replaces)."""
    if not (IS_WINDOWS and FROZEN):
        return False
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return Path(sys.executable).parent.resolve() == (Path(pf) / "Deck Narrator").resolve()


def open_path(path):
    """Open a file or folder with the system's default app."""
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 (a path the user chose or the tool wrote)
    elif IS_MAC:
        subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wav_seconds(path):
    import wave
    try:
        with wave.open(str(path), "rb") as f:
            return f.getnframes() / float(f.getframerate() or 1)
    except (OSError, EOFError, wave.Error):
        return None


def play_wav(path):
    """Starts playing a WAV and returns how long it is in seconds (None if unknown)."""
    seconds = wav_seconds(path)
    if IS_WINDOWS:
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return seconds
    for player in (["afplay"], ["aplay", "-q"], ["paplay"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]):
        try:
            subprocess.Popen(player + [str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return seconds
        except FileNotFoundError:
            continue
    raise OSError("no audio player found (afplay, aplay, paplay or ffplay)")


class Job:
    """One CLI run in a background process; output lines arrive on a queue."""

    def __init__(self, argv, env, on_line, on_done):
        self.lines = queue.Queue()
        self.on_line, self.on_done = on_line, on_done
        flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        self.proc = subprocess.Popen(           # its own process group, so Stop reaches Chatterbox and ffmpeg too
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, creationflags=flags,
            start_new_session=not IS_WINDOWS)
        self.cancelled = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.proc.wait()
        self.lines.put(None)

    def pump(self):
        """Called from the Tk loop: deliver queued lines. Returns False once finished."""
        try:
            while True:
                line = self.lines.get_nowait()
                if line is None:
                    self.on_done(self.proc.returncode, self.cancelled)
                    return False
                self.on_line(line)
        except queue.Empty:
            return True

    def cancel(self):
        self.cancelled = True
        if self.proc.poll() is not None:
            return
        if IS_WINDOWS:   # take LibreOffice/ffmpeg children down with it
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except OSError:
                self.proc.terminate()


UNOVERRIDE = re.compile(r"\[([^\[\]]*)\]\([^)]*\)")    # [word](/phonemes/) -> word, for showing a sentence


def same_word(issues, word, kinds):
    """The rows a dictionary entry for `word` settles: every issue of one of `kinds` whose word
    is `word` in any capitalization (Zscaler, zscaler, ZSCALER), and the distinct spellings
    among them, `word` first. The dictionary matches case-sensitively, so each spelling gets
    its own rule."""
    rows = [i for i, x in enumerate(issues) if x["kind"] in kinds and x["word"].lower() == word.lower()]
    spellings = [word] + sorted({issues[i]["word"] for i in rows} - {word})
    return rows, spellings


class PronunciationReview:
    """The Check pronunciation window: the words that may be said wrong, each way of saying
    one with a Play button, and Use this. For a word the dictionary doesn't know (or spells
    out), Use this saves it in the pronunciation dictionary, so every deck says it that way;
    for a word with more than one pronunciation, it writes the choice into this deck's notes,
    since the right one depends on the sentence."""

    TO_DICTIONARY = ("unknown", "spelled", "case")

    KINDS = {"case": "dictionary has it with other capitals",
             "heteronym": "more than one way to say it", "unknown": "not in the dictionary",
             "spelled": "all capitals: spelled out"}

    def __init__(self, app, issues, deck):
        self.app, self.issues, self.deck = app, issues, deck
        self.job = None
        self.wav = Path(tempfile.gettempdir()) / "deck-narrator-review.wav"
        self.clips = {}         # (voice, text) -> the saved sample's name, kept once Use this picks it
        self.in_sentence = tk.BooleanVar(value=False)   # Play says just the word unless this is on
        c = app.colors
        w = self.win = tk.Toplevel(app.root)
        w.title(f"{TITLE}: check pronunciation")
        w.configure(bg=c["bg"])
        w.transient(app.root)
        outer = ttk.Frame(w, padding=(12, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)
        self.header = ttk.Label(outer, wraplength=640, justify="left")
        self.header.grid(row=0, column=0, sticky="w", pady=(0, 6))
        frame = ttk.Frame(outer)
        frame.grid(row=1, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=("slide", "word", "why", "status"), show="headings", height=8,
                                 selectmode="browse")
        for col, text, width in (("slide", "Slide", 50), ("word", "Word", 120), ("why", "Why", 230),
                                 ("status", "Status", 200)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=width, anchor="w", stretch=col == "status")
        for i, issue in enumerate(issues):
            self.tree.insert("", "end", iid=str(i), values=(issue["slide"], issue["word"],
                                                            self.KINDS.get(issue["kind"], issue["kind"]),
                                                            f"now /{issue['current']}/"))
        self.tree.tag_configure("done", foreground=c["muted"])
        self.update_header()
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())

        self.detail = ttk.LabelFrame(outer, text="Choose how it's said", padding=(8, 4, 8, 6))
        self.detail.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.detail.columnconfigure(1, weight=1)
        self.status = ttk.Label(outer, text="", style="Hint.TLabel", wraplength=680, justify="left")
        self.status.grid(row=3, column=0, sticky="w", pady=(6, 0))
        btns = ttk.Frame(outer)
        btns.grid(row=4, column=0, sticky="e", pady=(6, 0))
        ttk.Button(btns, text="Close", command=self.close).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close)
        app.root.update_idletasks()
        w.geometry(f"720x520+{app.root.winfo_rootx() + 30}+{max(0, app.root.winfo_rooty() - 20)}")
        if issues:
            self.tree.selection_set("0")
        else:
            ttk.Label(self.detail, text="Nothing to check: every word has one clear pronunciation.").grid(
                row=0, column=0, sticky="w")

    def update_header(self):
        left = sum(1 for r in self.tree.get_children() if "done" not in self.tree.item(r, "tags"))
        self.header.configure(text=f"{left} of {len(self.issues)} word(s) still to check in {Path(self.deck).name}. "
                                   "Pick one and press Play to hear the word said each way (tick Play it in the sentence to hear "
                                   "the whole line). Use this saves a new word in your "
                                   "dictionary (every deck, and every other place it's listed here), or a word "
                                   "with two meanings in this deck's notes.")

    def mark_done(self, iid, status):
        self.tree.set(iid, "status", "\u2713 " + status)
        self.tree.item(iid, tags=("done",))

    def next_open(self):
        nxt = next((r for r in self.tree.get_children() if "done" not in self.tree.item(r, "tags")), None)
        if nxt:
            self.tree.selection_set(nxt)
            self.tree.see(nxt)
        self.update_header()

    def show(self):
        for child in self.detail.winfo_children():
            child.destroy()
        sel = self.tree.selection()
        if not sel:
            return
        issue = self.issues[int(sel[0])]
        where = "your dictionary" if issue["kind"] in self.TO_DICTIONARY else "this slide's notes"
        sentence = UNOVERRIDE.sub(r"\1", issue["sentence"])
        ttk.Label(self.detail, text=f"Slide {issue['slide']} ({issue['voice']}):  {sentence}   "
                                    f"(Use this saves it in {where})",
                  wraplength=660, justify="left").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 4))
        ttk.Checkbutton(self.detail, text="Play it in the sentence", variable=self.in_sentence).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(0, 4))
        row = 2
        for o in issue["options"]:
            ttk.Label(self.detail, text=f"/{o['phonemes']}/").grid(row=row, column=0, sticky="w", padx=(0, 8))
            ttk.Label(self.detail, text=o["label"], style="Hint.TLabel").grid(row=row, column=1, sticky="w")
            ttk.Button(self.detail, text="Play",
                       command=lambda o=o: self.play(issue, self.say_text(issue, o["phonemes"], o["say"]))).grid(
                row=row, column=2, padx=3, pady=1)
            ttk.Button(self.detail, text="Use this", command=lambda o=o: self.use(sel[0], issue, o["phonemes"])).grid(
                row=row, column=3, padx=3, pady=1)
            row += 1
        ttk.Label(self.detail, text="Sounds like").grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
        spell = tk.StringVar()
        ttk.Entry(self.detail, textvariable=spell).grid(row=row, column=1, sticky="ew", pady=(4, 0))
        ttk.Button(self.detail, text="Play", command=lambda: self.custom(sel[0], issue, spell.get(), False)).grid(
            row=row, column=2, padx=3, pady=(4, 0))
        ttk.Button(self.detail, text="Use this", command=lambda: self.custom(sel[0], issue, spell.get(), True)).grid(
            row=row, column=3, padx=3, pady=(4, 0))
        ttk.Label(self.detail, text="Or type a spelling that sounds right, e.g. \"op swat\" or \"zee scaler\".",
                  style="Hint.TLabel").grid(row=row + 1, column=1, columnspan=3, sticky="w")

    def run(self, args, done, what):
        if self.job:
            self.status.configure(text="Still busy with the last one...")
            return
        out = []
        self.status.configure(text=what)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")

        def finished(code, cancelled):
            self.job = None
            if code == 0:
                done(out)
            else:
                err = next((l for l in reversed(out) if "error:" in l), "it failed")
                self.status.configure(text=err.split("error:", 1)[-1].strip()[:200])
        try:
            self.job = Job(cli_command() + args, env, out.append, finished)
        except OSError as e:
            self.status.configure(text=f"Couldn't start the command line program: {e}")
            return
        self.poll()

    def poll(self):
        if self.job and self.job.pump():
            self.win.after(100, self.poll)

    def say_text(self, issue, phonemes, sentence_say):
        """What Play says: just the word said this way, or with Play it in the sentence ticked,
        the slide's sentence with the word said this way."""
        copy = issue.get("rule_word") and self.copy_option(issue, phonemes)
        if copy:        # the dictionary's own rule, through the dictionary, as narration will have it
            if self.in_sentence.get():
                span = narrate.nth_word_span(issue["sentence"], issue["word"], issue["n_in_sentence"])
                if span:
                    return issue["sentence"][:span[0]] + issue["rule_word"] + issue["sentence"][span[1]:]
            return issue["rule_word"]
        if self.in_sentence.get() and sentence_say:
            return sentence_say
        return f"[{issue['word']}](/{phonemes}/)"

    @staticmethod
    def copy_option(issue, phonemes):
        """True if phonemes is the "as your dictionary says ..." choice of a capitals mismatch."""
        return any(o.get("copy_rule") and o["phonemes"] == phonemes for o in issue["options"])

    def play(self, issue, text):
        def done(out):
            name = next((l.split(" saved as ", 1)[1].strip() for l in out if l.startswith("Sample saved as ")), None)
            if name:
                self.clips[(issue["voice"], text)] = name
            try:
                play_wav(self.wav)
                self.status.configure(text="Playing.")
            except Exception as e:
                self.status.configure(text=f"Couldn't play it: {e}")
        d = self.app.dictionary_in_use()
        self.run((["--pronunciations", str(d)] if d else []) +
                 ["--voice", issue["voice"], "--speed", self.app.v["speed"].get(), "--sample", text,
                  "-o", str(self.wav)], done, "Making the sample...")

    def keep_clip(self, issue, phonemes):
        """The clip played for the chosen way of saying it stays saved for good."""
        say = next((o["say"] for o in issue["options"] if o["phonemes"] == phonemes), None)
        for text in (say, f"[{issue['word']}](/{phonemes}/)"):
            name = self.clips.get((issue["voice"], text))
            if name:
                narrate.keep_sample(name)

    def use(self, iid, issue, phonemes):
        self.keep_clip(issue, phonemes)
        if issue["kind"] in self.TO_DICTIONARY:
            self.add_to_dictionary(issue, phonemes)
            return

        def done(out):
            self.mark_done(iid, f"fixed: /{phonemes}/")
            self.status.configure(text=f"Saved in slide {issue['slide']}'s notes. The original deck is kept as "
                                       f"\"{Path(self.deck).stem} (before deck-narrator).pptx\".")
            self.next_open()
        self.run([self.deck, "--fix-word", str(issue["slide"]), issue["word"], str(issue["n"]), phonemes],
                 done, "Saving the deck...")

    def add_to_dictionary(self, issue, phonemes):
        """Saves the word, and any other capitalization of it listed here, then marks every
        listed instance of it done."""
        path = self.app.v["pronunciations"].get().strip() or str(narrate.default_dictionary())
        word = issue["word"]
        rows, spellings = same_word(self.issues, word, self.TO_DICTIONARY)
        if issue.get("rule_word") and self.copy_option(issue, phonemes):
            self.copy_rule(path, issue["rule_word"], [w for w in spellings if w != issue["rule_word"]], rows)
            return
        todo = list(spellings)

        def saved(out):
            todo.pop(0)
            if todo:
                save_next()
                return
            for i in rows:
                self.mark_done(str(i), f"in dictionary: /{phonemes}/")
            self.app.v["pronunciations"].set(path)       # the dictionary in use, shown in Settings
            self.app.save_settings()
            self.app.show_dictionary()
            also = f" (and {', '.join(spellings[1:])})" if len(spellings) > 1 else ""
            self.status.configure(text=f"Saved {word}{also} in your dictionary ({Path(path).name}), and marked "
                                       f"all {len(rows)} place(s) it's listed done. Every deck says it this way now.")
            self.next_open()

        def save_next():
            self.run(["--pronunciations", path, "--add-word", todo[0], phonemes], saved,
                     f"Saving {todo[0]} in your dictionary...")
        save_next()

    def copy_rule(self, path, rule_word, spellings, rows):
        """A capitals mismatch: save rule_word's rule again for each other spelling, as it is
        (your own voice's respelling and the phonemes both)."""
        try:
            repl = narrate.current_rule(path, rule_word)
            if repl is None:
                raise narrate.Fail(f"{rule_word} isn't in {Path(path).name} any more")
            for w in spellings:
                narrate.save_rule(path, w, f"{w}={repl}")
        except (narrate.Fail, OSError, UnicodeDecodeError) as e:
            self.status.configure(text=f"Couldn't save it: {e}")
            return
        for i in rows:
            self.mark_done(str(i), f"in dictionary, like {rule_word}")
        self.app.v["pronunciations"].set(path)
        self.app.save_settings()
        self.app.show_dictionary()
        self.status.configure(text=f"Saved {', '.join(spellings)} in your dictionary ({Path(path).name}) the same "
                                   f"way as {rule_word}. Every deck says it that way now.")
        self.next_open()

    def custom(self, iid, issue, spelling, use):
        spelling = spelling.strip()
        if not spelling:
            self.status.configure(text="Type how the word should sound first.")
            return
        if narrate.is_own_voice(issue["voice"]):
            self.own_voice_custom(iid, issue, spelling, use)
            return

        def done(out):
            ps = next((l for l in reversed(out) if l.strip() and not l.startswith(("Loading", "deck-narrator"))), "")
            ps = ps.strip()
            if not ps:
                self.status.configure(text="Couldn't work out phonemes for that spelling.")
                return
            if use:
                self.use(iid, issue, ps)
            else:
                say = narrate.with_override(issue["sentence"], issue["word"], issue["n_in_sentence"], ps)
                self.play(issue, self.say_text(issue, ps, say))
        self.run(["--voice", issue["voice"], "--phonemes", spelling], done, "Working out the phonemes...")

    def own_voice_custom(self, iid, issue, spelling, use):
        """Your own voice reads spelling, not phonemes: Play says the typed spelling (in the
        sentence if that's ticked), and Use this saves it as how your own voice says the word."""
        if re.search(r"[\[\]()=/#]", spelling) or not re.search(r"[A-Za-z]", spelling):
            self.status.configure(text="Your own voice reads spelling, not phonemes: type plain letters, "
                                       "like \"lo punny\".")
            return
        if not use:
            text = spelling
            if self.in_sentence.get():
                span = narrate.nth_word_span(issue["sentence"], issue["word"], issue["n_in_sentence"])
                if span:
                    a, b = span
                    text = narrate.plain_text(issue["sentence"][:a] + spelling + issue["sentence"][b:])
            self.play(issue, text)
            return
        if issue["kind"] not in self.TO_DICTIONARY:
            self.status.configure(text=f"{issue['word']} is said more than one way depending on the sentence, so a "
                                       "spelling for your own voice would change it everywhere. Pick one of the "
                                       "ways above instead.")
            return
        path = self.app.v["pronunciations"].get().strip() or str(narrate.default_dictionary())
        word = issue["word"]
        rows, spellings = same_word(self.issues, word, self.TO_DICTIONARY)
        todo = list(spellings)

        def saved(out):
            todo.pop(0)
            if todo:
                save_next()
                return
            for i in rows:
                self.mark_done(str(i), f"your voice says it as \"{spelling}\"")
            self.app.v["pronunciations"].set(path)
            self.app.save_settings()
            self.app.show_dictionary()
            self.status.configure(text=f"Saved in your dictionary ({Path(path).name}): your own voice says {word} "
                                       f"as \"{spelling}\" in every deck.")
            self.next_open()

        def save_next():
            self.run(["--pronunciations", path, "--say-as", todo[0], spelling], saved,
                     f"Saving {todo[0]} in your dictionary...")
        save_next()

    def close(self):
        if self.job:
            self.job.cancel()
        self.win.destroy()
        self.app.review = None


class DictionaryView:
    """The whole pronunciation dictionary in one window: every word, how your own voice says it,
    how the built-in voices say it, and Play, which says the word through the chosen voice the
    way a video would (the dictionary applied, exactly as narration does)."""

    def __init__(self, app, on_done=None):
        self.app = app
        self.on_done = on_done      # test hook: called with (exit code, output lines) after each word
        self.job = None
        self.queue = []
        self.wav = Path(tempfile.gettempdir()) / "deck-narrator-dictionary.wav"
        c = app.colors
        w = self.win = tk.Toplevel(app.root)
        w.title(f"{TITLE}: pronunciation dictionary")
        w.configure(bg=c["bg"])
        w.transient(app.root)
        outer = ttk.Frame(w, padding=(12, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        self.header = ttk.Label(outer, wraplength=700, justify="left")
        self.header.grid(row=0, column=0, sticky="w", pady=(0, 6))
        top = ttk.Frame(outer)
        top.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(top, text="Voice").pack(side="left")
        self.voice = tk.StringVar(value=app.v["voice"].get())
        ttk.Combobox(top, textvariable=self.voice, state="readonly", width=34,
                     values=[voice_label(x) for x in narrate.available_voices()]).pack(side="left", padx=6)
        ttk.Label(top, text="Find").pack(side="left", padx=(12, 0))
        self.find = tk.StringVar()
        self.find.trace_add("write", lambda *a: self.fill())
        ttk.Entry(top, textvariable=self.find, width=16).pack(side="left", padx=6)
        self.show_builtin = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Show built-in words", variable=self.show_builtin,
                        command=self.fill).pack(side="left", padx=6)
        frame = ttk.Frame(outer)
        frame.grid(row=2, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=("word", "own", "builtin", "from"), show="headings", height=14,
                                 selectmode="extended")
        for col, text, width in (("word", "Word", 130), ("own", "Your own voice says", 170),
                                 ("builtin", "Built-in voices say", 200), ("from", "From", 150)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=width, anchor="w", stretch=col == "from")
        self.tree.tag_configure("builtin", foreground=c["muted"])
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.pick())

        ed = ttk.LabelFrame(outer, text="Add or change a word", padding=(8, 4, 8, 6))
        ed.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ed.columnconfigure(3, weight=1)
        self.e_word, self.e_said, self.e_ps = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(ed, text="Word").grid(row=0, column=0, sticky="w")
        ttk.Entry(ed, textvariable=self.e_word, width=14).grid(row=0, column=1, sticky="w", padx=(4, 12))
        ttk.Label(ed, text="Your own voice says").grid(row=0, column=2, sticky="w")
        ttk.Entry(ed, textvariable=self.e_said).grid(row=0, column=3, sticky="ew", padx=4)
        ttk.Label(ed, text="Built-in voices: phonemes").grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ps_row = ttk.Frame(ed)
        ps_row.grid(row=1, column=2, columnspan=2, sticky="ew", pady=(4, 0))
        ps_row.columnconfigure(0, weight=1)
        ttk.Entry(ps_row, textvariable=self.e_ps).grid(row=0, column=0, sticky="ew", padx=4)
        ttk.Button(ps_row, text="From the spelling", command=self.guess).grid(row=0, column=1, padx=3)
        eb = ttk.Frame(ed)
        eb.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(eb, text="Try it", command=self.try_it).pack(side="left", padx=3)
        ttk.Button(eb, text="Save", command=self.save).pack(side="left", padx=3)
        ttk.Button(eb, text="Remove", command=self.remove).pack(side="left", padx=3)
        ttk.Button(eb, text="Clear", command=lambda: [v.set("") for v in (self.e_word, self.e_said, self.e_ps)]).pack(
            side="left", padx=3)
        ttk.Label(ed, text="Type how it sounds (\"loo bit tahn\"), press From the spelling so the built-in voices match, "
                           "Try it in the voice above, then Save. Leave phonemes blank and every voice reads the spelling.",
                  style="Hint.TLabel", wraplength=680, justify="left").grid(row=3, column=0, columnspan=4, sticky="w",
                                                                          pady=(4, 0))

        self.status = ttk.Label(outer, text="", style="Hint.TLabel", wraplength=700, justify="left")
        self.status.grid(row=4, column=0, sticky="w", pady=(6, 0))
        btns = ttk.Frame(outer)
        btns.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(btns, text="Play", style="Accent.TButton", command=self.play_selected).pack(side="left", padx=3)
        ttk.Button(btns, text="Play all shown", command=self.play_all).pack(side="left", padx=3)
        ttk.Button(btns, text="Stop", command=self.stop).pack(side="left", padx=3)
        ttk.Button(btns, text="Edit file", command=app.edit_dict).pack(side="left", padx=(16, 3))
        ttk.Button(btns, text="Reload", command=self.load).pack(side="left", padx=3)
        ttk.Button(btns, text="Close", command=self.close).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close)
        app.root.update_idletasks()
        w.geometry(f"780x680+{app.root.winfo_rootx() + 30}+{max(0, app.root.winfo_rooty() - 20)}")
        self.load()

    def load(self):
        """Reads the dictionary again (after Edit file, say). Your rules replace built-in ones."""
        self.path = self.app.dictionary_in_use()
        mine = []
        problem = ""
        if self.path:
            try:
                mine = narrate.load_pronunciations(self.path)
            except (narrate.Fail, OSError, UnicodeDecodeError) as e:
                problem = f" It can't be read: {str(e)[:160]}"
        table = {w: (r, "built in") for w, r in narrate.BUILTIN_PRONUNCIATIONS}
        for w_, r in mine:
            table[w_] = (r, "your dictionary")
        self.rows = sorted(table.items(), key=lambda kv: (kv[1][1] == "built in", kv[0].lower(), kv[0]))
        where = self.path.name if self.path else "none yet"
        self.header.configure(text=f"Dictionary: {where}, {len(mine)} word(s) of yours plus "
                                   f"{len(narrate.BUILTIN_PRONUNCIATIONS)} built in.{problem} Pick words and press "
                                   "Play (or double-click) to hear them in the chosen voice, the way a video says them. "
                                   "Words match whole and exactly: lopunny and Lopunny are two different words.")
        self.fill()

    @staticmethod
    def describe(word, rule):
        """(what your own voice says, what the built-in voices say) for one rule."""
        say, ps = narrate.rule_parts(word, rule)
        own = say if say != word else f"{word} (as written)"
        return own, (f"/{ps}/" if ps is not None else f"sounds like \"{say}\"")

    def fill(self):
        q = self.find.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        for i, (word, (rule, src)) in enumerate(self.rows):
            if src == "built in" and not self.show_builtin.get():
                continue
            own, builtin = self.describe(word, rule)
            if q and q not in f"{word} {own} {builtin}".lower():
                continue
            self.tree.insert("", "end", iid=str(i), values=(word, own, builtin, src),
                             tags=("builtin",) if src == "built in" else ())

    def play_selected(self):
        words = [self.rows[int(i)][0] for i in self.tree.selection()]
        if not words:
            self.status.configure(text="Pick a word first.")
            return
        self.start([(w, w) for w in words])

    def play_all(self):
        self.start([(self.rows[int(i)][0],) * 2 for i in self.tree.get_children()])

    def start(self, items):
        """items: (what to call it, what to say); the dictionary applies to what's said."""
        self.stop()
        self.queue = list(items)
        self.next()

    def pick(self):
        sel = self.tree.selection()
        if len(sel) != 1:
            return
        word, (rule, src) = self.rows[int(sel[0])]
        said, ps = narrate.rule_parts(word, rule)
        self.e_word.set(word)
        self.e_said.set("" if said == word else said)
        self.e_ps.set(ps or "")

    def edited_rule(self):
        """The dictionary line the edit boxes make, or None (with the reason shown)."""
        try:
            return narrate.compose_rule(self.e_word.get(), self.e_said.get(), self.e_ps.get())
        except narrate.Fail as e:
            self.status.configure(text=str(e))
            return None

    def try_it(self):
        rule = self.edited_rule()
        if rule:
            word, repl = rule.split("=", 1)
            self.start([(f"{word} (not saved)", repl)])   # an override in the text wins over the dictionary

    def guess(self):
        said = self.e_said.get().strip() or self.e_word.get().strip()
        if not said or re.search(r"[\[\]()=/#]", said):
            self.status.configure(text="Type how the word sounds first, in plain letters.")
            return
        voice = voice_from_label(self.voice.get())
        voice = voice if narrate.is_kokoro_name(voice) else narrate.DEFAULT_VOICE
        out = []

        def finished(code, cancelled):
            self.job = None
            ps = next((l.strip() for l in reversed(out) if l.strip()
                       and not l.startswith(("Loading", "deck-narrator", "Dictionary"))), "")
            if code or not ps:
                self.status.configure(text="Couldn't work out phonemes for that spelling.")
                return
            self.e_ps.set(ps)
            self.status.configure(text=f"Phonemes for \"{said}\": /{ps}/. Try it, then Save.")
        self.stop()
        self.status.configure(text="Working out the phonemes...")
        try:
            self.job = Job(cli_command() + ["--voice", voice, "--phonemes", said],
                           dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"), out.append, finished)
        except OSError as e:
            self.status.configure(text=f"Couldn't start the command line program: {e}")
            return
        self.poll()

    def target(self):
        """The file Save and Remove change: the dictionary in use, else your own (created)."""
        return self.path or narrate.default_dictionary()

    def saved(self, word, text):
        self.app.v["pronunciations"].set(str(self.target()))
        self.app.save_settings()
        self.app.show_dictionary()
        self.load()
        row = next((str(i) for i, (w, _) in enumerate(self.rows) if w == word), None)
        if row and self.tree.exists(row):
            self.tree.selection_set(row)
            self.tree.see(row)
        self.status.configure(text=text)

    def save(self):
        rule = self.edited_rule()
        if not rule:
            return
        word = rule.split("=", 1)[0]
        try:
            narrate.save_rule(self.target(), word, rule)
        except (narrate.Fail, OSError) as e:
            self.status.configure(text=f"Couldn't save it: {e}")
            return
        self.saved(word, f"Saved {rule} in {self.target().name}. Every deck says it this way now.")

    def remove(self):
        word = self.e_word.get().strip()
        if not word:
            self.status.configure(text="Pick a word first.")
            return
        if not messagebox.askyesno(TITLE, f"Remove {word} from {self.target().name}?", parent=self.win):
            return
        try:
            gone = narrate.remove_rule(self.target(), word)
        except OSError as e:
            self.status.configure(text=f"Couldn't remove it: {e}")
            return
        builtin = word in dict(narrate.BUILTIN_PRONUNCIATIONS)
        self.saved(word, f"Removed {word}." + (" The built-in pronunciation applies again." if builtin else "")
                   if gone else f"{word} isn't in {self.target().name}" +
                   ("; it's built in, and only a rule of yours can replace it." if builtin else "."))

    def stop(self):
        self.queue = []
        if self.job:
            self.job.cancel()
            self.job = None
        self.status.configure(text="")

    def next(self):
        if not self.queue:
            return
        word, text = self.queue.pop(0)
        voice = voice_from_label(self.voice.get())
        args = ["--voice", voice, "--speed", self.app.v["speed"].get(), "--sample", text, "-o", str(self.wav)]
        if self.path:
            args = ["--pronunciations", str(self.path)] + args
        out = []
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        left = f" ({len(self.queue)} more after this)" if self.queue else ""

        def finished(code, cancelled):
            self.job = None
            if cancelled:
                return
            if self.on_done:
                self.on_done(code, out)
            if code != 0:
                err = next((l for l in reversed(out) if "error:" in l), "it failed")
                self.status.configure(text=f"{word}: " + err.split("error:", 1)[-1].strip()[:200])
                self.queue = []
                return
            try:
                length = play_wav(self.wav)
            except Exception as e:
                self.status.configure(text=f"Couldn't play it: {e}")
                self.queue = []
                return
            self.status.configure(text=f"Playing {word} ({voice}){left}.")
            if self.queue:   # let this one finish before the next starts
                self.win.after(int((length or 1.5) * 1000) + 400, self.next)
        self.status.configure(text=f"Making {word} in {voice}...{left}")
        try:
            self.job = Job(cli_command() + args, env, out.append, finished)
        except OSError as e:
            self.status.configure(text=f"Couldn't start the command line program: {e}")
            return
        self.poll()

    def poll(self):
        if self.job and self.job.pump():
            self.win.after(100, self.poll)

    def close(self):
        self.stop()
        self.win.destroy()
        self.app.dict_view = None


class App:
    def __init__(self, root, selftest=None):
        self.root = root
        self.job = None
        self.selftest = selftest
        self.last_video = None
        self.sample_wav = Path(tempfile.gettempdir()) / "deck-narrator-gui-sample.wav"
        root.title(f"{TITLE} {narrate.VERSION}")
        self.colors = apply_theme(root, system_prefers_dark())
        try:
            if IS_WINDOWS and icon_path():
                root.iconbitmap(default=str(icon_path()))
            elif asset_path("deck-narrator.png"):
                self.icon_img = tk.PhotoImage(file=str(asset_path("deck-narrator.png")))
                root.iconphoto(True, self.icon_img)
        except tk.TclError:
            pass
        self.v = {
            "deck": tk.StringVar(), "output": tk.StringVar(),
            "voice": tk.StringVar(value=voice_label(narrate.DEFAULT_VOICE)),
            "speed": tk.StringVar(value="1.0"), "device": tk.StringVar(value="auto"),
            "pronunciations": tk.StringVar(), "slides": tk.StringVar(),
            "pad": tk.StringVar(value="0.75"), "empty_duration": tk.StringVar(value="3.0"),
            "build_hold": tk.StringVar(value=str(narrate.BUILD_HOLD)),
            "skip_empty": tk.BooleanVar(), "no_builds": tk.BooleanVar(), "keep_temp": tk.BooleanVar(),
            "allow_desktop": tk.BooleanVar(),
            "sample_text": tk.StringVar(value=narrate.DEFAULT_SAMPLE_TEXT),
            "phonemes_text": tk.StringVar(),
            "say_word": tk.StringVar(), "say_text": tk.StringVar(),
            "check_voices": tk.BooleanVar(value=True),
            "check_updates": tk.BooleanVar(value=True),
            "renderer": tk.StringVar(value="auto"),
            "tab": tk.StringVar(value="0"),
        }
        self.last_voice_check = 0.0
        self.last_update_check = 0.0
        self.load_settings()
        self.build()
        self.fit_to_screen()
        self.check_dependencies()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        if self.v["check_voices"].get() and not selftest:
            root.after(1500, self.check_voices)
        if self.v["check_updates"].get() and not selftest:
            root.after(2500, self.check_updates)

    def fit_to_screen(self):
        """Open at the layout's natural size, but never taller or wider than the screen's
        work area (a 1024x768 screen minus the taskbar): the log pane shrinks instead."""
        self.root.geometry("")            # let the layout ask for its natural size again
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(self.root.winfo_reqwidth(), sw - 40)
        h = min(self.root.winfo_reqheight(), sh - 90)
        self.root.minsize(min(700, w), min(560, h))
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h - 60) // 2)}")

    # ------------------------------------------------------------ layout

    def build(self):
        pad = {"padx": 5, "pady": 3}
        outer = ttk.Frame(self.root, padding=(12, 8, 12, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        if asset_path("deck-narrator.png"):
            try:
                self.logo = tk.PhotoImage(file=str(asset_path("deck-narrator.png"))).subsample(8)
                ttk.Label(head, image=self.logo).pack(side="left", padx=(0, 8))
            except tk.TclError:
                pass
        ttk.Label(head, text=TITLE, style="Title.TLabel").pack(side="left")
        ttk.Label(head, text=f"  {narrate.VERSION}  ·  speaker notes to narrated video", style="Hint.TLabel").pack(
            side="left", pady=(6, 0))
        ttk.Button(head, text="Settings", command=self.open_settings).pack(side="right")
        self.update_btn = ttk.Button(head, style="Accent.TButton", command=self.do_update)   # shown when there's one

        self.banner = ttk.Frame(outer)
        self.banner.grid(row=1, column=0, sticky="ew")
        self.banner.columnconfigure(0, weight=1)
        self.banner_text = ttk.Label(self.banner, style="Warn.TLabel", wraplength=520, justify="left")
        self.banner_text.grid(row=0, column=0, rowspan=2, sticky="w")
        if IS_WINDOWS:
            ttk.Button(self.banner, text="Install LibreOffice", command=self.install_deps).grid(row=0, column=1, padx=3)
        ttk.Button(self.banner, text="Check again", command=self.check_dependencies).grid(row=1, column=1, padx=3, pady=2)

        # One tab per part of the job; the log is a tab too, shown when something runs.
        self.tabs = ttk.Notebook(outer)
        self.tabs.grid(row=2, column=0, sticky="nsew", pady=(4, 0))
        outer.rowconfigure(2, weight=1)

        def tab(text):
            f = ttk.Frame(self.tabs, padding=(10, 8))
            f.columnconfigure(1, weight=1)
            self.tabs.add(f, text=f"  {text}  ")
            return f

        files = tab("Deck")
        ttk.Label(files, text="Deck (.pptx)").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(files, textvariable=self.v["deck"]).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(files, text="Browse...", command=self.pick_deck).grid(row=0, column=2, **pad)
        ttk.Label(files, text="Save video as").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(files, textvariable=self.v["output"]).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(files, text="Browse...", command=self.pick_output).grid(row=1, column=2, **pad)
        ttk.Label(files, text="Leave blank to save next to the deck, with the same name.",
                  style="Hint.TLabel").grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(files, text="Only slides").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(files, textvariable=self.v["slides"], width=14).grid(row=3, column=1, sticky="w", **pad)
        ttk.Label(files, text="e.g. 3-5 or 1,4,6-8; blank = all", style="Hint.TLabel").grid(
            row=4, column=1, sticky="w", padx=6)

        voice = tab("Voice")
        ttk.Label(voice, text="Voice").grid(row=0, column=0, sticky="w", **pad)
        self.voice_box = ttk.Combobox(voice, textvariable=self.v["voice"], state="readonly", width=40,
                                      values=[voice_label(x) for x in narrate.available_voices()])
        self.voice_box.grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(voice, text="Speed").grid(row=0, column=2, sticky="e", **pad)
        ttk.Spinbox(voice, textvariable=self.v["speed"], from_=0.5, to=2.0, increment=0.05,
                    width=6).grid(row=0, column=3, sticky="w", **pad)
        ttk.Label(voice, text="[voice: am_michael] in the notes switches narrator mid-deck.",
                  style="Hint.TLabel").grid(row=1, column=1, columnspan=3, sticky="w", padx=6)
        ttk.Label(voice, text="Try it").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(voice, textvariable=self.v["sample_text"]).grid(row=2, column=1, columnspan=2, sticky="ew", **pad)
        self.sample_btn = ttk.Button(voice, text="Play sample", command=lambda: self.run("sample"))
        self.sample_btn.grid(row=2, column=3, **pad)

        pron = tab("Pronunciation")
        ttk.Label(pron, text="Phonemes for").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(pron, textvariable=self.v["phonemes_text"]).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(pron, text="Show", command=lambda: self.run("phonemes_text")).grid(row=0, column=2, sticky="w", **pad)
        ttk.Label(pron, text="Whole deck").grid(row=1, column=0, sticky="w", **pad)
        ttk.Button(pron, text="Show every slide's phonemes", command=lambda: self.run("phonemes")).grid(
            row=1, column=1, sticky="w", **pad)
        ttk.Label(pron, text="Dictionary").grid(row=2, column=0, sticky="w", **pad)
        self.dict_label = ttk.Label(pron, style="Hint.TLabel")
        self.dict_label.grid(row=2, column=1, sticky="w", **pad)
        dbtn = ttk.Frame(pron)
        dbtn.grid(row=2, column=2, sticky="w")
        ttk.Button(dbtn, text="View and play", command=self.view_dict).pack(side="left", padx=(6, 3))
        ttk.Button(dbtn, text="Edit", command=self.edit_dict).pack(side="left", padx=3)
        ttk.Label(pron, text="Check pronunciation (below) finds words that may be said wrong. Use this on a "
                             "new word saves it here, for every deck. Choose another file in Settings.",
                  style="Hint.TLabel", wraplength=560, justify="left").grid(row=3, column=1, columnspan=2, sticky="w", padx=6)
        ttk.Label(pron, text="Your own voice").grid(row=4, column=0, sticky="w", **pad)
        say = ttk.Frame(pron)
        say.grid(row=4, column=1, sticky="w")
        ttk.Label(say, text="says").pack(side="left", padx=(0, 4))
        ttk.Entry(say, textvariable=self.v["say_word"], width=14).pack(side="left")
        ttk.Label(say, text="as").pack(side="left", padx=4)
        ttk.Entry(say, textvariable=self.v["say_text"], width=14).pack(side="left")
        ttk.Button(pron, text="Save", command=lambda: self.run("say_as")).grid(row=4, column=2, sticky="w", **pad)
        ttk.Label(pron, text="Your own voice reads spelling, not phonemes: type how it sounds, like Ent as Ennt. "
                             "Saved in the dictionary for every deck; the built-in voices keep their phonemes.",
                  style="Hint.TLabel", wraplength=560, justify="left").grid(row=5, column=1, columnspan=2, sticky="w", padx=6)
        self.show_dictionary()

        logtab = ttk.Frame(self.tabs, padding=(4, 4))
        self.tabs.add(logtab, text="  Log  ")
        self.log_tab = logtab
        logtab.columnconfigure(0, weight=1)
        logtab.rowconfigure(0, weight=1)
        c = self.colors
        self.log = ScrolledText(logtab, height=9, width=60, wrap="word",
                                font=("Consolas" if IS_WINDOWS else "monospace", 9),
                                bg=c["field"], fg=c["ink"], insertbackground=c["ink"], relief="flat",
                                selectbackground=c["accent_dim"], selectforeground=c["on_accent"],
                                highlightthickness=1, highlightbackground=c["border"], highlightcolor=c["accent"])
        try:   # the classic scrollbar: colors apply on Linux; Windows draws its own
            self.log.vbar.configure(bg=c["panel"], troughcolor=c["field"], activebackground=c["accent_dim"],
                                    highlightthickness=0, bd=0)
        except tk.TclError:
            pass
        self.log.grid(row=0, column=0, sticky="nsew")
        self.log.configure(state="disabled")
        try:
            self.tabs.select(int(self.v["tab"].get()))
        except (tk.TclError, ValueError):
            pass
        self.settings_win = None

        actions = ttk.Frame(outer)
        actions.grid(row=3, column=0, sticky="ew", pady=(8, 4))
        self.make_btn = ttk.Button(actions, text="Make video", style="Accent.TButton", command=lambda: self.run("video"))
        self.make_btn.pack(side="left", padx=3)
        ttk.Button(actions, text="Check builds", command=lambda: self.run("builds")).pack(side="left", padx=3)
        ttk.Button(actions, text="Check pronunciation", command=lambda: self.run("check")).pack(side="left", padx=3)
        self.cancel_btn = ttk.Button(actions, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=3)
        self.folder_btn = ttk.Button(actions, text="Open folder", command=self.open_folder, state="disabled")
        self.folder_btn.pack(side="right", padx=3)
        self.open_btn = ttk.Button(actions, text="Play video", command=self.open_video, state="disabled")
        self.open_btn.pack(side="right", padx=3)

        self.progress = ttk.Progressbar(outer, mode="determinate", maximum=100)
        self.progress.grid(row=4, column=0, sticky="ew")
        self.status = ttk.Label(outer, text="Ready.")
        self.status.grid(row=5, column=0, sticky="w", pady=(2, 0))

    # ------------------------------------------------------------ settings window

    def open_settings(self):
        """The things that rarely change, in their own window. Its controls share the main
        window's variables, so a change takes effect at once and is saved on Close."""
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        pad = {"padx": 5, "pady": 3}
        c = self.colors
        w = self.settings_win = tk.Toplevel(self.root)
        w.title(f"{TITLE}: settings")
        w.configure(bg=c["bg"])
        w.transient(self.root)
        outer = ttk.Frame(w, padding=(12, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        def section(row, text):
            f = ttk.LabelFrame(outer, text=text, padding=(8, 4, 8, 6))
            f.grid(row=row, column=0, sticky="ew", pady=(0, 8))
            return f

        video = section(0, "Video")
        for r, (key, label, hi) in enumerate([("pad", "Pause around narration (s)", 5),
                                              ("empty_duration", "Slide with no notes (s)", 30),
                                              ("build_hold", "Silent build step (s)", 10)]):
            ttk.Label(video, text=label).grid(row=r, column=0, sticky="w", **pad)
            ttk.Spinbox(video, textvariable=self.v[key], from_=0, to=hi, increment=0.25, width=6).grid(
                row=r, column=1, sticky="w", **pad)
        checks = ttk.Frame(video)
        checks.grid(row=0, column=2, rowspan=3, sticky="nw", padx=(24, 0))
        for i, (key, label) in enumerate([("skip_empty", "Skip slides with no notes"),
                                          ("no_builds", "Ignore animations"),
                                          ("keep_temp", "Keep temp files"),
                                          ("allow_desktop", "Allow saving to a Desktop folder")]):
            ttk.Checkbutton(checks, text=label, variable=self.v[key]).grid(row=i, column=0, sticky="w", pady=1)

        pron = section(1, "Pronunciation dictionary")
        pron.columnconfigure(0, weight=1)
        ttk.Entry(pron, textvariable=self.v["pronunciations"], width=60).grid(row=0, column=0, sticky="ew", **pad)
        btns = ttk.Frame(pron)
        btns.grid(row=1, column=0, sticky="w")
        ttk.Button(btns, text="Import...", command=self.pick_dict).pack(side="left", padx=3)
        ttk.Button(btns, text="New...", command=self.new_dict).pack(side="left", padx=3)
        ttk.Button(btns, text="Edit", command=self.edit_dict).pack(side="left", padx=3)
        ttk.Button(btns, text="Use my own", command=lambda: self.v["pronunciations"].set("")).pack(side="left", padx=3)
        ttk.Label(pron, text=f"Blank = your own dictionary, {narrate.default_dictionary()}, which Use this in "
                             "Check pronunciation fills in. One word=sounds-like per line.",
                  style="Hint.TLabel", wraplength=560, justify="left").grid(row=2, column=0, sticky="w", padx=6)

        engine = section(2, "Engine")
        ttk.Label(engine, text="Draw slides with").grid(row=0, column=0, sticky="w", **pad)
        ttk.Combobox(engine, textvariable=self.v["renderer"], state="readonly", width=12,
                     values=["auto", "powerpoint", "keynote", "libreoffice"]).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(engine, text="auto = Keynote on a Mac, PowerPoint on Windows if installed",
                  style="Hint.TLabel").grid(row=0, column=2, sticky="w", **pad)
        ttk.Label(engine, text="Run voice on").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(engine, textvariable=self.v["device"], state="readonly", width=12,
                     values=["auto", "cuda", "mps", "cpu"]).grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(engine, text="auto = the fastest there is. Your own voice uses an NVIDIA GPU or\nApple Silicon; "
                               "the built-in voices are quick on the processor", style="Hint.TLabel",
                  justify="left").grid(row=1, column=2, sticky="w", **pad)

        own = section(3, "Your own voice")
        own.columnconfigure(1, weight=1)
        self.own_status = ttk.Label(own, wraplength=420, justify="left")
        self.own_status.grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        self.own_setup_btn = ttk.Button(own, command=self.setup_own_voice)
        self.own_setup_btn.grid(row=0, column=2, sticky="e", **pad)
        ttk.Button(own, text="Add a voice...", command=self.add_own_voice).grid(row=1, column=0, sticky="w", **pad)
        self.own_pick = ttk.Combobox(own, state="readonly", width=18)
        self.own_pick.grid(row=1, column=1, sticky="e", **pad)
        ttk.Button(own, text="Remove", command=self.remove_own_voice).grid(row=1, column=2, sticky="e", **pad)
        self.own_drop_btn = ttk.Button(own, text="Remove Chatterbox...", command=self.remove_own_voice_support)
        self.own_drop_btn.grid(row=3, column=2, sticky="e", **pad)
        ttk.Label(own, text="Narrate in a real person's voice, using Chatterbox. A voice is a clear 10-30 second "
                            "recording of them talking, or a voice pack (.zip). It runs best on an NVIDIA GPU or "
                            "Apple Silicon; on a plain processor it's slow. Only use voices you have permission to use.",
                  style="Hint.TLabel", wraplength=560, justify="left").grid(row=2, column=0, columnspan=3, sticky="w", padx=6)
        self.show_own_voice()

        upd = section(4, "Updates")
        ttk.Checkbutton(upd, text="Check for new voices at startup", variable=self.v["check_voices"]).grid(
            row=0, column=0, sticky="w", **pad)
        ttk.Button(upd, text="Check now", command=lambda: self.check_voices(force=True)).grid(row=0, column=1, **pad)
        ttk.Checkbutton(upd, text="Check for Deck Narrator updates at startup", variable=self.v["check_updates"]).grid(
            row=1, column=0, sticky="w", **pad)
        ttk.Button(upd, text="Check now", command=lambda: self.check_updates(force=True)).grid(row=1, column=1, **pad)

        bottom = ttk.Frame(outer)
        bottom.grid(row=5, column=0, sticky="ew")
        ttk.Button(bottom, text="Buy me a coffee", command=self.open_tip_jar).pack(side="left")
        ttk.Label(bottom, text="Deck Narrator is free. If it saves you time, a tip keeps it going.",
                  style="Hint.TLabel").pack(side="left", padx=8)
        ttk.Button(bottom, text="Close", style="Accent.TButton", command=self.close_settings).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close_settings)
        self.root.update_idletasks()
        w.geometry(f"+{self.root.winfo_rootx() + 40}+{max(0, self.root.winfo_rooty() - 10)}")

    def show_own_voice(self):
        """Settings' "Your own voice": whether Chatterbox is set up, and the voices there are."""
        if not (self.settings_win and self.settings_win.winfo_exists()):
            return
        ready = narrate.own_voice_ready()
        voices = sorted(narrate.own_voices())
        where = narrate.own_voice_where() if ready else ""
        if not ready:
            state = "Not set up yet. Setting up downloads 4 to 6 GB, once."
        elif where == "processor":
            state = "Set up. It runs on the processor (no NVIDIA graphics card found), so it's slow."
        elif where:
            state = f"Set up. It runs on the {where}."
        else:
            state = "Set up."
        self.own_status.configure(text=state + (f" Your voices: {', '.join(voices)}." if voices else
                                                " No voices of your own yet."))
        self.own_setup_btn.configure(text="Repair" if ready else "Set up")
        self.own_drop_btn.configure(state="normal" if narrate.own_voice_home().exists() else "disabled")
        self.own_pick.configure(values=voices)
        if self.own_pick.get() not in voices:
            self.own_pick.set(voices[0] if voices else "")

    def refresh_voices(self):
        self.voice_box.configure(values=[voice_label(x) for x in narrate.available_voices()])
        self.show_own_voice()

    def setup_own_voice(self):
        if not messagebox.askokcancel(TITLE, "Set up your own voice?\n\nThis downloads Chatterbox, its model and "
                                             "torch: 4 to 6 GB, once, into your user folder. It can take a while; "
                                             "the Log tab shows how it's going."):
            return
        self.run("install_own_voice")

    def add_own_voice(self):
        p = filedialog.askopenfilename(
            title="Choose a recording or a voice pack", initialdir=self.last_dir,
            filetypes=[("Recording or voice pack", "*.wav *.flac *.mp3 *.zip"), ("All files", "*.*")])
        if not p:
            return
        self.last_dir = str(Path(p).parent)
        guess = re.sub(r"[^a-z0-9_-]+", "-", Path(p).stem.lower()).strip("-_")
        guess = re.sub(r"-voice.*$", "", guess)[:32] or "my-voice"
        from tkinter import simpledialog
        name = simpledialog.askstring(TITLE, "Name this voice (lowercase, like mike or jane-doe):",
                                      initialvalue=guess, parent=self.settings_win or self.root)
        if name:
            self.pending_own = {"own_voice_name": name, "own_voice_file": p}
            self.run("add_voice")

    def remove_own_voice(self):
        name = self.own_pick.get()
        if name and messagebox.askyesno(TITLE, f"Delete your voice {name!r}? Its files are removed from this computer."):
            self.pending_own = {"own_voice_name": name}
            self.run("remove_voice")

    def remove_own_voice_support(self):
        if messagebox.askyesno(TITLE, "Remove Chatterbox?\n\nThis deletes its download (4 to 6 GB) from this "
                                      "computer. Your voices are kept, and Set up brings it all back."):
            self.run("remove_own_voice_support")

    def open_tip_jar(self):
        import webbrowser
        webbrowser.open(TIP_JAR)

    def close_settings(self):
        self.save_settings()
        self.show_dictionary()
        if self.settings_win:
            self.settings_win.destroy()
        self.settings_win = None

    def dictionary_in_use(self):
        """The file a run reads: the one chosen in Settings, else the personal one if it exists."""
        chosen = self.v["pronunciations"].get().strip()
        if chosen:
            return Path(chosen)
        d = narrate.default_dictionary()
        return d if d.is_file() else None

    def show_dictionary(self):
        d = self.dictionary_in_use()
        if not d:
            text = "none yet (Use this in Check pronunciation starts one)"
        else:
            try:
                text = f"{d.name}, {len(narrate.load_pronunciations(d))} word(s)"
            except (narrate.Fail, OSError, UnicodeDecodeError) as e:
                text = f"{d.name}: can't be read ({str(e)[:80]})"
        self.dict_label.configure(text=text)

    # ------------------------------------------------------------ settings

    SAVED = ("voice", "speed", "device", "pronunciations", "pad", "empty_duration", "build_hold",
             "skip_empty", "no_builds", "keep_temp", "allow_desktop", "sample_text", "check_voices", "renderer", "check_updates")

    def load_settings(self):
        self.last_dir = str(Path.home())
        self.load_saved()
        if not self.v["pronunciations"].get().strip() and narrate.default_dictionary().is_file():
            self.v["pronunciations"].set(str(narrate.default_dictionary()))   # your dictionary, once it exists

    def load_saved(self):
        try:
            data = json.loads(config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for k in self.SAVED:
            if k in data:
                try:
                    self.v[k].set(data[k])
                except tk.TclError:
                    pass
        self.last_dir = data.get("last_dir", self.last_dir)
        if self.v["sample_text"].get() == "Hello! This is how I sound narrating your slides.":   # 1.1/1.2 default
            self.v["sample_text"].set(narrate.DEFAULT_SAMPLE_TEXT)
        tab = int(data.get("tab", 0) or 0)
        self.v["tab"].set(str(tab if tab <= 2 else 0))     # 1.2.1 had an Options tab at 3
        self.last_voice_check = float(data.get("last_voice_check", 0) or 0)
        self.last_update_check = float(data.get("last_update_check", 0) or 0)

    def save_settings(self):
        data = {k: self.v[k].get() for k in self.SAVED}
        try:
            data["tab"] = min(self.tabs.index("current"), 2)   # reopen on the last form tab, not the log
        except (tk.TclError, AttributeError):
            pass
        data["last_dir"] = self.last_dir
        data["last_voice_check"] = self.last_voice_check
        data["last_update_check"] = self.last_update_check
        try:
            config_path().parent.mkdir(parents=True, exist_ok=True)
            config_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------ pickers

    def pick_deck(self):
        p = filedialog.askopenfilename(title="Choose a PowerPoint deck", initialdir=self.last_dir,
                                       filetypes=[("PowerPoint", "*.pptx"), ("All files", "*.*")])
        if p:
            self.v["deck"].set(p)
            self.last_dir = str(Path(p).parent)

    def pick_output(self):
        deck = self.v["deck"].get()
        p = filedialog.asksaveasfilename(
            title="Save video as", defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")],
            initialdir=str(Path(deck).parent) if deck else self.last_dir,
            initialfile=(Path(deck).stem + ".mp4") if deck else "narrated.mp4")
        if p:
            self.v["output"].set(p)

    def pick_dict(self):
        p = filedialog.askopenfilename(title="Import a pronunciation dictionary", initialdir=self.last_dir,
                                       filetypes=[("Text", "*.txt"), ("All files", "*.*")])
        if p:
            try:
                narrate.load_pronunciations(p)
            except narrate.Fail as e:
                messagebox.showerror(TITLE, f"That file isn't a valid dictionary:\n\n{e}")
                return
            except (OSError, UnicodeDecodeError) as e:
                messagebox.showerror(TITLE, f"Couldn't read that file:\n\n{e}")
                return
            self.v["pronunciations"].set(p)

    def new_dict(self):
        p = filedialog.asksaveasfilename(title="New pronunciation dictionary", defaultextension=".txt",
                                         initialdir=self.last_dir, initialfile="pronunciations.txt",
                                         filetypes=[("Text", "*.txt")])
        if not p:
            return
        if not Path(p).exists():
            Path(p).write_text(narrate.DICT_TEMPLATE, encoding="utf-8")
        self.v["pronunciations"].set(p)
        self.edit_dict()

    def view_dict(self):
        if getattr(self, "dict_view", None) and self.dict_view.win.winfo_exists():
            self.dict_view.voice.set(self.v["voice"].get())
            self.dict_view.load()
            self.dict_view.win.lift()
            return
        self.dict_view = DictionaryView(self)

    def edit_dict(self):
        p = self.v["pronunciations"].get().strip()
        if not p:                                   # your own dictionary: start it from the template
            d = narrate.default_dictionary()
            if not d.is_file():
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_text(narrate.DICT_TEMPLATE, encoding="utf-8")
            p = str(d)
            self.v["pronunciations"].set(p)
            self.show_dictionary()
        if not Path(p).is_file():
            messagebox.showinfo(TITLE, f"{p} doesn't exist. Choose another dictionary in Settings.")
            return
        if IS_WINDOWS:
            subprocess.Popen(["notepad.exe", p])
        else:
            open_path(p)

    # ------------------------------------------------------------ running

    def install_deps(self):
        """Run install-dependencies.cmd in a visible console, so its progress can be seen.
        The installer's finish page runs the same script."""
        script = asset_path("install-dependencies.cmd")
        if not script:
            messagebox.showerror(TITLE, "install-dependencies.cmd is missing from this install.")
            return
        subprocess.Popen(["cmd", "/c", "start", "Deck Narrator setup", str(script)])

    VOICE_CHECK_EVERY = 24 * 3600

    def check_voices(self, force=False):
        """Ask the CLI for new or updated voices, in the background, at most once a day
        unless forced. Offline or failing, it says so in the status line and nothing else."""
        import time
        if getattr(self, "voice_check_running", False):
            return
        if not force and time.time() - self.last_voice_check < self.VOICE_CHECK_EVERY:
            return
        self.voice_check_running = True
        self.status.configure(text="Checking for new voices...")
        flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        result = {}

        def work():
            try:
                r = subprocess.run(cli_command() + ["--update-voices"], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   creationflags=flags, timeout=900)
                result["line"] = next((l for l in r.stdout.splitlines() if l.startswith("voices:")), "")
                result["code"] = r.returncode
            except Exception as e:
                result["line"], result["code"] = f"voices: error {type(e).__name__}", 1

        t = threading.Thread(target=work, daemon=True)
        t.start()

        def wait():
            if t.is_alive():
                self.root.after(500, wait)
                return
            self.voice_check_running = False
            line = result.get("line", "")
            if result.get("code") == 0 and line != "voices: offline":
                self.last_voice_check = time.time()
                self.save_settings()
            self.voice_box.configure(values=[voice_label(x) for x in narrate.available_voices()])
            msg = {"voices: offline": "Couldn't check for new voices (offline). The installed voices work as usual.",
                   "voices: not bundled": "Voices download on demand in this install, so they're always current.",
                   "voices: 0 new; 0 updated": "Voices are up to date."}.get(line)
            if not msg:
                msg = (f"Voice update: {line[len('voices: '):]}" if result.get("code") == 0 and line
                       else "The voice check failed; the installed voices work as usual.")
            if not self.job:
                self.status.configure(text=msg)

        wait()

    UPDATE_CHECK_EVERY = 24 * 3600

    def check_updates(self, force=False):
        """Ask GitHub for the latest release, in the background, at most once a day unless
        forced. A newer one shows an "Update to x.y.z" button in the header."""
        import time
        if getattr(self, "update_check_running", False):
            return
        if not force and time.time() - self.last_update_check < self.UPDATE_CHECK_EVERY:
            return
        self.update_check_running = True
        result = {}

        def work():
            import urllib.request
            try:
                req = urllib.request.Request(RELEASES_API, headers={
                    "User-Agent": f"deck-narrator/{narrate.VERSION}", "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    result["update"] = update_from_release(json.loads(r.read().decode("utf-8")), narrate.VERSION)
                result["ok"] = True
            except Exception as e:
                result["error"] = f"{type(e).__name__}: {e}"

        t = threading.Thread(target=work, daemon=True)
        t.start()

        def wait():
            if t.is_alive():
                self.root.after(500, wait)
                return
            self.update_check_running = False
            if result.get("ok"):
                self.last_update_check = time.time()
                self.save_settings()
            self.update = result.get("update")
            if self.update:
                self.update_btn.configure(text=f"Update to {self.update['version']}")
                self.update_btn.pack(side="right")
                if not self.job:
                    self.status.configure(text=f"Deck Narrator {self.update['version']} is available.")
            elif force and not self.job:
                self.status.configure(text="Deck Narrator is up to date." if result.get("ok") else
                                      "Couldn't check for updates (offline?).")

        wait()

    def do_update(self):
        """Download the newer MSI, check it against the SHA-256 GitHub lists for it, then
        quit and let it replace this install; Deck Narrator opens again when it's done.
        Copies not installed by the MSI (zip, source) get the download page instead."""
        u = getattr(self, "update", None)
        if not u:
            return
        if not installed_by_msi() or not u.get("sha256"):
            import webbrowser
            webbrowser.open(RELEASES_PAGE)
            return
        if self.job:
            messagebox.showinfo(TITLE, "Wait for the current job to finish (or cancel it) first.")
            return
        size = f" (about {u['size'] // 1_000_000} MB)" if u.get("size") else ""
        if not messagebox.askyesno(TITLE, f"Download and install Deck Narrator {u['version']}{size}?\n\n"
                                          "Deck Narrator closes while it installs, and opens again afterwards."):
            return
        msi = Path(tempfile.gettempdir()) / f"deck-narrator-{u['version']}-x64.msi"
        state = {"got": 0}
        self.update_btn.configure(state="disabled")

        def work():
            import hashlib
            import urllib.request
            try:
                h = hashlib.sha256()
                part = msi.with_name(msi.name + ".part")
                req = urllib.request.Request(u["url"], headers={"User-Agent": f"deck-narrator/{narrate.VERSION}"})
                with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
                    for block in iter(lambda: r.read(1 << 20), b""):
                        f.write(block)
                        h.update(block)
                        state["got"] += len(block)
                if h.hexdigest() != u["sha256"]:
                    part.unlink()
                    raise ValueError("the download doesn't match the checksum GitHub lists for it")
                os.replace(part, msi)
                state["done"] = True
            except Exception as e:
                state["error"] = str(e)

        t = threading.Thread(target=work, daemon=True)
        t.start()

        def wait():
            if t.is_alive():
                total = u.get("size") or 0
                pct = f" {100 * state['got'] // total}%" if total else ""
                self.status.configure(text=f"Downloading Deck Narrator {u['version']}...{pct}")
                self.root.after(500, wait)
                return
            if not state.get("done"):
                self.update_btn.configure(state="normal")
                self.status.configure(text=f"The update didn't download: {state.get('error')}")
                return
            gui = Path(sys.executable)
            script = msi.with_suffix(".cmd")
            script.write_text(
                "@echo off\r\n"
                f'msiexec /i "{msi}" /passive /norestart\r\n'
                f'if %errorlevel%==0 start "" "{gui}"\r\n'
                f'if %errorlevel%==3010 start "" "{gui}"\r\n', encoding="utf-8")
            subprocess.Popen(["cmd", "/c", str(script)], creationflags=subprocess.CREATE_NO_WINDOW)
            self.save_settings()
            self.root.destroy()

        wait()

    def check_dependencies(self):
        if IS_WINDOWS:
            refresh_path()      # pick up what was just installed, without a restart
        missing = []
        try:
            narrate.find_ffmpeg()
        except narrate.Fail:
            missing.append("ffmpeg")
        if not (narrate.powerpoint_installed() or narrate.keynote_installed()):
            try:
                narrate.find_soffice()
            except narrate.Fail:
                missing.append("LibreOffice")
        if not missing:
            self.banner.grid_remove()
            return
        if IS_WINDOWS:
            how = ("Deck Narrator draws slides with PowerPoint or LibreOffice, and this PC has neither. "
                   "Install LibreOffice installs a minimal copy that leaves Office's file types alone."
                   if missing == ["LibreOffice"] else
                   f"Missing: {' and '.join(missing)}. Reinstall Deck Narrator, or set DECK_NARRATOR_FFMPEG.")
        elif IS_MAC:
            how = ("Deck Narrator draws slides with Keynote, which isn't on this Mac. Get it free from the "
                   "App Store, then click Check again."
                   if missing == ["LibreOffice"] else
                   f"Missing: {' and '.join(missing)}. Download Deck Narrator again and copy it to Applications.")
        else:
            how = (f"Missing: {' and '.join(missing)} (LibreOffice draws the slides, ffmpeg makes the MP4). "
                   "Install them:  sudo apt install libreoffice-impress ffmpeg")
        self.banner_text.configure(text=how)
        self.banner.grid()

    def form(self):
        f = {k: (v.get() if not isinstance(v, tk.BooleanVar) else bool(v.get())) for k, v in self.v.items()}
        f["voice"] = voice_from_label(f["voice"])
        f["sample_out"] = str(self.sample_wav)
        f.update(getattr(self, "pending_own", None) or {})
        for k in ("deck", "output", "pronunciations"):
            f[k] = f[k].strip()
        return f

    def run(self, mode):
        if self.job:
            return
        try:
            args = build_args(self.form(), mode)
        except ValueError as e:
            messagebox.showwarning(TITLE, str(e))
            return
        self.save_settings()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        if self.v["allow_desktop"].get():
            env["DECK_NARRATOR_ALLOW_DESKTOP"] = "1"
        argv = cli_command() + args
        self.mode = mode
        self.out_lines = []
        self.clear_log()
        if mode not in ("sample", "add_voice", "remove_voice", "remove_own_voice_support", "say_as"):
            self.tabs.select(self.log_tab)
        self.append("> deck-narrator " + " ".join(shlex.quote(a) for a in args))
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status.configure(text={"video": "Making the video...", "sample": "Synthesizing the sample...",
                                    "install_own_voice": "Setting up your own voice (a large download)...",
                                    "add_voice": "Adding the voice...", "remove_voice": "Removing the voice...",
                                    "remove_own_voice_support": "Removing Chatterbox...",
                                    "say_as": "Saving it in your dictionary...",
                                    "builds": "Reading the deck's animations...", "check": "Checking pronunciation..."}.get(mode, "Working..."))
        self.cancel_btn.configure(state="normal")
        self.make_btn.configure(state="disabled")
        self.sample_btn.configure(state="disabled")
        try:
            self.job = Job(argv, env, self.on_line, self.on_done)
        except OSError as e:
            self.on_done(-1, False)
            self.append(f"Couldn't start {argv[0]}: {e}")
            return
        self.poll()

    def poll(self):
        if self.job and self.job.pump():
            self.root.after(100, self.poll)

    def on_line(self, line):
        self.out_lines.append(line)
        if line.startswith('{"issues"'):        # --check-pronunciation --json: shown in its own window
            return
        self.append(line)
        m = re.match(r"\[(\d+)/(\d+)\] slide", line) or re.match(r"Rendering build pass (\d+)/(\d+)", line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            phase = 0 if line.startswith("Rendering") else 1     # slides render first, then the voice
            self.progress.stop()
            self.progress.configure(mode="determinate", value=(phase * 50) + 50 * done / total)
            self.status.configure(text=line)
        elif line.startswith(("Loading Kokoro", "Measuring loudness", "Encoding", "Starting Chatterbox",
                              "Chatterbox is running", "Making a Python", "Installing Chatterbox",
                              "Downloading the", "Your voice: ", "Updating your own voice")):
            self.status.configure(text=line)

    def on_done(self, code, cancelled):
        self.job = None
        self.progress.stop()
        self.progress.configure(mode="determinate", value=100 if code == 0 else 0)
        self.cancel_btn.configure(state="disabled")
        self.make_btn.configure(state="normal")
        self.sample_btn.configure(state="normal")
        self.pending_own = None
        if self.mode in ("install_own_voice", "add_voice", "remove_voice", "remove_own_voice_support"):
            self.refresh_voices()
        if self.mode == "say_as" and code == 0 and not cancelled:
            if not self.v["pronunciations"].get().strip():
                self.v["pronunciations"].set(str(narrate.default_dictionary()))   # the dictionary in use, shown in Settings
            self.show_dictionary()
        if cancelled:
            self.status.configure(text="Cancelled.")
        elif code != 0:
            err = next((l for l in reversed(self.out_lines) if "error:" in l), "it failed; see the log")
            self.status.configure(text=err.split("error:", 1)[-1].strip()[:200])
        elif self.mode == "video":
            vids = [l for l in self.out_lines if l.lower().endswith(".mp4") and Path(l).is_file()]
            self.last_video = Path(vids[-1]) if vids else None
            self.status.configure(text=f"Done: {self.last_video}" if self.last_video else "Done.")
            state = "normal" if self.last_video else "disabled"
            self.open_btn.configure(state=state)
            self.folder_btn.configure(state=state)
        elif self.mode == "check":
            data = next((l for l in self.out_lines if l.startswith('{"issues"')), None)
            issues = json.loads(data)["issues"] if data else []
            self.status.configure(text=f"{len(issues)} word(s) to check." if issues else
                                  "No likely pronunciation problems found.")
            self.append(f"{len(issues)} word(s) to check, in the Check pronunciation window.")
            if getattr(self, "review", None):
                self.review.close()
            self.review = PronunciationReview(self, issues, self.v["deck"].get())
        elif self.mode == "install_own_voice":
            self.status.configure(text="Your own voice is set up. Add a voice in Settings.")
        elif self.mode == "add_voice":
            name = next((l.split(":", 1)[1].strip() for l in self.out_lines if l.startswith("voice: ")), "")
            if name:
                self.v["voice"].set(voice_label(name))
            self.status.configure(text=f"Voice {name} added and chosen." if name else "Done.")
            if name and narrate.own_voice_ready():      # make its sample now; it's saved, so Play sample is instant later
                self.root.after(200, lambda: self.job is None and self.run("sample"))
        elif self.mode == "say_as":
            self.status.configure(text=f"Saved: your own voice says {self.v['say_word'].get().strip()} as "
                                       f"{self.v['say_text'].get().strip()}, in every deck.")
        elif self.mode == "sample":
            self.status.configure(text="Playing the sample.")
            try:
                play_wav(self.sample_wav)
            except Exception as e:
                self.status.configure(text=f"Sample made but couldn't play it: {e}")
        else:
            self.status.configure(text="Done.")
        if self.selftest:
            self.selftest(code)

    def cancel(self):
        if self.job:
            self.job.cancel()

    def open_video(self):
        if self.last_video and self.last_video.exists():
            open_path(self.last_video)

    def open_folder(self):
        if self.last_video:
            if IS_WINDOWS:
                subprocess.Popen(["explorer", "/select,", str(self.last_video)])
            else:
                open_path(self.last_video.parent)

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def append(self, line):
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def quit(self):
        if self.job:
            if not messagebox.askyesno(TITLE, "A job is still running. Stop it and quit?"):
                return
            self.job.cancel()
        self.save_settings()
        self.root.destroy()


def main(argv=None):
    """GUI entry point. Test-only: --selftest MODE DECK RESULT_FILE [LINGER_SECONDS]
    opens the window, presses the button for MODE (video, builds, check, phonemes, sample, or
    dictionary: View and play, then Play on the first word)
    on DECK, writes the exit code and log to RESULT_FILE, keeps the window up for
    LINGER_SECONDS (for a screenshot) and exits with 0 on success."""
    argv = sys.argv[1:] if argv is None else argv
    root = tk.Tk()
    exit_code = [0]
    if argv[:1] == ["--selftest"]:
        mode, deck, result = argv[1], argv[2], Path(argv[3])
        linger = float(argv[4]) if len(argv) > 4 else 0

        def finished(code):
            video = f"video {app.last_video}\n" if app.last_video else ""
            result.write_text(f"exit {code}\n{video}" + "\n".join(app.out_lines) + "\n", encoding="utf-8")
            exit_code[0] = 0 if code == 0 else 1
            root.after(int(linger * 1000), root.destroy)

        app = App(root, selftest=finished)
        app.v["deck"].set(deck)
        if mode == "dictionary":       # open the dictionary window and play its first word
            def play_first():
                app.out_lines = []
                app.view_dict()
                view = app.dict_view
                view.on_done = lambda code, out: (app.out_lines.extend(out), finished(code))
                first = view.tree.get_children()[:1]
                view.tree.selection_set(first)
                view.play_selected()
            root.after(500, play_first)
        else:
            root.after(500, lambda: app.run(mode))
    else:
        app = App(root)
        if argv:
            app.v["deck"].set(argv[0])     # "Open with" / drag onto the exe
    root.mainloop()
    return exit_code[0]


if __name__ == "__main__":
    sys.exit(main())
