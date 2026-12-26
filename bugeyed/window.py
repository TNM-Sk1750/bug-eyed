"""Bug-Eyed's window: a native Qt program window. No browser, no web page, no server."""
import ctypes
import os
import sys
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QMainWindow, QMessageBox, QRadioButton,
                             QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from . import ai, bugeye, gui_data, launchers, package, plain, xboxwatch
from .state import norm
from .util import FROZEN, ROOT, VIEWER, load_config, load_json, shell_folder
from .widgets import (BLUE, FAINT, GREEN, MUTED, ORANGE, QSS, RED, TEAL, YELLOW, Box, Edit, Elide, Flow, Fold, NoWheel, Row, Toast,
                      background, badge, banner, busy_card, button, clear, eye, fill_charts, grid, hbox, heading, kind_badge,
                      label, mem_card, net_card, fill_net, stat, table)

VIEW = load_json(os.path.join(ROOT, "viewer.json"), {}) if VIEWER else {}
def count(g):
    """'3 sessions', or '13 days' for the Xbox watch."""
    unit = "day" if g["folder"] == xboxwatch.NAME else "session"
    return "%d %s%s" % (g["sessions"], unit, "" if g["sessions"] == 1 else "s")


SEV = {"CRITICAL": RED, "ERROR": "#ff8a80", "WARNING": ORANGE}


def ask(parent, text, yes="Yes", no="Cancel"):
    m = QMessageBox(parent)
    m.setWindowTitle("Bug-Eyed")
    m.setTextFormat(Qt.TextFormat.PlainText)
    m.setText(text)
    y = m.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    m.setDefaultButton(m.addButton(no, QMessageBox.ButtonRole.RejectRole))
    m.exec()
    return m.clickedButton() is y


class Page(QWidget):
    """One screen. refresh() runs about every two seconds while it is showing."""

    def __init__(self, win):
        super().__init__()
        self.setObjectName("page")
        self.win, self.st = win, win.state
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(34, 26, 34, 34)
        self.v.setSpacing(16)

    def title(self, text, sub=None, *crumbs):
        plate = Box(name="head", pad=12, spacing=4)
        self.v.addWidget(plate)
        if crumbs:
            items = []
            for name, go in crumbs:
                items += [button(name, go, "link") if go else label(name, 13, MUTED, wrap=False), label("›", 13, FAINT, wrap=False)]
            plate.add(hbox(*items[:-1], spacing=4))
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(label(text, 28, bold=True))
        if sub:
            head.addWidget(label(sub, color="#b4c0cc"))
        plate.add(head)

    def add(self, *items):
        for i in items:
            (self.v.addWidget if isinstance(i, QWidget) else self.v.addLayout)(i)

    def refresh(self, status):
        pass

    def may_leave(self):
        return True

    def open_folder(self, kind, game=None, sid=None, index=0):
        try:
            self.st.open_folder_fn(gui_data.folder_for(kind, game, sid, index))
        except Exception as e:
            self.win.toast.say(str(e), True)


def activity_into(layout, items):
    clear(layout)
    if not items:
        layout.addWidget(label("Nothing yet.", color=MUTED))
    for a in items:
        h = QHBoxLayout()
        t = label(a["time"], 13, FAINT, wrap=False)
        t.setFixedWidth(70)
        h.addWidget(t, 0, Qt.AlignmentFlag.AlignTop)
        h.addWidget(label(a["text"], color=RED if a["level"] == "problem" else None), 1)
        layout.addLayout(h)


def lines_into(layout, lines, empty, limit=400):
    clear(layout)
    if not lines:
        layout.addWidget(label(empty, color=MUTED))
    for l in lines[:limit]:
        c = SEV.get(l["severity"], MUTED)
        h = QHBoxLayout()
        h.setSpacing(12)
        for text, w, col in ((l["time"], 64, FAINT), (plain.SOURCES.get(l["source"], l["source"]), 92, c)):
            x = label(text, 13, col, wrap=False)
            x.setFixedWidth(w)
            h.addWidget(x, 0, Qt.AlignmentFlag.AlignTop)
        h.addWidget(label(l["text"], 13, c, select=True), 1)
        layout.addLayout(h)
    if len(lines) > limit:
        layout.addWidget(label("... and %d more. The rest are in session.log in the session folder." % (len(lines) - limit), color=MUTED))


