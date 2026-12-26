import json
import os
import re
import sys
import time
from datetime import datetime, timezone


LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
APPDATA = os.environ.get("APPDATA", "")
USERPROFILE = os.environ.get("USERPROFILE", "")
LOCALLOW = os.path.join(USERPROFILE, "AppData", "LocalLow")


def shell_folder(csidl, fallback):
    """Where Windows really keeps a folder (Documents can be on another drive)."""
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    return buf.value if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value else fallback


def documents_dir():
    return shell_folder(5, os.path.join(USERPROFILE, "Documents"))


RES = os.path.dirname(os.path.abspath(__file__))  # the program's own files (icons)
FROZEN = getattr(sys, "frozen", False)  # running as Bug-Eyed.exe
# The player's data, never mixed with the program: Documents\\Bug-Eyed
# A package made for a game's developers has its report next to the program: then Bug-Eyed only shows that
_pkg = os.environ.get("BUGEYED_VIEW") or (os.path.join(os.path.dirname(sys.executable), "Report") if FROZEN else "")
VIEWER = bool(_pkg) and os.path.isfile(os.path.join(_pkg, "viewer.json"))
ROOT = _pkg if VIEWER else os.environ.get("BUGEYED_DATA") or os.path.join(documents_dir(), "Bug-Eyed")
SESSIONS = os.path.join(ROOT, "Reports")
SETTINGS_DIR = os.path.join(ROOT, "Settings")
PROFILES = os.path.join(SETTINGS_DIR, "games")
CONFIG = os.path.join(SETTINGS_DIR, "config.json")


def now_str(t=None):
    t = time.time() if t is None else t
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S.") + "%03d" % int((t % 1) * 1000)


def utc_iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def compact(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9 _.-]", "_", s).strip() or "game"


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, path)


def notes_path(session_dir):
    old = os.path.join(session_dir, "tim_notes.json")  # its name before 2.3
    return old if os.path.exists(old) else os.path.join(session_dir, "my_notes.json")


DEFAULT_CONFIG = {
    "network_watch": True,
    "local_ai_skip": [],  # local models never suggested, by the start of their name
    "extra_game_roots": [],
    "ignore_exes": ["crashreportclient", "epicwebhelper", "unitycrashhandler64", "unitycrashhandler32",
                    "vc_redist", "dxsetup", "ue4prereqsetup", "ueprereqsetup", "steamerrorreporter",
                    "uninstall", "unins000", "setup", "installer", "dotnetfx", "oalinst", "physx",
                    "crashpad_handler", "cefprocess", "qtwebengineprocess", "easyanticheat_eos_setup",
                    "easyanticheat_setup", "easyanticheat", "be_service", "beservice", "beclient", "battleye",
                    "wallpaper32", "wallpaper64", "webwallpaper32", "ui32", "launcherpatcher"],
    "ignore_install_folders": ["launcher", "epic online services", "directxredist", "steamworks shared",
                               "steam controller configs", "steamvr", "proton.*", "steam linux runtime.*",
                               "ea desktop", "ea app", "ubisoft connect", "uplay", "galaxy", "redist.*",
                               "common redistributables", "ea desktop.*", "electronic arts", "wallpaper_engine",
                               "wallpaper engine"],
    "sample_seconds": 5,
    "eventlog_seconds": 15,
    "leak_min_minutes": 10,
    "leak_min_growth_mb": 500,
    "diagnose_with_claude": True,
    "claude_timeout_seconds": 420,
    "bug_eye_view": True,
    "ai_provider": "claude",
    "ai_models": {},
    "ai_base_url": "",
    "test_cmdline_games": {},
    "xbox_watch": True,
    "ignore_cmdline": ["-PSOCacheGen"],
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_json(CONFIG, {}))
    return cfg


def steam_libraries():
    libs = []
    for steam in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        try:
            txt = open(vdf, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
            libs.append(m.group(1).replace("\\\\", "\\"))
    out = []
    for l in libs:
        p = os.path.join(l, "steamapps", "common")
        if os.path.isdir(p) and p.lower() not in [o.lower() for o in out]:
            out.append(p)
    return out
