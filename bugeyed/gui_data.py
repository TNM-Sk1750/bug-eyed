"""Reads Bug-Eyed's session folders for the GUI. Files only - nothing here touches a game process."""
import csv
import os
import re
import time

from . import netwatch
from .util import CONFIG, DEFAULT_CONFIG, PROFILES, ROOT, SESSIONS, load_json, notes_path, save_json

_NAME_OK = re.compile(r"^[A-Za-z0-9 _.\-]+$")


# ---------------------------------------------------------------- paths
def _clean_name(n):
    if not isinstance(n, str) or not n or n in (".", "..") or not _NAME_OK.match(n) or ".." in n:
        raise ValueError("bad name: %r" % (n,))
    return n


def game_dir(game):
    d = os.path.join(SESSIONS, _clean_name(game))
    if not os.path.isdir(d):
        raise FileNotFoundError("no such game: %s" % game)
    return d


def session_dir(game, sid):
    d = os.path.join(game_dir(game), _clean_name(sid))
    real = os.path.realpath(d)
    if not real.lower().startswith(os.path.realpath(SESSIONS).lower() + os.sep) or not os.path.isdir(real):
        raise FileNotFoundError("no such session: %s / %s" % (game, sid))
    return real


def is_inside(path, base):
    try:
        p = os.path.realpath(path).lower()
        b = os.path.realpath(base).lower().rstrip("\\/")
    except (OSError, ValueError):
        return False
    return p == b or p.startswith(b + os.sep)


