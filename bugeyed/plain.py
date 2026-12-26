"""Turns Bug-Eyed's technical findings into plain English for the window."""
import re
import time

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

TIPS = {
    "ram": "RAM: the PC's main working memory. A game loads its world into it. This is the part only the game uses.",
    "vram": "VRAM (video memory): memory on the graphics card itself, used for textures, models and shaders.",
    "dump": "Crash dump: a small file written at the moment of a crash, a snapshot of what the program was doing. Developers open it to find the bug.",
    "driver": "Driver: the software that lets Windows talk to a piece of hardware. Your graphics driver (e.g. AMD Adrenalin) is the big one for games.",
    "leak": "Memory leak: the game keeps taking more memory and never gives it back, so memory use climbs all session until something breaks. Bug-Eyed needs a long session to judge this.",
    "events": "Event Viewer: Windows' own diary of errors and warnings from programs and hardware. Bug-Eyed copies the ones written while you play.",
    "gamelog": "Game log: a text file many games write while they run, with their own warnings and errors. Not every game writes one.",
    "module": "Faulting module: the file (a piece of a program, like a .dll) whose code was running at the exact moment of the crash.",
    "cpu": "CPU: the main processor. GPU: the graphics card's processor. The percentages show how busy each one was with the game.",
    "update": "Bug-Eyed checks Steam's record of when the game last updated, so you can see whether a crash still happens on the newest version.",
    "ai": "The AI you chose in Settings reads everything Bug-Eyed collected (crash files, logs, history, your notes) and explains it in plain English.",
    "notes": "Anything you type here is given to the AI next time you press the Ask button, and is added to the report.",
}

KINDS = {"crash": ("Crashed", "red"), "maybe": ("Probably crashed", "orange"), "ok": ("Closed normally", "green"),
         "stopped": ("Bug-Eyed was stopped", "grey"), "live": ("Running now", "blue"), "trouble": ("Problems found", "orange"), "unknown": ("Unfinished", "grey")}

SOURCES = {"GAME-LOG": "game log", "ARCHIVE-RECOVERED": "game log*", "EVENTLOG": "Event Viewer", "CRASH": "crash"}

_MODULES = [(re.compile(rx, re.I), text) for rx, text in [
    (r"^amdxc64", "part of your AMD graphics driver (its DirectX 12 driver)"),
    (r"^(amdxx|amdxn|amddx|amdvlk|amdihk|amdenc|atidx|atiu|aticfx|atiadl)", "part of your AMD graphics driver"),
    (r"^(nvwgf2|nvoglv|nvd3dum|nvgpucomp|nvlddmkm|nvapi)", "part of the NVIDIA graphics driver"),
    (r"^(igd|igc64|igxe|igdumd)", "part of the Intel graphics driver"),
    (r"^(d3d12core|d3d12|d3d11|dxgi|d3dcompiler)", "part of Microsoft DirectX, Windows' graphics system"),
    (r"^kernelbase", "Windows itself. This usually means the game shut itself down on purpose after an error it couldn't handle"),
    (r"^ntdll", "Windows' core system library"),
    (r"^(ucrtbase|vcruntime|msvcp)", "Microsoft's shared C++ runtime"),
    (r"(-win64-shipping|-wingdk-shipping)\.exe$", "the game's own code"),
    (r"\.exe$", "the game's own program"),
]]


def minutes(m):
    if m is None:
        return "?"
    if m < 1:
        return "less than a minute"
    if m < 60:
        r = round(m)
        return "%d minute%s" % (r, "" if r == 1 else "s")
    return "%d h %d min" % (m // 60, round(m % 60))


def mb(v):
    if v is None:
        return "?"
    return "%.1f GB" % (v / 1024) if v >= 1024 else "%d MB" % round(v)


def pct(v):
    return "?" if v is None else "%d%%" % round(v)


def sid_date(sid):
    try:
        t = time.strptime(sid[:16], "%Y-%m-%d_%H-%M")
    except (ValueError, TypeError):
        return sid or ""
    return "%s %d %s %d, %02d:%02d" % (time.strftime("%a", t), t.tm_mday, MONTHS[t.tm_mon - 1], t.tm_year, t.tm_hour, t.tm_min)


def short_date(s):
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)[ _](\d\d)[:-](\d\d)", s or "")
    return "%d %s, %s:%s" % (int(m.group(3)), MONTHS[int(m.group(2)) - 1], m.group(4), m.group(5)) if m else (s or "")