# ---------------------------------------------------------------- overview / live
class Home(Page):
    def __init__(self, win):
        super().__init__(win)
        self.sig, self.live_ui, self.act, self.act_id = None, [], None, None
        self.refresh(self.st.status())

    def refresh(self, s):
        sig = repr([(l["folder"], l["id"]) if "id" in l else l for l in s["live"]] or (s["unseen"], s["monitor"]["state"], self.win.games_sig))
        if sig != self.sig:
            self.sig, self.live_ui, self.act_id = sig, [], None
            clear(self.v)
            (self.build_live if s["live"] else self.build_idle)(s)
            self.v.addStretch(1)
        for l, ui in zip(s["live"], self.live_ui):
            self.update_live(l, ui)
        if self.act is not None and s["activity_last_id"] != self.act_id:
            self.act_id = s["activity_last_id"]
            activity_into(self.act, list(self.st.activity.items)[-6:][::-1])

    def activity_card(self):
        b = Box("Latest activity", right=[button("See all", lambda: self.win.go("activity"), "link")])
        self.act = QVBoxLayout()
        self.act.setSpacing(6)
        self.add(b.add(self.act))

    def build_idle(self, s):
        self.title("Overview", "Bug-Eyed watches quietly in the background. Start any game and it notices by itself.")
        if s["unseen"]:
            b = Box("New crash reports", tone="red", spacing=4)
            names = gui_data.profile_names()
            for u in s["unseen"]:
                r = Row()
                r.h.addWidget(label(names.get(u["game"], u["game"]), bold=True, wrap=False))
                r.h.addWidget(Elide(plain.sid_date(u["id"])), 1)
                r.h.addWidget(badge("NEW", "red"))
                r.clicked.connect(lambda u=u: self.win.go("session", u["game"], u["id"]))
                b.add(r)
            self.add(b)
        paused = s["monitor"]["state"] == "paused"
        b, h, v = Box(), QHBoxLayout(), QVBoxLayout()
        h.setSpacing(18)
        h.addWidget(eye(52), 0, Qt.AlignmentFlag.AlignTop)
        v.addWidget(label("Paused" if paused else "Waiting for a game to start", 19, bold=True))
        v.addWidget(label("When a game starts, Bug-Eyed records its memory, CPU and graphics use, and copies warnings and errors from the "
                          "game's log and from Windows. After the game closes it looks for crash files and asks your chosen AI to explain "
                          "what happened. It never touches the game itself, so it's safe with anti-cheat.", color=MUTED))
        v.addSpacing(6)
        v.addLayout(hbox(button("Resume watching" if paused else "Pause watching", self.win.toggle_pause)))
        h.addLayout(v, 1)
        self.add(b.add(h))
        b = Box("Your games", spacing=4)
        if not self.win.games:
            b.add(label("No games recorded yet. Start one and it will show up here.", color=MUTED))
        for g in self.win.games:
            r = Row()
            n = label(g["name"], bold=True, wrap=False)
            n.setMinimumWidth(230)
            r.h.addWidget(n)
            c = label(count(g), color=MUTED, wrap=False)
            c.setMinimumWidth(90)
            r.h.addWidget(c)
            r.h.addWidget(Elide(("Last played " + plain.short_date(g["last_session"]) if g["last_session"] else "") +
                                ("  ·  %d crashed" % g["crash_sessions"] if g["crash_sessions"] else "")), 1)
            if g["last_kind"]:
                r.h.addWidget(kind_badge(g["last_kind"]))
            r.clicked.connect(lambda g=g: self.win.go("game", g["folder"]))
            b.add(r)
        self.add(b)
        self.activity_card()

    def build_live(self, s):
        for l in s["live"]:
            ui = {"mins": badge("", "blue"), "doing": label(""), "path": label("", 13, MUTED), "ram": stat("Game RAM", "?", "ram"),
                  "vram": stat("Game VRAM", "?", "vram"), "gpu": stat("GPU busy", "?", "cpu"), "cpu": stat("CPU busy", "?", "cpu"),
                  "mem": mem_card("Memory"), "busy": busy_card("How busy the PC is"), "net": net_card("Your connection"), "counts": label("", 13, MUTED, wrap=False),
                  "lines": QVBoxLayout(), "last": None}
            self.add(Box(name="head", pad=12, spacing=4).add(
                hbox(label(l["game"], 28, bold=True, wrap=False), ui["mins"], spacing=14),
                label("Bug-Eyed is recording this game. The report appears by itself when the game closes.", color="#b4c0cc")))
            b, h, v = Box(), QHBoxLayout(), QVBoxLayout()
            h.setSpacing(18)
            h.addWidget(eye(52), 0, Qt.AlignmentFlag.AlignTop)
            for w in (label("What Bug-Eyed is doing right now", 19, bold=True), ui["doing"], ui["path"]):
                v.addWidget(w)
            v.addStretch(1)
            h.addLayout(v, 1)
            self.add(b.add(h), grid([ui["ram"], ui["vram"], ui["gpu"], ui["cpu"]], 4), grid([ui["mem"], ui["busy"]], 2), ui["net"])
            b = Box("Warnings and errors so far", "gamelog", right=[ui["counts"]])
            b.add(label("Copied from the game's log and Windows' Event Viewer. Most warnings are harmless; they matter if the game crashes.", 13, MUTED),
                  ui["lines"])
            self.add(b)
            self.live_ui.append(ui)
        self.activity_card()

    def update_live(self, l, ui):
        if "error" in l:
            ui["doing"].setText("Couldn't read this session: %s" % l["error"])
            return
        last = l["samples"][-1] if l["samples"] else {}
        ui["mins"].setText("game closed, writing report" if l["ending"] else plain.minutes(l["minutes"]))
        ui["doing"].setText(l["doing"])
        ui["path"].setText("Game log: " + l["log_path"] if l["log_path"] else "")
        for k in ("ram", "vram"):
            ui[k].value.setText(plain.mb(last.get(k)))
        for k in ("gpu", "cpu"):
            ui[k].value.setText(plain.pct(last.get(k)))
        ui["counts"].setText("%d from the game log, %d from Event Viewer" % (l["warn_count"], l["event_count"]))
        fill_charts(ui["mem"], ui["busy"], l["samples"])
        ui["net"].setVisible(bool(l.get("net")))
        fill_net(ui["net"], l.get("net") or [])
        if l["recent"] != ui["last"]:
            ui["last"] = l["recent"]
            lines_into(ui["lines"], l["recent"][::-1], "None so far, which is good.")


# ---------------------------------------------------------------- one game
def history_into(layout, hist, mark=False):
    if not hist or "crash_groups" not in hist:
        layout.addWidget(label("No crash history yet.", color=MUTED))
        return
    n, bid = hist["total_crashes_on_record"], hist.get("steam_build_id")
    layout.addWidget(label("%d crash%s on record on this PC. Steam last updated the game %s%s." % (
        n, "" if n == 1 else "es", plain.short_date(hist["game_last_updated_by_steam"]),
        " (build %s)" % bid if bid and bid != "unknown" else ""), 13, MUTED))
    if not hist["crash_groups"]:
        layout.addWidget(label("No crash files found for this game.", color=MUTED))
    for g in hist["crash_groups"]:
        mod = plain.module_of(g["example"])
        ex = plain.explain_module(mod)
        h, v = QHBoxLayout(), QVBoxLayout()
        c = label("%d×" % g["count"], 22, ORANGE, bold=True, wrap=False)
        c.setFixedWidth(52)
        h.addWidget(c, 0, Qt.AlignmentFlag.AlignTop)
        v.setSpacing(3)
        v.addWidget(label(plain.clean_crash(g["example"]), bold=True, select=True))
        if mark and g.get("this_session"):
            v.addLayout(hbox(badge("this session", "red")))
        if ex:
            v.addWidget(label("Where: %s, %s." % (mod, ex), color=MUTED))
        v.addWidget(label("First %s, last %s%s" % (plain.short_date(g["first"]), plain.short_date(g["last"]),
                                                   "  ·  graphics drivers: " + ", ".join(g["drivers"]) if g.get("drivers") else ""), color=MUTED))
        if g.get("after_game_update"):
            v.addWidget(label("%d of these since the last game update, so it's not fixed yet" % g["after_game_update"], color=ORANGE, bold=True))
        when = plain.when_after_start(g)
        if when:
            v.addWidget(label(when, color=MUTED))
        h.addLayout(v, 1)
        layout.addSpacing(4)
        layout.addLayout(h)
    if hist.get("proven_facts"):
        b = Box(name="inner", tone="yellow", pad=16, spacing=5)
        b.add(label("Already ruled out", 16, YELLOW, bold=True),
              label("The crash history proves these, so the AI won't suggest them again.", 13, MUTED))
        b.add(*[label("•  " + plain.fact(f)) for f in hist["proven_facts"]])
        layout.addSpacing(4)
        layout.addWidget(b)


def crash_into(v, c, buttons=()):
    m, cc = c.get("minidump") or {}, c.get("crash_context") or {}
    v.addLayout(table([
        ("Summary", c.get("one_line")), ("Crash folder", c.get("folder")), ("Files", ", ".join(c.get("files") or [])),
        ("Exception", "%s (%s)" % (m["exception_name"], m.get("exception_code", "")) if m.get("exception_name") else None),
        ("Faulting module", "%s + %s (v%s)" % (m["faulting_module"], m.get("faulting_offset", ""), m.get("faulting_module_version", "?"))
         if m.get("faulting_module") else None),
        ("Error message", cc.get("ErrorMessage")), ("Seconds after start", cc.get("SecondsSinceStart")), ("Engine", cc.get("EngineVersion")),
        ("Graphics API", cc.get("RHI.RHIName")), ("Graphics card", cc.get("RHI.AdapterName")),
        ("Driver", "%s (%s)" % (cc["RHI.UserDriverVersion"], cc.get("RHI.InternalDriverVersion", "")) if cc.get("RHI.UserDriverVersion") else None),
        ("Seen before", c.get("seen_before"))]))
    if cc.get("callstack_top"):
        v.addWidget(label("Top of the call stack", bold=True))
        v.addWidget(Flow(text="\n".join(cc["callstack_top"]), name="mono", max_height=320))
    if buttons:
        v.addLayout(hbox(*buttons))


