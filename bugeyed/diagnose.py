"""Build the evidence for a finished session and hand it to the chosen AI (see ai.py) for a
plain-English diagnosis and a draft bug report."""
import json
import os
import re
from collections import OrderedDict

from . import ai

PROMPT = """You are Bug-Eyed's analyst. A game session on the player's Windows PC just ended. Below is
everything Bug-Eyed captured: system info, how the session went, warnings/errors copied from the
game's own log and from Windows Event Viewer, resource samples, and any crash dumps the game left.

Work ONLY from this evidence. Say plainly when something is a guess.
The session summary includes "crash_history": every crash this game has left on this PC, grouped by
signature, with drivers, dates and how many happened since Steam last updated the game. Use it:
- If this session's crash matches a group, say how many times it has happened before, on which drivers,
  and whether it still happens after the latest game update. A crash that repeats the same way across
  many sessions and drivers is strong evidence - raise your confidence accordingly.
- "proven_facts" are things the history has already shown. NEVER suggest anything they rule out.
- Don't suggest anything the history shows was already tried (e.g. a driver it already crashed on).
The player is not a programmer. Talk to them as "you", and
write the diagnosis in plain English, short sentences, no jargon without a one-line explanation.

Reply in exactly two parts with these exact marker lines:

=== DIAGNOSIS ===
- What happened (2-4 sentences).
- Most likely cause, and how sure you are (high/medium/low) and why.
- The connection: "connection" in the summary comes from pings sent every second to the router and the internet. Mention it
  only if there were lag spikes, or the player or the log mentions lag. It can't see the game's own server.
- Anything else worth noticing (memory leak verdict, Event Viewer GPU/driver events, repeated warnings).
- What the player can try (only things that make sense from the evidence), and what only the developers can fix.

=== BUG REPORT ===
A ready-to-send bug report for the game's developers: title line, system specs, what happened,
when (seconds after launch / where in the game if the log says), how many times it has happened
before according to crash_history (counts, date range, every driver version it happened on), crash details (exception, faulting
module + offset + module version, top of call stack), what was already tried if the evidence shows it
(other drivers, other graphics APIs), and which files to attach (give the folder names).
Keep it factual; no speculation presented as fact.

---- SESSION EVIDENCE ----
{evidence}
"""

_num = re.compile(r"0x[0-9a-fA-F]+|\d+")


def collapse_lines(lines, cap=160):
    """Dedupe repeated log lines (numbers/timestamps masked) and keep counts."""
    groups = OrderedDict()
    for l in lines:
        body = l.split("] ", 2)[-1] if "] " in l else l
        key = _num.sub("#", body)[:300]
        if key in groups:
            groups[key][1] += 1
        else:
            groups[key] = [l, 1]
    out = []
    for first, n in groups.values():
        out.append(first if n == 1 else "%s   (x%d similar)" % (first, n))
    if len(out) > cap:
        head = out[: cap // 2]
        tail = out[-cap // 2:]
        out = head + ["... %d more distinct lines omitted ..." % (len(out) - cap)] + tail
    return out


def build_evidence(summary, log_lines, event_lines, crashes, notes=None, cap=160):
    parts = []
    if notes:
        parts += ["## The player's own notes / answers about this session (trust these)"]
        parts += ["- (%s) %s" % (n.get("when", ""), n.get("text", "")) for n in notes] + [""]
    parts += ["## Session summary", json.dumps(summary, indent=2, default=str)]
    parts += ["", "## Game log warnings/errors (collapsed, in order)"]
    parts += collapse_lines(log_lines, cap) or ["(none captured)"]
    parts += ["", "## Windows Event Viewer warnings/errors during the session (collapsed)"]
    parts += collapse_lines(event_lines, max(5, cap // 2)) or ["(none)"]
    parts += ["", "## Crash dumps found after the game closed"]
    if crashes:
        slim = []
        for c in crashes:
            c2 = dict(c)
            cc = dict(c2.get("crash_context", {}))
            if "callstack_top" in cc:
                cc["callstack_top"] = cc["callstack_top"][:14]
            c2["crash_context"] = cc
            if "log_tail" in c2:
                c2["log_tail"] = c2["log_tail"][-25:]
            slim.append(c2)
        parts.append(json.dumps(slim, indent=2, default=str))
    else:
        parts.append("(no new crash dumps)")
    return "\n".join(parts)


def run_ai(summary, log_lines, event_lines, crashes, notes, workdir, cfg, previous=None):
    """(reply, None) or (None, why)."""
    limit = ai.MAX_LOCAL_CHARS if ai.uses_this_pc(cfg) else 400000
    for cap in (160, 90, 50, 25, 10):
        evidence = build_evidence(summary, log_lines, event_lines, crashes, notes, cap)
        if len(evidence) <= limit:
            break
    else:
        evidence = evidence[:limit] + "\n... (rest left out, too long)"
    if notes and previous:
        evidence += ("\n\n## The previous explanation the player was given (what their notes may refer to, not evidence)\n" + previous[:6000] +
                     "\n(End of the previous explanation.) If their notes say they tried its suggestions, those are DONE: do not suggest "
                     "them again, list them by name in the bug report as already tried, and say so plainly if nothing is left for them to try.")
    prompt = PROMPT.format(evidence=evidence)
    with open(os.path.join(workdir, "ai_prompt.txt"), "w", encoding="utf-8") as f:
        f.write(prompt)
    return ai.ask(prompt, cfg)


def split_reply(text):
    diag, report = text, ""
    m = re.search(r"^[#*\s]*=== ?BUG REPORT ?===[*\s]*$", text, re.M | re.I)
    if m:
        diag, report = text[: m.start()], text[m.end():]
    diag = re.sub(r"^[#*\s]*=== ?DIAGNOSIS ?===[*\s]*$", "", diag, flags=re.M | re.I).strip()
    return diag, report.strip()
