"""What the window and the tray need to know: live sessions, activity feed, AI jobs.

Nothing here touches a game process: it reads Bug-Eyed's own files and what the monitor
already collected.
"""
import os
import re
import threading
import time
from collections import deque

from . import ai, gui_data, netwatch, report
from .util import SESSIONS, SETTINGS_DIR, load_json, safe_name, save_json

ACTIVITY_LOG = os.path.join(SETTINGS_DIR, "activity.log")
STATE_FILE = os.path.join(SETTINGS_DIR, "window.json")


def norm(p):
    return os.path.normcase(os.path.realpath(p))


# ---------------------------------------------------------------- plain-English activity
_PLAIN = [
    (re.compile(r"^Watching for games: (.*)$"), lambda m: "Started watching for games: %s" % m.group(1)),
    (re.compile(r"^!! Xbox watch problem: (.*)$"), lambda m: "The Xbox app watch hit a problem: %s" % m.group(1)),
    (re.compile(r"^>> (.+?) started\. Session folder: .*$"),
     lambda m: "%s started. Bug-Eyed is now recording memory, CPU/GPU, the game's log and Event Viewer." % m.group(1)),
    (re.compile(r"^(.+?) log: (.*)$"), lambda m: "Found %s's log file: %s" % (m.group(1), m.group(2))),
    (re.compile(r"^(.+?): (\d+) min, (\d+) log warn/err, (\d+) events, RAM (\S+) MB, VRAM (\S+) MB$"),
     lambda m: "%s has been running %s min. So far: %s warnings/errors in its log, %s Event Viewer entries. Memory: %s MB, video memory: %s MB."
     % m.groups()),
    (re.compile(r"^<< (.+?) closed after ([\d.]+) min\..*$"),
     lambda m: "%s closed after %s min. Looking for crash files and finishing the log..." % m.groups()),
    (re.compile(r"^asking (.+) to explain .*$"), lambda m: "Asking %s to explain what happened (takes a minute or two)..." % m.group(1)),
    (re.compile(r"^waiting: the local AI will explain this after you finish playing$"),
     lambda m: "A game is running, so the local AI will explain this one after you finish playing."),
    (re.compile(r"^AI explanation failed: (.*)$"), lambda m: "The AI couldn't write an explanation this time. %s" % m.group(1)),
    (re.compile(r"^== (.+?) report ready: .*$"), lambda m: "Report ready for %s." % m.group(1)),
    (re.compile(r"^crash: (.*)$"), lambda m: "Crash found: %s" % m.group(1)),
    (re.compile(r"^crash history failed: (.*)$"), lambda m: "Couldn't read the older crash history: %s" % m.group(1)),
    (re.compile(r"^WMI hiccup.*$"), lambda m: "Windows' program-start notifications hiccuped; retrying."),
    (re.compile(r"^WMI reconnected$"), lambda m: "Reconnected to Windows' program-start notifications."),
    (re.compile(r"^stopping; finishing open sessions\.\.\.$"), lambda m: "Stopping. Finishing any open game session first..."),
    (re.compile(r"^!! (.*)$"), lambda m: "Problem: %s" % m.group(1)),
]


def plain(msg):
    s = msg.strip()
    for rx, fn in _PLAIN:
        m = rx.match(s)
        if m:
            try:
                return fn(m)
            except Exception:
                break
    return s