class Game(Page):
    def __init__(self, win, game):
        super().__init__(win)
        g = gui_data.game_details(game, self.st.live_dirs(), self.st.unseen)
        self.sig = [(s["id"], s["kind"]) for s in g["sessions"]]
        self.game, hist = game, g["crash_history"]
        crashed = sum(s["kind"] in ("crash", "maybe") for s in g["sessions"])
        if VIEWER:
            self.title(g["name"], "Crash report from a player, made %s. This copy of Bug-Eyed only shows the report." % plain.short_date(VIEW["made"]))
        else:
            self.title(g["name"], "Every session Bug-Eyed recorded for this game, newest first.", ("Overview", lambda: win.go("home")), ("Game", None))
        self.add(grid([stat("Sessions recorded", len(g["sessions"])), stat("Sessions that crashed", crashed, color=RED if crashed else None),
                       stat("Crashes on record", hist["total_crashes_on_record"] if hist else "?", "dump"),
                       stat("Game last updated", plain.short_date(hist["game_last_updated_by_steam"]) if hist else "?", "update")], 4))
        self.pack_btn = button("Package for the developers", self.pack, "primary")
        b = Box("Days" if game == xboxwatch.NAME else "Sessions", right=[] if VIEWER or game == xboxwatch.NAME else [self.pack_btn, button("Open this game's folder", lambda: self.open_folder("game", game))], spacing=4)
        if not g["sessions"]:
            b.add(label("No sessions yet.", color=MUTED))
        for s in g["sessions"]:
            r = Row()
            w = label(plain.sid_date(s["id"]), bold=True, wrap=False)
            w.setMinimumWidth(190)
            m = label(plain.minutes(s["minutes"]) if s["minutes"] is not None else "", color=MUTED, wrap=False)
            m.setMinimumWidth(120)
            r.h.addWidget(w)
            r.h.addWidget(m)
            r.h.addWidget(Elide(plain.clean_crash(s["crashes"][0]) if s["crashes"] else "recording now..." if s["kind"] == "live" else ""), 1)
            if s["unseen"]:
                r.h.addWidget(badge("NEW", "red"))
            r.h.addWidget(kind_badge(s["kind"]))
            r.clicked.connect(lambda s=s: win.go("session", game, s["id"]))
            b.add(r)
        self.add(b)
        b = Box("Crash history", "dump")
        history_into(b.v, hist)
        self.add(b)
        if VIEWER:
            self.add(heading("Every crash, with its original files (%d)" % len(VIEW["crashes"])))
            for c in reversed(VIEW["crashes"]):
                def one(v, c=c):
                    crash_into(v, c, [button("Open these crash files", lambda: self.open_folder("package", index=c["copy"]))])
                    if c.get("left_out"):
                        v.addWidget(label("Left out because it was too big: " + ", ".join(c["left_out"]), color=MUTED))
                self.add(Fold("%s    %s" % (plain.short_date(c["when"]), plain.clean_crash(c["one_line"])[:130]), one))
        self.v.addStretch(1)

    def pack(self):
        if not ask(self, "This makes one zip on your Desktop for %s's developers, with:\n\n"
                   "  •  a view-only copy of Bug-Eyed\n  •  this game's sessions, explanations, bug report and your notes\n"
                   "  •  every original crash file this game left on your PC\n\n"
                   "Crash files can hold IDs the game stores about this PC or your account, so send it privately. "
                   "Nothing is sent by Bug-Eyed itself." % self.game, "Make the zip"):
            return
        prog = os.path.dirname(sys.executable) if FROZEN else os.environ.get("BUGEYED_PROGRAM", "")
        desk = shell_folder(16, os.path.expandvars(r"%USERPROFILE%\Desktop"))
        self.pack_btn.setEnabled(False)
        self.pack_btn.setText("Packaging...")

        def done(path, err):
            self.pack_btn.setEnabled(True)
            self.pack_btn.setText("Package for the developers")
            if err:
                return self.win.toast.say("Couldn't make it: %s" % err, True)
            self.st.activity.add("Package for the developers made: %s" % path)
            self.win.toast.say("It's on your Desktop: %s (%d MB)" % (os.path.basename(path), round(os.path.getsize(path) / 1e6)))
        background(lambda: package.build(self.game, desk, prog), done, self)

    def refresh(self, s):
        try:
            ss = gui_data.list_sessions(self.game, self.st.live_dirs(), self.st.unseen)
        except (OSError, ValueError):
            return
        if [(x["id"], x["kind"]) for x in ss] != self.sig:
            self.win.reload()


