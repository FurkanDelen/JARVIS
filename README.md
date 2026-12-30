# JARVIS

[![Tests](https://github.com/FurkanDelen/JARVIS/actions/workflows/tests.yml/badge.svg)](https://github.com/FurkanDelen/JARVIS/actions/workflows/tests.yml)

A Telegram-controlled personal assistant for Windows. You send a task from Telegram; JARVIS routes it
(natural-language router, policy checks), hands coding work to coding agents (Cline / Claude / a native
engine), runs and tests projects, and reports the result back to Telegram.

## Structure
| Path | What it is |
|---|---|
| `jarvis_telegram_bot.py` | Telegram bot (long polling): commands, task routing, reports |
| `jarvis_inbox_watcher.py`, `jarvis_send_result.py` | File-based inbox / result hand-off with Cline |
| `core/` | Routing, policy and security checks, task engine and queue, coding-agent bridges, project runner, notifications |
| `tests/` | Unit tests (`pip install pytest`, then `python -m pytest tests`) |
| `config/` | Settings docs and templates (`*.example.json`) |
| `AGENTS.example.md` | Template for the Cline instructions file `AGENTS.md` |

## Setup (Windows, Python 3.11+)
1. Create a Telegram bot with @BotFather and set **environment variables** (never put them in files):
   `JARVIS_TELEGRAM_BOT_TOKEN`, `JARVIS_TELEGRAM_CHAT_ID` (see `.env.example` and `TELEGRAM_SETUP.md`).
2. Copy the templates and fill in your own values (these copies are git-ignored):
   - `config/local_settings.example.json` → `config/local_settings.json`
   - `config/workspace.example.json` → `config/workspace.json`
   - `AGENTS.example.md` → `AGENTS.md`
3. Install the dependencies: `pip install -r requirements.txt`
4. Start: `start_jarvis.bat`

## Privacy
Secrets are read only from environment variables. Personal paths, names and project lists live in
the git-ignored local files above; the code derives paths from the current user's home folder.

## License
[MIT](LICENSE)
