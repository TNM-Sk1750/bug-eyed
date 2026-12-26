"""Write REPORT.md (+ AI diagnosis and bug_report_draft.md) for a session folder.
Used when a session ends, and again on demand (the GUI's "ask again") straight from
the files already on disk."""
import ast
import os
import re
import threading
import time

from . import ai, diagnose, history
from .util import PROFILES, compact, load_config, load_json, notes_path, safe_name, save_json


def compact_history(hist):
    if not hist:
        return "unavailable"
    out = {k: v for k, v in hist.items() if k != "crash_groups"}
    out["crash_groups"] = [{k: v for k, v in g.items() if k != "seconds_after_launch"}
                           | {"seconds_after_launch": g.get("seconds_after_launch", [])[-15:]}
                           for g in hist.get("crash_groups", [])[:8]]
    return out


def player_notes(session_dir):
    """The player's own answers / notes for this session (typed in the GUI)."""
    return load_json(notes_path(session_dir), {}).get("notes", [])


PENDING = "ai_pending.json"  # this session still needs its explanation (a game was running)
_PLACEHOLDER = ("Waiting: the AI", "The AI couldn't explain", "Claude diagnosis failed")


WAITING = "## Diagnosis\n\nWaiting: the AI hasn't explained this session yet. It will as soon as it can."


def _write(path, lines):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(path + ".tmp", path)


def old_diagnosis(rpath):
    """The explanation already in REPORT.md (heading included), or None."""
    try:
        with open(rpath, encoding="utf-8") as f:
            md = f.read()
    except OSError:
        return None
    m = re.search(r"^## Diagnosis(?: \(.*\))?[ \t]*$", md, re.M)
    if not m or md[m.end():].strip().startswith(_PLACEHOLDER):
        return None
    return md[m.start():]


_writing, _writing_lock = set(), threading.Lock()


def being_written(session_dir):
    """True while any thread is writing this session's report (its AI answer included)."""
    return os.path.normcase(os.path.realpath(session_dir)) in _writing


def write_report(session_dir, *args, **kw):
    key = os.path.normcase(os.path.realpath(session_dir))
    with _writing_lock:
        if key in _writing:
            raise ValueError("this report is already being written")
        _writing.add(key)
    try:
        return _write_report(session_dir, *args, **kw)
    finally:
        _writing.discard(key)


def _session_header(summary, sev):
    return ["# Bug-Eyed report: %s" % summary.get("game"), "",
           "- **Session:** %s to %s%s" % (summary.get("started"), summary.get("ended"),
                                          " (%.1f min)" % summary["minutes"] if summary.get("minutes") is not None else ""),
           "- **How it ended:** %s" % summary.get("how_it_ended"),
           "- **Game log:** %s" % summary.get("game_log"),
           "- **Log rotation check:** %s" % summary.get("log_rotation_check"),
           "- **Game log warnings/errors:** %s" % (sev or "none"),
           "- **Event Viewer warnings/errors during session:** %d" % summary.get("event_viewer_entries", 0)]


def _write_report(session_dir, summary, crashes, hist, log_lines, event_lines, cfg,
                 ask_claude=True, say=print):
    sev = summary.get("game_log_counts") or {}
    leaks = summary.get("memory_leak_check", {})
    if summary.get("watch"):  # a day of the always-on Xbox watch, not a game session
        report = ["# Bug-Eyed report: %s" % summary.get("game"), "",
                  "- **Day:** %s" % (summary.get("started") or "")[:10], "- **Recorded:** %s" % summary.get("how_it_ended"),
                  "- **Windows events:** %d" % summary.get("event_viewer_entries", 0)]
    else:
        report = _session_header(summary, sev)
    if leaks:
        r, v = leaks.get("game_ram_private_mb", {}), leaks.get("game_vram_mb", {})
        report += ["- **Memory leak check:** RAM: %s. VRAM: %s." % (r.get("verdict"), v.get("verdict")),
                   "  - %s" % r.get("detail"), "  - %s" % v.get("detail")]
    if (summary.get("connection") or {}).get("text"):
        report.append("- **Connection:** %s" % summary["connection"]["text"])
    for c in crashes:
        report.append("- **Crash:** %s  \n  folder: `%s`" % (c.get("one_line", c.get("signature", c.get("error"))), c.get("folder")))
        if c.get("seen_before"):
            report.append("  - seen before: %s" % c["seen_before"])
    if hist and hist.get("crash_groups"):
        report += ["", "## Crash history for this game (%d on record; Steam last updated it %s)" % (
            hist["total_crashes_on_record"], hist["game_last_updated_by_steam"]), ""]
        for g in hist["crash_groups"][:8]:
            report.append("- **%dx** %s  \n  %s to %s; drivers: %s%s" % (
                g["count"], g["example"], g["first"], g["last"], ", ".join(g["drivers"]) or "?",
                "; %d since the last game update" % g["after_game_update"] if g.get("after_game_update") else ""))
        for f in hist.get("proven_facts", []):
            report.append("- Proven: %s" % f)
    notes = player_notes(session_dir)
    if notes:
        report += ["", "## The player's notes", ""] + ["- (%s) %s" % (n.get("when", ""), n.get("text", "")) for n in notes]
    report.append("")

    status = "skipped"
    rpath = os.path.join(session_dir, "REPORT.md")
    old = old_diagnosis(rpath)
    pending = os.path.join(session_dir, PENDING)
    if ask_claude and cfg.get("diagnose_with_claude", True):
        fresh = load_config()  # the AI may have been switched while the game was running
        cfg = {**cfg, **{k: fresh[k] for k in ("ai_provider", "ai_models", "ai_base_url")}}
        who = ai.full_name(cfg)
        # write what we have first: if the PC goes down mid-answer, the app picks this up again
        save_json(pending, {"since": time.strftime("%Y-%m-%d %H:%M")})
        _write(rpath, report + [old.rstrip() if old else WAITING, ""])
        say("   asking %s to explain (takes a minute or two)..." % who)
        reply, err = diagnose.run_ai(summary, log_lines, event_lines, crashes, notes, session_dir, cfg, old)
        if reply:
            diag, bug = diagnose.split_reply(reply)
            report += ["## Diagnosis (%s)" % who, "", diag, ""]
            if bug:
                with open(os.path.join(session_dir, "bug_report_draft.md"), "w", encoding="utf-8") as f:
                    f.write(bug + "\n")
                report += ["## Draft bug report for the devs", "", "See `bug_report_draft.md` in this folder.", ""]
            status, old = "ok", None
        elif err == ai.GAME_RUNNING:
            say("   waiting: the local AI will explain this after you finish playing")
            status = "waiting"
            if not old:
                report += [WAITING, ""]
        else:
            say("   AI explanation failed: %s" % err)
            status = "failed: %s" % err
            if not old:
                report += ["## Diagnosis", "", "The AI couldn't explain this one: %s" % err, ""]
    if old:  # nothing new: never throw away an explanation we already had
        report += [old.rstrip(), ""]
    if ask_claude and status != "waiting" and os.path.exists(pending):
        os.remove(pending)
    _write(rpath, report)
    return rpath, status


