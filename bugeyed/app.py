"""Bug-Eyed: the game watcher, its tray icon and its window, in one program.

    Bug-Eyed.exe            start (or bring up) the window
    Bug-Eyed.exe --quiet    start in the tray only (used by 'Start with Windows')
    Bug-Eyed.exe --quit     ask a running Bug-Eyed to finish up and close

A crash never opens the window: it only turns the tray eye red and shows a notification.
"""
import ctypes
import os
import sys
import threading
import time
import traceback

from .util import SESSIONS, SETTINGS_DIR, VIEWER, load_json

VERSION = "2.3.1"
ERROR_LOG = os.path.join(SETTINGS_DIR, "errors.log")
MUTEX_NAME, SHOW_EVENT, QUIT_EVENT = "Local\\BugEyedV1", "Local\\BugEyedShow", "Local\\BugEyedQuit"


def log_error(text):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write("%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass


def message_box(text):
    ctypes.windll.user32.MessageBoxW(None, text, "Bug-Eyed", 0x40)


class App:
    def __init__(self, show=True):
        from PyQt6.QtCore import QObject, QTimer, pyqtSignal

        from . import monitor, shortcuts, window
        from .state import Activity, AppState

        class Signals(QObject):  # other threads (tray, watcher) -> the window's thread
            open = pyqtSignal()
            quit = pyqtSignal()
            bye = pyqtSignal()
        self.qt = window.make_app()
        self.activity = Activity()
        monitor.set_say_sink(self.activity.add)
        self.mon = monitor.Monitor()
        self.mon.on_session_done = self.on_session_done
        self.mon.on_xbox_crash = self.on_xbox_crash
        self.state = AppState(self.mon, self.activity)
        self.state.startup_get, self.state.startup_set = shortcuts.startup_enabled, shortcuts.set_startup
        self.window = window.Window(self.state, self.told_still_watching)
        self.sig = Signals()
        self.sig.open.connect(self.window.open)
        self.sig.quit.connect(self.begin_quit)
        self.sig.bye.connect(lambda: self.qt.exit(0))  # only ever from the window's own thread, or Qt locks up
        self.tray = self.mon_thread = None
        self.quitting, self.show = False, show
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.ticks = 0

    # --- watcher thread (restarts itself if it dies)
    def run_monitor(self):
        delay = 20
        while not self.mon.stop_event.is_set():
            self.state.monitor_state, self.state.monitor_error = "watching", None
            self.state.changed()
            try:
                self.mon.run()  # initialises COM/WMI in this thread
                break
            except Exception as e:
                self.state.monitor_state = "stopped"
                self.state.monitor_error = "%s (trying again in %d s)" % (e, delay)
                self.activity.add("!! The watcher stopped because of an error: %r. Restarting in %d seconds." % (e, delay))
                log_error(traceback.format_exc())
                self.state.changed()
                if self.mon.stop_event.wait(delay):
                    break
                delay = min(delay * 2, 300)
        self.state.monitor_state = "stopped"
        self.state.changed()

    def on_session_done(self, session):
        s = load_json(os.path.join(session.dir, "summary.json"), {})
        how = (s.get("how_it_ended") or "").lower()
        if how.startswith("crashed") or "probably crashed" in how:
            self.state.mark_unseen(session.dir)
            self.notify("%s crashed - report ready" % session.key, "Bug-Eyed saved what happened. Click here when you're ready to look.", True)
        elif (s.get("minutes") or 0) >= 2:
            self.notify("%s closed - report ready" % session.key, "No crash this time. The report is in Bug-Eyed.")
        self.refresh_tray()

    def on_xbox_crash(self, day_folders):
        for d in day_folders:
            self.state.mark_unseen(d)
        if not self.state.live_sessions():  # never pop up over a game
            self.notify("The Xbox app or Gaming Services crashed", "Windows filed a crash report. Bug-Eyed saved it under Xbox app and Gaming Services.", True)
        self.refresh_tray()

    def notify(self, title, text, warning=False):
        if self.tray and not self.quitting:
            self.tray.notify(title, text, warning)

    def told_still_watching(self):
        self.notify("Bug-Eyed is still watching", "Click the eye by the clock to open it again. Right-click the eye to quit.")

    def refresh_tray(self):
        if not self.tray or self.quitting:
            return
        st = self.state.status()
        m, n = st["monitor"]["state"], len(st["unseen"])
        icon = "alert" if n or m == "stopped" else "paused" if m == "paused" else "game" if st["live"] else "watching"
        self.tray.set_state(icon, self.state.summary_line() + (" - %d new crash report%s" % (n, "" if n == 1 else "s") if n else ""))

    def toggle_pause(self):
        self.mon.paused = not self.mon.paused
        self.activity.add("Paused: new games won't be watched until you resume." if self.mon.paused else "Resumed watching for games.")
        self.refresh_tray()

    def tick(self):
        self.ticks += 1
        self.refresh_tray()
        if self.ticks % 10 == 0 and not self.quitting:  # every 30 s: explanations that waited for a game to close
            try:
                self.state.run_pending()
            except Exception:
                log_error(traceback.format_exc())

    # --- another Bug-Eyed.exe was started
    def listen(self, show_ev, quit_ev):
        import win32event
        while True:
            r = win32event.WaitForMultipleObjects([show_ev, quit_ev], False, win32event.INFINITE)
            if r == win32event.WAIT_OBJECT_0:
                self.sig.open.emit()
            else:
                self.sig.quit.emit()
                return

    # --- run / quit
    def run(self, show_ev, quit_ev):
        from .tray import Tray
        os.makedirs(SESSIONS, exist_ok=True)
        self.tray = Tray(self.sig.open.emit, lambda: os.startfile(SESSIONS), self.toggle_pause, self.sig.quit.emit,
                         is_paused=lambda: self.mon.paused).start()
        self.state.on_change.append(self.refresh_tray)
        self.mon_thread = threading.Thread(target=self.run_monitor, daemon=True, name="monitor")
        self.mon_thread.start()
        threading.Thread(target=self.listen, args=(show_ev, quit_ev), daemon=True, name="listen").start()
        self.activity.add("Bug-Eyed %s started." % VERSION)
        if self.show:
            self.window.open()
        self.timer.start(3000)
        self.qt.exec()

    def begin_quit(self):
        if self.quitting:
            return
        live = self.state.live_sessions()
        self.quitting = True
        self.window.timer.stop()
        self.window.hide()
        if live:
            self.tray.set_state(None, "Bug-Eyed: finishing the %s report before closing..." % live[0].key)
        self.mon.stop_event.set()

        def wait():
            self.mon_thread.join(660 if live else 15)
            self.tray.stop()
            self.sig.bye.emit()
        threading.Thread(target=wait, daemon=True).start()


def view_only(picture=None):
    """A package opened by a game's developer: shows the report, nothing else. No watcher, tray or AI."""
    from . import window
    from .state import Activity, AppState
    try:
        qt = window.make_app()
        qt.setQuitOnLastWindowClosed(True)
        w = window.Window(AppState(None, Activity(path=None)))
        if picture:  # test: draw every page into picture files without showing a window
            from PyQt6.QtCore import Qt
            from PyQt6.QtTest import QTest
            w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.open()
        if picture:
            w.resize(1400, 940)
            for n, page in enumerate([w.route, ("session", (w.route[1][0], w.games and window.gui_data.list_sessions(w.route[1][0])[0]["id"]))]):
                w.go(page[0], *page[1])
                for f in w.page.findChildren(window.Fold)[-2:]:
                    f.toggle()
                QTest.qWait(500)
                w.resize(1400, min(5000, w.page.sizeHint().height() + 60))
                QTest.qWait(500)
                w.grab().save("%s_%d.png" % (picture, n))
            os._exit(0)
        qt.exec()
    except Exception as e:
        message_box("This report couldn't be opened: %s\n\nMake sure the whole zip was unpacked first. "
                    "The raw crash files are in the Report folder." % e)
    os._exit(0)


def self_check(out):
    """Bug-Eyed.exe --check <file>: proves the built program has every Windows piece it needs."""
    import json
    import tempfile

    from . import ai, eventlog, metrics, monitor, shortcuts, util
    res = {"data": util.ROOT, "startup": shortcuts.startup_dir()}

    def t(name, fn):
        try:
            res[name] = fn()
        except Exception as e:
            res[name] = "FAILED %r" % e
    tmp = tempfile.mkdtemp()
    t("shortcut", lambda: (shortcuts.set_startup(True, tmp), shortcuts.read_shortcut(os.path.join(tmp, "Bug-Eyed.lnk")), shortcuts.set_startup(False, tmp))[1])
    t("encrypt", lambda: ai._decrypt(ai._encrypt("ok")))
    t("wmi", lambda: monitor.system_info(monitor.wmi_connect()))
    t("eventlog", lambda: len(eventlog.query("System", time.time() - 86400) or []))
    t("metrics", lambda: sorted(metrics.Sampler().sample([os.getpid()]) or {}))
    t("ai", lambda: {k: v["text"] for k, v in ai.overview()["status"].items()})
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)


def main(argv):
    if "--check" in argv:
        return self_check(argv[argv.index("--check") + 1])
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if VIEWER:
        return view_only(argv[argv.index("--picture") + 1] if "--picture" in argv else None)
    sys.excepthook = lambda *a: log_error("".join(traceback.format_exception(*a)))
    threading.excepthook = lambda a: log_error("".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    import win32api
    import win32event
    import winerror
    mutex = win32event.CreateMutex(None, False, MUTEX_NAME)
    running = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
    show_ev = win32event.CreateEvent(None, False, False, SHOW_EVENT)
    quit_ev = win32event.CreateEvent(None, False, False, QUIT_EVENT)
    if running or "--quit" in argv:
        if running and "--quit" in argv:
            win32event.SetEvent(quit_ev)
        elif running and "--quiet" not in argv:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let the running one come to the front
            win32event.SetEvent(show_ev)
        return
    try:
        App(show="--quiet" not in argv).run(show_ev, quit_ev)
    except Exception:
        log_error(traceback.format_exc())
        message_box("Bug-Eyed couldn't start. Details are in Documents\\Bug-Eyed\\Settings\\errors.log.")
    finally:
        del mutex
        os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1:])
