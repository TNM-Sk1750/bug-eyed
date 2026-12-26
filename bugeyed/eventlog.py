"""Copy Windows Event Viewer warnings/errors/criticals (Application + System) via wevtutil."""
import re
import subprocess
import xml.etree.ElementTree as ET

from .util import utc_iso

NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
LEVELS = {"1": "Critical", "2": "Error", "3": "Warning"}
GPU_PROVIDERS = re.compile(r"^(amdkmdag|amdwddmg|amdfendr|nvlddmkm|igfx.*|display|dxgkrnl|"
                           r"microsoft-windows-dxgkrnl|livekernelevent|application error|application hang|"
                           r"windows error reporting|microsoft-windows-resource-exhaustion-detector|"
                           r"microsoft-windows-kernel-power|microsoft-windows-whea-logger|disk|ntfs|volmgr|directx.*)$", re.I)
CREATE_NO_WINDOW = 0x08000000


def query(log, since_ts):
    """Warnings/errors since then, oldest first; None if the log couldn't be read this time (worth trying again)."""
    q = ("*[System[(Level=1 or Level=2 or Level=3) and TimeCreated[@SystemTime>='%s']]]" % utc_iso(since_ts))
    try:
        out = subprocess.run(["wevtutil", "qe", log, "/q:" + q, "/f:RenderedXml", "/rd:false"],
                             capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
    except (subprocess.TimeoutExpired, OSError):
        return None
    txt = out.stdout.decode("utf-8", errors="replace")
    if not txt.strip():
        return []
    try:
        root = ET.fromstring("<r>" + txt + "</r>")
    except ET.ParseError:
        return None
    res = []
    for ev in root.findall("e:Event", NS):
        sysn = ev.find("e:System", NS)
        prov = sysn.find("e:Provider", NS)
        rec = sysn.findtext("e:EventRecordID", default="", namespaces=NS)
        tc = sysn.find("e:TimeCreated", NS)
        msg = ev.findtext("e:RenderingInfo/e:Message", default="", namespaces=NS) or ""
        if not msg:
            msg = " | ".join((d.text or "") for d in ev.findall("e:EventData/e:Data", NS) if d.text)
        res.append({
            "log": log,
            "record": rec,
            "time_utc": tc.get("SystemTime") if tc is not None else "",
            "level": LEVELS.get(sysn.findtext("e:Level", default="", namespaces=NS), "?"),
            "provider": prov.get("Name") if prov is not None else "?",
            "event_id": sysn.findtext("e:EventID", default="", namespaces=NS),
            "message": " ".join(msg.split())[:1500],
        })
    return res


def is_relevant(ev, tokens):
    blob = (ev["provider"] + " " + ev["message"]).lower()
    if any(t and t.lower() in blob for t in tokens):
        return True
    return bool(GPU_PROVIDERS.search(ev["provider"]))