# ---------------------------------------------------------------- one session
class Session(Page):
    def __init__(self, win, game, sid):
        super().__init__(win)
        self.game, self.sid, self.dir = game, sid, gui_data.session_dir(game, sid)
        self.dirty, self.bug, self.watching, self.ask_btn = False, None, False, None
        d = self.d = gui_data.session_details(game, sid, self.st.live_dirs())
        s = d["summary"] or {}
        self.title(s.get("game") or d["name"], plain.sid_date(sid), *(() if VIEWER else (("Overview", lambda: win.go("home")),)),
                   (d["name"], lambda: win.go("game", game)), ("Session", None))
        if d["live"]:
            self.add(Box().add(hbox(kind_badge("live"), label("This game is running right now.", 17, wrap=False)),
                               label("The report appears here by itself when the game closes. Live charts are on the Overview page.", color=MUTED)))
            self.v.addStretch(1)
            return
        self.st.mark_seen(self.dir)
        if not s:
            self.add(Box().add(hbox(kind_badge("unknown"), label("This session never finished.", 17, wrap=False)),
                               label("Bug-Eyed was closed or the PC shut down before the game ended, so there is no report. The raw log is below.", color=MUTED)),
                     Fold("Bug-Eyed's own log for this session",
                          lambda v: v.addWidget(Flow(text=d["session_log"] or "(empty)", name="mono", max_height=600)), True))
            self.v.addStretch(1)
            return
        self.build(d, s)
        self.v.addStretch(1)
        self.refresh(None)

    def build(self, d, s):
        peaks, leaks = s.get("resource_peaks") or {}, s.get("memory_leak_check") or {}
        ram = leaks.get("game_ram_private_mb")
        b = Box(spacing=14)
        b.add(hbox(kind_badge(d["kind"])), label(plain.verdict(d), 16, select=True))
        if s.get("watch") == "xbox":
            n = s.get("counts") or {}
            b.add(grid([stat("Crashes", n.get("crash", 0), color=RED if n.get("crash") else None, boxed=False),
                        stat("Freezes / stuck starts", n.get("freeze", 0), boxed=False),
                        stat("Failed installs / updates", n.get("update", 0), boxed=False),
                        stat("Other warnings", n.get("other", 0), boxed=False)], 4))
        else:
            b.add(grid([stat("How long it ran", plain.minutes(s.get("minutes")), boxed=False),
                        stat("Most RAM used", plain.mb((peaks.get("game_ram_private_mb") or {}).get("peak")), "ram", boxed=False),
                        stat("Most video memory used", plain.mb((peaks.get("game_vram_mb") or {}).get("peak")), "vram", boxed=False),
                        stat("Memory leak?", plain.leak(ram), "leak", sub=(ram or {}).get("detail"), boxed=False),
                        stat("Game log", "None found" if s.get("game_log") == "not found" else os.path.basename(s.get("game_log") or "?"), "gamelog",
                             sub="This game may not write one." if s.get("game_log") == "not found" else None, boxed=False),
                        stat("Warnings / errors captured", len(d["captured"]), boxed=False)], 3))
        b.add(hbox(*([button("Open crash folder", lambda: self.open_folder("package", index=os.path.basename(d["crashes"][0].get("folder", ""))) if VIEWER
                           else self.open_folder("crash", self.game, self.sid, 0))] if d["crashes"] else []),
                   button("Open session folder", lambda: self.open_folder("session", self.game, self.sid))))
        self.add(b)

        self.ask_btn = button("Ask " + ai.name(), self.ask_ai, "primary")
        b = Box("What the AI thinks happened", "ai", right=[] if VIEWER else [self.ask_btn])
        if d["diagnosis_by"] and d["diagnosis_md"]:
            b.add(label("Explained by " + d["diagnosis_by"], 13, MUTED))
        self.ask_state = QVBoxLayout()
        b.add(self.ask_state)
        b.add(Flow(d["diagnosis_md"]) if d["diagnosis_md"] else label("No explanation for this session yet. Press the button to get one.", color=MUTED))
        self.add(b)

        if d["metrics"]:
            mem, busy = mem_card("Memory during the session"), busy_card("How busy the PC was")
            fill_charts(mem, busy, d["metrics"], ("game_ram_private_mb", "game_vram_mb", "game_gpu_pct", "game_cpu_pct"))
            self.add(grid([mem, busy], 2))
        if d["net"]:
            net = net_card("Your connection during the session", (s.get("connection") or {}).get("text"))
            fill_net(net, d["net"])
            self.add(net)

        b = Box("The player's notes" if VIEWER else "Your notes / answers", None if VIEWER else "notes")
        self.notes = QVBoxLayout()
        self.note = Edit("", "Type a note...", 3)
        if VIEWER:
            b.add(self.notes)
        else:
            b.add(label("Tell Bug-Eyed anything it doesn't know, like \"it crashed at 86% compiling shaders\" or \"happened right after I pressed Play\". "
                    "The AI uses it next time you press the Ask button.", color=MUTED))
            b.add(self.notes, self.note, hbox(button("Save note", self.add_note, "primary")))
        self.draw_notes(d["notes"])
        if d["notes"] or not VIEWER:
            self.add(b)

        b = Box("Bug report for the developers", right=[button("Copy", self.copy_bug)] + ([] if VIEWER else [button("Save changes", self.save_bug, "primary")]))
        self.bug = Edit(d["bug_report_md"], "No draft yet. Press the Ask button above to make one.", 20, mono=True)
        self.bug.textChanged.connect(lambda: setattr(self, "dirty", True))
        self.bug.setReadOnly(VIEWER)
        b.add(label("Drafted by an AI from the evidence." if VIEWER else
                    "The AI drafted this from the evidence, so give it a quick read first. Edit anything you like, then paste it into the "
                    "game's bug-report form or Discord.", color=MUTED), self.bug)
        self.add(b)

        if d["crash_history"]:
            self.add(Fold("Crash history for this game", lambda v: history_into(v, d["crash_history"], True)))
        if d["crashes"]:
            self.add(Fold("Technical crash details", self.tech))
        self.add(Fold("Warnings and errors captured (%d)" % len(d["captured"]),
                      lambda v: lines_into(v, d["captured"], "Nothing was captured in this session.")))
        sysi = s.get("system") or {}

        def pc(v):
            v.addLayout(table([("Processor", sysi.get("cpu")), ("Graphics", "; ".join(sysi.get("gpus") or [])),
                               ("RAM", "%s GB" % sysi["ram_gb"] if sysi.get("ram_gb") else None), ("Windows", sysi.get("os")),
                               ("Log check", s.get("log_rotation_check")), ("Re-checked", s.get("reanalyzed"))]))
            v.addWidget(Flow(text=d["session_log"], name="mono", max_height=520))
        self.add(Fold("PC details and Bug-Eyed's own log", pc))

    def tech(self, v):
        for i, c in enumerate(self.d["crashes"]):
            v.addWidget(label("Crash %d" % (i + 1), 16, bold=True))
            crash_into(v, c, ([] if VIEWER else [button("Open original crash folder", lambda i=i: self.open_folder("crash", self.game, self.sid, i))]) +
                       ([button("Open Bug-Eyed's copy", lambda: self.open_folder("crash_copy", self.game, self.sid))] if self.d["has_crash_files"] else []))

    # --- notes / bug report
    def draw_notes(self, notes):
        clear(self.notes)
        for i, n in enumerate(notes):
            h = QHBoxLayout()
            h.addWidget(label(n.get("when", ""), 13, FAINT, wrap=False), 0, Qt.AlignmentFlag.AlignTop)
            h.addSpacing(10)
            h.addWidget(label(n.get("text", ""), select=True), 1)
            if not VIEWER:
                h.addWidget(button("Delete", lambda i=i, n=n: self.del_note(i, n), "link"), 0, Qt.AlignmentFlag.AlignTop)
            self.notes.addLayout(h)

    def add_note(self):
        try:
            self.draw_notes(gui_data.add_note(self.game, self.sid, self.note.toPlainText()))
        except (ValueError, OSError) as e:
            return self.win.toast.say("Type something first." if "empty" in str(e) else str(e), True)
        self.note.clear()
        self.win.toast.say("Note saved. Press \"Ask %s\" to have the AI use it." % ai.name())

    def del_note(self, i, n):
        if ask(self, "Delete this note?\n\n" + n.get("text", "")[:300], "Delete"):
            try:
                self.draw_notes(gui_data.delete_note(self.game, self.sid, i, n.get("text")))
            except (ValueError, OSError) as e:
                self.win.toast.say(str(e), True)

    def copy_bug(self):
        QApplication.clipboard().setText(self.bug.toPlainText())
        self.win.toast.say("Copied. Paste it wherever you report bugs.")

    def save_bug(self):
        try:
            gui_data.save_bug_report(self.game, self.sid, self.bug.toPlainText())
        except (ValueError, OSError) as e:
            return self.win.toast.say(str(e), True)
        self.dirty = False
        self.win.toast.say("Bug report saved.")

    def may_leave(self):
        if VIEWER:
            return True
        unsaved = [x for x, on in (("your changes to the bug report", self.dirty), ("the note you typed", bool(self.bug and self.note.toPlainText().strip()))) if on]
        return not unsaved or ask(self, "You haven't saved %s. Leave this page anyway?" % " or ".join(unsaved), "Leave without saving", "Stay here")

    # --- the AI
    def ask_ai(self):
        if self.dirty and not ask(self, "The AI writes a new bug report, which replaces the changes you haven't saved. Go ahead?", "Go ahead"):
            return
        try:
            self.st.start_rebuild(self.game, self.sid)
        except (ValueError, OSError) as e:
            return self.win.toast.say(str(e), True)
        self.dirty = False
        self.refresh(None)

    def refresh(self, _):
        if self.d["live"]:
            if norm(self.dir) not in self.st.live_dirs():
                self.win.reload()
            return
        if not self.ask_btn:
            return
        j = self.st.job_for(self.dir)
        if j and j["state"] == "running":
            self.watching = True
            self.ask_btn.setEnabled(False)
            clear(self.ask_state)
            self.ask_state.addWidget(banner("%s is reading the evidence... %d s (usually a minute or two). You can leave this page; it keeps going." % (
                j.get("ai", "The AI"), time.time() - j["started"])))
        elif self.watching and j:
            self.watching = False
            self.win.toast.say(j["message"], j["state"] != "done")
            if self.dirty or self.note.toPlainText().strip():  # don't wipe what is being typed
                clear(self.ask_state)
                self.ask_state.addWidget(banner(j["message"] + " Leave this page and come back to see it."))
                self.ask_btn.setEnabled(True)
            else:
                self.win.reload()


