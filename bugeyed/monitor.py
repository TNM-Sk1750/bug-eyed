"""Bug-Eyed v1: lightweight game-session monitor.

Anti-cheat safety: Bug-Eyed never opens, reads, or injects into a game's process. It
learns about processes from WMI (the same source Task Manager uses), reads performance
counters, watches folders, reads files the game wrote to disk, and reads Event Viewer.
"""
import csv
import os
import re
import shutil
import sys
import threading
import time
import traceback

import pythoncom
import pywintypes
import win32com.client
import win32process
from collections import Counter

from . import ai, diagnose, eventlog, history, launchers, logs, metrics, minidump, netwatch, report, xboxwatch
from .util import (APPDATA, LOCALAPPDATA, LOCALLOW, PROFILES, SESSIONS, USERPROFILE, compact,
                   documents_dir, load_config, load_json, now_str, safe_name, save_json)

WBEM_TIMEOUT = -2147209215  # 0x80043001 wbemErrTimedOut

PRINT_LOCK = threading.Lock()
SAY_SINK = None  # the GUI app sets this to a function(msg); None = print to the console


def set_say_sink(fn):
    global SAY_SINK
    SAY_SINK = fn


def say(msg):
    if SAY_SINK is not None:
        try:
            SAY_SINK(msg)
        except Exception:
            pass
        return
    with PRINT_LOCK:
        print("%s  %s" % (now_str()[11:19], msg), flush=True)


def wmi_connect():
    pythoncom.CoInitialize()
    return win32com.client.GetObject(r"winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2")


def proc_dict(p):
    def g(n):
        try:
            return getattr(p, n)
        except Exception:
            return None
    return {"pid": int(g("ProcessId") or 0), "name": g("Name") or "", "path": g("ExecutablePath") or "",
            "cmdline": g("CommandLine") or "", "ppid": int(g("ParentProcessId") or 0)}


def stem(name):
    return os.path.splitext(os.path.basename(name or ""))[0].lower()


def ue_project_names(install_dir, exe_names):
    """Unreal project names: '<Proj>-Win64-Shipping.exe' and '<install>\\<Proj>\\Binaries'."""
    names = []
    for n in exe_names:
        m = re.match(r"(.+?)(-win64|-wingdk|-windows|_win64)", n, re.I)
        if m:
            names.append(m.group(1))
    if install_dir and os.path.isdir(install_dir):
        try:
            for e in os.scandir(install_dir):
                if e.is_dir() and e.name.lower() != "engine" and os.path.isdir(os.path.join(e.path, "Binaries")):
                    names.append(e.name)
        except OSError:
            pass
    out = []
    for n in names:
        if n.lower() not in [o.lower() for o in out]:
            out.append(n)
    return out


def system_info(wmi):
    info = {}
    try:
        info["gpus"] = ["%s (driver %s)" % (v.Name, v.DriverVersion) for v in wmi.ExecQuery("SELECT Name, DriverVersion FROM Win32_VideoController")]
        info["cpu"] = [p.Name.strip() for p in wmi.ExecQuery("SELECT Name FROM Win32_Processor")][0]
        cs = list(wmi.ExecQuery("SELECT TotalPhysicalMemory FROM Win32_ComputerSystem"))[0]
        info["ram_gb"] = round(int(cs.TotalPhysicalMemory) / 2**30, 1)
        os_ = list(wmi.ExecQuery("SELECT Caption, BuildNumber FROM Win32_OperatingSystem"))[0]
        info["os"] = "%s build %s" % (os_.Caption, os_.BuildNumber)
    except Exception as e:
        info["error"] = repr(e)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\AMD\CN") as k:
            info["amd_software_version"] = winreg.QueryValueEx(k, "RadeonSoftwareVersion")[0]
    except OSError:
        pass
    return info


def is_main_proc(p, cfg):
    s = stem(p["name"])
    if any(x.lower() in (p.get("cmdline") or "").lower() for x in cfg.get("ignore_cmdline", [])):
        return False  # e.g. Star Citizen's shader pre-build run from its launcher
    return not any(s.startswith(i) for i in cfg["ignore_exes"]) and not re.search(r"(setup|install|redist|prereq)", s)


SYSTEM_EXES = {"system", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
               "lsass.exe", "svchost.exe", "winlogon.exe", "memory compression", "fontdrvhost.exe", "dwm.exe",
               "audiodg.exe", "msmpeng.exe", "secure system", "lsaiso.exe", "wudfhost.exe", "spoolsv.exe",
               "searchindexer.exe", "taskhostw.exe", "conhost.exe", "dllhost.exe", "runtimebroker.exe", "sihost.exe"}


