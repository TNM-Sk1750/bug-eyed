# Bug-Eyed

A Windows program that watches your games, records what goes wrong, and explains crashes and lag in plain English.

It sits in the tray. When a game starts it begins recording; when the game closes you get a report you can read,
with a bug report drafted for the game's developers.

![Bug-Eyed while a game runs](docs/live.png)

## Download
Get the zip from the [latest release](https://github.com/TNM-Sk1750/bug-eyed/releases/latest), unzip the whole folder and open `Bug-Eyed.exe`.
There is nothing to install. It isn't code-signed, so Windows may warn you first: click **More info**, then **Run anyway**.

## What it records
- **Crashes:** crash dumps the game leaves behind, grouped with every earlier crash of that game.
- **Warnings and errors** from the game's own log and from Windows' Event Viewer.
- **Memory, video memory, CPU and GPU**, including a check for memory leaks.
- **Your connection:** one small ping a second to your router and to the internet, plus how much the PC is
  downloading and uploading. This separates lag inside your home from lag at your internet provider. It can't see the game's own server.
- **The Xbox app and Gaming Services:** their crashes, freezes and failed updates (can be switched off).

It finds games from Steam, Epic, Battle.net, EA app, Ubisoft Connect, GOG, Rockstar, Riot, Amazon Games, Xbox / Microsoft Store,
RSI Launcher, itch.io and Heroic. Other folders can be added in Settings.

## What it does not do
- It never opens, reads or injects into a game's process. Everything comes from Windows' performance counters, WMI, files and Event Viewer.
- No browser, web page, server or open ports. It is a normal Windows window (Qt).
- No accounts, ads or usage tracking.

## Privacy
Reports and settings stay on your PC, in `Documents\Bug-Eyed`. Two things use the internet:
- **Pings** to `1.1.1.1` and `8.8.8.8` while a game runs. Settings has a switch.
- **The AI explanation.** When a game closes, that session's evidence (log warnings, system details, crash summaries, file paths, which can include
  your Windows user name) is sent to the AI you chose. Pick Local AI to keep it on your PC, or switch explanations off in Settings.
  Passwords and login codes found in log lines are hidden before they are saved, but no filter is perfect.

## AI choices
Claude (default, through the Claude Code program), Local AI (Ollama), ChatGPT (Codex), Gemini (Antigravity), or any OpenAI-style address.
You need your own access to whichever one you pick. Settings can install the tool it uses (through winget) and opens its sign-in. Everything else works without an AI.

## Run it from source
Needs Windows 10 or 11 and Python 3.12.

```
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python Bug-Eyed.py
```

`packaging\build.cmd` builds `packaging\dist\Bug-Eyed\Bug-Eyed.exe`; `Bug-Eyed.exe --check out.json` then checks that the build has every
Windows piece it needs. The program is not code-signed, so Windows may show "unknown publisher".

`--quiet` starts it in the tray only, `--quit` closes it.

## How the code is laid out
| File | What it does |
|---|---|
| `launchers.py` | finds installed games from the launchers' own records |
| `monitor.py` | notices games starting and runs a recording session |
| `metrics.py`, `netwatch.py` | memory/CPU/GPU, and the connection |
| `logs.py`, `eventlog.py`, `minidump.py`, `history.py` | game logs, Event Viewer, crash dumps, crash history |
| `diagnose.py`, `ai.py`, `report.py` | the AI explanation and the written report |
| `xboxwatch.py` | the Xbox app and Gaming Services watch |
| `package.py` | zips one game's reports and crash files, with a view-only Bug-Eyed, for its developers |
| `window.py`, `widgets.py`, `plain.py`, `bugeye.py`, `tray.py` | the window and tray icon |

## Tests
`tests\test_network.py` runs anywhere. `tests\test_app.py <Documents\Bug-Eyed>` and `tests\test_v2.py` were written against the author's own
recorded reports and installed games, so parts of them fail on another PC.

## Licence
GPL-3.0, see `LICENSE`. Built with help from Claude.
