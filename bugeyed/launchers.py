"""Where every game launcher installed its games, read from each launcher's own records.

Two kinds of answer:
  games    one folder = one game, with the launcher's name for it  (Battle.net, EA, Ubisoft, GOG, Epic, ...)
  libraries a folder whose sub-folders are games                   (Steam libraries, Xbox drives, ...)
Only files and the registry are read; no launcher is started or contacted.
"""
import glob
import json
import os
import re
import sqlite3
import threading
import time
import winreg

from .util import APPDATA, LOCALAPPDATA, USERPROFILE, load_json, steam_libraries

PROGRAMDATA = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
PF = [r"C:\Program Files", r"C:\Program Files (x86)"]

# The launchers' own programs and tools: never games
NOT_GAMES = re.compile(r"(?i)^((.* )?launcher|battle\.net|gog ?galaxy|ubisoft connect|uplay|epic games|epic online services|"
                       r"ea ?(app|desktop)|origin|riot (client|vanguard)|amazon games( app)?|(rockstar games )?social club|xbox( app)?|"
                       r"steam|steamworks shared|steamvr|ue_\d.*|unreal engine.*|directx.*|redist|_commonredist|vc_?redist.*|"
                       r"easyanticheat|battleye|gamesave)$")
# Publishers whose Windows "installed programs" entries are games
GAME_PUBLISHERS = re.compile(r"(?i)blizzard|activision|electronic arts|\bea\b|ubisoft|rockstar|take-two|2k games|riot games|bethesda|"
                             r"cd projekt|square enix|bandai|sega|capcom|konami|paradox|hello games|bungie|respawn|"
                             r"warner bros|wb games|focus (home|entertainment)|deep silver|thq|devolver|annapurna|frontier developments|"
                             r"cloud imperium|grinding gear|digital extremes|wargaming|gaijin|embark|nexon|smilegate|pearl abyss|"
                             r"hoyoverse|mihoyo|krafton|facepunch|iron gate|coffee stain|team17|11 bit|larian|fromsoftware|bandai namco")


def _numbered(read, key):
    """Everything winreg lists one number at a time."""
    i = 0
    while True:
        try:
            yield read(key, i)
        except OSError:
            return
        i += 1


def _reg_subkeys(path):
    """[(subkey name, {value: data})] under an HKLM/HKCU path, 32- and 64-bit; empty if it isn't there."""
    out = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                    for name in _numbered(winreg.EnumKey, key):
                        try:
                            with winreg.OpenKey(key, name) as sub:
                                out.append((name, {v[0]: v[1] for v in _numbered(winreg.EnumValue, sub)}))
                        except OSError:
                            pass
            except OSError:
                pass
    return out


def _clean(p):
    if not p or not isinstance(p, str):
        return None
    p = os.path.normpath(p.strip().strip('"'))
    return p if len(p) > 3 and os.path.isdir(p) else None