def _is_timeout(e):
    codes = [e.args[0]] if e.args else []
    if len(e.args) >= 3 and e.args[2]:
        codes.append(e.args[2][5])
    return WBEM_TIMEOUT in codes


class ExeIndex:
    """exe name -> (game name, install folder), for processes whose path WMI can't read
    (anti-cheat protected games hide it)."""

    def __init__(self, game_folders, previous=None):
        """previous: the index to keep answering from while this one is being built."""
        self.folders, self.previous = game_folders, previous
        self.map, self.ready = {}, threading.Event()
        threading.Thread(target=self._build, daemon=True).start()

    def _build(self):
        for folder, name, _launcher in self.folders:
            for _dp, _dns, fns in self._walk(folder, 6):
                for fn in fns:
                    if fn.lower().endswith(".exe"):
                        self.map.setdefault(fn.lower(), (name, folder))
        self.ready.set()
        self.previous = None

    def find(self, exe):
        previous = self.previous
        if not self.ready.is_set():
            if previous:
                return previous.find(exe)
            if exe.lower() not in SYSTEM_EXES:
                self.ready.wait(60)  # only right after Bug-Eyed starts
        return self.map.get(exe.lower())

    @staticmethod
    def _walk(path, depth):
        stack = [(path, 0)]
        while stack:
            p, d = stack.pop()
            try:
                ents = list(os.scandir(p))
            except OSError:
                continue
            dns = [e.path for e in ents if e.is_dir(follow_symlinks=False)]
            fns = [e.name for e in ents if e.is_file()]
            yield p, dns, fns
            if d < depth:
                stack.extend((x, d + 1) for x in dns)