# ---------------------------------------------------------------- helpers
def _read_text(path, limit=2_000_000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read(limit + 1)
    except OSError:
        return None
    if len(txt) > limit:
        txt = txt[:limit] + "\n... (cut off; the file is bigger than the window can show)"
    return txt


def _tail_lines(path, max_lines=3000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return [], 0
    return lines[-max_lines:], len(lines)


def ended_kind(how):
    h = (how or "").lower()
    if not h:
        return "unknown"
    if h.startswith("crashed"):
        return "crash"
    if "probably crashed" in h:
        return "maybe"
    if "stopped" in h:
        return "stopped"
    if "no crash" in h:
        return "ok"
    if h.startswith("problems found"):
        return "trouble"
    return "unknown"


def _sid_time(sid):
    try:
        return time.mktime(time.strptime(sid[:19], "%Y-%m-%d_%H-%M-%S"))
    except ValueError:
        return 0


def profile_names():
    """folder name -> display name, from profiles/*.json."""
    out = {}
    try:
        files = os.listdir(PROFILES)
    except OSError:
        return out
    from .util import safe_name
    for f in files:
        if f.endswith(".json") and not f.endswith("_crash_cache.json"):
            p = load_json(os.path.join(PROFILES, f), {})
            g = p.get("game") or f[:-5]
            out[safe_name(g)] = g
    return out


# ---------------------------------------------------------------- games / sessions
def session_brief(game, sid, live_dirs=(), unseen=()):
    d = os.path.join(SESSIONS, game, sid)
    s = load_json(os.path.join(d, "summary.json"), None)
    live = os.path.normcase(os.path.realpath(d)) in live_dirs
    item = {"game": game, "id": sid, "start_ts": _sid_time(sid), "live": live,
            "unseen": os.path.normcase(os.path.realpath(d)) in unseen}
    if s:
        peaks = s.get("resource_peaks") or {}
        hist = s.get("crash_history") if isinstance(s.get("crash_history"), dict) else {}
        item.update({
            "started": s.get("started", "")[:16], "minutes": s.get("minutes"),
            "how_it_ended": s.get("how_it_ended"), "kind": ended_kind(s.get("how_it_ended")),
            "crashes": s.get("crashes", []),
            "peak_ram_mb": (peaks.get("game_ram_private_mb") or {}).get("peak"),
            "peak_vram_mb": (peaks.get("game_vram_mb") or {}).get("peak"),
            "has_report": os.path.exists(os.path.join(d, "REPORT.md")),
            "total_crashes_on_record": hist.get("total_crashes_on_record"),
        })
    else:
        item.update({"minutes": None,
                     "how_it_ended": "game is running now" if live else "unfinished (Bug-Eyed was stopped or is still finishing)",
                     "kind": "live" if live else "unknown", "crashes": [], "has_report": False})
        item["started"] = "%s %s" % (sid[:10], sid[11:16].replace("-", ":"))
    return item


def list_sessions(game, live_dirs=(), unseen=()):
    gd = game_dir(game)
    out = []
    for e in os.scandir(gd):
        if e.is_dir() and _NAME_OK.match(e.name) and (os.listdir(e.path) or norm_live(e.path, live_dirs)):
            out.append(session_brief(game, e.name, live_dirs, unseen))  # empty folders are skipped
    out.sort(key=lambda x: x["id"], reverse=True)
    return out


def norm_live(path, live_dirs):
    return os.path.normcase(os.path.realpath(path)) in live_dirs


def list_games(live_dirs=(), unseen=(), live_games=()):
    names = profile_names()
    folders = set()
    try:
        for e in os.scandir(SESSIONS):
            if e.is_dir() and _NAME_OK.match(e.name):
                folders.add(e.name)
    except OSError:
        pass
    games = []
    for f in sorted(folders | set(names)):
        item = {"folder": f, "name": names.get(f, f), "sessions": 0, "crash_sessions": 0,
                "last_session": None, "last_kind": None, "unseen": 0, "live": f in live_games,
                "total_crashes_on_record": None}
        if f in folders:
            try:
                ss = list_sessions(f, live_dirs, unseen)
            except (OSError, ValueError):
                ss = []
            if not ss and f not in names and f not in live_games:
                continue  # leftover empty folder
            item["sessions"] = len(ss)
            item["crash_sessions"] = sum(1 for s in ss if s["kind"] in ("crash", "maybe"))
            item["unseen"] = sum(1 for s in ss if s["unseen"])
            if ss:
                item["last_session"] = ss[0]["started"]
                item["last_kind"] = ss[0]["kind"]
                item["last_id"] = ss[0]["id"]
                for s in ss:
                    if s.get("total_crashes_on_record") is not None:
                        item["total_crashes_on_record"] = s["total_crashes_on_record"]
                        break
        games.append(item)
    games.sort(key=lambda g: (not g["live"], -(_sid_time(g.get("last_id", "")) or 0), g["name"].lower()))
    return games


def game_details(game, live_dirs=(), unseen=()):
    ss = list_sessions(game, live_dirs, unseen)
    names = profile_names()
    hist = None
    hist_from = None
    for s in ss:  # newest crash history on record
        d = os.path.join(SESSIONS, game, s["id"])
        h = load_json(os.path.join(d, "crash_history.json"), None)
        if h:
            hist, hist_from = h, s["id"]
            break
    return {"folder": game, "name": names.get(game, game), "sessions": ss, "crash_history": hist,
            "crash_history_from": hist_from}


_line = re.compile(r"^(\S+ \S+) \[([\w-]+)\]\[(\w+)\] (.*)$")


def captured_lines(log_lines):
    out = []
    for l in log_lines:
        m = _line.match(l)
        if m and m.group(2) in ("GAME-LOG", "ARCHIVE-RECOVERED", "EVENTLOG", "CRASH"):
            out.append({"time": m.group(1)[11:19], "source": m.group(2), "severity": m.group(3), "text": m.group(4)[:2000]})
    return out


def parse_metrics(path, max_points=1500):
    rows = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                row = {}
                for k, v in r.items():
                    if k == "time" or k is None:
                        continue
                    try:
                        row[k] = float(v)
                    except (TypeError, ValueError):
                        pass
                if "t" in row:
                    rows.append(row)
    except OSError:
        return []
    if len(rows) > max_points:
        step = len(rows) / max_points
        rows = [rows[int(i * step)] for i in range(max_points)] + [rows[-1]]
    return rows


def split_report(md):
    """(diagnosis markdown, which AI wrote it) from REPORT.md."""
    if not md:
        return None, None
    m = re.search(r"^## Diagnosis(?: \((.*)\))?[ \t]*$", md, re.M)
    if not m:
        return None, None
    rest = md[m.end():]
    m2 = re.search(r"^## Draft bug report for the devs\s*$", rest, re.M)
    diag = rest[:m2.start()] if m2 else rest
    return diag.strip(), m.group(1)


def pending_sessions():
    """[(game, id)] whose explanation is still waiting, oldest first."""
    out = []
    try:
        for g in os.listdir(SESSIONS):
            gd = os.path.join(SESSIONS, g)
            for sid in (os.listdir(gd) if os.path.isdir(gd) else []):
                if os.path.exists(os.path.join(gd, sid, "ai_pending.json")):
                    out.append((g, sid))
    except OSError:
        pass
    return sorted(out, key=lambda x: x[1])


def session_details(game, sid, live_dirs=()):
    d = session_dir(game, sid)
    summary = load_json(os.path.join(d, "summary.json"), None)
    lines, total = _tail_lines(os.path.join(d, "session.log"))
    report_md = _read_text(os.path.join(d, "REPORT.md"))
    diag, diag_by = split_report(report_md)
    crash_files = os.path.join(d, "crash_files")
    return {
        "game": game, "id": sid, "name": profile_names().get(game, game), "folder": d,
        "live": os.path.normcase(d) in live_dirs,
        "summary": summary, "kind": ended_kind((summary or {}).get("how_it_ended")),
        "crashes": load_json(os.path.join(d, "crashes.json"), []),
        "crash_history": load_json(os.path.join(d, "crash_history.json"), None),
        "metrics": parse_metrics(os.path.join(d, "metrics.csv")),
        "net": netwatch.thin(netwatch.load(os.path.join(d, netwatch.FILE)), 1500),
        "session_log": "\n".join(lines), "session_log_lines": total,
        "captured": captured_lines(lines),
        "report_md": report_md, "diagnosis_md": diag, "diagnosis_by": diag_by,
        "ai_pending": os.path.exists(os.path.join(d, "ai_pending.json")),
        "bug_report_md": _read_text(os.path.join(d, "bug_report_draft.md")),
        "notes": load_json(notes_path(d), {}).get("notes", []),
        "has_crash_files": os.path.isdir(crash_files),
    }


# ---------------------------------------------------------------- notes / bug report
def add_note(game, sid, text):
    text = (text or "").strip()
    if not text:
        raise ValueError("the note is empty")
    if len(text) > 20000:
        raise ValueError("the note is too long")
    d = session_dir(game, sid)
    p = notes_path(d)
    data = load_json(p, {})
    notes = data.get("notes", [])
    notes.append({"when": time.strftime("%Y-%m-%d %H:%M"), "text": text})
    data["notes"] = notes
    save_json(p, data)
    return notes


def delete_note(game, sid, index, text=None):
    d = session_dir(game, sid)
    p = notes_path(d)
    data = load_json(p, {})
    notes = data.get("notes", [])
    if not isinstance(index, int) or not 0 <= index < len(notes):
        raise ValueError("that note doesn't exist any more")
    if text is not None and notes[index].get("text") != text:
        raise ValueError("the notes changed; reload the page and try again")
    notes.pop(index)
    data["notes"] = notes
    save_json(p, data)
    return notes


def save_bug_report(game, sid, text):
    if not isinstance(text, str) or len(text) > 500000:
        raise ValueError("bad text")
    d = session_dir(game, sid)
    p = os.path.join(d, "bug_report_draft.md")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    os.replace(tmp, p)


# ---------------------------------------------------------------- folders
def folder_for(kind, game=None, sid=None, index=0):
    """Validated folder to open in Explorer. Only Bug-Eyed's own folders, or a crash folder
    that this session's crashes.json names."""
    if kind == "reports":
        return SESSIONS
    if kind == "root":
        return ROOT
    if kind == "game":
        return game_dir(game)
    if kind == "package":  # view-only package: index is the crash folder's name
        p = os.path.join(ROOT, "Crash files", _clean_name(index))
        return p if os.path.isdir(p) else os.path.dirname(p)
    d = session_dir(game, sid)
    if kind == "session":
        return d
    if kind == "crash_copy":
        p = os.path.join(d, "crash_files")
        if os.path.isdir(p):
            return p
        raise FileNotFoundError("no copied crash files in this session")
    if kind == "crash":
        crashes = load_json(os.path.join(d, "crashes.json"), [])
        try:
            folder = crashes[int(index)].get("folder")
        except (IndexError, ValueError, TypeError, AttributeError):
            raise ValueError("no such crash")
        if folder and os.path.isdir(folder):
            return folder
        if folder and os.path.isfile(folder):
            return os.path.dirname(folder)
        p = os.path.join(d, "crash_files")
        if os.path.isdir(p):
            return p  # original folder is gone: show Bug-Eyed's copy
        raise FileNotFoundError("the crash folder no longer exists")
    raise ValueError("unknown folder kind")


# ---------------------------------------------------------------- settings
SETTINGS = [
    # key, type, label, help
    ("bug_eye_view", "bool", "Bug-eye view", "See Bug-Eyed through a bug's eyes.", None, None),
    ("xbox_watch", "bool", "Watch the Xbox app and Gaming Services", "Records their crashes, freezes and failed updates.", None, None),
    ("network_watch", "bool", "Record your internet connection", "Checks it every second while a game runs, so lag spikes can be traced.", None, None),
    ("sample_seconds", "int", "Measure memory, CPU and GPU every ... seconds",
     "How often Bug-Eyed takes a reading while a game runs. 5 is a good balance. Smaller = more detail, slightly more work.", 1, 60),
    ("leak_min_minutes", "int", "Shortest session to judge a memory leak (minutes)",
     "A memory leak can only be spotted in a long session. Shorter sessions are marked 'too short to tell'.", 1, 600),
    ("leak_min_growth_mb", "int", "Memory growth needed to call it a leak (MB)",
     "How much the game's memory must climb (and never come back down) before Bug-Eyed calls it a likely leak. 1024 MB = 1 GB.", 50, 100000),
    ("diagnose_with_claude", "bool", "Explain each session with AI",
     "When a game closes, the AI you chose above explains what happened and drafts a bug report.", None, None),
    ("ignore_exes", "list", "Programs to ignore",
     "Helper programs that are not games (crash reporters, installers, anti-cheat). One per line; the start of the program name is enough, without .exe.", None, None),
    ("ignore_install_folders", "list", "Install folders to ignore",
     "Folders inside your game libraries that are launchers or tools, not games. One per line. '.*' means 'anything', e.g. 'redist.*'.", None, None),
    ("extra_game_roots", "list", "Extra game folders",
     "Bug-Eyed already reads every game launcher's records (see Games Bug-Eyed knows about). Add any other folder that holds games, one per line, e.g. D:\\Games.", None, None),
]


def get_settings():
    raw = load_json(CONFIG, {})
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(raw)
    out = []
    for key, typ, label, help_, lo, hi in SETTINGS:
        out.append({"key": key, "type": typ, "label": label, "help": help_, "min": lo, "max": hi,
                    "value": cfg.get(key), "default": DEFAULT_CONFIG.get(key),
                    "changed": key in raw and raw[key] != DEFAULT_CONFIG.get(key)})
    return out


def save_settings(values):
    """Validate and write config.json (only values that differ from the defaults; other keys kept)."""
    if not isinstance(values, dict):
        raise ValueError("bad settings")
    raw = load_json(CONFIG, {})
    if not isinstance(raw, dict):
        raw = {}
    warnings = []
    spec = {s[0]: s for s in SETTINGS}
    for key, val in values.items():
        if key not in spec:
            continue
        _, typ, label, _, lo, hi = spec[key]
        if typ == "int":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise ValueError("'%s' must be a whole number" % label)
            if not lo <= val <= hi:
                raise ValueError("'%s' must be between %d and %d" % (label, lo, hi))
        elif typ == "bool":
            val = bool(val)
        elif typ == "list":
            if isinstance(val, str):
                val = val.splitlines()
            if not isinstance(val, list):
                raise ValueError("bad list for '%s'" % label)
            val = [str(v).strip() for v in val if str(v).strip()]
            if key == "ignore_install_folders":
                for v in val:
                    try:
                        re.compile(v)
                    except re.error:
                        raise ValueError("'%s' is not a valid folder pattern" % v)
            if key == "ignore_exes":
                val = [v.lower()[:-4] if v.lower().endswith(".exe") else v.lower() for v in val]
            if key == "extra_game_roots":
                for v in val:
                    if not os.path.isdir(v):
                        warnings.append("Folder not found (saved anyway): %s" % v)
        if val == DEFAULT_CONFIG.get(key):
            raw.pop(key, None)
        else:
            raw[key] = val
    save_json(CONFIG, raw)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(raw)
    return cfg, warnings
