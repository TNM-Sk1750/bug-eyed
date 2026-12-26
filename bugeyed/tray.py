"""Windows notification-area (tray) icon for Bug-Eyed, using pywin32 only.

Runs its own hidden message window + message loop on a background thread.
Other threads call set_state()/notify(); those use Shell_NotifyIcon directly (thread-safe).
"""
import threading

import win32api
import win32con
import win32gui

from . import icons

WM_TRAY = win32con.WM_USER + 20
ID_OPEN, ID_REPORTS, ID_PAUSE, ID_QUIT = 1001, 1002, 1003, 1004
NIIF_INFO = 0x1
NIN_BALLOONUSERCLICK = win32con.WM_USER + 5
NIIF_WARNING = 0x2
NIIF_NOSOUND = 0x10


class Tray:
    def __init__(self, on_open, on_reports, on_pause, on_quit, is_paused=lambda: False,
                 class_name="BugEyedTrayV1"):
        self.on_open, self.on_reports, self.on_pause, self.on_quit = on_open, on_reports, on_pause, on_quit
        self.is_paused = is_paused
        self.class_name = class_name
        self.hwnd = None
        self.state = "watching"
        self.tip = "Bug-Eyed"
        self.icons = {}
        self.ready = threading.Event()
        self.thread = None
        self._added = False

    # ---------------------------------------------------------- lifecycle
    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="tray")
        self.thread.start()
        self.ready.wait(10)
        return self

    def _load_icons(self):
        icons.ensure_icons()
        cx = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
        for st in icons.STATES:
            try:
                self.icons[st] = win32gui.LoadImage(0, icons.icon_path(st), win32con.IMAGE_ICON, cx, cx, win32con.LR_LOADFROMFILE)
            except Exception:
                self.icons[st] = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)

    def _run(self):
        self.msg_taskbar = win32gui.RegisterWindowMessage("TaskbarCreated")
        wc = win32gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = self.class_name
        wc.lpfnWndProc = {self.msg_taskbar: self._on_taskbar_created, WM_TRAY: self._on_tray,
                          win32con.WM_COMMAND: self._on_command, win32con.WM_DESTROY: self._on_destroy,
                          win32con.WM_CLOSE: self._on_close}
        try:
            win32gui.RegisterClass(wc)
        except win32gui.error:
            pass  # already registered in this process
        # message-only windows don't get TaskbarCreated, so use a normal hidden (never shown) window
        self.hwnd = win32gui.CreateWindow(self.class_name, "Bug-Eyed tray", win32con.WS_OVERLAPPED,
                                          0, 0, 0, 0, 0, 0, wc.hInstance, None)
        self._load_icons()
        self._add()
        self.ready.set()
        win32gui.PumpMessages()

    def _nid(self, flags, info=None, title="", info_flags=0):
        icon = self.icons.get(self.state) or self.icons.get("watching")
        if info is None:
            return (self.hwnd, 0, flags, WM_TRAY, icon, self.tip[:127])
        return (self.hwnd, 0, flags | win32gui.NIF_INFO, WM_TRAY, icon, self.tip[:127],
                info[:255], 10000, title[:63], info_flags)

    def _add(self):
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, self._nid(win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP))
            self._added = True
        except win32gui.error:
            self._added = False

    def stop(self):
        """Remove the icon and end the message loop."""
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                pass
        if self.thread:
            self.thread.join(5)

    # ---------------------------------------------------------- updates (any thread)
    def set_state(self, state=None, tip=None):
        changed = False
        if state and state != self.state and state in icons.STATES:
            self.state, changed = state, True
        if tip and tip != self.tip:
            self.tip, changed = tip, True
        if changed and self._added:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, self._nid(win32gui.NIF_ICON | win32gui.NIF_TIP))
            except win32gui.error:
                pass

    def notify(self, title, text, warning=False):
        if not self._added:
            return
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, self._nid(
                win32gui.NIF_ICON | win32gui.NIF_TIP, info=text, title=title,
                info_flags=(NIIF_WARNING if warning else NIIF_INFO)))
        except win32gui.error:
            pass

    # ---------------------------------------------------------- window procedure
    def _on_taskbar_created(self, hwnd, msg, wparam, lparam):
        self._add()  # Explorer restarted
        return 0

    def _on_close(self, hwnd, msg, wparam, lparam):
        win32gui.DestroyWindow(hwnd)
        return 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        if self._added:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
            except win32gui.error:
                pass
            self._added = False
        win32gui.PostQuitMessage(0)
        return 0

    def _on_tray(self, hwnd, msg, wparam, lparam):
        if lparam in (win32con.WM_LBUTTONUP, NIN_BALLOONUSERCLICK):
            self._safe(self.on_open)
        elif lparam == win32con.WM_RBUTTONUP:
            self._menu()
        return 0

    def _menu(self):
        m = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_OPEN, "Open Bug-Eyed")
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_REPORTS, "Open reports folder")
        win32gui.AppendMenu(m, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_PAUSE, "Resume watching" if self.is_paused() else "Pause watching")
        win32gui.AppendMenu(m, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_QUIT, "Quit Bug-Eyed")
        win32gui.SetMenuDefaultItem(m, ID_OPEN, False)
        pos = win32gui.GetCursorPos()
        try:
            win32gui.SetForegroundWindow(self.hwnd)
        except win32gui.error:
            pass
        win32gui.TrackPopupMenu(m, win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON, pos[0], pos[1], 0, self.hwnd, None)
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(m)

    def _on_command(self, hwnd, msg, wparam, lparam):
        cmd = win32api.LOWORD(wparam)
        if cmd == ID_OPEN:
            self._safe(self.on_open)
        elif cmd == ID_REPORTS:
            self._safe(self.on_reports)
        elif cmd == ID_PAUSE:
            self._safe(self.on_pause)
        elif cmd == ID_QUIT:
            self._safe(self.on_quit)
        return 0

    @staticmethod
    def _safe(fn):
        def run():
            try:
                fn()
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
