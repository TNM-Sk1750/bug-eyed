"""Always-on watch of the Xbox app and Gaming Services (the Windows parts Game Pass games depend on).

Their problems happen outside any game, so a game session never sees them. Every minute this reads
new Windows events about them, plus Windows' own crash reports for them, and files each day under
Reports\\Xbox app and Gaming Services\\<date>, like a game session. It only reads: it never starts,
stops or repairs anything.

Each day's records live in events.json under a unique id, and everything else in the folder is
worked out from that file. So reading the same events again (after an error or a restart) is harmless.

What it cannot see: the Xbox app's black screen while stuck at sign-in leaves no error anywhere.
"""
import calendar
import os
import re
import threading
import time

from . import eventlog, history, report
from .util import LOCALAPPDATA, SESSIONS, SETTINGS_DIR, load_json, now_str, save_json

NAME = "Xbox app and Gaming Services"
STATE_FILE = os.path.join(SETTINGS_DIR, "xbox_watch.json")
LOGS = ("Application", "System", "Microsoft-Windows-AppXDeploymentServer/Operational")
LOOK_BACK = 14 * 86400  # the first start files the last two weeks, so there is history at once
OVERLAP = 120  # seconds read twice on purpose: Windows can write an event a little late
ABOUT = re.compile(r"(?i)gaming ?services|xboxpcapp|xbox app|microsoft\.(gamingapp|gaming\b|xboxapp)|xboxgamingoverlay|"
                   r"xboxidentityprovider|xblauthmanager|xblgamesave|xboxnetapisvc|gamelaunchhelper")
WER_NAME = re.compile(r"(?i)gaming|xbox|gamelaunchhelper")
WER_DIRS = [os.path.join(base, r"Microsoft\Windows\WER", sub)
            for base in (os.environ.get("PROGRAMDATA", r"C:\ProgramData"), LOCALAPPDATA) for sub in ("ReportArchive", "ReportQueue")]
WORDS = {"crash": ("crash", "crashes"), "freeze": ("freeze or stuck start", "freezes or stuck starts"),
         "update": ("failed install or update", "failed installs or updates"), "other": ("other warning", "other warnings")}


def kind_of(ev):
    provider, number = ev["provider"].lower(), ev["event_id"]
    if provider == "application error":
        return "crash"
    if provider == "application hang" \
            or (provider == "service control manager" and number in ("7000", "7009", "7011", "7022", "7031", "7034")) \
            or (provider == "microsoft-windows-distributedcom" and number in ("10005", "10010")):
        return "freeze"
    if "appxdeployment" in provider or "windowsupdateclient" in provider:
        return "update"
    return "other"


def describe(counts):
    parts = ["%d %s" % (n, WORDS[k][n != 1]) for k, n in counts.items() if n]
    return ("CRASHED: " if counts["crash"] else "problems found: ") + ", ".join(parts)


def day_folder(day):
    return os.path.join(SESSIONS, NAME, day + "_00-00-00")


def _local_day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _utc(s):
    """'2026-12-14T19:23:59.123Z' -> seconds since 1970."""
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", s or "")
    return calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)) if m else time.time()


