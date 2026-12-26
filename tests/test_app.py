"""Drives the real window without showing it (nothing appears on screen), on copies of real sessions.

    .venv\\Scripts\\python.exe tests\\test_app.py <folder with Reports\\ and Settings\\games\\> [--ask]
"""
import json
import os
import shutil
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="bugeyed_test_")
for sub in ("Reports", os.path.join("Settings", "games")):
    shutil.copytree(os.path.join(sys.argv[1], sub), os.path.join(TMP, sub))
os.environ["BUGEYED_DATA"] = TMP
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QPushButton  # noqa: E402

from bugeyed import ai, gui_data, report, shortcuts, state, util, widgets, window  # noqa: E402
from fakes import FakeMonitor  # noqa: E402

SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_shots")
VERSE, SID = "Verse Project Playtest", "2026-12-11_17-53-39"
bad, errors = [], []
sys.excepthook = lambda *a: (errors.append(repr(a[1])), sys.__excepthook__(*a))


def check(name, ok, info=""):
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else "  -> %s" % (info,)))
    if not ok:
        bad.append(name)


assert util.ROOT == TMP and util.CONFIG.startswith(TMP)
app = window.make_app()
opened, signed = [], []
answer, yes = [], [True]
window.ask = lambda parent, text, *a: (answer.append(text), yes[0])[1]
ai.sign_in = signed.append
real_ask = ai.ask
mon = FakeMonitor(live=False)
st = state.AppState(mon, state.Activity())
st.monitor_state = "watching"
st.open_folder_fn = opened.append
sd = os.path.join(TMP, "startup")
os.makedirs(sd)
st.startup_get, st.startup_set = (lambda: shortcuts.startup_enabled(sd)), (lambda on: shortcuts.set_startup(on, sd))
st.mark_unseen(gui_data.session_dir(VERSE, SID))
closed = []
w = window.Window(st, lambda: closed.append(1))
w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
w.open()
scr = [s for s in app.screens() if s != app.primaryScreen()]
check("opens on the other screen", not scr or scr[0].geometry().contains(w.geometry().center()), w.geometry())
if scr:  # as on 2026-12-18: it had ended up on the main screen; hidden and reopened, it must go back
    w.hide()
    w.move(app.primaryScreen().geometry().center())
    w.open()
    QTest.qWait(200)
    check("reopened from the main screen, it moves to the other one", scr[0].geometry().contains(w.geometry().center()), w.geometry())
w.resize(1400, 940)


def wait(cond, secs=60):
    t = time.time()
    while not cond() and time.time() - t < secs:
        QTest.qWait(50)
    return cond()


def shot(name, full=False):
    QTest.qWait(250)
    size = w.size()
    if full:
        w.resize(size.width(), min(6000, w.page.sizeHint().height() + 60))
        QTest.qWait(250)
    w.grab().save(os.path.join(SHOTS, name + ".png"))
    w.resize(size)
    QTest.qWait(50)


def press(text):
    for b in w.page.findChildren(QPushButton):
        if b.text() == text and b.isEnabled() and not b.isHidden():
            QTest.mouseClick(b, Qt.MouseButton.LeftButton)
            return True
    return False


def texts():
    from PyQt6.QtWidgets import QLabel
    return " | ".join(getattr(x, "full", x.text()) for x in w.page.findChildren(QLabel))


os.makedirs(SHOTS, exist_ok=True)
check("overview shows the new crash", "New crash reports" in texts())
shot("00_overview")
check("pause button", press("Pause watching") and mon.paused and "Paused" in w.pill_text.text(), w.pill_text.text())
check("resume button", press("Resume watching") and not mon.paused)
w.go("game", VERSE)
check("game page", "Crash history" in texts() and "Already ruled out" in texts())
shot("02_game", True)
check("open game folder", press("Open this game's folder") and opened[-1].endswith(VERSE))
w.go("session", VERSE, SID)
p = w.page
check("session page", "It happened inside amdxc64.dll" in texts() and "Explained by Claude" in texts(), texts()[:400])
check("opening a report clears NEW", not st.unseen)
shot("03_session", True)
check("crash + session folder buttons", press("Open crash folder") and "UECC" in opened[-1] and press("Open session folder") and opened[-1].endswith(SID), opened)
folds = p.findChildren(widgets.Fold)
for f in folds:
    f.toggle()
