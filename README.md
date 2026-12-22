# Jarvis

A Windows voice assistant: wake word, speech-to-text, a Gemini brain with offline and backup fallbacks, and tools for apps, browser, Discord, Spotify, smart lights, files and more. It has a desktop dashboard and an optional Ultron personality.

Full breakdown of every part and the rules for editing it: [CLAUDE.md](CLAUDE.md).
A generic blueprint for building your own: [for-friend/CLAUDE.md](for-friend/CLAUDE.md).

## Setup

1. Python 3.12 on Windows. Create a venv and install the packages the code imports.
2. Put your keys in Windows **user environment variables**, never in files: `GEMINI_API_KEY`, `GROQ_API_KEY`, and optionally `GOVEE_API_KEY`, `TELEGRAM_BOT_TOKEN`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`.
3. Start it: `venv\Scripts\python.exe app.py` (desktop window) or `venv\Scripts\python.exe jarvisctl.py start` (background).

## Not included

Personal data stays on the owner's PC: memories, notes, voice samples, settings and backups (see `.gitignore`).
