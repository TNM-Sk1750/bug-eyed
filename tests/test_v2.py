"""v2 checks on this PC's real records, without touching any of them.

    .venv\\Scripts\\python.exe tests\\test_v2.py
"""
import os
import shutil
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="bugeyed_v2_")
os.environ["BUGEYED_DATA"] = TMP
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bugeyed import ai, eventlog, gui_data, launchers, monitor, report, util, xboxwatch  # noqa: E402

bad = []


def check(name, ok, info=""):
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else "  -> %s" % (info,)))
    if not ok:
        bad.append(name)


cfg = util.load_config()
t = time.time()
cat = launchers.Catalog(cfg)
check("catalogue reads every launcher quickly and quietly", time.time() - t < 5 and not cat.problems, cat.problems)
want = {r"D:\Diablo IV\Diablo IV.exe": ("Diablo IV", "Battle.net"), r"C:\Call of Duty\_retail_\cod.exe": ("Call of Duty", "Battle.net"),
        r"G:\World of Warcraft\_retail_\Wow.exe": ("World of Warcraft", "Battle.net"), r"G:\Apex\r5apex.exe": ("Apex Legends", "EA app"),
        "D:\\XboxGames\\No Man's Sky\\Content\\Binaries\\NMS.exe": ("No Man's Sky", "Xbox / Microsoft Store"),
        r"C:\Program Files (x86)\Roberts Space Industries\StarCitizen\PTU\Bin64\StarCitizen.exe": ("Star Citizen", "RSI Launcher"),
        r"C:\Program Files (x86)\Steam\steamapps\common\Verse Project Playtest\ProjectVerse.exe": ("Verse Project Playtest", "Steam"),
        r"C:\Games\rocketleague\Binaries\Win64\RocketLeague.exe": ("Rocket League", "Epic Games")}
for path, (name, launcher) in want.items():
    hit = cat.identify(path)
    check("finds %s (%s)" % (name, launcher), hit and hit[0] == name and hit[2] == launcher, hit)
for path in (r"D:\Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor.exe", r"C:\Program Files (x86)\Battle.net\Battle.net.exe", r"C:\Program Files (x86)\Ubisoft\Ubisoft Game Launcher\UbisoftConnect.exe",
             r"C:\Program Files (x86)\Steam\steam.exe", r"C:\XboxGames\GameSave\x.exe", r"C:\Windows\notepad.exe"):
    check("ignores " + os.path.basename(path), cat.identify(path) is None, cat.identify(path))

from bugeyed import logs  # noqa: E402
check("login codes in game logs are hidden", logs.redact("Command line: -AUTH_PASSWORD=89c5abcdef01 -AUTH_TYPE=exchangecode") ==
      "Command line: -AUTH_PASSWORD=<hidden> -AUTH_TYPE=exchangecode" and "<hidden>" in logs.redact('DSRToken="eyJhbGciOi"'))
check("ordinary warnings stay as they are", logs.redact("Warning: texture pool 95% full") == "Warning: texture pool 95% full")
check("Bug-Eyed's own files are never a game log", logs.is_ours(os.path.join(util.SESSIONS, "Verse", "x", "session.log")) and
      not logs.is_ours(r"C:\Users\Player\Documents\My Games\Rocket League\TAGame\Logs\Launch.log"))
own = os.path.join(util.SESSIONS, "Verse Project Playtest", "2026", "session.log")
os.makedirs(os.path.dirname(own))
open(own, "w").write("x")
check("log search skips our own folder", own.lower() not in [k.lower() for k in logs.scan_logs([util.ROOT], 0)])
m = monitor.Monitor()
m.refresh_catalog()
check("Monitor uses the catalogue", m.catalog is not None and m.index is not None)
m.index.ready.wait(120)
check("anti-cheat hidden path: StarCitizen.exe by name", m.identify({"name": "StarCitizen.exe", "path": "", "cmdline": "", "pid": 1}) ==
      ("Star Citizen", r"C:\Program Files (x86)\Roberts Space Industries\StarCitizen"))
first_index = m.index
m.refresh_catalog()
check("an unchanged game list isn't indexed again", m.index is first_index)
m.index = monitor.ExeIndex([], previous=first_index)
m.index.ready.clear()
m.index.previous = first_index
t = time.time()
check("the old index answers while a new one is built", m.index.find("StarCitizen.exe") and time.time() - t < 1)
m.index = first_index
check("path given: Diablo IV", m.identify({"name": "Diablo IV.exe", "path": r"D:\Diablo IV\Diablo IV.exe", "cmdline": "", "pid": 1}) ==
      ("Diablo IV", r"D:\Diablo IV"))