class Session(threading.Thread):
    def __init__(self, key, install_dir, cfg, idle_sizes):
        super().__init__(daemon=True)
        self.key, self.install_dir, self.cfg = key, install_dir, cfg
        self.t0 = time.time()
        self.dir = os.path.join(SESSIONS, safe_name(key), time.strftime("%Y-%m-%d_%H-%M-%S"))
        os.makedirs(self.dir, exist_ok=True)
        self.procs = {}  # pid -> dict
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.idle_sizes = idle_sizes
        self.log_lines, self.event_lines, self.samples = [], [], []
        self.captured_text = Counter()
        self.flood = Counter()
        self.ending = False
        self.loop_errors = 0
        self.touched = {}
        self.size_hist = {}
        self.tailer = None
        self.net = None
        self.seen_events = set()
        self.log_how = ""
        self.done = False
        self.on_done = None  # optional callback(session), set by Monitor (the GUI listens)
        self.profile_path = os.path.join(PROFILES, safe_name(key) + ".json")
        self.profile = load_json(self.profile_path, {"game": key})
        self._f = open(os.path.join(self.dir, "session.log"), "a", encoding="utf-8")

    # ---------- bookkeeping ----------
    def write(self, src, sev, text, t=None):
        line = "%s [%s][%s] %s" % (now_str(t), src, sev, text)
        with self.lock:
            self._f.write(line + "\n")
            self._f.flush()
        return line

    def is_main(self, p):
        return is_main_proc(p, self.cfg)

    def pids(self):
        with self.lock:
            return set(self.procs)

    def add_proc(self, p):
        with self.lock:
            new = p["pid"] not in self.procs
            self.procs[p["pid"]] = p
        if new:
            self.write("BUG-EYED", "INFO", "process joined: %s (pid %d) %s" % (p["name"], p["pid"], p["path"]))

    # ---------- main loop ----------
    def run(self):
        try:
            self._run()
        except Exception:
            self.write("BUG-EYED", "ERROR", "monitor crashed: " + traceback.format_exc().replace("\n", " | "))
            say("!! Bug-Eyed error in %s session, see session.log" % self.key)
            try:
                self._finish(aborted=True)
            except Exception:
                pass
        finally:
            self.done = True
            if self.on_done:
                try:
                    self.on_done(self)
                except Exception:
                    pass

    def _run(self):
        self.wmi = wmi_connect()
        say(">> %s started. Session folder: %s" % (self.key, self.dir))
        self.sysinfo = system_info(self.wmi)
        with self.lock:
            exe_names = sorted({p["name"] for p in self.procs.values()})
        self.ue_projects = ue_project_names(self.install_dir, [stem(n) for n in exe_names] + self.profile.get("exe_names", []))
        self.tokens = list(dict.fromkeys([self.key] + self.ue_projects + [stem(n) for n in exe_names if self.is_main({"name": n})]))
        self.write("BUG-EYED", "INFO", "session start: game=%s install=%s tokens=%s" % (self.key, self.install_dir, self.tokens))
        self.write("BUG-EYED", "INFO", "system: %s" % self.sysinfo)
        self.crash_dirs = self._crash_dirs()
        self.crash_before = self._crash_snapshot()
        self.write("BUG-EYED", "INFO", "watching crash folders: %s" % self.crash_dirs)

        # watchers for files being written
        docs = documents_dir()
        wroots = [d for d in [self.install_dir, LOCALAPPDATA, APPDATA, LOCALLOW, docs, os.path.join(USERPROFILE, "Saved Games")] if d and os.path.isdir(d)]
        for d in wroots:
            logs.DirWatcher(d, self._touched, self.stop_event).start()

        cached = self.profile.get("log_path")
        if cached:
            self.write("BUG-EYED", "INFO", "profile says the log lives at %s; waiting for it to be written" % cached)

        csvf = open(os.path.join(self.dir, "metrics.csv"), "w", newline="", encoding="utf-8")
        sampler = metrics.Sampler()
        if self.cfg.get("network_watch", True):
            self.net = netwatch.NetWatch(self.dir)
            self.net.start()
        disc_times = [3, 8, 15, 30, 60, 90, 120, 180]
        state = {"writer": None, "next_sample": 0, "next_ev": 0, "next_alive": 0,
                 "last_alive": time.time(), "last_status": time.time(), "last_disc": 0}

        while True:
            try:
                if self._step(sampler, csvf, cached, disc_times, state):
                    break
                self.loop_errors = 0
            except Exception:
                self.loop_errors += 1
                self.write("BUG-EYED", "ERROR", "loop error (%d): %s" % (self.loop_errors, traceback.format_exc().replace("\n", " | ")))
                if self.loop_errors > 30:
                    raise
            if self.stop_event.wait(1.0):
                break
        self.ending = True
        csvf.close()
        if self.net:
            self.net.stop()
            if self.net.problem:
                self.write("BUG-EYED", "WARNING", "connection recording stopped: %s" % self.net.problem)
        self._finish(aborted=self.stop_event.is_set())

    def _step(self, sampler, csvf, cached, disc_times, st):
        """One pass of the session loop. Returns True when the game has closed."""
        if True:
            now = time.time()
            el = now - self.t0
            # --- log discovery ---
            if self.tailer is None:
                if cached and os.path.exists(cached) and os.path.getmtime(cached) >= self.t0 - 5:
                    self._start_tail(cached, "cached in profile from an earlier session")
                elif disc_times and el >= disc_times[0]:
                    disc_times.pop(0)
                    self._discover()
                elif not disc_times and now - st["last_disc"] >= 60:
                    st["last_disc"] = now
                    self._discover()
            # --- tail ---
            if self.tailer:
                self._consume(self.tailer.read_new())
            # --- metrics ---
            if now >= st["next_sample"]:
                st["next_sample"] = now + self.cfg["sample_seconds"]
                s = sampler.sample(self.pids())
                if s and s.get("game_ram_private_mb"):
                    self.samples.append(s)
                    if st["writer"] is None:
                        st["writer"] = csv.DictWriter(csvf, fieldnames=["time"] + list(s.keys()))
                        st["writer"].writeheader()
                    st["writer"].writerow(dict(s, time=now_str(s["t"])))
                    csvf.flush()
            # --- event viewer ---
            if now >= st["next_ev"]:
                st["next_ev"] = now + self.cfg["eventlog_seconds"]
                self._poll_events()
            # --- liveness ---
            if now >= st["next_alive"]:
                st["next_alive"] = now + 3
                if self._refresh_procs():
                    st["last_alive"] = now
                elif now - st["last_alive"] > 5:
                    return True
            if now - st["last_status"] > 120:
                st["last_status"] = now
                say("   %s: %.0f min, %d log warn/err, %d events, RAM %s MB, VRAM %s MB"
                    % (self.key, el / 60, len(self.log_lines), len(self.event_lines),
                       self.samples[-1]["game_ram_private_mb"] if self.samples else "?",
                       self.samples[-1]["game_vram_mb"] if self.samples else "?"))
        return False

    # ---------- processes ----------
    def _refresh_procs(self):
        """True while at least one main (non-helper) game process is alive.

        Uses EnumProcesses (a PID list from the kernel): no handle to any process is opened.
        New game processes join via the Monitor's WMI creation events.
        """
        current = set(win32process.EnumProcesses())
        with self.lock:
            gone = [pid for pid in self.procs if pid not in current]
            for pid in gone:
                p = self.procs.pop(pid)
                self._f.write("%s [BUG-EYED][INFO] process exited: %s (pid %d)\n" % (now_str(), p["name"], pid))
            return any(self.is_main(p) for p in self.procs.values())

    # ---------- logs ----------
    def _touched(self, path):
        if not logs.is_ours(path):  # our own session.log is written in a folder named after the game
            self.touched[path] = time.time()

    def _discover(self):
        dirs = logs.candidate_dirs(self.tokens, self.install_dir, self.ue_projects)
        found = logs.scan_logs(dirs, self.t0 - 5)
        ctoks = [compact(t) for t in self.tokens if len(compact(t)) >= 4]
        for p in list(self.touched):
            cp = compact(p)
            if (self.install_dir and p.lower().startswith(self.install_dir.lower())) or any(t in cp for t in ctoks):
                try:
                    st = os.stat(p)
                    if st.st_mtime >= self.t0 - 5:
                        found[p] = (st.st_size, st.st_mtime)
                except OSError:
                    pass
        scored = []
        for p, (size, mt) in found.items():
            prev = self.size_hist.get(p)
            grew = prev is not None and size > prev
            self.size_hist[p] = size
            sc = logs.score_candidate(p, self.tokens, grew, self.install_dir)
            if p in self.touched:
                sc += 2  # seen being written live
            scored.append((sc, size, p))
        scored.sort(reverse=True)
        if scored:
            self.write("BUG-EYED", "INFO", "log candidates (score,size,path): %s" % scored[:6])
        if scored and scored[0][0] >= 5:
            self._start_tail(scored[0][2], "found by watching files written this session (score %d)" % scored[0][0])

    def _start_tail(self, path, how):
        prev = self.idle_sizes.get(path.lower())  # (size, first bytes) while no session was running
        size = os.path.getsize(path) if os.path.exists(path) else 0
        # same file appended to -> continue from its old end; rotated/new file -> whole file
        same_file = prev is not None and size >= prev[0] and logs.file_head(path, len(prev[1])) == prev[1]
        self.tailer = logs.Tailer(path, start_at_zero=True)
        if same_file:
            self.tailer.pos = prev[0]
            how += "; appended log, reading from where the last session ended"
        self.log_how = how
        self.write("BUG-EYED", "INFO", "game log: %s (%s)" % (path, how))
        say("   %s log: %s" % (self.key, path))
        self.profile.update({"log_path": path, "log_dir": os.path.dirname(path)})
        save_json(self.profile_path, self.profile)

    def _consume(self, lines, tag="GAME-LOG"):
        for l in lines:
            l = logs.redact(l)
            sev = logs.classify(l)
            if sev:
                self.captured_text[l.strip()] += 1
                key = diagnose._num.sub("#", l.strip())[:300]
                self.flood[key] += 1
                if self.flood[key] <= 50:
                    self.log_lines.append(self.write(tag, sev, l.strip()))
                elif self.flood[key] in (51, 1000, 10000):
                    self.write("BUG-EYED", "INFO", "line repeats a lot (%d times so far); further copies only counted: %s" % (self.flood[key], l.strip()[:200]))

    # ---------- event viewer ----------
    def _poll_events(self):
        seen = self.seen_events
        for lg in ("Application", "System"):
            for ev in eventlog.query(lg, self.t0 - 2) or []:
                k = (lg, ev["record"])
                if k in seen:
                    continue
                seen.add(k)
                rel = eventlog.is_relevant(ev, self.tokens + [p["name"] for p in self.procs.values()])
                line = self.write("EVENTLOG", ev["level"].upper(), "%s%s/%s id %s @%s: %s" % (
                    "(relevant) " if rel else "", lg, ev["provider"], ev["event_id"], ev["time_utc"], ev["message"]))
                if rel or len(self.event_lines) < 400:
                    self.event_lines.append(line)

    # ---------- crashes ----------
    def _crash_dirs(self):
        d = []
        for p in self.ue_projects:
            d.append(os.path.join(LOCALAPPDATA, p, "Saved", "Crashes"))
            if self.install_dir:
                d.append(os.path.join(self.install_dir, p, "Saved", "Crashes"))
        for base in logs.candidate_dirs(self.tokens, None, []):
            for sub in ("Crashes", "CrashDumps", "Crash", r"Saved\Crashes"):
                d.append(os.path.join(base, sub))
        if self.install_dir:
            for sub in ("Crashes", "CrashDumps", "crashdumps"):
                d.append(os.path.join(self.install_dir, sub))
        d.append(os.path.join(LOCALAPPDATA, "CrashDumps"))
        d.append(os.path.join(LOCALAPPDATA, r"Microsoft\Windows\WER\ReportArchive"))
        d.append(os.path.join(LOCALAPPDATA, r"Microsoft\Windows\WER\ReportQueue"))
        d += self.profile.get("crash_dirs", [])
        out = []
        for x in d:
            if x.lower() not in [o.lower() for o in out]:
                out.append(x)
        return out

    def _crash_snapshot(self):
        snap = {}  # path -> when it was last written, so a rewritten file counts as new
        for d in self.crash_dirs:
            try:
                for e in os.scandir(d):
                    snap[e.path.lower()] = e.stat().st_mtime
            except OSError:
                pass
        return snap

    def _new_crash_entries(self):
        exe_stems = {stem(n) for n in self.profile.get("exe_names", [])} | {compact(t) for t in self.tokens}
        new = []
        for d in self.crash_dirs:
            try:
                ents = list(os.scandir(d))
            except OSError:
                continue
            generic = "\\wer\\" in d.lower() or d.lower() == os.path.join(LOCALAPPDATA, "CrashDumps").lower()
            loose_changed = False
            for e in ents:
                before = self.crash_before.get(e.path.lower())
                if before is not None:
                    try:  # same name, rewritten: Star Citizen overwrites crashes\error.dmp every time
                        if e.is_dir() or e.stat().st_mtime == before:
                            continue
                    except OSError:
                        continue
                if generic and not any(s and s in compact(e.name) for s in exe_stems):
                    continue
                if not generic and e.is_file():
                    if e.name.lower().endswith((".dmp", ".mdmp")):
                        loose_changed = True  # the folder itself is the crash (dump + log side by side)
                else:
                    new.append(e.path)
            if loose_changed:
                new.append(d)
        return new

    def _collect_crashes(self):
        # folders that only appeared during the session (e.g. first launch) count too
        for d in self._crash_dirs():
            if d.lower() not in [x.lower() for x in self.crash_dirs]:
                self.crash_dirs.append(d)
        # give the crash reporter time to finish writing
        deadline = time.time() + 120
        time.sleep(10)
        last = None
        stable_since = time.time()
        while time.time() < deadline:
            cur = self._new_crash_entries()
            sig = []
            for p in cur:
                try:
                    if os.path.isdir(p):
                        sig += [(f.path, f.stat().st_size) for f in os.scandir(p)]
                    else:
                        sig.append((p, os.path.getsize(p)))
                except OSError:
                    pass
            sig = sorted(sig)
            if sig != last:
                last, stable_since = sig, time.time()
            elif time.time() - stable_since >= 8:
                break
            time.sleep(2)
        results = []
        cdir = os.path.join(self.dir, "crash_files")
        for p in self._new_crash_entries():
            try:
                if os.path.isdir(p):
                    if re.search(r"(appcrash|apphang|kernel)", os.path.basename(p), re.I):
                        results.append(self._wer_report(p))
                    else:
                        results.append(minidump.analyze_crash_folder(p))
                    shutil.copytree(p, os.path.join(cdir, os.path.basename(p)), dirs_exist_ok=True)
                elif p.lower().endswith(".dmp"):
                    md = minidump.parse_minidump(p)
                    results.append({"folder": os.path.dirname(p), "files": [os.path.basename(p)],
                                    "minidump": {k: v for k, v in md.items() if k != "modules"},
                                    "graphics_modules": minidump.interesting_modules(md.get("modules", []))})
                    os.makedirs(cdir, exist_ok=True)
                    shutil.copy2(p, cdir)
            except Exception as e:
                results.append({"folder": p, "error": repr(e)})
        for r in results:
            if "minidump" in r or "crash_context" in r:
                r["one_line"] = minidump.one_line(r)
            d = os.path.dirname(r.get("folder", ""))
            if d and d not in self.profile.setdefault("crash_dirs", []) and "\\wer\\" not in d.lower():
                self.profile["crash_dirs"].append(d)
        return results

    @staticmethod
    def _wer_report(folder):
        res = {"folder": folder, "files": sorted(os.listdir(folder)), "type": "Windows Error Reporting"}
        rp = os.path.join(folder, "Report.wer")
        try:
            raw = open(rp, "rb").read()
            txt = raw.decode("utf-16", errors="replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
            names, vals = {}, {}
            for line in txt.splitlines():
                m = re.match(r"Sig\[(\d+)\]\.(Name|Value)=(.*)", line)
                if m:
                    (names if m.group(2) == "Name" else vals)[m.group(1)] = m.group(3)
            res["signature"] = {names.get(k, k): v for k, v in vals.items()}
        except OSError:
            pass
        for f in res["files"]:
            if f.lower().endswith(".dmp"):
                md = minidump.parse_minidump(os.path.join(folder, f))
                res["minidump"] = {k: v for k, v in md.items() if k != "modules"}
        return res

    # ---------- end of session ----------
    def _finish(self, aborted=False):
        t_end = time.time()
        self.write("BUG-EYED", "INFO", "game closed%s; collecting final log lines, archive, crash dumps" % (" (Bug-Eyed stopped)" if aborted else ""))
        say("<< %s closed after %.1f min. Collecting crash dumps and logs..." % (self.key, (t_end - self.t0) / 60))

        # step 4: final read + archive comparison
        archive_note = "no game log was found"
        if self.tailer:
            self._consume(self.tailer.read_new())
            if self.tailer.partial.strip():
                self._consume([self.tailer.partial])
                self.tailer.partial = ""
        log_path = self.tailer.path if self.tailer else self.profile.get("log_path")
        if not aborted:
            time.sleep(3)
            self._poll_events()
        if log_path:
            arch, places = logs.find_archived_log(log_path, self.t0)
            if arch:
                try:
                    alines = logs.read_shared(arch).decode("utf-8", "replace").splitlines()
                    have = Counter(self.captured_text)
                    flagged = [l for l in alines if logs.classify(l)]
                    if self.captured_text and not any(l.strip() in have for l in flagged):
                        raise ValueError("archive shares no lines with this session's log; it is probably an older session")
                    missing = []
                    for l in flagged:
                        if have[l.strip()] > 0:
                            have[l.strip()] -= 1
                        else:
                            missing.append(l)
                    self.write("BUG-EYED", "INFO", "archived log %s: %d warn/err lines, %d were missing from the live copy" % (
                        arch, sum(1 for l in alines if logs.classify(l)), len(missing)))
                    self._consume(missing, tag="ARCHIVE-RECOVERED")
                    archive_note = "compared with archived copy %s: %d lines recovered" % (arch, len(missing))
                    self.profile["archive_dir"] = os.path.dirname(arch)
                except (OSError, pywintypes.error, ValueError) as e:
                    archive_note = "archive %s not used: %s" % (arch, e)
            elif self.tailer and os.path.exists(log_path):
                archive_note = "live log still in place (no archive written this session); final read done"
            elif self.tailer:
                archive_note = "live log disappeared and no archived copy found in %s" % places

        crashes = [] if aborted else self._collect_crashes()
        if not aborted:
            self._poll_events()
        for c in crashes:
            self.write("CRASH", "CRITICAL", "%s -> %s" % (c.get("folder"), c.get("one_line", c.get("signature", c.get("error")))))
        save_json(os.path.join(self.dir, "crashes.json"), crashes)

        # crash history: every crash this game has left on this PC, grouped, plus proven facts
        hist = None
        try:
            exe_stems = {stem(n) for n in self.profile.get("exe_names", [])} | {compact(t) for t in self.tokens}
            entries = history.scan(self.key, self._crash_dirs(),
                                   lambda name: any(x and x in compact(name) for x in exe_stems))
            upd, bid = history.steam_update_time(self.install_dir)
            hist = history.summarize(entries, {history.signature(c) for c in crashes}, upd, bid)
            save_json(os.path.join(self.dir, "crash_history.json"), hist)
            for c in crashes:
                g = next((g for g in hist["crash_groups"] if g["signature"] == history.signature(c)), None)
                if g:
                    c["seen_before"] = "%d times on record (first %s), drivers: %s" % (
                        g["count"], g["first"], ", ".join(g["drivers"]) or "?")
        except Exception as e:
            self.write("BUG-EYED", "WARNING", "crash history failed: %r" % e)

        # summary
        sev = {}
        for l in self.log_lines:
            m = re.search(r"\]\[(\w+)\] ", l)
            if m:
                sev[m.group(1)] = sev.get(m.group(1), 0) + 1
        leaks = {}
        for key in ("game_ram_private_mb", "game_vram_mb"):
            v, why = metrics.leak_verdict(self.samples, key, self.cfg["leak_min_minutes"], self.cfg["leak_min_growth_mb"])
            leaks[key] = {"verdict": v, "detail": why}
        peaks = {}
        for key in ("game_ram_private_mb", "game_vram_mb", "game_cpu_pct", "game_gpu_pct", "sys_vram_mb"):
            vals = [s[key] for s in self.samples if s.get(key) is not None]
            if vals:
                peaks[key] = {"peak": max(vals), "last": vals[-1]}
        wer_crash = any(re.search(r"Application Error|Windows Error Reporting", l) and any(compact(t) in compact(l) for t in self.tokens)
                        for l in self.event_lines)
        ended = "Bug-Eyed was stopped before the game closed" if aborted else (
            "CRASHED (crash dump found)" if crashes else ("probably crashed (Windows logged an application error)" if wer_crash else "closed with no crash files"))
        summary = {
            "game": self.key, "install_dir": self.install_dir, "exes": self.profile.get("exe_names", []),
            "started": now_str(self.t0), "ended": now_str(t_end), "minutes": round((t_end - self.t0) / 60, 1),
            "how_it_ended": ended, "system": self.sysinfo,
            "game_log": log_path or "not found", "game_log_how_found": self.log_how,
            "log_rotation_check": archive_note,
            "game_log_counts": sev, "event_viewer_entries": len(self.event_lines),
            "resource_peaks": peaks, "memory_leak_check": leaks,
            "connection": netwatch.judge(list(self.net.rows)) if self.net else None,
            "crashes": [c.get("one_line", c.get("signature", c.get("error"))) for c in crashes],
            "crash_history": report.compact_history(hist),
            "anti_cheat_note": "Bug-Eyed never opened or read the game process; data came from WMI, perf counters, files and Event Viewer.",
        }
        save_json(os.path.join(self.dir, "summary.json"), summary)
        self.profile["sessions"] = self.profile.get("sessions", 0) + 1
        self.profile["last_session"] = self.dir
        if self.ue_projects:
            self.profile["ue_projects"] = self.ue_projects
        save_json(self.profile_path, self.profile)

        rpath, _ = report.write_report(self.dir, summary, crashes, hist, self.log_lines, self.event_lines, self.cfg,
                                       ask_claude=bool(crashes or sev or (not aborted and (t_end - self.t0) >= 120)), say=say)
        self.write("BUG-EYED", "INFO", "report written: %s" % rpath)
        self.stop_event.set()  # stops folder watchers
        self._f.close()
        say("== %s report ready: %s" % (self.key, rpath))
        for c in summary["crashes"]:
            say("   crash: %s" % c)

    def stop(self):
        self.stop_event.set()


class Monitor:
    def __init__(self):
        self.cfg = load_config()
        self.catalog = self.index = None  # filled in by run(), so starting the window never waits for it
        self.catalog_changed = threading.Event()  # set when the extra folders change in Settings
        self.xbox = None
        self.sessions = {}
        ai.set_game_check(lambda: any(not s.done and not s.ending for s in list(self.sessions.values())))
        self.idle_sizes = {}
        self.stop_event = threading.Event()  # set by the GUI app to stop watching
        self.paused = False  # GUI "Pause watching": new games are not picked up
        self.on_session_done = None  # optional callback(session)
        self.on_xbox_crash = None  # optional callback(day folders with new Xbox app / Gaming Services crashes)

    def refresh_catalog(self):
        """Pick up newly installed games. Only ever called on the watcher's own thread."""
        self.catalog = launchers.catalog(self.cfg)
        folders = self.catalog.every_game_folder()
        if self.index is None or folders != self.index.folders:
            self.index = ExeIndex(folders, previous=self.index)

    def identify(self, p):
        """Return (game name, install folder) if this process is a game, else None."""
        for key, spec in self.cfg.get("test_cmdline_games", {}).items():
            if spec.get("cmdline_contains") and spec["cmdline_contains"].lower() in (p["cmdline"] or "").lower():
                return key, spec.get("install_dir", "")
        if p["path"]:
            hit = self.catalog.identify(p["path"])
            found = hit[:2] if hit else None
        else:  # the path is hidden: match the program's name against the games' folders
            found = self.index.find(p["name"] or "")
            if not found:
                found = next(((prof["game"], prof.get("install_dir", "")) for prof in self._profiles()
                              if (p["name"] or "").lower() in [e.lower() for e in prof.get("exe_names", [])]), None)
        if found and not self._ignored(found):
            return found
        return None

    def _ignored(self, found):
        names = (found[0], os.path.basename((found[1] or "").rstrip("\\")))
        return any(re.fullmatch(pat, n or "", re.I) for pat in self.cfg["ignore_install_folders"] for n in names)

    def _profiles(self):
        out = []
        try:
            for f in os.listdir(PROFILES):
                if f.endswith(".json"):
                    out.append(load_json(os.path.join(PROFILES, f), {}))
        except OSError:
            pass
        return out

    def on_process(self, p):
        g = self.identify(p)
        if not g:
            return
        key, inst = g
        s = self.sessions.get(key)
        if s and not s.done and not s.ending:
            s.add_proc(p)
            return
        if not is_main_proc(p, self.cfg):
            return  # helper (crash reporter, installer) with no game running
        if self.paused:
            return
        tmp = Session(key, inst, self.cfg, self.idle_sizes)
        tmp.on_done = self.on_session_done
        tmp.add_proc(p)
        names = set(tmp.profile.get("exe_names", []))
        names.add(p["name"])
        tmp.profile.update({"game": key, "install_dir": inst, "exe_names": sorted(names)})
        save_json(tmp.profile_path, tmp.profile)
        self.sessions[key] = tmp
        tmp.start()

    @staticmethod
    def _subscribe(wmi):
        return wmi.ExecNotificationQuery(
            "SELECT * FROM __InstanceCreationEvent WITHIN 1 WHERE TargetInstance ISA 'Win32_Process'")

    def _safe_on_process(self, p):
        try:
            self.on_process(p)
        except Exception:
            say("!! error handling process %s: %s" % (p.get("name"), traceback.format_exc().splitlines()[-1]))

    def snapshot_idle_logs(self):
        for prof in self._profiles():
            lp = prof.get("log_path")
            if lp and not (self.sessions.get(prof.get("game")) and not self.sessions[prof["game"]].done):
                try:
                    self.idle_sizes[lp.lower()] = (os.path.getsize(lp), logs.file_head(lp))
                except OSError:
                    self.idle_sizes.pop(lp.lower(), None)

    def run(self):
        wmi = wmi_connect()
        self.refresh_catalog()
        c = self.catalog
        say("Watching for games: %d games and %d game libraries from %d launchers." % (
            len(c.games), len(c.libraries), len({x[-1] for x in list(c.games.values()) + list(c.libraries.values())})))
        if self.cfg.get("xbox_watch", True) and not (self.xbox and self.xbox.is_alive()):  # run() can be restarted
            self.xbox = xboxwatch.XboxWatch(self.stop_event, self.on_xbox_crash)
            self.xbox.start()
        if SAY_SINK is None:
            say("Leave this window open (minimized is fine). Ctrl+C to stop.")
        self.snapshot_idle_logs()
        for proc in wmi.ExecQuery("SELECT ProcessId, Name, ExecutablePath, CommandLine, ParentProcessId FROM Win32_Process"):
            self._safe_on_process(proc_dict(proc))
        watcher = self._subscribe(wmi)
        last_snap = time.time()
        errors = 0
        try:
            while not self.stop_event.is_set():
                try:
                    ev = watcher.NextEvent(1000)
                    errors = 0
                    self._safe_on_process(proc_dict(ev.TargetInstance))
                except pywintypes.com_error as e:
                    if not _is_timeout(e):
                        errors += 1
                        say("WMI hiccup (%d): %s" % (errors, e))
                        time.sleep(2)
                        if errors >= 3:
                            try:
                                wmi = wmi_connect()
                                watcher = self._subscribe(wmi)
                                say("WMI reconnected")
                                errors = 0
                            except pywintypes.com_error as e2:
                                say("WMI reconnect failed: %s" % (e2,))
                                time.sleep(10)
                if self.catalog_changed.is_set():
                    self.catalog_changed.clear()
                    self.refresh_catalog()
                if time.time() - last_snap > 30:
                    last_snap = time.time()
                    self.snapshot_idle_logs()
                    self.refresh_catalog()
                    self.sessions = {k: s for k, s in self.sessions.items() if not s.done}
        except KeyboardInterrupt:
            pass
        say("stopping; finishing open sessions...")
        for s in list(self.sessions.values()):
            s.stop()
        for s in list(self.sessions.values()):
            s.join(timeout=600)


def main(argv):
    if len(argv) >= 2 and argv[0] == "analyze":
        import json
        for f in argv[1:]:
            r = minidump.analyze_crash_folder(f)
            print(json.dumps(r, indent=2, default=str))
            print("=>", minidump.one_line(r))
        return
    import win32event
    import winerror
    import win32api
    mutex = win32event.CreateMutex(None, False, "Local\\BugEyedV1")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        print("Bug-Eyed is already running.")
        time.sleep(4)
        return
    import ctypes
    ctypes.windll.kernel32.SetConsoleTitleW("Bug-Eyed v1")
    Monitor().run()
    del mutex


if __name__ == "__main__":
    main(sys.argv[1:])
