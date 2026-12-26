"""Windows shortcuts (.lnk) for Bug-Eyed: desktop launcher and the optional 'start with Windows' entry."""
import os
import sys

from .util import RES, shell_folder

EXE = sys.executable  # Bug-Eyed.exe
APP_ICON = os.path.join(RES, "static", "icons", "bugeyed.ico")
STARTUP_NAME = "Bug-Eyed.lnk"


def startup_dir():
    return shell_folder(7, os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"))


def make_shortcut(path, target, args="", workdir=None, icon=None, description="Bug-Eyed"):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        sh = win32com.client.Dispatch("WScript.Shell")
        lnk = sh.CreateShortcut(path)
        lnk.TargetPath = target
        lnk.Arguments = args
        lnk.WorkingDirectory = workdir or os.path.dirname(target)
        lnk.IconLocation = (icon or target) + ",0"
        lnk.Description = description
        lnk.Save()
        del lnk, sh  # release COM objects before CoUninitialize
    finally:
        pythoncom.CoUninitialize()
    return path


def read_shortcut(path):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        lnk = win32com.client.Dispatch("WScript.Shell").CreateShortcut(path)
        out = {"target": lnk.TargetPath, "args": lnk.Arguments, "workdir": lnk.WorkingDirectory, "icon": lnk.IconLocation}
        del lnk
        return out
    finally:
        pythoncom.CoUninitialize()


def startup_enabled(folder=None):
    return os.path.exists(os.path.join(folder or startup_dir(), STARTUP_NAME))


def set_startup(enabled, folder=None):
    """Create/remove '<Startup>\\Bug-Eyed.lnk' (runs the app quietly, no window)."""
    p = os.path.join(folder or startup_dir(), STARTUP_NAME)
    if enabled:
        make_shortcut(p, EXE, "--quiet", description="Bug-Eyed: watches games quietly in the tray")
    elif os.path.exists(p):
        os.remove(p)
    return os.path.exists(p)