class Activity:
    """Ring buffer of recent messages + append-only log file."""

    def __init__(self, path=ACTIVITY_LOG, maxlen=600):
        self.items = deque(maxlen=maxlen)
        self.lock = threading.Lock()
        self.next_id = 1
        self.path = path
        self.listeners = []

    def add(self, msg, level="info", prefix=""):
        t = time.time()
        text = prefix + plain(msg)
        if "!!" in msg[:4] or msg.lower().startswith(("problem", "error")):
            level = "problem"
        with self.lock:
            item = {"id": self.next_id, "t": t, "time": time.strftime("%H:%M:%S", time.localtime(t)),
                    "date": time.strftime("%Y-%m-%d", time.localtime(t)), "text": text,
                    "raw": prefix + msg.strip(), "level": level}
            self.next_id += 1
            self.items.append(item)
            if self.path:
                try:
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    if os.path.exists(self.path) and os.path.getsize(self.path) > 2_000_000:
                        os.replace(self.path, self.path + ".old")
                    with open(self.path, "a", encoding="utf-8") as f:
                        f.write("%s  %s%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), prefix, msg.strip()))
                except OSError:
                    pass
        for fn in list(self.listeners):
            try:
                fn(item)
            except Exception:
                pass
        return item

    def since(self, after=0):
        with self.lock:
            return [i for i in self.items if i["id"] > after]


# ---------------------------------------------------------------- app state
class AppState:
    def __init__(self, monitor=None, activity=None):
        self.monitor = monitor
        self.monitor_state = "none" if monitor is None else "starting"
        self.monitor_error = None
        self.activity = activity or Activity()
        self.jobs = {}
        self.tried = set()
        self.ai_test = None
        self.lock = threading.Lock()
        st = load_json(STATE_FILE, {})
        self.unseen = set(st.get("unseen", []))
        self.on_change = []  # callbacks for the tray (icon / tooltip)
        self.open_folder_fn = os.startfile
        self.startup_get = lambda: False
        self.startup_set = None

    # --- unseen crash reports
    def _save(self):
        try:
            save_json(STATE_FILE, {"unseen": sorted(self.unseen)})
        except OSError:
            pass

    def mark_unseen(self, d):
        with self.lock:
            self.unseen.add(norm(d))
            self._save()
        self.changed()

    def mark_seen(self, d):
        n = norm(d)
        with self.lock:
            if n not in self.unseen:
                return
            self.unseen.discard(n)
            self._save()
        self.changed()

    def changed(self):
        for fn in list(self.on_change):
            try:
                fn()
            except Exception:
                pass

    # --- live
    def live_sessions(self):
        m = self.monitor
        if m is None:
            return []
        try:
            return [s for s in list(m.sessions.values()) if not s.done]
        except Exception:
            return []

    def live_dirs(self):
        return {norm(s.dir) for s in self.live_sessions()}

    def live_info(self, s):
        now = time.time()
        samples = list(s.samples)
        if len(samples) > 600:
            step = len(samples) / 600.0
            samples = [samples[int(i * step)] for i in range(600)] + [samples[-1]]
        ser = [{"t": x.get("t"), "ram": x.get("game_ram_private_mb"), "vram": x.get("game_vram_mb"),
                "cpu": x.get("game_cpu_pct"), "gpu": x.get("game_gpu_pct"), "sys_vram": x.get("sys_vram_mb"),
                "sys_cpu": x.get("sys_cpu_pct"), "ram_free": x.get("sys_ram_avail_mb")} for x in samples]
        net = getattr(s, "net", None)
        net = netwatch.thin(list(net.rows)) if net else []
        recent = gui_data.captured_lines(list(s.log_lines[-20:]) + list(s.event_lines[-20:]))
        recent.sort(key=lambda r: r["time"])
        log_path = s.tailer.path if getattr(s, "tailer", None) else None
        every = (getattr(s, "cfg", None) or {}).get("sample_seconds", 5)
        if s.ending:
            doing = ("The game has closed. Bug-Eyed is collecting crash files, reading the last log lines and "
                     "writing the report. Then %s explains what happened - this can take a few minutes." % ai.name())
        elif log_path:
            doing = ("Reading the game's log as it is written, measuring memory, CPU and GPU every %s seconds, "
                     "and checking Windows' Event Viewer for errors. Nothing to do - just play." % every)
        else:
            doing = ("Measuring memory, CPU and GPU every %s seconds and checking Windows' Event Viewer for errors. "
                     "Still looking for the game's log file (some games don't write one)." % every)
        return {"game": s.key, "folder": safe_name(s.key), "id": os.path.basename(s.dir),
                "minutes": round((now - s.t0) / 60, 1), "ending": bool(s.ending),
                "log_path": log_path, "warn_count": len(s.log_lines), "event_count": len(s.event_lines),
                "samples": ser, "net": net, "recent": recent[-25:], "doing": doing, "sample_seconds": every}

    def status(self):
        live = []
        for s in self.live_sessions():
            try:
                live.append(self.live_info(s))
            except Exception as e:
                live.append({"game": getattr(s, "key", "?"), "error": repr(e)})
        unseen = []
        for d in sorted(self.unseen):
            if not os.path.isdir(d):
                continue
            parts = os.path.relpath(os.path.realpath(d), os.path.realpath(SESSIONS)).split(os.sep)  # real letter case
            if len(parts) == 2:
                unseen.append({"game": parts[0], "id": parts[1]})
        with self.lock:
            jobs = [dict(j) for j in self.jobs.values() if j["state"] == "running"]
        m = self.monitor
        paused = bool(m and getattr(m, "paused", False))
        state = self.monitor_state
        if state == "watching" and paused:
            state = "paused"
        last = self.activity.items[-1]["id"] if self.activity.items else 0
        return {"monitor": {"state": state, "error": self.monitor_error},
                "live": live, "unseen": unseen, "jobs": jobs, "activity_last_id": last,
                }

    def summary_line(self):
        st = self.status()
        if st["monitor"]["state"] in ("stopped", "none"):
            return "Bug-Eyed: monitor stopped!"
        if st["monitor"]["state"] == "paused":
            return "Bug-Eyed: paused (not watching)"
        if st["live"]:
            g = st["live"][0]
            return "Bug-Eyed: watching %s (%d min)" % (g["game"], g.get("minutes") or 0)
        return "Bug-Eyed: watching for games"

    # --- explanations that had to wait for a game to close
    def run_pending(self):
        if self.live_sessions():
            return
        with self.lock:
            if any(j["state"] == "running" for j in self.jobs.values()):
                return
        for g in gui_data.pending_sessions():
            d = gui_data.session_dir(*g)
            n = norm(d)
            if n not in self.tried and not report.being_written(d):
                self.tried.add(n)  # once per app start, unless a game interrupted it
                self.start_rebuild(*g)
                return

    # --- ask the AI again
    def start_rebuild(self, game, sid):
        d = gui_data.session_dir(game, sid)
        n = norm(d)
        if n in self.live_dirs() or report.being_written(d):
            raise ValueError("This session is still being recorded. Wait until its report is ready.")
        if not os.path.exists(os.path.join(d, "summary.json")):
            raise ValueError("This session never finished (no summary), so there's nothing to re-check.")
        with self.lock:
            j = self.jobs.get(n)
            if j and j["state"] == "running":
                raise ValueError("The AI is already working on this one.")
            job = {"game": game, "id": sid, "state": "running", "started": time.time(), "finished": None,
                   "message": "Re-reading the crash history and asking %s..." % ai.full_name(),
                   "ai": ai.name()}
            self.jobs[n] = job
        self.activity.add("Asking %s about %s (%s)..." % (ai.full_name(), game, sid))

        def run():
            try:
                _, status = report.rebuild(d, say=lambda m: self.activity.add(m, prefix="%s: " % game))
                job["state"] = "done" if status in ("ok", "skipped", "waiting") else "failed"
                job["message"] = {"ok": "The new explanation is ready.",
                                  "waiting": "A game is running. The local AI will explain this after you finish playing.",
                                  "skipped": "Report rebuilt. (AI explanations are switched off in Settings, so there's no new one.)"}.get(
                    status, "No new explanation. %s" % status.replace("failed: ", "", 1))
                if status == "waiting":
                    self.tried.discard(n)
            except Exception as e:
                job["state"] = "failed"
                job["message"] = "Something went wrong: %s" % e
            job["finished"] = time.time()
            self.activity.add("%s (%s): %s" % (game, sid, job["message"]))
            self.changed()
        threading.Thread(target=run, daemon=True, name="rebuild").start()
        return job

    def job_for(self, d):
        with self.lock:
            j = self.jobs.get(norm(d))
            return dict(j) if j else None

    # --- try the chosen AI (no game data is sent)
    def start_ai_test(self):
        with self.lock:
            if self.ai_test and self.ai_test["state"] == "running":
                raise ValueError("A test is already running.")
            t = self.ai_test = {"state": "running", "started": time.time(), "name": ai.full_name(), "message": ""}

        def run():
            ans, err = ai.ask("This is a connection test. Reply with one short, friendly sentence saying you are ready "
                              "to explain game crashes. Do nothing else.")
            secs = round(time.time() - t["started"])
            if ans:
                t["message"] = "It works (%d seconds). %s said: %s" % (secs, t["name"], " ".join(ans.split())[:300])
            elif err == ai.GAME_RUNNING:
                t["message"] = "A game is running. The local AI only works after you finish playing."
            else:
                t["message"] = "That didn't work. %s" % err
            t["state"] = "done" if ans else "failed"
        threading.Thread(target=run, daemon=True, name="aitest").start()
        return t

    # --- settings
    def apply_settings(self, cfg):
        m = self.monitor
        if m is None:
            return
        old_roots = list(m.cfg.get("extra_game_roots", []))
        m.cfg.update(cfg)
        if cfg.get("extra_game_roots", []) != old_roots:
            m.catalog_changed.set()  # the watcher re-reads it within a second or two