# ---------------------------------------------------------------- activity
class ActivityPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.title("Activity", "What Bug-Eyed has been doing, newest first.")
        self.box, self.last = QVBoxLayout(), None
        self.add(Box().add(self.box))
        self.v.addStretch(1)
        self.refresh(None)

    def refresh(self, _):
        items = list(self.st.activity.items)
        if items and items[-1]["id"] == self.last:
            return
        self.last = items[-1]["id"] if items else None
        activity_into(self.box, items[-150:][::-1])


# ---------------------------------------------------------------- settings
AIS = [("claude", "Claude", "Sent to Anthropic", "Uses your Claude plan. Counts toward your plan's usage."),
       ("local", "Local AI (on this PC)", "Stays on this PC",
        "Free and private. Runs on your graphics card after the game closes, never while you play, then frees the memory again."),
       ("chatgpt", "ChatGPT", "Sent to OpenAI", "Uses your ChatGPT account, through OpenAI's Codex tool."),
       ("gemini", "Gemini", "Sent to Google", "Uses your Google account, through Google's Antigravity tool."),
       ("api", "Other service or LM Studio", "Sent to the address you enter",
        "For LM Studio on this PC, or an online service with a key. Online services usually charge for each use.")]
STATE_COLORS = {"ready": GREEN, "expiring": ORANGE, "problem": RED}


