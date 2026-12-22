# Jarvis

A voice assistant for Windows that you talk to and that actually does things on your PC. Say the wake word and ask it to open apps, play music, message friends, control a smart light, watch a product's price, or read a chat and reply. It has a desktop dashboard and an optional second personality, **Ultron**, with its own voice.

It is built to stay light: it runs at low priority, pauses the wake word during fullscreen games, and uses no GPU while you play.

## Screenshots

The screenshots use sample data, not real activity.

![Dashboard overview](docs/dashboard.jpg)

![Full-screen HUD](docs/hud.jpg)

## What it can do

- **Voice control:** wake word, speech-to-text, a Gemini brain with NVIDIA, OpenRouter and local Ollama fallbacks, and speech through edge-tts.
- **Apps and browser:** open, close and minimise apps; Chrome tabs; YouTube; Spotify (including song ID and Jams); Netflix profile picker; Riot/Valorant account switching.
- **Messaging:** Discord voice channels and DMs, WhatsApp and Discord "read the chat and reply", a 24/7 group watcher. Risky actions ask first, and Esc cancels anything.
- **Smart home:** Govee light by voice.
- **Watches and research:** product-page price and stock watches, web watches, and cited research reports, announced by voice or Telegram.
- **Files:** find files by name, content or meaning; sort folders; safe delete to the Recycle Bin.
- **Phone:** text it from Telegram, paired to one private chat.
- **Self-improving:** it learns from corrections, and a nightly self-review drafts fixes that only apply when you approve them.
- **Ultron mode:** a different personality, dashboard theme, wake word and a deeper voice with a local metallic effect (numpy and scipy only).
- **Dashboard and HUD:** live stats, settings, memories, activity logs and a full-screen HUD.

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
- **Safety by design:** risky actions ask for confirmation, secrets are stripped before text reaches a model, the self-review feature cannot approve its own changes, and file tools can only write in two folders.
- **Testing without side effects:** a replay bench runs hundreds of past commands against the routing logic with no real actions, and the self-review module ships with 95 automated checks that run on temporary copies.
- **Debugging from evidence:** most fixes in [CLAUDE.md](CLAUDE.md) started from a log line. Each one records the cause and what changed, for example a message reported as sent that never was, or a PIN typed into the wrong box.
- **Resource limits:** it runs at low priority and stays off the GPU during games, which meant measuring CPU and GPU use instead of guessing.

## Privacy and safety

Your memories, notes, voice samples, settings and logs stay on your PC and are not part of this repo. Secrets are redacted before text reaches an AI model. Messages you did not dictate are confirmed before they are sent. It automates your own apps and accounts on the PC it runs on, and nothing leaves that PC except the requests to the AI and chat services you set up.

## Credits

- The Dynamic Island mod is a fork of [Dynamic Island for Windows](https://github.com/devcode90/Dynamic-Island-for-Windows) by Himanshu (MIT).
- Some ideas come from [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (Stanford) and its fork OpenUltron.
- Built with Claude Code.

## License

MIT, see [LICENSE](LICENSE). The Dynamic Island mod keeps its own MIT notice in its header.