check("all fold-outs open", len(folds) == 4 and all(f.body is not None for f in folds))
shot("03b_session_open", True)
n0 = len(report.player_notes(p.dir))
p.note.setPlainText("TEST NOTE it crashed at 86%")
check("save note", press("Save note") and report.player_notes(p.dir)[-1]["text"].startswith("TEST NOTE"))
p.del_note(n0, report.player_notes(p.dir)[n0])
check("delete note", len(report.player_notes(p.dir)) == n0)
p.bug.setPlainText("EDITED <b>by</b> test")
yes[0] = False
w.go("home")
check("unsaved changes are protected", w.route[0] == "session" and "bug report" in answer[-1])
yes[0] = True
check("save bug report", press("Save changes") and "EDITED" in open(os.path.join(p.dir, "bug_report_draft.md"), encoding="utf-8").read())
ai.ask = lambda prompt, cfg=None: (time.sleep(1), ("=== DIAGNOSIS ===\nFAKE ANSWER ![x](file:///C:/x.png) <img src=x>\n=== BUG REPORT ===\nfake", None))[1]
check("ask button starts", press("Ask Claude") and not w.page.ask_btn.isEnabled())
check("new explanation appears by itself", wait(lambda: "FAKE ANSWER" in (w.page.d["diagnosis_md"] or ""), 30))
ai.ask = lambda prompt, cfg=None: (None, "Claude: no internet")
press("Ask Claude")
wait(lambda: not st.job_for(p.dir) or st.job_for(p.dir)["state"] != "running", 20)
QTest.qWait(2500)
check("a failed answer keeps the old one", "FAKE ANSWER" in (w.page.d["diagnosis_md"] or ""))

ai.ask = lambda prompt, cfg=None: ("ready", None)
w.go("settings")
check("AI list loads", wait(lambda: w.page.over is not None, 60))
check("Claude is the default", w.page.over["provider"] == "claude" and "in use" in texts())
shot("04_settings", True)
for pid in ("local", "chatgpt", "gemini", "api"):
    w.page.choose(pid)
    shot("05_ai_" + pid)
real_over, real_install, asked = w.page.over, ai.install, []
ai.install = asked.append
w.page.over = dict(real_over, status={p: {"state": "missing", "text": "Not installed on this PC"} for p in real_over["status"]})
for pid, tool in (("claude", "Claude Code"), ("chatgpt", "OpenAI's Codex"), ("gemini", "Google's Antigravity CLI"), ("local", "Ollama")):
    w.page.pick = pid
    w.page.draw_ai()
    check("install button for " + pid, press("Install " + tool) and asked[-1] == pid)
    shot("05_install_" + pid)
w.page.over, ai.install = real_over, real_install
w.page.choose("api") if w.page.pick != "api" else w.page.draw_ai()
w.page.url.setText("http://example.com/v1")
w.page.model.setText("m")
w.page.key.setText("SECRET-1")
w.page.save_ai()
check("online address without https refused", not os.path.exists(util.CONFIG) or "example.com" not in open(util.CONFIG).read())
w.page.url.setText("https://example.com/v1")
w.page.save_ai()
check("service saved, key encrypted", wait(lambda: w.page.over["provider"] == "api" and w.page.over["has_key"], 60) and
      "SECRET-1" not in open(util.CONFIG).read() + open(ai.KEY_FILE).read())
check("test result shown", wait(lambda: "It works" in texts(), 20), texts()[-300:])
w.page.choose("claude")
check("get my code button", press("Get my code") and signed[-1] == "claude_long")
w.page.tok.setText("hello")
press("Save code")
check("wrong code refused", not os.path.exists(ai.TOKEN_FILE))
fake = "sk-ant-oat01-" + "FAKE_" * 18
w.page.tok.setText(fake)
press("Save code")
check("code saved encrypted, Claude in use again", os.path.exists(ai.TOKEN_FILE) and fake not in open(ai.TOKEN_FILE).read() and
      wait(lambda: w.page.over["provider"] == "claude" and w.page.over["status"]["claude"].get("long"), 60))