class Settings(Page):
    def __init__(self, win):
        super().__init__(win)
        self.over, self.pick, self.test_seen = None, None, False
        self.title("Settings")
        b = Box("Starting up")
        self.startup = QCheckBox("Start Bug-Eyed with Windows")
        self.startup.setChecked(bool(self.st.startup_get()))
        self.startup.toggled.connect(self.set_startup)
        b.add(self.startup, label("It starts quietly by the clock when you sign in to Windows, so it's always watching. No window pops up.", color=MUTED))
        self.add(b)
        b = Box("Look")
        self.eye = QCheckBox("Bug-eye view")
        self.eye.setChecked(bool(load_config().get("bug_eye_view", True)))
        self.eye.toggled.connect(self.set_eye)
        b.add(self.eye, label("See everything through a bug's eyes. Turn it off for a plain dark background.", color=MUTED))
        self.add(b)
        b = Box("Games Bug-Eyed knows about")
        b.add(label("Read from each game launcher's own records, so games are found wherever you installed them. "
                    "A game in none of these places can be added under Extra game folders below.", color=MUTED))
        self.games_box = QVBoxLayout()
        self.games_box.addWidget(label("Reading the launchers...", color=MUTED))
        self.xbox = QCheckBox("Watch the Xbox app and Gaming Services")
        self.xbox.setChecked(bool(load_config().get("xbox_watch", True)))
        self.xbox.toggled.connect(self.set_xbox)
        b.add(self.games_box, self.xbox,
              label("Records their crashes, freezes and failed updates all the time, not only during games, under "
                    "\"Xbox app and Gaming Services\". It only reads Windows' records and never changes anything. "
                    "Changes count from the next time Bug-Eyed starts.", color=MUTED))
        self.add(b)
        background(lambda: launchers.catalog(load_config()).summary(), self.draw_games, self)
        self.ai_box = Box("Which AI explains your games")
        self.ai_body = QVBoxLayout()
        self.ai_body.setSpacing(10)
        self.ai_body.addWidget(label("Checking what's available on this PC...", color=MUTED))
        self.add(self.ai_box.add(self.ai_body))
        self.load_ai()
        self.fields = {}
        b = Box("Watching games", spacing=16)
        for s in gui_data.get_settings():
            if s["key"] not in ("bug_eye_view", "xbox_watch"):
                b.add(self.field(s))
        b.add(hbox(button("Save settings", self.save, "primary"), button("Put back the defaults", self.reset), None,
                   button("Open Bug-Eyed's data folder", lambda: self.open_folder("root"))),
              label("If a game is running right now, some changes only count from the next game.", 13, MUTED))
        self.add(b)
        self.v.addStretch(1)

    def field(self, s):
        h, v = QHBoxLayout(), QVBoxLayout()
        h.setSpacing(24)
        v.setSpacing(3)
        v.addWidget(label(s["label"], bold=True))
        v.addWidget(label(s["help"], 13, MUTED))
        if s["type"] == "bool":
            w = QCheckBox("On")
            w.setChecked(bool(s["value"]))
        elif s["type"] == "int":
            w = QSpinBox()
            w.setRange(s["min"], s["max"])
            w.setValue(int(s["value"]))
            v.addWidget(label("Default: %s" % s["default"], 13, FAINT))
        else:
            w = Edit("\n".join(s["value"] or []), "", min(7, max(3, len(s["value"] or []) + 1)), mono=True)
        v.addStretch(1)
        w.setFixedWidth(330)
        self.fields[s["key"]] = (s, w)
        h.addLayout(v, 1)
        h.addWidget(w, 0, Qt.AlignmentFlag.AlignTop)
        return h

    def draw_games(self, summary, err):
        clear(self.games_box)
        if err:
            return self.games_box.addWidget(label("Couldn't read the launchers: %s" % err, color=RED))
        for launcher, items in summary.items():
            h = QHBoxLayout()
            name = label(launcher, bold=True, wrap=False)
            name.setFixedWidth(210)
            h.addWidget(name, 0, Qt.AlignmentFlag.AlignTop)
            h.addWidget(label("\n".join(items), select=True), 1)
            self.games_box.addLayout(h)

    def set_xbox(self, on):
        try:
            gui_data.save_settings({"xbox_watch": on})
        except (ValueError, OSError) as e:
            return self.win.toast.say(str(e), True)
        self.win.toast.say("Saved. It counts from the next time Bug-Eyed starts.")

    def set_eye(self, on):
        try:
            gui_data.save_settings({"bug_eye_view": on})
        except (ValueError, OSError) as e:
            return self.win.toast.say(str(e), True)
        self.win.bug_eye(on)

    def set_startup(self, on):
        try:
            self.st.startup_set(on)
            self.win.toast.say("Bug-Eyed will start with Windows." if on else "Bug-Eyed won't start with Windows any more.")
        except Exception as e:
            self.win.toast.say("Couldn't change that: %s" % e, True)

    def save(self, defaults=False):
        vals = {k: s["default"] if defaults else w.isChecked() if s["type"] == "bool" else w.value() if s["type"] == "int" else w.toPlainText()
                for k, (s, w) in self.fields.items()}
        try:
            cfg, warn = gui_data.save_settings(vals)
        except (ValueError, OSError) as e:
            return self.win.toast.say(str(e), True)
        self.st.apply_settings(cfg)
        self.win.toast.say(" ".join(warn) or ("Defaults restored." if defaults else "Settings saved."), bool(warn))
        if defaults:
            self.win.reload()

    def reset(self):
        if ask(self, "Put every setting under \"Watching games\" back to its default?", "Put back"):
            self.save(True)

    # --- AI picker
    def load_ai(self, pick=None, then=None):
        def got(o, err):
            if err:
                clear(self.ai_body)
                self.ai_body.addWidget(label("Couldn't check the AIs: %s" % err, color=RED))
                return
            self.over, self.pick = o, pick or o["provider"]
            self.draw_ai()
            if then:
                then()
        background(ai.overview, got, self)

    def draw_ai(self):
        o, st = self.over, self.over["status"][self.pick]
        clear(self.ai_body)
        add = lambda i: (self.ai_body.addWidget if isinstance(i, QWidget) else self.ai_body.addLayout)(i)  # noqa: E731
        add(label("It reads the crash files, log lines, PC specs and your notes. Folder names can include your Windows user name.", 13, MUTED))
        for pid, name, where, help_ in AIS:
            s, r = o["status"][pid], Row("opt")
            r.setProperty("on", "true" if pid == self.pick else "false")
            dot = QRadioButton()
            dot.setChecked(pid == self.pick)
            dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            dot.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            r.h.addWidget(dot)
            v = QVBoxLayout()
            v.setSpacing(2)
            v.addLayout(hbox(label(name, bold=True, wrap=False), *([badge("in use", "teal")] if pid == o["provider"] else [])))
            v.addWidget(label(help_, 13, MUTED))
            r.h.addLayout(v, 1)
            v = QVBoxLayout()
            v.setSpacing(2)
            for t, c in ((s["text"], STATE_COLORS.get(s["state"], MUTED)), (where, MUTED)):
                x = label(t, 13, c)
                x.setAlignment(Qt.AlignmentFlag.AlignRight)
                x.setFixedWidth(250)
                v.addWidget(x)
            r.h.addLayout(v)
            r.clicked.connect(lambda pid=pid: self.choose(pid))
            add(r)
        self.model = self.url = self.key = self.forget = None
        models = st.get("models")
        if self.pick in ("local", "gemini") and models:
            self.model = QComboBox()
            self.model.installEventFilter(self.win.nowheel)
            if self.pick == "gemini":
                self.model.addItem("Automatic", "")
                for m in models:
                    self.model.addItem(m, m)
            else:
                for m in models:
                    self.model.addItem("%s  (%s GB%s)" % (m["name"], m["gb"], ", recommended" if m["name"] == st["recommended"] else
                                                         "" if m["fits"] else ", bigger than fits comfortably, slower"), m["name"])
            self.model.setCurrentIndex(max(0, self.model.findData(o["models"][self.pick])))
            add(label("Model", bold=True))
            add(self.model)
        elif self.pick == "api":
            add(hbox(*[button(p["name"], lambda p=p: self.url.setText(p["url"])) for p in o["presets"]]))
            self.url, self.model, self.key = QLineEdit(o["base_url"]), QLineEdit(o["models"]["api"]), QLineEdit()
            self.url.setPlaceholderText("https://.../v1")
            self.key.setEchoMode(QLineEdit.EchoMode.Password)
            self.key.setPlaceholderText("A key is saved. Leave empty to keep it." if o["has_key"] else "Not needed for LM Studio")
            for t, w in (("Address", self.url), ("Model name", self.model), ("Key", self.key)):
                add(label(t, bold=True))
                add(w)
            add(label("Windows encrypts the key for your account. It is only ever sent to the address above.", 13, MUTED))
            if o["has_key"]:
                self.forget = QCheckBox("Forget the saved key")
                add(self.forget)
        elif self.pick == "claude" and st["state"] != "missing":
            add(self.long_sign_in(st))
        if st["state"] == "missing":
            add(self.how_to_install(st))
        can = self.pick == "api" or st["state"] in ("ready", "expiring")
        name = next(a[1] for a in AIS if a[0] == self.pick)
        self.save_btn = button(("Save and test " if self.pick == o["provider"] else "Use and test ") + name, self.save_ai, "primary")
        self.save_btn.setEnabled(can)
        row = [self.save_btn]
        if self.pick in ("claude", "chatgpt", "gemini") and st["state"] != "missing":
            row.append(button("Sign in" if st["state"] == "signed_out" else "Sign in again", lambda: self.sign_in(self.pick)))
        again = button("Check again", lambda: (again.setEnabled(False), again.setText("Checking..."), self.load_ai(self.pick)))
        add(hbox(*row, again))
        self.test_box = QVBoxLayout()
        add(self.test_box)

    def how_to_install(self, st):
        b = Box(name="inner", pad=16, spacing=7)
        name, tool, need = {
            "claude": ("Claude", "Claude Code", "You need your own paid Claude plan."),
            "chatgpt": ("ChatGPT", "OpenAI's Codex", "You need your own ChatGPT account."),
            "gemini": ("Gemini", "Google's Antigravity CLI", "You need your own Google account."),
            "local": ("Local AI", "Ollama", "It's free, needs no account, and works best with a strong graphics card.")}[self.pick]
        b.add(label("Set up %s on this PC" % name, 16, bold=True))
        if self.pick == "local" and "no models" in st["text"]:
            b.add(label("Ollama is here, but it has no AI model yet. Download one in the Ollama app, then press Check again."))
            return b
        b.add(label("Only if you want it: nothing is installed unless you press the button, and everything but the written explanations works without an AI. " + (
                  "This one runs the AI itself on your PC." if self.pick == "local" else "This is only the tool Bug-Eyed uses to reach %s, which runs online." % name)),
              label(need),
              label("1.  Press Install. A black window opens and Windows downloads %s from its maker. If it asks a question, type Y and press Enter." % tool),
              label("2.  When it says it's installed, close the black window and press Check again below."),
              label("3.  Download a model in the Ollama app, then press Check again." if self.pick == "local" else
                    "3.  Press the Sign in button that appears, and sign in with your own account."),
              hbox(button("Install %s" % tool, lambda: self.install(self.pick), "primary")))
        return b

    def install(self, what):
        try:
            ai.install(what)
            self.win.toast.say("The installer is opening. When it's done, press Check again here.")
        except Exception as e:
            self.win.toast.say(str(e), True)

    def long_sign_in(self, st):
        b = Box(name="inner", pad=16, spacing=7)
        b.add(label("Long-lasting sign-in (about a year)", 16, bold=True))
        if st.get("long"):
            b.add(label("This is set up. You only need these steps to replace it.", color=GREEN))
        b.add(*[label(t) for t in (
            "1.  Press Get my code. A black window opens, then Claude's sign-in page in your normal browser (Claude only allows sign-in there).",
            "2.  On that page, sign in if it asks, then press Authorize.",
            "3.  Go back to the black window. Select the whole code that starts with sk-ant-oat and press Ctrl+C.",
            "4.  Paste it below and press Save code. Then you can close the black window.")])
        self.tok = QLineEdit()
        self.tok.setEchoMode(QLineEdit.EchoMode.Password)
        self.tok.setPlaceholderText("Paste the code here")
        h = hbox(button("Get my code", lambda: self.sign_in("claude_long")), stretch=False)
        h.addWidget(self.tok, 1)
        h.addWidget(button("Save code", self.save_token, "primary"))
        if st.get("long"):
            h.addWidget(button("Remove", self.drop_token))
        b.add(h, label("Treat the code like a password: don't share it or paste it in a chat. Windows encrypts it, and only Bug-Eyed uses it.", 13, MUTED))
        return b

    def choose(self, pid):
        if pid != self.pick:
            self.pick = pid
            self.draw_ai()

    def sign_in(self, what):
        try:
            ai.sign_in(what)
            self.win.toast.say("A sign-in window is opening. When you're done there, " + (
                "paste the code here." if what == "claude_long" else "press Check again here."))
        except Exception as e:
            self.win.toast.say(str(e), True)

    def save_token(self):
        try:
            ai.save_claude_token(self.tok.text())
        except Exception as e:
            return self.win.toast.say(str(e), True)
        self.tok.clear()
        self.st.activity.add("Claude's long-lasting sign-in was saved.")
        self.save_ai()

    def drop_token(self):
        if ask(self, "Remove the long-lasting sign-in from Bug-Eyed? It will use the normal Claude sign-in instead.", "Remove"):
            ai.forget_claude_token()
            self.load_ai("claude")

    def save_ai(self):
        model = self.model.currentData() if isinstance(self.model, QComboBox) else self.model.text() if self.model else None
        try:
            ai.save_choice(self.pick, model, self.url.text() if self.url else None, self.key.text() if self.key else None,
                           bool(self.forget and self.forget.isChecked()))
            self.st.activity.add("AI for explanations is now: %s" % ai.full_name())
            self.st.start_ai_test()
        except Exception as e:
            return self.win.toast.say(str(e), True)
        def show():  # only once the list is redrawn, or the redraw would wipe a quick answer
            self.test_seen = True
            self.refresh(None)
        self.save_btn.setEnabled(False)
        self.load_ai(self.pick, show)

    def refresh(self, _):
        t = self.st.ai_test
        if not (self.test_seen and t and self.over):
            return
        clear(self.test_box)
        if t["state"] == "running":
            self.save_btn.setEnabled(False)
            self.test_box.addWidget(banner("Saved. Testing %s... %d s" % (t["name"], time.time() - t["started"])))
        else:
            self.save_btn.setEnabled(True)
            self.test_box.addWidget(banner(t["message"], "blue" if t["state"] == "done" else "red"))
            self.test_seen = False


