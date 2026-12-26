# Jarvis

A voice assistant for Windows that you talk to and that actually does things on your PC. Say the wake word and ask it to open apps, play music, message friends, control a smart light, watch a product's price, or read a chat and reply. It has a desktop dashboard and an optional second personality, **Ultron**, with its own voice.

It is built to stay light: it runs at low priority, pauses the wake word in games, and draws nothing on the graphics card while you play.

Made by [sudilaj](https://github.com/sudilaj) with [Harithaweera](https://github.com/Harithaweera), whose own assistant **Charlotte** is where many of its features come from.

## Screenshots

The screenshots use sample data, not real activity. They are from version 2.11; the dashboard has been redesigned since.

![Dashboard overview](docs/dashboard.jpg)

![Full-screen HUD](docs/hud.jpg)

## What it can do

- **Voice control:** wake word, speech-to-text, a Gemini brain with NVIDIA, OpenRouter and local Ollama fallbacks, and speech through edge-tts.
- **Apps and browser:** open, close and minimise apps; Chrome tabs; YouTube; Spotify (including song ID and Jams); Netflix profile picker; Riot/Valorant account switching.
- **Messaging:** WhatsApp and Discord messages and files, reading new messages out and offering a reply, live replies in Discord until you press Backspace, voice channels, a group watcher. Risky actions ask first, and Esc cancels anything.
- **On your screen:** "where is the export button" puts a ring around it, "walk me through this" goes one click at a time, "check my work" marks mistakes in red, and holding a key over anything lets you ask about it.
- **Planning:** timers, alarms, reminders, birthdays, to-dos with dates, schedules, a morning routine, projects you can pick up again, and a focus guard that closes distracting sites.
- **Studying and documents:** quizzes from your own files, notes on a lecture or call, PowerPoint, Word and PDF files, and questions about any file you drop on the dashboard.
- **Talking naturally:** interrupt it while it speaks, dictate, hold a key to type by voice, and teach it your own commands or routines by showing it once.
- **Watch together:** play, pause and stay in step with someone on another PC, even on different sites.
- **Smart home:** Govee light by voice.
- **Watches and research:** product-page price and stock watches, web watches, and cited research reports, announced by voice or Telegram.
- **Files:** find files by name, content or meaning; sort folders; safe delete to the Recycle Bin.
- **Phone:** text it from Telegram, paired to one private chat.
- **Self-improving:** it learns from corrections, and a nightly self-review drafts fixes that only apply when you approve them.
- **Ultron mode:** a different personality, dashboard theme, wake word and a deeper voice with a local metallic effect (numpy and scipy only).
- **Dashboard and HUD:** live stats, messages, settings, memories, activity logs, and a full-screen HUD with a particle core that reacts to both voices.

## Setup

1. Windows 10/11 and Python 3.12.
2. Create a virtual environment and install the packages:

   ```powershell
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```

3. Put your keys in **Windows user environment variables**, never in files: `GEMINI_API_KEY` and `GROQ_API_KEY` are required; `GOVEE_API_KEY`, `TELEGRAM_BOT_TOKEN`, `NVIDIA_API_KEY` and `OPENROUTER_API_KEY` are optional.
4. Edit `config.py` for your own name, city and voice (`OWNER_NAME`, `BRIEFING_CITY`, `TTS_VOICE`, ...).
5. Start it:

   ```powershell
   venv\Scripts\python.exe app.py
   ```

   or run it in the background with `venv\Scripts\python.exe jarvisctl.py start`.

Optional: the Dynamic Island status pill needs [Windhawk](https://windhawk.net) and the mod in `dynamic-island-jarvis.wh.cpp`.

## How it is organised

`app.py` shows the dashboard in a window, `dashboard.py` supervises and restarts `jarvis.py` (the voice loop), and `brain.py` and `tools.py` decide and run the actions. The full breakdown, with every feature and the rules for editing it, is in [CLAUDE.md](CLAUDE.md). A generic blueprint for building your own assistant is in [for-friend/CLAUDE.md](for-friend/CLAUDE.md).

## How it was built, and what it taught me

This project was built by pair-programming with Claude Code: I set the goals, tested everything on a real PC and read the logs, and the AI wrote and edited the code with me. The parts I'm most interested in as an engineer:

- **Reliability under failure:** every cloud service has a fallback (Gemini, then NVIDIA, then OpenRouter, then a local model), and a supervisor restarts the assistant and rolls back a bad change automatically.
- **Safety by design:** risky actions ask for confirmation, secrets are stripped before text reaches a model, the self-review feature cannot approve its own changes, and file tools only write in two folders unless you allow more, and after reading something other people wrote, anything you didn't ask for yourself needs your yes.
- **Testing without side effects:** a replay bench runs hundreds of past commands against the routing logic with no real actions, 16 test suites run on throwaway data (`tests/run.py`), and the self-review module has 104 more checks on temporary copies.
- **Debugging from evidence:** most fixes in [CLAUDE.md](CLAUDE.md) started from a log line. Each one records the cause and what changed, for example a message reported as sent that never was, or a PIN typed into the wrong box.
- **Resource limits:** it runs at low priority and stays off the GPU during games, which meant measuring CPU and GPU use instead of guessing.

## Privacy and safety

Your memories, notes, voice samples, settings and logs stay on your PC and are not part of this repo. Secrets are redacted before text reaches an AI model. Messages you did not dictate are confirmed before they are sent, except in the chat-reply modes you switch on yourself. It automates your own apps and accounts on the PC it runs on, and nothing leaves that PC except the requests to the AI and chat services you set up.

## Credits

- **[Harithaweera](https://github.com/Harithaweera)** (Haritha) is a contributor and the creator of **Charlotte**, the assistant many of these features were first built for: Esc to cancel, confirmations, the on-screen agent, file tools, song ID, reading and answering messages, quizzes, scam protection, watch together and more.
- The Dynamic Island mod is a fork of [Dynamic Island for Windows](https://github.com/devcode90/Dynamic-Island-for-Windows) by Himanshu (MIT).
- Some ideas come from [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (Stanford) and its fork OpenUltron.
- Built with Claude Code.

## License

MIT, see [LICENSE](LICENSE). The Dynamic Island mod keeps its own MIT notice in its header.