class XboxWatch(threading.Thread):
    def __init__(self, stop_event, on_crash=None, every=60):
        """on_crash(day folders) is called when Windows files a new crash report (not for the first look back)."""
        super().__init__(daemon=True, name="xbox-watch")
        self.stop_event, self.on_crash, self.every = stop_event, on_crash, every
        state = load_json(STATE_FILE, {})
        self.first = not state.get("read_until")
        self.read_until = state.get("read_until") or {}  # per Windows log, so one failing log holds back only itself
        self.reports = {}  # crash-report folder name -> (day, details), or None if it can't be read

    def run(self):
        from .monitor import say
        while not self.stop_event.is_set():
            try:
                self.check()
            except Exception as e:  # never take the game watcher down with it
                say("!! Xbox watch problem: %r" % e)
            if self.stop_event.wait(self.every):
                break

    def check(self):
        days = {}  # day -> {id: record}
        read = {}
        for log in LOGS:
            start = time.time()
            events = eventlog.query(log, self.read_until.get(log, start - LOOK_BACK) - OVERLAP)
            if events is None:
                continue  # couldn't be read this time: ask for the same stretch again next time
            read[log] = start
            for ev in events:
                if ABOUT.search(ev["provider"] + " " + ev["message"]):
                    t = _utc(ev["time_utc"])
                    days.setdefault(_local_day(t), {})["%s|%s|%s" % (log, ev["record"], ev["time_utc"])] = {
                        "t": t, "kind": kind_of(ev),
                        "line": "%s [EVENTLOG][%s] (relevant) %s/%s id %s @%s: %s" % (
                            now_str(t), ev["level"].upper(), log, ev["provider"], ev["event_id"], ev["time_utc"], ev["message"])}
        for name, (day, crash) in self._crash_reports().items():
            days.setdefault(day, {})["report|" + name] = {"t": crash["t"], "crash": crash}

        problem, crashed = None, []
        for day, records in sorted(days.items()):
            try:
                if self._file(day, records):
                    crashed.append(day_folder(day))
            except Exception as e:  # one bad day must not hold up the others
                problem = e
        if crashed and not self.first and self.on_crash:
            self.on_crash(crashed)
        if problem:
            raise problem  # read_until stays put, so everything is offered again next time
        self.read_until.update(read)
        self.first = False
        save_json(STATE_FILE, {"read_until": self.read_until})

    def _crash_reports(self):
        """{folder name: (day, details)} of Windows' crash reports for these apps from the last two weeks."""
        from .monitor import Session
        for d in WER_DIRS:
            try:
                entries = [e for e in os.scandir(d) if e.is_dir() and WER_NAME.search(e.name) and e.name not in self.reports]
            except OSError:
                continue
            for e in entries:
                self.reports[e.name] = None
                try:
                    t = e.stat().st_mtime
                    if t < time.time() - LOOK_BACK:
                        continue
                    c = Session._wer_report(e.path)
                except OSError:  # some are admin-only; Event Viewer still has the same crash
                    continue
                sig = c.get("signature") or {}
                c.update(t=t, one_line="%s crashed in %s (%s)" % (
                    sig.get("Application Name") or sig.get("AppName") or "Xbox app",
                    sig.get("Fault Module Name") or sig.get("ModName") or "?", sig.get("Exception Code") or "?"))
                self.reports[e.name] = (_local_day(t), c)
        return {name: r for name, r in self.reports.items() if r}

    def _file(self, day, records):
        """Add the day's new records and bring its folder up to date. True if there's a new crash report."""
        d = day_folder(day)
        path = os.path.join(d, "events.json")
        known = load_json(path, {})
        new = {k: v for k, v in records.items() if k not in known}
        if not new and os.path.exists(os.path.join(d, "REPORT.md")):
            return False
        known.update(new)
        ordered = sorted(known.values(), key=lambda r: r["t"])
        lines = [r["line"] for r in ordered if "line" in r]
        crashes = [r["crash"] for r in ordered if "crash" in r]
        counts = {k: sum(r.get("kind") == k for r in ordered) for k in WORDS}
        counts["crash"] = max(counts["crash"], len(crashes))  # Windows notes most crashes in both places

        hist = history.summarize(history.scan(NAME, WER_DIRS, lambda n: bool(WER_NAME.search(n))),
                                 {history.signature(c) for c in crashes})
        summary = {
            "game": NAME, "watch": "xbox", "counts": counts,
            "note": ("This is not a game session. It is one day of Windows events about the Xbox app and Gaming Services "
                     "(the Windows parts that Xbox / Game Pass games depend on), collected by Bug-Eyed's always-on watch."),
            "started": now_str(ordered[0]["t"]), "ended": now_str(ordered[-1]["t"]), "minutes": None,
            "how_it_ended": describe(counts), "event_viewer_entries": len(lines),
            "crashes": [c["one_line"] for c in crashes], "crash_history": report.compact_history(hist),
        }
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "session.log"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        save_json(os.path.join(d, "crashes.json"), crashes)
        save_json(os.path.join(d, "crash_history.json"), hist)
        save_json(os.path.join(d, "summary.json"), summary)
        if not report.being_written(d):  # the AI is busy with this day; its own report will follow
            report.write_report(d, summary, crashes, hist, [], lines, {}, ask_claude=False)
        save_json(path, known)  # last: until this is written, the records count as not filed yet
        return any("crash" in r for r in new.values())