class Catalog:
    def __init__(self, cfg):
        self.games = {}      # folder (lower) -> (folder, name, launcher)
        self.libraries = {}  # folder (lower) -> (folder, launcher)
        self.problems = []
        for fn in (self._steam, self._epic, self._battlenet, self._ea, self._ubisoft, self._gog, self._rockstar, self._riot,
                   self._amazon, self._xbox, self._rsi, self._itch, self._legendary, self._uninstall_entries):
            try:
                fn()
            except Exception as e:  # one launcher's odd records must never stop the others
                self.problems.append("%s: %r" % (fn.__name__.strip("_"), e))
        for x in cfg.get("extra_game_roots", []):
            self.library(x, "Your extra folders")

    # --- adding
    def game(self, folder, name, launcher):
        folder = _clean(folder)
        if not folder:
            return
        if re.fullmatch(r"_\w+_", os.path.basename(folder)):  # e.g. World of Warcraft\_retail_
            folder = os.path.dirname(folder)
        name = (name or os.path.basename(folder)).strip()
        if NOT_GAMES.match(name) or NOT_GAMES.match(os.path.basename(folder)) or folder.lower() in [p.lower() for p in PF]:
            return
        self.games.setdefault(folder.lower(), (folder, name, launcher))

    def library(self, folder, launcher):
        folder = _clean(folder)
        if folder:
            self.libraries.setdefault(folder.lower(), (folder, launcher))

    # --- the launchers
    def _steam(self):
        for lib in steam_libraries():
            self.library(lib, "Steam")

    def _epic(self):
        for f in glob.glob(os.path.join(PROGRAMDATA, r"Epic\EpicGamesLauncher\Data\Manifests\*.item")):
            m = load_json(f, {})
            if not isinstance(m, dict) or m.get("bIsIncompleteInstall"):
                continue
            if "games" in [str(c).lower() for c in m.get("AppCategories") or ["games"]]:  # not Unreal Engine or plugins
                self.game(m.get("InstallLocation"), m.get("DisplayName"), "Epic Games")
        self._epic_v2()
        for pf in PF:
            self.library(os.path.join(pf, "Epic Games"), "Epic Games")

    def _epic_v2(self):
        """The new Epic launcher (since Dec 2026): installations.jsonl, one line per change, newest last."""
        base = os.path.join(LOCALAPPDATA, "com.epicgames.eglv2")
        installs = {}
        try:
            with open(os.path.join(base, "installations.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and e.get("installationId"):
                        if e.get("deleted"):
                            installs.pop(e["installationId"], None)
                        else:
                            installs[e["installationId"]] = e
        except OSError:
            return
        titles = (load_json(os.path.join(base, r"cache\prod\catalog-cache.json"), {}) or {}).get("items") or {}
        for e in installs.values():
            if e.get("namespace") == "ue" or "unrealeditor" in (e.get("launchExecutable") or "").lower():
                continue  # Unreal Engine, not a game
            item = (titles.get(e.get("itemId")) or {}).get("item") or {}
            title = re.sub(r"[^\w\s:'&.,!-]", "", item.get("title") or "").strip()  # drops the (R) mark
            self.game(e.get("dir"), title or None, "Epic Games")

    def _battlenet(self):
        db = os.path.join(PROGRAMDATA, r"Battle.net\Agent\product.db")
        try:  # binary file: the install folders are plain text inside it
            with open(db, "rb") as f:
                raw = f.read()
        except OSError:
            raw = b""
        if raw:
            for m in re.finditer(rb"[A-Za-z]:[\\/][\x20-\x7e]{1,200}", raw):
                p = m.group().decode("ascii", "replace")
                if "programdata" not in p.lower():
                    self.game(p, None, "Battle.net")
        for name, v in _reg_subkeys(r"SOFTWARE\Blizzard Entertainment"):
            self.game(v.get("InstallPath") or v.get("GamePath"), name, "Battle.net")

    def _ea(self):
        for name, v in _reg_subkeys(r"SOFTWARE\EA Games"):
            self.game(v.get("Install Dir"), v.get("DisplayName") or name, "EA app")

    def _ubisoft(self):
        for _, v in _reg_subkeys(r"SOFTWARE\Ubisoft\Launcher\Installs"):
            self.game(v.get("InstallDir"), None, "Ubisoft Connect")
        for pf in PF:
            self.library(os.path.join(pf, r"Ubisoft\Ubisoft Game Launcher\games"), "Ubisoft Connect")

    def _gog(self):
        for _, v in _reg_subkeys(r"SOFTWARE\GOG.com\Games"):
            self.game(v.get("path"), v.get("gameName"), "GOG Galaxy")
        for _, v in _reg_subkeys(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"):
            if (v.get("DisplayName") or "").lower().startswith("gog galaxy") and v.get("InstallLocation"):
                self.library(os.path.join(v["InstallLocation"], "Games"), "GOG Galaxy")
        for pf in PF:
            self.library(os.path.join(pf, r"GOG Galaxy\Games"), "GOG Galaxy")

    def _rockstar(self):
        for name, v in _reg_subkeys(r"SOFTWARE\Rockstar Games"):
            self.game(v.get("InstallFolder"), name, "Rockstar")
        for pf in PF:
            self.library(os.path.join(pf, "Rockstar Games"), "Rockstar")

    def _riot(self):
        for f in glob.glob(os.path.join(PROGRAMDATA, r"Riot Games\Metadata\*\*.product_settings.yaml")):
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    m = re.search(r'product_install_full_path:\s*"?([^"\r\n]+)', fh.read())
            except OSError:
                continue
            if m:
                self.game(m.group(1), os.path.basename(os.path.dirname(f)).split(".")[0].replace("_", " ").title(), "Riot")
        self.library(r"C:\Riot Games", "Riot")

    def _amazon(self):
        db = os.path.join(LOCALAPPDATA, r"Amazon Games\Data\Games\Sql\GameInstallInfo.sqlite")
        if os.path.exists(db):
            con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
            try:
                for path, title, inst in con.execute("SELECT InstallDirectory, ProductTitle, Installed FROM DbSet"):
                    if inst:
                        self.game(path, title, "Amazon Games")
            finally:
                con.close()

    def _xbox(self):
        """Each drive the Xbox app installs to has a .GamingRoot file naming its game folder."""
        for d in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            f = d + r":\.GamingRoot"
            try:
                with open(f, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            for part in raw[8:].decode("utf-16-le", "ignore").split("\0"):
                if part.strip():
                    self.library(os.path.join(d + ":\\", part.strip()), "Xbox / Microsoft Store")

    def _rsi(self):
        try:
            with open(os.path.join(APPDATA, r"rsilauncher\logs\log.log"), encoding="utf-8", errors="replace") as f:
                text = f.read()[-2_000_000:].replace("\\\\", "\\")
            for m in re.finditer(r'([A-Za-z]:\\[^",;\r\n]*?\\StarCitizen)\\', text):
                self.game(m.group(1), "Star Citizen", "RSI Launcher")
        except OSError:
            pass
        for pf in PF:
            self.game(os.path.join(pf, r"Roberts Space Industries\StarCitizen"), "Star Citizen", "RSI Launcher")

    def _itch(self):
        self.library(os.path.join(APPDATA, r"itch\apps"), "itch.io")

    def _legendary(self):
        for f in (os.path.join(USERPROFILE, r".config\legendary\installed.json"),
                  os.path.join(APPDATA, r"heroic\legendaryConfig\legendary\installed.json")):
            for g in (load_json(f, {}) or {}).values():
                if isinstance(g, dict):
                    self.game(g.get("install_path"), g.get("title"), "Heroic / Legendary")

    def _uninstall_entries(self):
        """Windows' list of installed programs: catches games from publishers' own launchers."""
        for _, v in _reg_subkeys(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"):
            pub, name, loc = v.get("Publisher") or "", v.get("DisplayName") or "", v.get("InstallLocation")
            if loc and pub and GAME_PUBLISHERS.search(pub) and not self.identify(os.path.join(os.path.normpath(loc), "x.exe")):
                launcher = ("Battle.net" if re.search("(?i)blizzard|activision", pub) else "EA app" if re.search("(?i)electronic arts", pub)
                            else "Ubisoft Connect" if "ubisoft" in pub.lower() else "Installed programs")
                self.game(loc, name, launcher)

    # --- answers
    def identify(self, path):
        """(name, install folder, launcher) for a program path inside a game, else None."""
        lp = os.path.normcase(path)
        best = None
        for key, (folder, name, launcher) in self.games.items():
            if lp.startswith(os.path.normcase(folder) + "\\") and (best is None or len(folder) > len(best[0])):
                best = (folder, name, launcher)
        if best:
            return best[1], best[0], best[2]
        for folder, launcher in self.libraries.values():
            r = os.path.normcase(folder) + "\\"
            if lp.startswith(r):
                top = path[len(r):].split("\\")[0]
                if top.lower().endswith(".exe") or NOT_GAMES.match(top):
                    return None
                return top, os.path.join(folder, top), launcher
        return None

    def every_game_folder(self):
        """[(folder, name, launcher)] for the exe-name index: known games, plus each library's sub-folders."""
        out = list(self.games.values())
        for folder, launcher in self.libraries.values():
            try:
                for e in os.scandir(folder):
                    if e.is_dir() and not NOT_GAMES.match(e.name):
                        out.append((e.path, e.name, launcher))
            except OSError:
                pass
        return out

    def summary(self):
        """{launcher: sorted names/folders} for the Settings page."""
        out = {}
        for _, name, launcher in self.games.values():
            out.setdefault(launcher, []).append(name)
        for folder, launcher in self.libraries.values():
            try:
                n = sum(1 for e in os.scandir(folder) if e.is_dir() and not NOT_GAMES.match(e.name))
            except OSError:
                n = 0
            out.setdefault(launcher, []).append("%s  (%d game folder%s)" % (folder, n, "" if n == 1 else "s"))
        return {k: sorted(set(v), key=str.lower) for k, v in sorted(out.items())}


_cache = {"at": 0, "cat": None, "key": None}
_lock = threading.Lock()


def catalog(cfg, max_age=600):
    """The catalogue, re-read at most every 10 minutes (installs change rarely)."""
    key = json.dumps(cfg.get("extra_game_roots", []))
    with _lock:
        if _cache["cat"] is None or time.time() - _cache["at"] > max_age or _cache["key"] != key:
            old, new = _cache["cat"], Catalog(cfg)
            if old and new.problems:  # a launcher couldn't be read this time: keep what we knew
                for k, v in old.games.items():
                    if os.path.isdir(v[0]):
                        new.games.setdefault(k, v)
            _cache.update(cat=new, at=time.time(), key=key)
        return _cache["cat"]