# ---------------------------------------------------------------- the window
class Window(QMainWindow):
    PAGES = {"home": Home, "game": Game, "session": Session, "activity": ActivityPage, "settings": Settings}

    def __init__(self, state, on_first_close=None):
        super().__init__()
        self.state, self.on_first_close = state, on_first_close
        self.route, self.page, self.games, self.games_sig, self.side_sig, self.games_at = None, None, [], "", None, 0
        self.nowheel = NoWheel(self)
        QApplication.instance().installEventFilter(self.nowheel)
        self.setWindowTitle("Bug-Eyed")
        self.setMinimumSize(980, 620)
        root = self.root = bugeye.EyeRoot(lambda: side.width())
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(272)
        s = QVBoxLayout(side)
        s.setContentsMargins(14, 20, 14, 16)
        s.setSpacing(6)
        s.addLayout(hbox(eye(34), label("Bug-Eyed", 22, bold=True, wrap=False), spacing=12))
        self.pill = Box(name="inner", pad=13)
        self.pill_dot, self.pill_text = label("●", 15, TEAL, wrap=False), label("Starting up...")
        ph = QHBoxLayout()
        ph.addWidget(self.pill_dot, 0, Qt.AlignmentFlag.AlignTop)
        ph.addWidget(self.pill_text, 1)
        self.pill.add(ph)
        s.addSpacing(8)
        s.addWidget(self.pill)
        s.addSpacing(8)
        self.nav = {}
        if not VIEWER:
            s.addWidget(self.nav_row("home", "Overview"))
            s.addSpacing(10)
        s.addWidget(label("   THIS REPORT" if VIEWER else "   YOUR GAMES", 12, FAINT, bold=True))
        games = QWidget()
        self.glist = QVBoxLayout(games)
        self.glist.setContentsMargins(0, 0, 0, 0)
        self.glist.setSpacing(2)
        ga = QScrollArea()
        ga.setWidgetResizable(True)
        ga.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        ga.setWidget(games)
        ga.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        s.addWidget(ga, 1)
        if not VIEWER:
            s.addWidget(self.nav_row("activity", "Activity"))
            s.addWidget(self.nav_row("settings", "Settings"))
        h.addWidget(side)
        right = QVBoxLayout()
        right.setSpacing(0)
        self.banner = QVBoxLayout()
        self.banner.setContentsMargins(34, 0, 34, 0)
        right.addLayout(self.banner)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.addWidget(self.area, 1)
        h.addLayout(right, 1)
        self.setCentralWidget(root)
        self.bug_eye(load_config().get("bug_eye_view", True))
        self.toast = Toast(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.tick(True)
        self.go(*(("game", VIEW["game"]) if VIEWER else ("home",)))
        if VIEWER:
            self.setWindowTitle("Bug-Eyed - %s crash report (view only)" % VIEW["name"])

    def bug_eye(self, on):
        self.setStyleSheet(QSS + (bugeye.QSS if on else ""))
        self.root.set_on(bool(on))

    def nav_row(self, name, text):
        r = Row()
        r.h.addWidget(label(text, wrap=False))
        r.clicked.connect(lambda: self.go(name))
        self.nav[name] = r
        return r

    @staticmethod
    def _on(row, on):
        if row.property("on") != on:
            row.setProperty("on", on)
            row.style().unpolish(row)
            row.style().polish(row)

    # --- moving between pages
    def go(self, name, *args):
        if self.page and not self.page.may_leave():
            return
        self._show(name, args)

    def reload(self):
        self._show(*self.route, keep=True)

    def _show(self, name, args, keep=False):
        pos = self.area.verticalScrollBar().value() if keep else 0
        self.route = (name, args)
        try:
            self.page = self.PAGES[name](self, *args)
        except (OSError, ValueError) as e:
            self.page = Page(self)
            self.page.title("Not found", str(e))
            self.page.v.addStretch(1)
        self.area.setWidget(self.page)  # Qt deletes the previous page
        QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(pos))
        self.side_sig = None
        self.draw_side()

    # --- keeping up to date
    def tick(self, force=False):
        if not force and not self.isVisible():
            return
        s = self.state.status()
        live = {l.get("folder") for l in s["live"]}
        sig = repr((sorted(live, key=str), s["unseen"], s["monitor"]["state"], len(s["jobs"])))
        if force or sig != self.games_sig or time.time() - self.games_at > 20:
            self.games = gui_data.list_games(self.state.live_dirs(), self.state.unseen, live)
            self.games_sig, self.games_at = sig, time.time()
        self.draw_status(s)
        self.draw_side()
        if self.page:
            self.page.refresh(s)

    def draw_status(self, s):
        m = s["monitor"]["state"]
        tone, text, warn = TEAL, "Watching for games", None
        if VIEWER:
            tone, text = BLUE, "View only, not watching games"
        elif m in ("stopped", "none"):
            tone, text = RED, "Not watching!"
            warn = ("Bug-Eyed has stopped watching. %s" % (s["monitor"]["error"] or "If this stays, quit it from the eye icon by the clock and start it again."), "red", None)
        elif m == "paused":
            tone, text = ORANGE, "Paused, not watching"
            warn = ("Watching is paused. New games won't be recorded.", "orange", button("Resume watching", self.toggle_pause))
        elif m == "starting":
            tone, text = MUTED, "Starting up..."
        elif s["live"]:
            l = s["live"][0]
            tone, text = BLUE, "Finishing the %s report..." % l["game"] if l.get("ending") else "Watching %s, %s" % (l["game"], plain.minutes(l.get("minutes")))
        self.pill_text.setText(text)
        self.pill_dot.setStyleSheet("color:%s;font-size:15px;" % tone)
        key = warn and warn[0]
        if key != getattr(self, "_warn", None):
            self._warn = key
            clear(self.banner)
            self.banner.setContentsMargins(34, 16 if warn else 0, 34, 0)
            if warn:
                self.banner.addWidget(banner(*warn))

    def draw_side(self):
        if not self.route:
            return
        here = self.route[1][0] if self.route[0] in ("game", "session") else None
        for n, r in self.nav.items():
            self._on(r, "true" if n == self.route[0] else "false")
        sig = repr((self.games, here))
        if sig == self.side_sig:
            return
        self.side_sig = sig
        clear(self.glist)
        if not self.games:
            self.glist.addWidget(label("No games yet. Start one and it will show up here.", 13, MUTED))
        for g in self.games:
            r, v = Row(), QVBoxLayout()
            v.setSpacing(0)
            v.addWidget(label(g["name"], bold=True))
            v.addWidget(label("playing now" if g["live"] else "%s%s" % (
                count(g), "  ·  " + plain.short_date(g["last_session"]) if g["last_session"] else ""),
                13, BLUE if g["live"] else MUTED))
            r.h.addLayout(v, 1)
            if g["unseen"]:
                r.h.addWidget(badge("NEW", "red"))
            elif g["crash_sessions"]:
                b = badge(str(g["crash_sessions"]), "red")
                b.setToolTip("Sessions that crashed")
                r.h.addWidget(b)
            r.clicked.connect(lambda g=g: self.go("game", g["folder"]))
            self._on(r, "true" if g["folder"] == here else "false")
            self.glist.addWidget(r)
        self.glist.addStretch(1)

    def toggle_pause(self):
        m = self.state.monitor
        if m is None:
            return
        m.paused = not m.paused
        self.state.activity.add("Paused: new games won't be watched until you resume." if m.paused else "Resumed watching for games.")
        self.state.changed()
        self.tick(True)

    # --- the window itself
    def target_screen(self):
        """The other screen, never the main (gaming) one, if there is another; a package's viewer uses the main one."""
        main = QApplication.primaryScreen()
        return next((x for x in QApplication.screens() if x != main and not VIEWER), main)

    def on_target(self):
        """Where the window really is (Qt keeps reporting the old screen while it is hidden)."""
        return QApplication.screenAt(self.geometry().center()) == self.target_screen()

    def place(self):
        scr = self.target_screen()
        a = scr.availableGeometry()
        w, h = min(1400, a.width() - 60), min(940, a.height() - 70)
        if self.windowHandle():
            self.windowHandle().setScreen(scr)  # first, or Qt resizes it for the wrong screen
        self.setGeometry(a.x() + (a.width() - w) // 2, a.y() + (a.height() - h) // 2 + 12, w, h)

    def open(self):
        """Checked every time, not only the first: a screen that was asleep when Bug-Eyed started appears later."""
        if not self.isVisible() and not self.on_target():
            self.place()
        self.tick(True)
        self.timer.start(2000)
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        if not self.on_target():  # Windows can move a new window; put it back
            self.place()
        QTimer.singleShot(400, self.recheck_place)  # and again once Windows has finished showing it

    def recheck_place(self):
        if self.isVisible() and not self.on_target():
            where = QApplication.screenAt(self.geometry().center())
            self.state.activity.add("The window had opened on %s; moved it to your other screen." % (where.name() if where else "?"))
            self.place()
        try:  # dark title bar
            ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(ctypes.c_int(1)), 4)
        except Exception:
            pass
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        """The X only hides the window; Bug-Eyed keeps watching from the tray."""
        if VIEWER:
            return e.accept()
        e.ignore()
        if self.page and not self.page.may_leave():
            return
        self.timer.stop()
        self.hide()
        self._show("home", ())
        if self.on_first_close:
            self.on_first_close()
            self.on_first_close = None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.toast.hide()


def make_app():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BugEyed.App")  # own taskbar icon
    app = QApplication(["Bug-Eyed"])
    app.setApplicationName("Bug-Eyed")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    from .shortcuts import APP_ICON
    app.setWindowIcon(QIcon(APP_ICON))
    return app
