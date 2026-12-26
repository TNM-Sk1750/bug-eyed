"""Crash history for a game: every crash folder it has ever left, grouped by crash signature,
plus facts the history proves (e.g. 'this build refuses to start on DX11') so the diagnosis
never suggests something already shown not to work. Reads files only."""
import os
import re
import time
from collections import OrderedDict

from . import minidump
from .util import PROFILES, load_json, save_json, safe_name, steam_libraries

_num = re.compile(r"0x[0-9a-fA-F]+|\b\d+\b")


def signature(c):
    """Stable id for 'the same crash': faulting module + exception for dumps, else the masked message."""
    md = c.get("minidump", {}) or {}
    cc = c.get("crash_context", {}) or {}
    mod = md.get("faulting_module")
    exc = md.get("exception_name", "")
    if mod and md.get("exception_code") not in ("0x00004000", "0x00008000"):
        return "%s %s in %s" % (exc, md.get("access_violation", "").split(" 0x")[0], mod)
    em = " ".join((cc.get("ErrorMessage") or exc or "unknown").split())
    em = re.sub(r"\[File:[^\]]*\]\s*\[Line:\s*\d+\]\s*", "", em)
    return _num.sub("#", em)[:160]


def _entry(path, c):
    md = c.get("minidump", {}) or {}
    cc = c.get("crash_context", {}) or {}
    try:
        t = os.path.getmtime(path)
    except OSError:
        t = 0
    return {
        "folder": path, "time": t,
        "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "?",
        "signature": signature(c), "one_line": minidump.one_line(c),
        "offset": md.get("faulting_offset", ""), "module_version": md.get("faulting_module_version", ""),
        "driver": cc.get("RHI.UserDriverVersion", ""), "driver_internal": cc.get("RHI.InternalDriverVersion", ""),
        "rhi": cc.get("RHI.RHIName", ""), "seconds_after_launch": cc.get("SecondsSinceStart", ""),
        "error_message": " ".join((cc.get("ErrorMessage") or "").split())[:400],
        "crash_type": cc.get("CrashType", ""),
    }


def scan(game_key, crash_dirs, name_filter=None):
    """Analyze every crash folder/dump in crash_dirs (cached by path+mtime). name_filter(name)->bool
    limits generic folders (WER, CrashDumps) to this game's files."""
    cache_path = os.path.join(PROFILES, safe_name(game_key) + "_crash_cache.json")
    cache = load_json(cache_path, {})
    out, seen = [], set()
    for d in crash_dirs:
        generic = "\\wer\\" in d.lower() or d.lower().endswith("\\crashdumps")
        try:
            ents = list(os.scandir(d))
        except OSError:
            continue
        for e in ents:
            if e.path.lower() in seen:
                continue
            if generic and name_filter and not name_filter(e.name):
                continue
            if not (e.is_dir() or e.name.lower().endswith(".dmp")):
                continue
            seen.add(e.path.lower())
            try:
                mt = e.stat().st_mtime
            except OSError:
                continue
            hit = cache.get(e.path)
            if hit and hit.get("_mtime") == mt:
                out.append(hit)
                continue
            try:
                if e.is_dir():
                    c = minidump.analyze_crash_folder(e.path)
                else:
                    d2 = minidump.parse_minidump(e.path)
                    c = {"folder": e.path, "minidump": {k: v for k, v in d2.items() if k != "modules"}}
                if "minidump" not in c and "crash_context" not in c:
                    continue  # folder with nothing we can read
                ent = _entry(e.path, c)
            except Exception as ex:  # unreadable crash: keep a stub so it still counts
                ent = {"folder": e.path, "time": mt, "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)),
                       "signature": "unreadable crash files", "one_line": "could not read: %r" % ex}
            ent["_mtime"] = mt
            cache[e.path] = ent
            out.append(ent)
    for k in [k for k in cache if not os.path.exists(k)]:
        del cache[k]
    save_json(cache_path, cache)
    out.sort(key=lambda x: x.get("time", 0))
    return out


def steam_update_time(install_dir):
    """(last_updated_epoch, buildid) from the Steam app manifest of this install folder, or (None, None)."""
    if not install_dir:
        return None, None
    name = os.path.basename(install_dir.rstrip("\\/")).lower()
    for lib in steam_libraries():
        sa = os.path.dirname(lib.rstrip("\\/"))  # steam_libraries() gives ...\steamapps\common
        try:
            files = [f for f in os.listdir(sa) if f.startswith("appmanifest_")]
        except OSError:
            continue
        for f in files:
            try:
                with open(os.path.join(sa, f), encoding="utf-8", errors="replace") as fh:
                    txt = fh.read()
            except OSError:
                continue
            m = re.search(r'"installdir"\s+"([^"]+)"', txt)
            if m and m.group(1).lower() == name:
                lu = re.search(r'"LastUpdated"\s+"(\d+)"', txt)
                bid = re.search(r'"buildid"\s+"(\d+)"', txt)
                return (int(lu.group(1)) if lu else None), (bid.group(1) if bid else None)
    return None, None


def proven_facts(entries):
    """Things the crash history proves, phrased as rules for the diagnosis."""
    facts = []
    for e in entries:
        em = e.get("error_message", "")
        m = re.search(r"Unable to launch with RHI '(\w+)' since the project is not configured to support it", em)
        if m:
            api = m.group(1)
            flag = {"D3D11": "-dx11", "Vulkan": "-vulkan", "D3D12": "-dx12"}.get(api, "")
            f = "This game build refuses to start with %s (%s, %s). Do NOT suggest %s." % (
                api, e["when"], os.path.basename(e["folder"]), flag or ("switching to " + api))
            if f not in facts:
                facts.append(f)
    return facts


def summarize(entries, current_sigs=(), game_updated=None, buildid=None):
    groups = OrderedDict()
    for e in entries:
        g = groups.setdefault(e["signature"], {"signature": e["signature"], "count": 0, "first": e["when"],
                                               "last": e["when"], "drivers": [], "offsets": [], "example": e["one_line"],
                                               "seconds_after_launch": [], "after_game_update": 0})
        g["count"] += 1
        g["last"] = e["when"]
        g["example"] = e["one_line"]
        for k, v in (("drivers", e.get("driver")), ("offsets", e.get("offset"))):
            if v and v not in g[k]:
                g[k].append(v)
        if e.get("seconds_after_launch"):
            g["seconds_after_launch"].append(e["seconds_after_launch"])
        if game_updated and e.get("time", 0) >= game_updated:
            g["after_game_update"] += 1
    groups = sorted(groups.values(), key=lambda g: -g["count"])
    for g in groups:
        g["this_session"] = g["signature"] in current_sigs
    return {
        "total_crashes_on_record": len(entries),
        "game_last_updated_by_steam": time.strftime("%Y-%m-%d %H:%M", time.localtime(game_updated)) if game_updated else "unknown",
        "steam_build_id": buildid or "unknown",
        "crash_groups": groups,
        "proven_facts": proven_facts(entries),
    }