w.page.drop_token()
check("code removed", not os.path.exists(ai.TOKEN_FILE))
wait(lambda: not w.page.over["status"]["claude"].get("long"), 60)
spin = w.page.fields["sample_seconds"][1]
spin.setValue(7)
w.page.fields["ignore_exes"][1].setPlainText("crashreportclient\nMyHelper.exe")
press("Save settings")
cfg = json.load(open(util.CONFIG, encoding="utf-8"))
check("settings saved and used", cfg.get("sample_seconds") == 7 and cfg.get("ignore_exes") == ["crashreportclient", "myhelper"] and mon.cfg["sample_seconds"] == 7, cfg)
w.page.startup.setChecked(True)
check("start with Windows on", shortcuts.startup_enabled(sd) and shortcuts.read_shortcut(os.path.join(sd, "Bug-Eyed.lnk"))["args"] == "--quiet")
w.page.startup.setChecked(False)
check("start with Windows off", not shortcuts.startup_enabled(sd))
for n in (("home",), ("game", VERSE), ("session", VERSE, SID), ("settings",)):
    w.go(*n)
    QTest.qWait(150)
    check("nothing runs off the right edge: " + n[0], w.page.minimumSizeHint().width() <= w.area.viewport().width(), w.page.minimumSizeHint().width())
w.go("settings")
w.page.eye.setChecked(False)
check("bug-eye view off", not w.root.on and json.load(open(util.CONFIG, encoding="utf-8"))["bug_eye_view"] is False)
shot("07_plain")
w.page.eye.setChecked(True)
check("bug-eye view on again", w.root.on)
t0 = time.time()
w.root.key = None
w.root.redraw()
print("      bug-eye drawing time: %d ms" % ((time.time() - t0) * 1000))
check("launchers card filled", wait(lambda: "Battle.net" in texts() and "Diablo IV" in texts(), 30), texts()[:300])
shot("04b_settings_launchers", True)
from bugeyed import xboxwatch  # noqa: E402
import threading  # noqa: E402
xboxwatch.XboxWatch(threading.Event()).check()
w.tick(True)
xdays = gui_data.list_sessions(xboxwatch.NAME)
w.go("game", xboxwatch.NAME)
check("Xbox entry in the game list, no package button", xboxwatch.NAME in [g["folder"] for g in w.games] and
      not any(b.text() == "Package for the developers" for b in w.page.findChildren(QPushButton)))
w.go("session", xboxwatch.NAME, xdays[0]["id"])
check("Xbox day page shows its counts", "Freezes / stuck starts" in texts() and "black screen" in texts(), texts()[:300])
shot("08_xbox_day", True)
w.go("activity")
shot("06_activity")
live = FakeMonitor(live=True)
mon.sessions = live.sessions
w.go("home")
w.tick(True)
check("live page", "What Bug-Eyed is doing right now" in texts() and "Watching" in w.pill_text.text(), w.pill_text.text())
check("live page shows the connection", w.page.live_ui[0]["net"].isVisibleTo(w.page) and len(w.page.live_ui[0]["net"].chart.series[0][2]) == 600)
shot("01_live", True)
mon.sessions = {}
w.tick(True)
check("back to idle by itself", "Waiting for a game" in texts())
for i in range(30):  # hammer page changes
    w.go(*[("home",), ("game", VERSE), ("session", VERSE, SID), ("settings",), ("activity",)][i % 5])
    QTest.qWait(15)
w.close()
check("X only hides it", closed and not w.isVisible())
if "--ask" in sys.argv:
    ai.ask = real_ask
    w.open()
    w.go("session", VERSE, SID)
    press("Ask Claude")
    ok = wait(lambda: (st.job_for(p.dir) or {}).get("state") != "running", 300)
    QTest.qWait(2500)
    check("real Claude answer through the window", st.job_for(p.dir)["state"] == "done" and w.page.d["diagnosis_by"] == "Claude" and "FAKE" not in w.page.d["diagnosis_md"] and len(w.page.d["diagnosis_md"]) > 500, w.page.d["diagnosis_md"])
ai.ask = lambda prompt, cfg=None: (time.sleep(2), ("=== DIAGNOSIS ===\nx\n=== BUG REPORT ===\ny", None))[1]
import threading  # noqa: E402
asked = []
threading.Thread(target=lambda: asked.append(report.rebuild(p.dir, say=lambda m: None)[1])).start()
time.sleep(1)
before = len(st.jobs)
st.jobs.clear()
st.run_pending()
check("no second question while a report is being written", report.being_written(p.dir) and not st.jobs)
wait(lambda: asked, 20)
check("and it frees up again", asked == ["ok"] and not report.being_written(p.dir))
check("no hidden errors", not errors, errors)
shutil.rmtree(TMP, ignore_errors=True)
print("\n%s" % ("%d FAILED: %s" % (len(bad), bad) if bad else "ALL PASSED"), flush=True)
os._exit(1 if bad else 0)