_line = re.compile(r"^\S+ \S+ \[([\w-]+)\]\[(\w+)\] (.*)$")


def rebuild(session_dir, ask_claude=True, say=print):
    """Re-run crash history + report (+ AI) for a finished session, from its files."""
    summary = load_json(os.path.join(session_dir, "summary.json"), None)
    if summary is None:
        raise FileNotFoundError("no summary.json in %s (session not finished?)" % session_dir)
    crashes = load_json(os.path.join(session_dir, "crashes.json"), [])
    cfg = load_config()
    log_lines, event_lines, crash_dirs = [], [], []
    try:
        with open(os.path.join(session_dir, "session.log"), encoding="utf-8", errors="replace") as f:
            for l in f:
                l = l.rstrip("\n")
                m = _line.match(l)
                if not m:
                    continue
                src, text = m.group(1), m.group(3)
                if src in ("GAME-LOG", "ARCHIVE-RECOVERED"):
                    log_lines.append(l)
                elif src == "EVENTLOG":
                    event_lines.append(l)
                elif src == "BUG-EYED" and text.startswith("watching crash folders: "):
                    try:
                        crash_dirs = ast.literal_eval(text[len("watching crash folders: "):])
                    except (ValueError, SyntaxError):
                        pass
    except OSError:
        pass
    if summary.get("watch"):  # the Xbox watch keeps this day's data current itself; only the explanation is new
        hist = load_json(os.path.join(session_dir, "crash_history.json"), None)
        return write_report(session_dir, summary, crashes, hist, log_lines, event_lines, cfg, ask_claude, say)
    for c in crashes:
        if c.get("folder"):
            d = os.path.dirname(c["folder"])
            if d.lower() not in [x.lower() for x in crash_dirs]:
                crash_dirs.append(d)
    game = summary.get("game", "")
    profile = load_json(os.path.join(PROFILES, safe_name(game) + ".json"), {})
    stems = {compact(os.path.splitext(n)[0]) for n in summary.get("exes", []) + profile.get("exe_names", [])}
    stems.add(compact(game))
    hist = None
    try:
        entries = history.scan(game, crash_dirs, lambda name: any(s and s in compact(name) for s in stems))
        upd, bid = history.steam_update_time(summary.get("install_dir"))
        hist = history.summarize(entries, {history.signature(c) for c in crashes}, upd, bid)
        save_json(os.path.join(session_dir, "crash_history.json"), hist)
        for c in crashes:
            g = next((g for g in hist["crash_groups"] if g["signature"] == history.signature(c)), None)
            if g:
                c["seen_before"] = "%d times on record (first %s), drivers: %s" % (
                    g["count"], g["first"], ", ".join(g["drivers"]) or "?")
        save_json(os.path.join(session_dir, "crashes.json"), crashes)
    except Exception as e:
        say("   crash history failed: %r" % e)
    summary["crash_history"] = compact_history(hist)
    summary["reanalyzed"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_json(os.path.join(session_dir, "summary.json"), summary)
    return write_report(session_dir, summary, crashes, hist, log_lines, event_lines, cfg, ask_claude, say)


if __name__ == "__main__":
    import sys
    for d in sys.argv[1:]:
        path, status = rebuild(d)
        print("report:", path, "| AI:", status)