def module_of(text):
    m = re.search(r"\bin ([\w.\-]+\.(?:dll|exe|sys))", text or "", re.I)
    return m.group(1) if m else None


def explain_module(mod):
    return next((t for rx, t in _MODULES if rx.search(mod or "")), None) if mod else None


def explain_crash(t):
    t, out = t or "", []
    if "EXCEPTION_ACCESS_VIOLATION" in t:
        out.append("the program tried to use memory it wasn't allowed to" +
                   (" (address 0 means 'nothing', a classic programming bug)" if re.search(r"address 0x0+\b", t) else ""))
    if "STACK_OVERFLOW" in t:
        out.append("the program ran out of its scratch space (a stack overflow)")
    if "ILLEGAL_INSTRUCTION" in t:
        out.append("the processor was given an instruction it doesn't understand")
    if re.search(r"LowLevelFatalError|fatal error", t, re.I):
        out.append("the game engine hit an error it can't recover from and closed the game")
    if re.search(r"GPU Crash|DXGI_ERROR_DEVICE|device (removed|hung)", t, re.I):
        out.append("the graphics card stopped responding (a GPU crash or driver timeout)")
    if re.search(r"out of (video )?memory|OutOfMemory", t, re.I):
        out.append("the game ran out of memory")
    return "; ".join(out)


def leak(v):
    if not v:
        return "Not checked"
    return {"too short": "Too short to tell", "likely leak": "Looks like a memory leak",
            "no leak pattern": "No sign of a leak"}.get(v.get("verdict"), v.get("verdict") or "Not checked")


def clean_crash(t):
    t = re.sub(r"\[File:[^\]]*\]\s*\[Line:\s*\d+\]\s*", "", t or "")
    t = re.sub(r"^Unreal fatal error \(LowLevelFatalError / check\): LowLevelFatalError\s*", "Unreal fatal error: ", t)
    return re.sub(r"hr failed at \S+?(\w+\.cpp):\d+", r"DirectX call failed in \1", t)


def fact(f):
    f = re.sub(r"\s*\((\d{4}-\d\d-\d\d \d\d:\d\d), [^)]*\)", r" (seen \1)", f)
    return re.sub(r"Do NOT suggest (.+?)\.\s*$", r"So trying \1 won't help.", f)


def verdict(d):
    s, parts = d.get("summary") or {}, []
    if s.get("watch") == "xbox":
        return ("Over this day Windows recorded these problems with the Xbox app and Gaming Services: %s. "
                "The Xbox app's black screen while stuck at sign-in leaves no record, so it can't show up here."
                % (s.get("how_it_ended") or "").split(": ", 1)[-1])
    mins = minutes(s.get("minutes"))
    parts.append({"crash": "The game crashed after %s." % mins,
                  "maybe": "The game probably crashed after %s (Windows logged an application error, but no crash file was found)." % mins,
                  "ok": "The game closed normally after %s. No crash files were found." % mins,
                  "stopped": "Bug-Eyed was stopped while the game was still running, so this session is incomplete."}.get(d.get("kind"), ""))
    if d.get("crashes"):
        line = d["crashes"][0].get("one_line") or ""
        mod, what = module_of(line), explain_crash(line)
        ex = explain_module(mod)
        if mod:
            parts.append("It happened inside %s%s." % (mod, ", " + ex if ex else ""))
        if what:
            parts.append("In short: %s." % what)
        g = next((g for g in (d.get("crash_history") or {}).get("crash_groups", []) if g.get("this_session")), None)
        if g and g["count"] > 1:
            parts.append("This same crash is on record %d times on this PC (first %s)." % (g["count"], short_date(g["first"])))
    return " ".join(p for p in parts if p)


def when_after_start(g):
    secs = []
    for x in g.get("seconds_after_launch") or []:
        try:
            secs.append(int(float(x)))
        except (TypeError, ValueError):
            pass
    if not secs:
        return ""
    lo, hi = min(secs), max(secs)
    if hi == 0:
        return "Happened right as the game started"
    return "Happened %s seconds after the game started" % (hi if lo == hi else "%d to %d" % (lo, hi))
