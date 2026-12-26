"""Packs one game's reports and raw crash files, plus a view-only copy of Bug-Eyed, into a zip for its developers.

Only that game goes in: no settings, keys, sign-ins, other games, AI prompts or unrelated Windows events.
The player's Windows user name is taken out of Bug-Eyed's own text. Raw crash files are never altered.
"""
import json
import os
import re
import shutil
import tempfile
import time
import zipfile

from . import gui_data, history, minidump
from .util import PROFILES, SESSIONS, USERPROFILE, load_json, safe_name

KEEP = {"summary.json", "crashes.json", "crash_history.json", "metrics.csv", "network.csv", "session.log", "REPORT.md",
        "bug_report_draft.md", "tim_notes.json", "my_notes.json"}
MAX_FILE = 100 * 2**20  # a full memory dump can be many GB and holds far more than a developer needs

README = """{game} - crash report from a player
{line}

TO JUST GET THE CRASH FILES: nothing needs to be run.
  They are unchanged originals, in  Report\\Crash files  ({n} crash folders).
  The written bug report is in      Report\\Bug report.txt

TO SEE EVERYTHING IN BUG-EYED: unzip the whole folder first, then open Bug-Eyed.exe.
  Bug-Eyed is the player's own crash-watching program. This copy only shows this report: it does not
  watch games, change anything, or go online. It is not code-signed, so Windows may say "unknown
  publisher" (More info > Run anyway).

Made {when}.
"""


def scrub(text, prose=False):
    user = re.escape(os.path.basename(USERPROFILE.rstrip("\\/")))
    text = re.sub(r"(?i)(\bUsers(?:\\+|/))" + user + r"(?=[\\/\"'\s`]|$)", r"\1player", text)
    if prose and len(user) > 2:  # an explanation or note may use the player's name
        text = re.sub(r"\b%s\b" % user, "the player", text, flags=re.I)
    return text


def _copy_text(src, dst, name):
    with open(src, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if name == "session.log":  # Windows events from other programs are nobody else's business
        text = "".join(l for l in text.splitlines(True) if "[EVENTLOG]" not in l or "(relevant)" in l)
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write(scrub(text, name.endswith(".md") or name.endswith("_notes.json")))


def crash_paths(game):
    """Every crash folder/dump of this game still on the PC, oldest first."""
    cache = load_json(os.path.join(PROFILES, safe_name(game) + "_crash_cache.json"), {})
    seen = [p for p in cache if os.path.exists(p)]
    for d in load_json(os.path.join(PROFILES, safe_name(game) + ".json"), {}).get("crash_dirs", []):
        seen += [e["folder"] for e in history.scan(game, [d]) if os.path.exists(e["folder"])]
    return sorted({os.path.normcase(p): p for p in seen}.values(), key=os.path.getmtime)


def build(game, out_dir, program_dir, say=lambda m: None):
    """Make the zip; returns its path."""
    name = gui_data.profile_names().get(game, game)
    title = safe_name(name)[:60] + " - crash report"
    sessions = [s for s in gui_data.list_sessions(game) if s.get("kind") not in ("live", "unknown")]
    tmp = tempfile.mkdtemp(prefix="bugeyed_pkg_")
    try:
        top = os.path.join(tmp, title)
        rep = os.path.join(top, "Report")
        say("Copying the reports...")
        for s in sessions:
            src, dst = os.path.join(SESSIONS, game, s["id"]), os.path.join(rep, "Reports", game, s["id"])
            os.makedirs(dst)
            for f in KEEP & set(os.listdir(src)):
                _copy_text(os.path.join(src, f), os.path.join(dst, f), f)
        say("Copying the crash files...")
        every = []
        for p in crash_paths(game):
            base = os.path.basename(p)
            dst = os.path.join(rep, "Crash files", base)
            skipped = []

            def skip(d, names):
                big = [n for n in names if os.path.isfile(os.path.join(d, n)) and os.path.getsize(os.path.join(d, n)) > MAX_FILE]
                skipped.extend(big)
                return big
            if os.path.isdir(p):
                c = minidump.analyze_crash_folder(p)
                shutil.copytree(p, dst, ignore=skip)
            else:
                if skip(os.path.dirname(p), [base]):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(p, dst)
                m = minidump.parse_minidump(p)
                c = {"folder": p, "files": [base], "minidump": {k: v for k, v in m.items() if k != "modules"}}
            c.pop("log_tail", None)
            c.update(one_line=minidump.one_line(c), copy=base, left_out=skipped,
                     when=time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p))))
            every.append(c)
        if not sessions and not every:
            raise ValueError("There is nothing recorded for this game yet.")
        os.makedirs(os.path.join(rep, "Settings", "games"))
        with open(os.path.join(rep, "Settings", "games", safe_name(name) + ".json"), "w", encoding="utf-8") as f:
            json.dump({"game": name}, f)
        with open(os.path.join(rep, "viewer.json"), "w", encoding="utf-8") as f:
            f.write(scrub(json.dumps({"game": game, "name": name, "made": time.strftime("%Y-%m-%d %H:%M"), "crashes": every}, indent=1, default=str)))
        crashed = next((s for s in sessions if s["kind"] in ("crash", "maybe")), sessions[0] if sessions else None)
        draft = crashed and os.path.join(SESSIONS, game, crashed["id"], "bug_report_draft.md")
        if draft and os.path.exists(draft):
            _copy_text(draft, os.path.join(rep, "Bug report.txt"), "bug.md")
        with open(os.path.join(top, "START HERE.txt"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(README.format(game=name, line="=" * (len(name) + 29), n=len(every), when=time.strftime("%Y-%m-%d")))
        say("Adding the view-only Bug-Eyed...")
        shutil.copy2(os.path.join(program_dir, "Bug-Eyed.exe"), top)
        shutil.copytree(os.path.join(program_dir, "_internal"), os.path.join(top, "_internal"))
        say("Zipping...")
        os.makedirs(out_dir, exist_ok=True)
        out, n = os.path.join(out_dir, title + ".zip"), 2
        while os.path.exists(out):
            out, n = os.path.join(out_dir, "%s (%d).zip" % (title, n)), n + 1
        part = out + ".part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
                for d, _, files in os.walk(tmp):
                    for f in sorted(files):
                        p = os.path.join(d, f)
                        z.write(p, os.path.relpath(p, tmp))
            os.replace(part, out)
        finally:
            if os.path.exists(part):
                os.remove(part)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