check("shader pre-build is not a game session", not monitor.is_main_proc({"name": "StarCitizen.exe", "cmdline": "StarCitizen.exe -PSOCacheGen"}, m.cfg))
m.cfg["ignore_install_folders"] = m.cfg["ignore_install_folders"] + ["diablo iv"]
check("ignore list still works", m.identify({"name": "Diablo IV.exe", "path": r"D:\Diablo IV\Diablo IV.exe", "cmdline": "", "pid": 1}) is None)

# Xbox watch on the real Windows records, filed into a throwaway folder
import threading  # noqa: E402
w = xboxwatch.XboxWatch(threading.Event())
t = time.time()
w.check()
days = gui_data.list_sessions(xboxwatch.NAME) if os.path.isdir(os.path.join(util.SESSIONS, xboxwatch.NAME)) else []
check("Xbox watch files the last two weeks in %.0f s" % (time.time() - t), len(days) > 0, days)
tot = {}
for d in days:
    s = gui_data.session_details(xboxwatch.NAME, d["id"])
    for k, v in (s["summary"].get("counts") or {}).items():
        tot[k] = tot.get(k, 0) + v
    ok = s["kind"] in ("crash", "trouble") and s["diagnosis_md"] is None and s["captured"]
    if not ok:
        check("day %s readable" % d["id"], False, s["kind"])
print("      totals over %d days: %s" % (len(days), tot))
check("finds the Gaming Services freezes and crashes", tot.get("freeze", 0) > 0 and tot.get("crash", 0) > 0, tot)


def snapshot():
    return {d["id"]: [open(os.path.join(util.SESSIONS, xboxwatch.NAME, d["id"], f), encoding="utf-8").read() for f in ("session.log", "crashes.json", "summary.json")]
            for d in days}


before = snapshot()
os.remove(xboxwatch.STATE_FILE)  # as if nothing had been saved: everything is read again
xboxwatch.XboxWatch(threading.Event()).check()
check("reading everything again counts nothing twice", snapshot() == before)

# an error half way: nothing lost, nothing doubled
shutil.rmtree(os.path.join(util.SESSIONS, xboxwatch.NAME))
os.remove(xboxwatch.STATE_FILE)
real, calls = report.write_report, []


def flaky(*a, **k):
    calls.append(1)
    if len(calls) == 3:
        raise OSError("disk hiccup")
    return real(*a, **k)


report.write_report = flaky
w = xboxwatch.XboxWatch(threading.Event())
try:
    w.check()
    check("a failed day is reported", False)
except OSError:
    check("a failed day is reported", True)
check("and isn't remembered as done", not os.path.exists(xboxwatch.STATE_FILE))
w.check()
check("the next round repairs it exactly", snapshot() == before)
report.write_report = real

# asking the AI about a day keeps its numbers and history
day = os.path.join(util.SESSIONS, xboxwatch.NAME, days[0]["id"])
files = [open(os.path.join(day, f), encoding="utf-8").read() for f in ("summary.json", "crash_history.json")]
ai.ask = lambda prompt, cfg=None: (prompts.append(prompt), ("=== DIAGNOSIS ===\nX-ANSWER\n=== BUG REPORT ===\ny", None))[1]
prompts = []
check("Ask works on an Xbox day", report.rebuild(day, say=lambda m: None)[1] == "ok" and "not a game session" in prompts[0])
check("Ask leaves the day's data alone", files == [open(os.path.join(day, f), encoding="utf-8").read() for f in ("summary.json", "crash_history.json")])
md = open(os.path.join(day, "REPORT.md"), encoding="utf-8").read()
check("report has no game-only lines", "None" not in md.split("## ")[0] and "X-ANSWER" in md, md[:400])
eventlog.query = lambda *a: None
w3 = xboxwatch.XboxWatch(threading.Event())
was = dict(w3.read_until)
w3.check()
check("an unreadable Windows log is tried again, not skipped", w3.read_until == was)
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + ("%d FAILED: %s" % (len(bad), bad) if bad else "ALL PASSED"))
sys.exit(1 if bad else 0)
