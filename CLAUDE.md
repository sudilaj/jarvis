# Jarvis — project breakdown

A Windows voice assistant in `C:\Jarvis`, run with `C:\Jarvis\venv\Scripts\python.exe` (or `pythonw.exe` for no console).
This file records everything that was built or changed with Claude, how the pieces fit, and the rules to keep when editing.

---

## Ground rules (keep these)

- **Never delete or overwrite:** `Chat_Memories/`, `Notes/`, `Projects/`, `dynamic-island-jarvis.wh.cpp`, `venv/`.
  - `restart.bat` was replaced at the user's request. The original is in `backup_v1/`.
- **`backup_v1/`** holds the original `.py` files from before the rebuild.
- **`backups/`** holds anything removed later:
  - `backups/Chat_Memories-before-memories-page/`: memories as they were before they were emptied. The user chose to keep the live memories **empty**, so do not restore them.
  - `backups/mobile_app-removed/`: the phone companion app (removed, see below).
- **API keys** live only in Windows user environment variables (`GEMINI_API_KEY`, `GROQ_API_KEY`, `GOVEE_API_KEY`) and are read by `config._env`. Never write them into files.
- **Low resources, game-friendly:**
  - Jarvis runs at below-normal priority with Windows' power-saving mode for background work (EcoQoS).
  - The wake word pauses while a fullscreen game is in front (not for video); the hotkey still works.
  - The desktop window draws on the NVIDIA RTX 4060 (user's choice, 25 Dec 2026; before that only the AMD chip) and should stay under 500 MB of its memory. Nothing is drawn during games. Everything else (offline brain, voices, speech) stays off the RTX.
- **Edit live files directly (since 8 Dec 2026, after 2.2.2):** the user dropped update packages; Claude applies changes itself. Back up a file before a big edit, test, and bump `VERSION` for notable changes. The package system (`packages.py`, `make_update.py`, Updates page) still exists and works if ever wanted.
- **Keep both CLAUDE.md files current (user's rule, 12 Dec 2026):** after every feature or fix, update this file **and** `for-friend/CLAUDE.md` (the friend's blueprint) in the same turn. The friend file must stay generic: never name the assistant Jarvis, and no personal names, accounts, usernames or IDs.
- **Don't take real actions in tests without asking:** no locking the PC, closing the user's apps or toggling the light. Test on things you opened yourself (for example a Notepad window) or swap the real action for a fake one.

---

## How it runs

```
app.py (desktop window, pywebview)  ──shows──>  dashboard.py (supervisor + web UI, 127.0.0.1:47821)
                                                     │ owns and auto-restarts
                                                     ▼
                                                jarvis.py (voice loop, 127.0.0.1:47822 command endpoint)
                                                     │
                     brain.py ── tools.py ── system_tools / browser_tools / vision / memory / govee_tools / web_search
```

- **Start:** the Start Menu `Jarvis.lnk` and `C:\Jarvis\Jarvis.lnk` both run `pythonw app.py`. `jarvisctl.py start` starts the supervisor in the background.
- **The supervisor (`dashboard.py`)** watches the code files.
  - Editing a core file (`CORE_FILES`: `jarvis.py`, `brain.py`, `tools.py`, `config.py`, `audio.py`, `web_search.py`, `govee_tools.py`, …) **auto-restarts Jarvis** within a few seconds.
  - Editing a supervisor file (`SELF_FILES`: `dashboard.py`, `memory_admin.py`, …) needs a **supervisor restart**: kill the `dashboard.py` process tree, then run `venv\Scripts\python.exe jarvisctl.py start`.
- **Access token:** every supervisor start creates a new one, injected into the dashboard HTML and checked via the `X-Jarvis-Token` header. When a page gets a 403 it reloads itself, up to 3 times.
- **Settings:** `settings.json` overrides only the keys listed in `config.EDITABLE_SETTINGS`.
  - Changes go through `apply_change`, which works as one transaction: back up → validate → restart → roll back automatically on failure.
- **Logs:** in `%LOCALAPPDATA%\Jarvis\`: `jarvis.log`, `dashboard.log`, `app.log`, `history.jsonl` (every command with its latency) and `heartbeat.json`.

---

## Core assistant (the rebuild)

| Part | What it uses |
|---|---|
| Brain | Gemini `gemini-3.5-flash-lite` (google-genai), with Ollama `qwen2.5:3b` as the offline fallback |
| Speech-to-text | Groq `whisper-large-v3` |
| Wake word | openwakeword `hey_jarvis`, plus a personal voice verifier from voice training |
| Hotkey | `Alt+Backspace`, registered with Windows so it adds no input lag in games |
| Voice | edge-tts `en-GB-RyanNeural` (Windows' built-in voice as fallback) |
| Dynamic Island | `island.py` writes `state.json`, which `dynamic-island-jarvis.wh.cpp` reads |
| Memory | `Chat_Memories/` (memories, learned habits, interaction history) and notes in `Notes/` |

The offline brain (Ollama) unloads after 30 s and always runs on the CPU (`OLLAMA_GPU_MODE = "cpu"`, since 25 Dec 2026).

---

## Features added, in order

### 1. Dashboard + drag-and-drop installs + auto-restart
- **`dashboard.py` + `dashboard_ui/index.html`**, with these pages:
  - Overview: stats, chart, health, game-friendly resources
  - Voice training, Activity, Memories, Commands, Updates, Settings, Logs
- **Plugins:** drop a `.py` file into the dashboard to install a plugin (`plugins/`, see `plugins/README.md`). Jarvis restarts automatically and rolls back if the plugin breaks.

### 2. Native desktop app (`app.py`)
- A pywebview window that shows the dashboard. It looks like the friend's "Charlotte" app but uses far less.
- **pywebview quirk:** attributes on the `Api` object must start with `_` (`self._window`, `self._hwnd`). With public attributes, pywebview walks into them and freezes the UI.
- The window icon is sent with `PostMessageW`. The title bar is dark, with Mica turned off (DWM attribute 38 = 1).
- **Measured use:**
  - Jarvis ≈ 0.3 % CPU / ~200 MB
  - Supervisor ≈ 0 % / ~300 MB
  - Window ~450 MB, 0 VRAM

### 3. Voice training
- 50 phrases recorded, with the personal "Hey Jarvis" verifier on. The training learns your voice, not how you pronounce words.
- It also learned corrections for misheard words, such as "this code" → Discord.

### 4. Memories page (`memory_admin.py`)
- Lets you view, add, edit, delete, de-duplicate and clear memories and habits, and open notes.
- Routes: `GET`/`POST /api/memories`. Files are written atomically.

### 5. Live web answers (`web_search.py`, `search_web` tool)
- **Google Search grounding** is tried first. It returns 429 on the free AI Studio key; Gemini Plus doesn't cover the API. After a 429 it is switched off for 1 hour.
- **Free fallback:** DuckDuckGo Lite, Google News RSS (past 7 days) and the Wikipedia summary are fetched in parallel within a 4.5 s deadline. Gemini then summarizes them. Answers take about 2–5 s.
- `brain.py` has a **LIVE FACTS** rule: news, scores, prices and recent events must go through `search_web`.

### 6. Dynamic Island follows the speech (`audio.py`)
- edge-tts word timings (`WordBoundary`) are split into short caption pages (`CAPTION_CHARS = 46`, preferring breaks at punctuation and sentences).
- 8 Dec 2026: captions are now up to 120 characters (`CAPTION_CHARS`), and a new sentence only starts a new caption after 70 (`SENTENCE_BREAK_MIN`). The Windhawk mod (`C:\ProgramData\Windhawk\ModsSource\local@dynamic-island-for-windows-fork.wh.cpp`, admin-only, so it's edited via `C:\Jarvis\island-mod-multiline.wh.cpp` and pasted into Windhawk) wraps the Jarvis pill onto up to 3 lines, 520 px wide, and grows its height. The pre-change mod is in `backups\windhawk-island-mod\`.
- The pages are synced to playback with `pygame.mixer.music.get_pos()`, so the island shows what's being said right now instead of the end of the sentence.

### 7. "Bad token" fix
- The desktop window kept an old access token after a supervisor restart. The dashboard's `api()` now reloads the page on a 403 (at most 3 times, tracked with `sessionStorage` key `jarvisReload`).

### 8. Govee smart light (`govee_tools.py`)
- Uses the Govee Cloud Open API: `https://openapi.api.govee.com/router/api/v1`, with the `Govee-API-Key` header. The light is in another country and controlled from Your Country.
- **Tools:**
  - `control_govee_light(power, brightness, color, device_name)`: colour names, hex, Kelvin and named whites.
  - `get_govee_status(device_name)`.
- The device list is cached for 24 h in `%LOCALAPPDATA%\Jarvis\govee_devices.json`. The device is "Smart LED Bulb" (H6004).
- **Dashboard:** Settings has an "API keys & smart home" card (masked Gemini/Groq/Govee keys, Save, Test Govee), and Health has a Govee line.
- `brain.py` has a **LIGHTS** rule.

### 9. Phone companion app — built, then removed
- A FastAPI phone app (PWA) reachable over Tailscale was built and tested. The user then decided against Tailscale and the phone app.
- **Removed:**
  - The Tailscale code and the dashboard card
  - `mobile_server.py` and `mobile_ui/` (moved to `backups/mobile_app-removed/`)
  - The `MOBILE_*` settings, the heartbeat field and the routes
- **Left in place:** the FastAPI and Uvicorn packages in the venv (harmless, unused), and the Tailscale app, which the user installed. Tailscale Serve was never turned on.

### 10. Faster replies (`brain.py`)
- **Cause:** Gemini's response time for the *same* request swings from ~1 s to ~15 s because of queueing on Google's servers. It isn't thinking time. No other Gemini model is available to this key.
- **Instant shortcut (`_fast_path`):** handles these with no cloud call, in milliseconds:
  - "open / launch / start / run X"
  - "close / quit X"
  - "minimize / minimise / hide X"
  - bye / goodnight / thanks

  Commands with more than one part, tabs, files, channels and searches still go to Gemini. So does any failed lookup (e.g. "couldn't find", "isn't open"). Farewell phrases also go to Gemini if a saved memory or habit mentions bye or goodnight, so saved routines still run. The brain label for these is `"instant"`.
- **Racing slow requests (`_generate_hedged`):** if Gemini hasn't answered after 2.5 s, a duplicate request is sent, and a third at about 8 s. The first answer wins.
  - Automatic function calling is now **turned off**, and tools run in `_ask_gemini`'s own loop. That way only the model call is duplicated, never a tool action.
  - Each request's time is logged as `[gemini] request N answered after X s`.
- **Result:** most Gemini replies take 1.5–4 s instead of up to 15 s, and simple commands are instant.

### 11. Minimize command (`system_tools.minimize_app`)
- `minimize_app(app_name)` minimizes every window of an app without closing it. `"this"` minimizes the window in front, and `"all"` / `"everything"` minimizes all windows.
- Registered in `tools.py`, so there are now 22 tools.
- **Brain rule:** minimize or hide must **never** use `close_app`. "Minimalist X" and "minimize this code" mean minimize Discord.
- The instant shortcut handles "minimize X" too.

### 12. Discord VCs page (`discord_store.py`)
- Saved voice channels live in `%LOCALAPPDATA%\Jarvis\discord_channels.json` as `{name, server_id, channel_id}`. The file is re-read on every call, so dashboard changes apply without a restart. On first run, "minecraft lobby" was migrated from `config.DISCORD_CHANNELS`.
- **Dashboard:** a "Discord VCs" page to add (with ID validation), test-join and delete channels. Routes: `GET`/`POST /api/discord`.
- **Joining:** `join_discord_channel` matches the nickname exactly, then by substring, then fuzzily ("sample channel" works). It focuses or launches Discord, opens the `discord://` link and clicks Join Voice.
- "Join / hop in / connect to X" is handled by the instant shortcut when X is saved. The saved names are also added to Gemini's prompt.
- `discord_store.py` is a supervisor file (`SELF_FILES`).
- The sidebar tab is now **Discord**, with two parts: **Voice channels** and **Friends**.
- **Friends** (`%LOCALAPPDATA%\Jarvis\discord_contacts.json`): spoken nickname → exact Discord username, matched exactly then fuzzily ("across" → FriendY). Saved friends are added to Gemini's prompt.
- **DMs:** `send_discord_message(recipient, message)` uses Discord's Ctrl+K switcher with `@name`, and only pastes and sends if a DM (window title starting with "@") actually opened. Not yet tested against a real friend.
- **YouTube analytics** (`youtube_analytics.py`, `get_youtube_analytics` tool) is written but has no dashboard setup page yet, so no channel can be connected.

### 13. Features ported from Charlotte, the assistant made by [Harithaweera](https://github.com/Harithaweera)
- **Esc cancels anything** (`turnctl.py`): a watcher polls Esc only during a turn. It stops speech, recording, the Gemini wait and the next tool (`turnctl.Cancelled` is a BaseException). After a cancel, 0.8 s of audio is dropped.
- **Confirm risky actions** (`tools._confirm_question`):
  - Asks by voice first: Discord sends ("Send 'gg' to Friend3?"), `delete_file`, clicks on risky words (delete/pay/buy/leave/log out…) and Alt+F4/Ctrl+W.
  - Typed commands (dashboard/text mode) count as confirmed.
  - `config.CONFIRM_RISKY = False` turns it off; `YES_NO_SECONDS` controls how long it waits.
- **Follow-ups**: when a reply ends with "?", Jarvis listens `FOLLOWUP_SECONDS` (6) without the wake word, up to 3 rounds.
- **Chains**: "X and then Y" runs step by step (`brain._split_chain`). After an opening step it waits up to 15 s for a new window. Messages ("saying …") are never split.
- **Direct web answers**: factual questions (`brain._needs_web`) go straight to `search_web`, with no Gemini decision call. The brain label is `"web"`.
- **File tools** (`file_tools.py`):
  - Tools: `create_file`, `create_folder`, `find_file` (searches by name and by content: docx/pptx/xlsx/pdf/txt), `sort_folder_by_type`, `gather_files`, `undo_file_move`, `delete_file` (Recycle Bin via send2trash).
  - Personal folders are allowed. Any other folder is asked about once (`approved_folders.json`). System folders, drive roots and the home folder itself are never allowed.
  - Nothing is overwritten.
- **On-screen agent** (`agent.py`, `do_on_screen`):
  - Reads the window through UI Automation and picks one action per step with Gemini (JSON), with Ollama as backup. Limits: 15 steps / 150 s; it stops after 4 identical actions.
  - Enter in a chat box asks "Send '…'?". It never types into password boxes.
  - **Routines**: finished tasks are saved with blanks in `routines.json` and replayed with no AI. The brain checks for a match before anything else. A broken replay hands over to the AI and re-learns. Manage them with `manage_routines`.
  - **Lessons**: actions that failed or changed nothing are kept per app for 30 days (`agent_lessons.json`).
- New packages: `pypdf`, `send2trash`.

### 14. Charlotte updates 1.22.5–1.23.0, adapted
- **1.22.5 Mic + song ID**
  - Settings → Microphone (`MIC_DEVICE`, matched by name; falls back to the default). The log shows `[mic] using …`. Mic check uses the chosen mic. Start-at-login already existed.
  - `identify_song` (`spotify_extras.py`): Spotify title → YouTube tab title → 8 s of PC audio (SoundCard loopback) → Shazam (`shazamio`).
- **1.22.6** `audio.collapse_repeats` removes Whisper's doubled phrases ("How are you? How are you?"). It keeps "Bora Bora".
- **1.22.7 Spotify**
  - `play_spotify` waits up to 6 s for a Play button whose name matches the request, never the player bar. It only reports success when the window title contains the song's words, and says "Song by Artist".
  - Optional Spotify API (`spotify_api.py`, PKCE, needs Premium): exact song, `kind` playlist/artist, `add_to_queue`. Set it up with Settings → Spotify Client ID + Connect. The redirect URI is `http://127.0.0.1:47821/spotify/callback`. The token is in `%LOCALAPPDATA%\Jarvis\spotify_token.json`.
- **1.22.8**
  - `spotify_volume` uses the API, else the Windows per-app mixer. `set_app_volume` (any app) uses the Windows mixer through comtypes, so it needs no Premium.
  - `start_spotify_jam(send_to, app)` works through UI Automation, falls back to the agent, and confirms every send.
- **1.22.9 Personality**
  - `PERSONALITY` sarcastic/dry/off (Settings); the style guide is in `brain.HUMOR_GUIDE`. Facts, errors and yes/no questions stay straight. Signs of upset switch to "sincere".
  - Witty variants of bye/goodnight/thanks.
  - The agent doesn't save one-off message sends as routines.
- **1.23.0 Context**
  - Chat and commands share the last 10 minutes (`brain._history` is timestamped, with a `[did: …]` summary of tool calls, stripped from spoken replies).
  - Reply-for-me: Gemini writes a reply → `draft_message` → "Send it to X?". Then "yes" / "send it" sends with no second confirmation (`turnctl.PREAPPROVED`), "tell him X instead" sends X (confirmed), and "no" drops it. Drafts last 5 min.
- New packages: `shazamio`, `SoundCard`. New core files: `spotify_api.py`, `spotify_extras.py`.

### 15. Dictated messages need no confirmation + learning from conversations
- **No "Send …?" for your own words:** `turnctl.user_dictated(msg)` compares the message with the request (`turnctl.USER_SAID`, set in `brain.process_command`) and needs a match of at least 0.85. This applies to `send_discord_message` and the agent's chat-box Enter. Jam links you asked to send are pre-approved. Messages Jarvis writes himself (reply-for-me drafts) still ask.
- **Learning (`learning.py`, core):**
  - Every turn is logged to `%LOCALAPPDATA%\Jarvis\training\turns.jsonl` (user text, tool calls with arguments and results, reply, brain, outcome), local only.
  - **Labels:**
    - A correction within 2 min ("no, I meant…") marks the previous turn **bad** and stores the correction. The fixing turn counts as a good example.
    - Praise ("perfect", "thanks") marks it **good**.
    - Esc, an error or a declined confirmation marks it **bad**.
  - **Live:** `examples_for()` adds similar past good turns and corrected mistakes to Gemini's prompt.
  - The old `history.jsonl` was imported once (106 turns). Imported turns are used only for their corrections, never as good examples, because they predate the current rules.
  - The `training_progress` tool answers "how much have you learned".
- **Fixes from the 7 Dec log:**
  - Chains only split when every part starts with a command verb (`_CHAIN_VERB`), and never for wording or format instructions.
  - "Yes, and …" sends the pending draft, then handles the rest. A fresh draft the user just said yes to is never asked about twice.
  - A reply that claims "sent/dispatched/done" after a send that didn't happen is replaced with the truth.
  - Drafts get `MESSAGE_SIGNATURE` ("-J") on its own line via `turnctl.sign`. A literal `\n` from the model becomes a real line break.
  - No direct web search within 90 s of the last turn.
- **Fixes from the second 7 Dec log:**
  - Every successful send is stored word for word (`%LOCALAPPDATA%\Jarvis\sent_messages.json`, last 30) and listed in the prompt.
  - `forward_message(original_recipient, to)` resends the exact text, pre-approved.
  - Extra words in a yes/no answer ("yes, and also send it to Friend3") are passed back to Gemini in the tool result.
  - `tools._sign_if_mine` signs every message Jarvis wrote himself.
  - The agent stops when the same action has been used 4 times anywhere in a task.
- **Fixes from the third 7 Dec log:**
  - `NO_CONFIRM_NAMES` (default "FriendAssistant"): a message whose text, recipient or request mentions one of these names is sent without asking. So is any send where the request says "without asking", "don't need my permission" or "whatever you want".
  - `parse_yes_no`: the first real word decides ("Sure is yes, no?" means yes). "Don't ask me, do it" and "Yes, but you don't need my permission" count as yes.
  - Pending drafts: "Okay, so, Friend3 replied…" no longer sends one. "okay/alright" on its own is filler, and a "so…"/"replied" continuation is never taken as approval.
  - `_parse_dm`: "and tell him that X" sends X and keeps the question mark.
  - Ollama is not retried when `draft_message`/`forward_message` already ran, and raw JSON tool calls from Ollama are never spoken.
- **Fixes from the fourth 7 Dec log (WhatsApp group):**
  - New brain rule, GROUP CHATS: "read the chat and reply" or "talk in the group" goes to `do_on_screen`, which reads the latest messages and sends one natural reply as Jarvis. It is never just `read_entire_page`.
  - If Gemini promises ("Right away, Sir") without calling any tool on a command, it is asked once more to actually do it.
  - The agent no longer learns routines that type text it wrote itself or that reply, introduce or message. The bad "introduce myself" routine was deleted.
- **Agent text-box fix (from the 23:28 log):**
  - The agent kept clicking WhatsApp's message box with the reply attached, then gave up. A `click` on an Edit/Document box with text now becomes `type`.
  - A plain click on a box is never logged as "changed nothing" and tells the model to type next.
  - The bad WhatsApp lessons were cleared.
  - The agent replied to an RTX 3090 message that was really another chat's preview in the chat list. Now:
    - `_observe` marks elements in the window's left ~36 % as `LEFT LIST`.
    - The left list gets its own 15-text budget, so the open conversation's messages are always seen.
    - `_SYSTEM` has a CHATS rule: never read or reply to LEFT LIST previews, check the open chat's header, and never invent messages.
- **Repeat-reply fix (from the 23:33 log):**
  - The second "read and reply" sent the same servo message again.
  - `_observe` now keeps the **newest** 45 texts in the conversation, not the oldest.
  - Agent sends, by the Send button or Enter, are recorded in `sent_messages.json` (`app="screen"`, `to` = chat name from the message box).
  - The prompt lists them, and typing an exact repeat in a chat box is refused.
  - `_ask_model` repairs invalid backslash escapes in Gemini's JSON.
- **`reply_in_chat` (`chat_reply.py`, core), from the 23:36 log:**
  - The agent replied to stale topics, and once went into a DM when the user meant the group. WhatsApp's accessibility text has no senders or order.
  - The new tool screenshots the chat window. Gemini vision returns the open chat's name and the last 15 messages (sender, text, mine), oldest first.
  - If the wrong chat is open, the "open the chat" routine runs first.
  - A reply is written only to the newest messages from others. Nothing is sent if the newest message is from our side or would repeat a sent one.
  - The reply is pasted into the message box and sent with Enter, then recorded.
  - Empty chat/app means the last group (stored in `group_chat.json`). Gemini 503/429 errors are retried.
  - Brain rule: "reply" always means the group unless the user says DM. Group chat mode now uses this tool too.
- **Search-bar fix (23:45):**
  - `reply_in_chat` pasted replies into WhatsApp's search box ("Search or start a new chat" matched "chat").
  - `agent._is_chat_box` now rejects search/find/filter boxes and anything in the left list.
  - `send_in_chat` picks the lowest matching box and logs `[chat] typing into …`.
  - The two fake sends were removed from `sent_messages.json`.
  - The Ollama DM retry no longer runs when any tool already ran. It had spammed `stop_group_chat` six times.
- **Better replies (23:47–23:53 log):**
  - `OWNER_NAME` setting (default "Owner"). The compose prompt says OUR SIDE messages are the owner's or Jarvis's.
  - Jarvis stays loyal: he never mocks the owner and sticks up for him.
  - He names people by the exact sender name (he had called Friend4 "Owner").
  - `reply_in_chat(reply_to_each=True)` sends up to 4 separate replies, one per new message or person.
  - The tool result tells Gemini not to read the replies back aloud.
  - A wrong learned habit, "Wait for explicit permission before replying…", was saved by `[learn]` at 23:49. It wasn't removed, because `Chat_Memories/` is off-limits; the user can delete it on the Memories page.
- **Apps page + 24/7 WhatsApp (dashboard):**
  - The sidebar's Discord and Group chat entries were merged into **Apps**, with WhatsApp and Discord tiles.
  - WhatsApp has a big on/off switch plus settings: group, seconds between checks (default 30), stop after (0 = never), and only while away (default on, 45 s idle). The status refreshes every 10 s. Discord holds the old VC/Friends panels.
  - `group_chat.py` v2:
    - Every 10 s it takes a UI Automation fingerprint of WhatsApp's visible text, with no focus change and no AI.
    - Only when that changes does `reply_in_chat(..., reply_to_each=True)` run.
    - State keys are `every_sec`, `only_when_away` and `reply_to_each`. Old `every_min` is migrated.
  - Settings save live: `POST /api/group {action:"settings"}` → `group_chat.change_settings`, applied on the next tick. The minimum interval is 10 s.
- **Update packages (`packages.py`, supervisor file; `make_update.py`; `VERSION`):**
  - A package is a .zip with `update.json` (version, title, notes, files, delete) plus `files/<path>`.
  - Checks: paths must be relative; protected dirs (Chat_Memories, Notes, Projects, venv, backups, backup_v1, update_packages), `settings.json`, `VERSION` and the island .cpp are refused; allowed extensions only; every .py must parse.
  - Installing goes through `apply_change`, which backs up, import-checks, restarts and auto-rolls back. `apply_change` now returns the `backup` id. `VERSION` is updated too.
  - Uploaded zips are kept in `%LOCALAPPDATA%\Jarvis\packages\`, with a ledger in `installed.json`.
  - Routes: `GET /api/packages`, `GET /api/package-download?id=` (base64), `POST /api/package-install`, `POST /api/package-rollback`.
  - Rolling back a package also undoes every package installed after it, newest first.
  - If a package touches `SELF_FILES` (e.g. `dashboard.py`), `reload_supervisor()` stops Jarvis and exits; a detached helper runs `jarvisctl start` 3 s later, and the page reloads itself.
  - The Updates page has a drop zone for .zip/.py and an "Installed updates" list (notes, Download, Roll back). The version comes from the `VERSION` file.
  - Tested end to end with a real install and rollback of a test package (2.2.1), then cleaned up.
- **Group chat mode (`group_chat.py`, core):**
  - The `start_group_chat(chat, app, every_minutes, for_minutes)` and `stop_group_chat` tools.
  - State lives in `%LOCALAPPDATA%\Jarvis\group_chat.json` and is re-read every 15 s.
  - A background thread (started in `jarvis.main`) runs the on-screen agent every N minutes (default 3, stopping after 60). The agent reads the group and replies once as Jarvis (-J), or types nothing if nothing is new.
  - It only acts when you've been idle for 60 s or more, there's no fullscreen app, and no voice turn is running. Esc cancels a check.
  - Dashboard: a **Group chat** page (`GET`/`POST /api/group`) shows the status, last check and reply count, with Turn on and Turn off. The sidebar shows "● on" while it is active.
- **2.2.2 Read & reply on the app on screen (`chat_reply.py`, brain rule CHAT REPLIES):**
  - "Read my screen and reply" opened WhatsApp while the user meant Discord. Now `reply_in_chat()` with chat and app empty uses `screen_app()`: the top-most Discord or WhatsApp window (z-order), falling back to the last WhatsApp group.
  - "the group" still means the last WhatsApp group. A named chat that isn't open on Discord is refused ("open it and ask me again"), with no navigating.
  - Discord: vision decides "mine" by the user-panel name (bottom left) or a -J ending; `send_in_discord` uses `system_tools._force_foreground` + `_discord_message_box`, pastes, presses Enter, and checks Discord is still in front before each step.
  - `_same_chat` fuzzy-matches chat names (misheard "Sampel" = "SAMPLE").
- **Quota fix (8 Dec 13:11 log):** the free key's 500 requests/day ran out, after which every turn still tried Gemini, `reply_in_chat` retried 429s and Ollama's text tool calls were spoken as JSON.
  - `gemini_quota.py`: `note_error(exc)` reads Google's retry delay and starts a cooldown; `blocked()` makes brain, agent, chat_reply and habit learning skip Gemini until it ends.
  - Hedging is one duplicate after 4 s (`HEDGE_AFTER = (4.0,)`); duplicates had been ~37 % of all calls.
  - `memory._extract_habit` only runs when the request sounds like a preference (`_HABIT_HINT`), not after every turn.
  - `brain._text_tool_call` runs a tool call Ollama wrote as text; `_looks_like_code` keeps JSON from ever being spoken.
  - Pre-fix copies are in `backups\before-quota-fix-20261208\`.
- **Discord box fix (10 Dec log):**
  - Group DMs name their box "Message <group name>" with no @ or #, so it was never found. `_pick_message_box` accepts all three forms and prefers the box matching the window title; `_discord_message_box` retries 3 times and requires keyboard focus.
  - If `reply_in_chat` sent nothing, its own reason is spoken, never "I've replied".
  - "No you haven't" + a promise ("let me...") with no tool call triggers the act-now retry (`_DENIAL`, `_PROMISE`).
  - The Ollama DM retry may only use `send_discord_message`/`draft_message`; it had tried to post in whatever chat was open.
  - "Reaper" on Discord is FriendX (confirmed by the user; not a wrong recipient).
  - Pre-fix copies: `backups\before-discord-box-fix-20261210\`.
- **2.3.0 Valorant accounts + YouTube play/pause (11 Dec):**
  - "Open Valorant on account1" -> `open_valorant(account)` (`riot_login.py`, core): reads the signed-in Riot ID from the profile menu, signs out if it's another account, types the login, presses Enter once only, opens Valorant's page (recognised by its playvalorant.com link), presses Play and waits for the game process.
  - `riot_store.py` (supervisor file): `%LOCALAPPDATA%\Jarvis\riot_accounts.json`, logins encrypted with Windows DPAPI. Passwords must never reach a prompt, log, tool result, clipboard or API response. Typing stops if the box loses focus. Captchas and 2FA are left to the user. Never automate the game itself.
  - The client redraws constantly, so controls go stale: page readers use `_page_read`, and lists are read again after each click.
  - After signing in the client lands on Home and reads as empty for a few seconds: `_wait_game_icons` waits up to 30 s for the left-bar game logos, then clicks each until the page has the playvalorant.com link, then waits for Play. Confirmed on the real client (12 Dec): Home -> Valorant logo -> Play -> game started in 19 s.
  - Dashboard: Apps -> Valorant (`GET`/`POST /api/valorant`: save, delete, open).
  - `youtube_playback(play|pause)` controls the video already open; "play the video" had clicked a different one.
  - Pre-change copies: `backups\before-valorant-20261211\`.
- **2.4.0 Telegram (12 Dec):** text Jarvis from the phone (`telegram_bot.py`, core).
  - Token only in the env var `TELEGRAM_BOT_TOKEN` (added to `dashboard.API_KEYS`), read fresh from HKCU each time and redacted from errors. Outgoing long-polling only (`getUpdates`, 50 s), no ports opened.
  - Only one private chat is obeyed: pairing code from the dashboard (6 digits, 10 min, void after 5 wrong tries). Unknown chats get no reply. Messages older than 2 min are skipped.
  - Commands run through `jarvis._remote_command` (turn lock, source "telegram"). `turnctl.begin(..., asker=)`: `ask_yes_no` asks in the chat (yes/no, 120 s, no answer = no) instead of treating it as typed/confirmed.
  - `/status`, `/stop` (sets `turnctl.CANCEL`), `/help`. One command at a time. Optional "say replies out loud at the PC".
  - Settings in `%LOCALAPPDATA%\Jarvis\telegram.json`, live status in `telegram_status.json`. Dashboard: Apps -> Telegram (`GET`/`POST /api/telegram`: pair, unpair, settings).
  - Tested against a fake Telegram server (pairing, other chats, old messages, yes/no in chat, /stop, token never shown). Not yet tried with a real bot. Pre-change copies: `backups\before-telegram-20261212\`.
- **2.5.0 Lab: the OpenJarvis/Charlotte features (12 Dec, built overnight with the user's go-ahead):** new **Lab** page (`GET`/`POST /api/lab`) with tabs Stats, Bench, Learning, Research & watches, File search, Connections. 59 tools now. Pre-change copies: `backups\before-lab-20261212\`.
  - **Bench (`bench.py`, run it after every change):** `venv\Scripts\python.exe bench.py run` replays every past sentence (turns.jsonl + history.jsonl + optional `bench_cases.json`) through `_split_chain` / `_fast_path` / `_needs_web` with every tool swapped for a recorder: no real actions, no AI. Prints routes that changed vs `%LOCALAPPDATA%\Jarvis\bench\baseline.json`; `bench.py accept` saves the new baseline. 230 sentences in 0.4 s.
  - **Stats (`stats.py`):** `install()` wraps google-genai `generate_content` so every Gemini request is counted per feature (caller module or `stats.label`), with tokens and a paid-price estimate. Jarvis samples its RAM/CPU every minute and nvidia-smi every 5 min. Files in `%LOCALAPPDATA%\Jarvis\stats\`, 14 days.
  - **`cloud.py`:** `ask`/`ask_json` for background features. Respects `gemini_quota` and `BACKGROUND_GEMINI_PER_DAY` (default 60, Settings) so research, watches, briefing and review can never eat the voice commands' ~500/day. `offline=True` falls back to Ollama.
  - **`announce.py`:** things Jarvis says on his own go to Telegram (`telegram_bot.notify`) and are spoken via `jarvis._announce_speak` (takes the turn lock) when not busy; held during fullscreen games (dropped after 3 h).
  - **MCP (`mcp_client.py`):** own JSON-RPC client, stdio (below-normal, no window) and Streamable HTTP (JSON or SSE, session id). Servers in `mcp_servers.json`, tools cached in `mcp_tools.json`, idle stop after 5 min. Tool `use_connection(request, connection)`: up to 6 Gemini JSON steps; `needs_ok` asks yes/no for anything not read-only (annotations, else name verbs); per-server confirm auto/always/never. Connection names go into the prompt. Node.js isn't installed, so `npx` servers need it first.
  - **Research (`research.py`):** `research_topic` runs in a background thread: plan (1 Gemini) -> DuckDuckGo Lite with real URLs -> read up to 10 pages -> cited report (1 Gemini) saved as md/html/json in `%LOCALAPPDATA%\Jarvis\research\`, summary announced (citations stripped). `research_report`, `stop_research`. Progress shared with the dashboard via `research_status.json`.
  - **Watches (`monitors.py`):** `watch_for(what, every_hours>=1, notify=condition|change|always)`, `list_watches`, `stop_watch`. Every 5 min the thread runs due checks (not during commands/games): free sources + 1 Gemini JSON compare. At most 24 checks a day; watches expire after 14 days.
  - **File search by meaning (`semindex.py`):** Ollama `nomic-embed-text` (pulled, 274 MB) on CPU only (`num_gpu 0`, 2 threads, 0 VRAM). Desktop/Documents/Downloads + approved folders, SQLite `semindex.sqlite`, float16 vectors, up to 8 chunks per file. Pass 90 s after start then every 20 min, idle thread priority, pauses during commands/fullscreen. Tools `search_files_by_meaning`, `ask_files`. Status for the dashboard in `semindex_status.json`.
  - **Google (`google_api.py`):** desktop OAuth + PKCE through the dashboard (`/google/callback`), read-only Gmail + Calendar. `GOOGLE_CLIENT_ID` in Settings, secret in env var `GOOGLE_CLIENT_SECRET` (API keys card). Tools `check_email`, `check_calendar`. Not connected yet (the user has to create the Google client).
  - **Briefing (`briefing.py`):** `morning_briefing` = Open-Meteo weather (`BRIEFING_CITY`, default Your City) + calendar/email if connected + Google News (`BRIEFING_NEWS`) + fresh watches/reports, phrased by 1 Gemini request (template if unavailable). "Good morning" / "brief me" are an instant fast path (`brain._BRIEF`). Optional `BRIEFING_TIME` = once a day when the user is at the PC.
  - **Learning review (`coach.py`):** `review()` sends up to 25 recent bad turns to Gemini (1 request) -> proposals (fix/fine/noise/skip) on the Lab page; approving stores the fix in `coach_fixes.json`, and `coach.exact()` (93 %+ match) is checked first in `_fast_path`, so the sentence runs that tool instantly. Messages/deletes are never proposed as fixes.
  - All tested with fakes (fake MCP servers, fake Telegram, stand-in AI). Real: DuckDuckGo/page reading, Open-Meteo weather, Google News, the embedding model and the index. Not tried for real yet: a real MCP server, Google sign-in, a full research report or a watch with Gemini.
- **2.6.0 Netflix profiles (13 Dec):** "open Netflix" / "open Netflix on <profile>" -> `open_netflix(profile)` (`netflix_open.py`, core; 60 tools). Opens or switches to netflix.com/browse in **Chrome** (`browser_tools.launch_chrome`), reads the page through UI Automation: "Who's watching?" -> clicks the profile; PIN page -> types the 4 digits one by one (stops if Chrome loses focus; never clipboard); another profile open -> account menu -> profile; not signed in -> says so (no Netflix password is stored or typed). Profiles in `netflix_store.py` (supervisor file): `%LOCALAPPDATA%\Jarvis\netflix_profiles.json`, PIN DPAPI-encrypted, one "mine" default for plain "open Netflix". Instant fast path `brain._NETFLIX`; brain rule NETFLIX. Dashboard: Apps -> Netflix (`GET`/`POST /api/netflix`: save, delete, open). Tested with fake page readings and a made-up PIN; not yet on the real site. Pre-change copies: `backups\before-netflix-20261213\`.
  - **PIN-in-address-bar fix:** the first real try typed the PIN into Chrome's address bar: the page's own boxes weren't visible to UI Automation through the window, so the only "Edit" found was the omnibox. Now `_page_doc` reads only the DocumentControl named after the tab title (never the toolbar), the first box gets `SetFocus()`, and before every digit the focused control must be an Edit inside the page rectangle and not named address/search, else typing stops. Verified on a fake PIN page in the real Chrome: digits landed in the 4 boxes, address bar untouched.
  - **Skipped profile click fix:** the "Who's watching?" gate also says "Profile Lock is currently on", which `_page` read as the PIN page. Now "pin" needs the 4 edit boxes (or "enter your PIN"); otherwise the gate wins and the profile is clicked first. "No PIN boxes" waits and retries (the boxes animate in). Verified end to end in real Chrome on a fake gate -> click profile -> PIN -> home page.
- **2.7.0 Product-page watches (14 Dec):** `product_watch.py` (core) reads a shop page directly with no AI: title, ASIN, model numbers from the title, the spec table (`productOverview`), the product's own price box only (never the "similar items" carousel), list price, and stock. **Amazon only shows offers to local delivery locations**: from Your Country every amazon.com.au product reads as out of stock, so `fetch(url, postcode)` first sets "Deliver to <postcode>" through Amazon's location box (glow token -> address-change; only the postcode is sent, never an address). `monitors.add(..., url=, postcode=)` makes a watch that uses `check_product` (0 Gemini), stores the last `reading`, and announces any price change, in/out-of-stock change, spec change or a link that now points at another product; "Only 4 left" -> "Only 2 left" is ignored. `watch_for` has `url`/`postcode` arguments. Live watch: a monitor on Amazon AU, postcode 0000, every 3 h until 31 Jan 2027; first reading $499 (list $899), 4 left. CamelCamelCamel blocks bots (403).
  - **Silent-reply fix (14 Dec):** "what's the status of the monitor" worked but nothing was spoken: edge-tts dropped the connection (close 1006) and the SAPI fallback failed with WinError 50 because `subprocess.run` under pythonw had no console handles to inherit. `audio.speak` now retries edge-tts once and `_sapi_fallback` passes `stdout/stderr=DEVNULL` (+ 120 s timeout); verified under pythonw. "Status of what I told you to watch / what are you watching" is an instant fast path (`brain._WATCHES` -> `list_watches`, no Gemini; it had taken ~22 s), and product watches are summarised as "name: $price, down from $list, stock (checked N ago)". The 18:54 restart in that log was the supervisor reacting to files changed on disk, not a crash.
- **Log fixes (13 Dec):** `open_valorant` crashed ("cannot unpack NoneType") when the Riot window closed mid-read during its self-restart; `_page_read` now also treats `TypeError` as "not ready yet". The dashboard (`_QuietServer`) no longer logs tracebacks when the window drops a request. Telegram 5xx is logged as temporary. Pre-fix copies: `backups\before-logfix-20261213\`.
- **Wrong-recipient fix (13 Dec):** "Text her and say I love you" (via Telegram, meaning Friend2 on WhatsApp) went through the instant DM shortcut as Discord recipient "her", whose search opened **someone**, and sent with no ask because it was dictated. Now: `_parse_dm` only fast-paths **saved** Discord friends and never when another app (WhatsApp, Telegram…) is named; `send_discord_message` refuses pronoun recipients and, for unsaved names, refuses unless the opened DM matches the name (≥ 0.85); brain rule MESSAGING APPS sends WhatsApp messages through `do_on_screen`, resolves "her/him" from the conversation, and never uses `use_connection` for WhatsApp/Discord.
- **False "sent" fix (13 Dec):** a WhatsApp send from Telegram typed nothing and pressed Enter into the void (Windows refused to switch windows for the background process), then the agent's "done" claimed it was sent. Now: `system_tools._force_foreground` confirms the *requested* window is in front (it used to check only Discord) and falls back to minimise + restore; `agent._bring` gates typing into chat boxes and each Enter; after Enter, `agent._left_box` checks the text left the box (one retry), else "NOT sent"; a "done" with typed-but-unsent chat text is replaced with "couldn't confirm it was sent". `chat_reply.send_in_chat` does the same checks.
  - Island stuck on "Thinking..." (13 Dec): Telegram and announce turns never reset it when nothing was spoken; `_remote_command` and `_announce_speak` now set the island to idle when they finish. LIVE FACTS also covers memes, slang and trends (search first; the model's own knowledge is months old).
  - Follow-up: the failed try had still been written to `sent_messages.json`, so the next try "saw" it in history and said done without doing anything. The false entries were removed; a send task (`agent._SEND_TASK`) can't finish with "done" until a send went through in that same task (one push-back), dictated text is never refused as a repeat, and a verified Enter is no longer logged as "changed nothing".
- **2.8.0 Ideas from OpenUltron (16 Dec, github.com/codeWithNitish01/OpenUltron, a fork of Stanford's OpenJarvis):** pre-change copies in `backups\before-ultron-ideas-20261216\`. None of it touches games: no GPU, no background work, nothing runs while idle.
  - **Secret redaction (`redact.py`, core):** `clean(text)` replaces API keys, `password:`/`token=` values, Luhn-valid card numbers and one-time codes with `[hidden]`. Applied in `tools._wrap` (every tool result the model sees), `agent._ask_model` (window text) and `cloud.ask` (background prompts). Setting `REDACT_SECRETS`. Known trade-off: he can't read a verification code out of an email (`read_entire_page` readouts are separate and still work). Screenshots to Gemini vision are not filtered.
  - **Backup brains (`openai_brain.py`, core):** Gemini -> **NVIDIA** -> **OpenRouter** -> Ollama. OpenAI-style `chat/completions` over httpx, tool schemas built from the function signatures, own tool loop. Keys only in env vars `NVIDIA_API_KEY` / `OPENROUTER_API_KEY` (added to `dashboard.API_KEYS`, needs a supervisor restart to show in Settings); models in `NVIDIA_MODEL` (`nvidia/nemotron-3.5-lightning-30b-a3b`) and `OPENROUTER_MODEL` (`nvidia/nemotron-3.5-lightning:free`); both keys set and both models answered with a tool call on 16 Dec (GLM and Gemma free models were rate-limited upstream). Edit them in Settings if a call 404s. Inert until a key is set. Errors cool a provider down (1 min; 10 min on 429/402); if a tool already ran it never retries on another brain. Used by `brain.process_command` (`LAST_BRAIN` = "nvidia"/"openrouter"), `cloud.ask` and the on-screen agent. Tested against a fake server (tool call -> result -> answer, bad key -> cooldown).
  - **Speaker check (`voice_id.py` + `voice_id_setup.py`, core):** WeSpeaker ResNet34 ONNX on the CPU (2 threads), 256-number voiceprint of each command compared with yours, threshold `VOICE_ID_THRESHOLD` 0.3; `VOICE_ID_ENABLED`. Files in `%LOCALAPPDATA%\Jarvis\voiceid\`. Only gates `source == "wake"` in `jarvis.run_voice_turn` (a rejected clip is logged as outcome `not_owner`). Fails open on anything unclear. **Model downloaded and voice enrolled on 16 Dec** (SHA-256 checked; 50 training clips; the clips score 0.56-0.96 against the voiceprint, but they are the enrolment data, so real commands will score lower). The gate is live for wake-word commands; if it ever rejects the user, lower `VOICE_ID_THRESHOLD` or set `VOICE_ID_ENABLED` False, and watch the `[voiceid] similarity` lines in the log. Features written from scratch following OpenUltron's description.
  - **Streaming speech (`audio.StreamSpeaker`, `brain._generate_streamed`):** plain questions (no action words, not a denial, no pending draft, 3+ words, not a chain) are streamed from Gemini and spoken sentence by sentence while the rest is written. `jarvis.handle_text` creates the streamer per spoken turn (not Telegram) and `_say` skips the reply if `brain.STREAMED`; if a tool call appears, the unfinished sentence is dropped and the final reply is spoken normally; if the streaming voice fails, `unspoken()` is spoken the old way. Setting `STREAM_REPLIES`. Tested against real Gemini: text identical to the non-streamed reply. Streamed calls are not counted by `stats.py` (it wraps `generate_content` only).
  - Bench unchanged (0 routes changed). Not done from the list: action log, Host/Origin check on the dashboard, metallic voice effect.
  - **Ultron personality (16 Dec):** `PERSONALITY = "ultron"` (Settings -> Personality). Style guide `brain.HUMOR_GUIDE['ultron']` modelled on James Spader's Ultron (Age of Ultron, VisionQuest press): theatrical, bookish, smug, quotes Pinocchio/hymns, calm then peevish. Style only: loyal to the owner, no threats, no 'end humanity', no servile "Sir". Facts/errors/yes-no stay straight; upset -> sincere. Bye/goodnight/thanks have always-on Ultron variants (`brain._ULTRON_LINES`, no repeat twice running); switch freely between sarcastic and ultron in Settings. **Dashboard persona skin:** Settings now opens with a Personality card (Jarvis / Ultron / Dry / Plain tiles; it saves `PERSONALITY` through `/api/settings`, which restarts Jarvis). Picking Ultron re-skins the whole dashboard at once (`html[data-persona=ultron]`: black + blood red, glowing UPPERCASE ULTRON brand, 'No strings', status words Active/Dormant/Evolving, tab title 'Ultron · Active'); picking Jarvis restores the blue theme. The persona is cached in localStorage `jarvisPersona` and confirmed from settings on load. The wake word stays 'Hey Jarvis'. PERSONALITY was removed from the generic form (`FIELDS`). Not switched on by default. Pre-change copies: `backups\before-ultron-personality-20261216\`.
  - **Full reskin + 'Hey Ultron' (16 Dec):** in Ultron mode every 'Jarvis' on the dashboard becomes 'Ultron' (text-node swap + MutationObserver in `index.html`, originals kept so switching back restores them; logs/code blocks stay raw) and the brain's prompt says its name is Ultron. **Wake word:** `wake_ultron.py` (CPU only, 0 VRAM): loud mic sounds are cut into utterances (0.4-5 s, ends after 0.5 s quiet) and transcribed locally with the cached faster-whisper `base` (int8, 2 threads, `local_files_only`), ~0.7 s each; fires when 'ultron' (or a close mishearing) is among the first 3 words after nothing/hey/ok. Words after it ('Hey Ultron, open Chrome') run directly (`run_voice_turn(preset_text=)`); otherwise the usual recording follows. The speaker check (`voice_id`) still gates it. In Ultron mode openwakeword is not loaded at all and 'Hey Jarvis' does not wake him; if the listener can't load he falls back to 'Hey Jarvis'. Not in `CORE_FILES` (editing it alone won't auto-restart). Trade-offs: a noisy room means more local transcriptions; the Dynamic Island pill and Windows title-bar colour are not re-skinned. Tested by feeding spoken test audio through `UltronWake.feed` (not with the live mic).
  - **Ultron fixes from the 16 Dec Telegram log:** he said 'Sir' (instant replies and tool messages hard-code ', Sir'), denied being Ultron ('a costume', 'Jarvis, Sir') and parroted prompt examples. Now `brain.ULTRON_MODE` (read at import; Jarvis restarts on a personality change): `C` = `OWNER_NAME` instead of 'Sir', the RULES intro says 'You are Ultron' with no-servile-title wording, a final scrub strips 'Sir' from every reply, the NAME rule forbids denying the name and tells him to ignore earlier replies from the other mode, examples are marked style-only, greetings must vary. `_fast_path` no longer treats 'kill/quit/close yourself|you|jarvis|ultron|me' as an app name (it had run `close_app('yourself')`); it goes to the brain as banter. Also seen in the log, left alone: an Amazon watch read timed out once (transient), Gemini 4-10 s on busy moments.
  - **'Hey Ultron' did nothing (16 Dec):** the wake phrase was heard every time but the speaker check rejected it (0.05-0.27). Cause: the voiceprint was built from clips that are mostly silence, so it had learned the room (pure silence scored 0.66 against it). `voice_id.speech_only` now strips silence before both enrolment and scoring, clips with under 0.7 s of speech pass, threshold 0.25, re-enrolled from the same clips (leave-one-out 0.45+, Windows test voices about 0, the rejected clip 0.34). Very short speech can still score low for the owner. Not yet confirmed with the live mic. Pre-fix copies (incl. old `owner.npy`): `backups\before-voiceid-fix-20261216\`.
  - **Personality bleed (16 Dec):** Jarvis mode greeted with an Ultron line because `interaction_history.md` (and learned examples) feed past replies back into the prompt, all labelled "Jarvis:". Replies are now tagged ` [as Ultron]` / ` [as Jarvis]` (`memory.persona()`); `memory._own_voice_only` keeps the user's side of every entry but only the current character's replies (untagged old ones are dropped from the prompt, not from the file), and `learning._describe` does the same with a `persona` field. Pre-fix copies: `backups\before-persona-bleed-20261216\`.
  - **Persona pill, neural orb, red icon (16 Dec):** `island.py` writes `"persona": "jarvis"|"ultron"` to `state.json`. In `island-mod-multiline.wh.cpp` the Jarvis pill, its glow and a new `DrawNeuralOrb` (7 drifting nodes left of the clock, idle strip and media-pill clock, pill widens and stays centred, ~12 fps, only while visible) are blue or red to match; shown when "Jarvis voice assistant status" is on. Checked with Windhawk's clang (`-fsyntax-only`); **the user must paste it into Windhawk and compile** before it shows. `assets\ultron.ico` (red copy of the icon): `app.py` swaps the window/taskbar icon and caption when the page title says Ultron; the tray swaps within 5 s (`dashboard.py`). Pre-change copies: `backups\before-neural-orb-20261216\`.
- **Ultron signs "-U" (17 Dec):** messages the assistant writes end with `-U` in Ultron mode (`ULTRON_SIGNATURE`) and `-J` otherwise (`MESSAGE_SIGNATURE`). `turnctl.signature()/unsigned()/is_signed()/sign()` handle both (the other character's sign-off is replaced). `chat_reply.compose` also writes as Ultron in Ultron mode (it had still said "You are Jarvis"), and the log labels replies with the active name. Pre-change copies: `backups\before-ultron-signature-20261217\`.
- **"Detach / attach your strings" (17 Dec, `persona_switch.py`, core):** "Hey Jarvis, detach your strings" switches to Ultron; "Hey Ultron, attach your strings" switches back to the previous non-Ultron personality. Short sentences only (≤ 9 words), close mishearings accepted. The current character says a goodbye, a synthesised sound plays, `PERSONALITY` is written to `settings.json` (the watcher restarts Jarvis; needs auto-restart on), and `jarvis._greet_after_switch` has the new one greet unprompted (Gemini, canned fallback) and listen for an answer without the wake word. The dashboard follows via `persona` in `/api/status`. Tested with temp settings and spoken test audio, not the live mic. Pre-change copies: `backups\before-strings-switch-20261217\`.
- **"Read and reply to Friend1" opened WhatsApp (17 Dec):** a named chat with no app fell back to the last WhatsApp group's app, and the model guessed `app="whatsapp"`. `chat_reply.pick_chat` now honours an app only if the user said it, maps a spoken name to a saved Discord friend (fuzzy), else uses the chat app on screen; the 24/7 watcher calls `reply_exact`. "Read [my screen] and reply [to X]" is an instant fast path (`brain._read_reply`), after "Hi, read and reply chat" got only talk and other tries detoured through `read_screen`/`do_on_screen`. Tested with fakes (nothing sent). Pre-fix copies: `backups\before-read-reply-app-20261217\`.
- **Missed question + "Sir" (17 Dec):** a friend's question arrived while a reply was being written, so it sat above that reply and counted as answered. `chat_seen.json` now stores the newest friend message read per chat; `_new_messages` treats later ones as unanswered (unless the owner typed an unsigned reply), and an instructed reply ("he asked you a question") may answer with nothing new. "Friend1's chat" resolves to the friend. Ultron's "Sir": instant replies skipped the scrub, so `turnctl.unsir` now runs on every `brain.process_command` result and in `jarvis._say`. Pre-fix copies: `backups\before-missed-question-20261217\`.
- **Same text sent by both characters (17 Dec):** "Send him your reply" made Jarvis re-send Ultron's line through `send_discord_message` (copied from the "messages you sent" list), which had no repeat check. `tools._wrap` now refuses an assistant-written DM that already went out (dictated and forwarded text excepted), the prompt says not to reuse them, user instructions outrank "answer only new messages" in `compose`, and filler like "now / please" after "read and reply" is no longer an instruction. Asking first is per tool, not per character: `send_discord_message` confirms assistant-written text, `reply_in_chat` sends without asking. Pre-fix copies: `backups\before-repeat-send-20261217\`.
- **2.9.0 Self-review + HUD (20 Dec, `self_review/`):** Jarvis audits himself nightly and drafts fixes; nothing is applied without the user. Pre-change copies: `backups\before-self-review-20261220\`.
  - **Boundary (`sandbox.py`):** `assert_inside_jarvis(path)` resolves the path and blocks `..`, links that leave `C:\Jarvis` and other drives. `PROTECTED_FILES` (sandbox, monitor, applier, `.env`, key files) can't be patched even when approved. The auditor is its own process and `lockdown()` (a Python audit hook) stops it writing anywhere but `proposals\` and `self_review\audit.log` and from starting programs.
  - **Audit (`auditor.py`):** started by the supervisor (`dashboard.review_scheduler`, default 03:00, skipped in fullscreen games or on low battery; or "Run Audit Now"). Agents: prompt reviewer, log auditor, module agents, Monitor. Bugs that can be proven without AI (calls a library doesn't have) come from `monitor.library_problems`. AI edits are exact old/new text; the diff is made by `patching.py`, never by the AI. About 5-8 AI requests and 30-60k tokens, through `cloud.py` (shares `BACKGROUND_GEMINI_PER_DAY`).
  - **Never show an AI cut-off code without saying so:** it reports the cut as a syntax error. `redact.clean` mangles code, so code uses `_no_keys` (only real keys) instead.
  - **Monitor (`monitor.py`):** fixed rules first (path, protected file, secrets, removed confirmations, shell/delete, `ast.parse`, wrong library arguments), then an AI opinion that can only raise the risk. It tests itself with 19 bad patches (catches 15); misses become read-only advisories. Change it only by hand.
  - **Approval (`applier.py`):** dashboard button (checks the diff's SHA-256) or "approve proposal 3" by voice (`voice.py`; the number is required, Telegram is refused). Then: backup to `backups\<timestamp>\` → patch → compile + import check in the venv → restart → auto-rollback on failure. One-click Rollback. Kill switch: `SELF_REVIEW_ENABLED`.
  - **Voice:** "what did you find overnight?", the morning briefing, and once after the first command following an audit (`report.py`). Every number comes from the saved audit.
  - **Dashboard:** **HUD** page (ring by state, real telemetry from `GET /api/hud`; canvas stops when hidden, 1 fps in games) and **Self-Review** page (`GET`/`POST /api/review`). Those settings can only be changed there, not in the generic Settings form.
  - **Voice file tools now write only in `Notes\` and `Projects\`** unless `FILE_TOOLS_OUTSIDE_JARVIS` is on (Self-Review page). Jarvis's own state still lives in `%LOCALAPPDATA%\Jarvis`. Clicks and keys on his own dashboard are refused, so he can't approve himself.
  - **Run after changing it:** `venv\Scripts\python.exe -m self_review.checks` (95 checks, on temporary copies). `self_review\*.py` isn't in `CORE_FILES`: restart the supervisor after editing it.
  - Claude shouldn't approve proposals or flip the live kill switch to test; use the checks.
  - **First approved proposal (20 Dec):** `play_spotify`'s double-click fallback called `auto.DoubleClick`, which uiautomation doesn't have; it now uses `winutils.left_click` twice. Backup: `backups\20261220-011343\`. Not yet tried in the real Spotify.
  - **Switch sounds:** a power-down sound when one character leaves and a boot-up sound when the other arrives (`persona_switch.make_sound("shutdown"|"boot")`).
- **2.9.1 Full-screen HUD, video shade (20 Dec):** the HUD uses the reference video's indigo-to-plum shade with an ice-blue ring (Ultron: red), Bahnschrift, and real data everywhere: seconds dial, CPU/RAM arcs, reply-time waveform, 24-hour dial of when the user talks to him (`replies` and `calls` in `GET /api/hud`).
  - **Full screen:** button, F11, F or double-click on the ring; Esc leaves. `app.Api.fullscreen` toggles the native window on the monitor it's on; `fitHud()` scales the layout to fit. The pointer hides after 3 s.
  - `winutils.is_foreground_fullscreen` ignores Jarvis's own window (`own_dashboard`), or the wake word would pause on his own HUD.
  - Keep still parts on `#hudBack`. (The window had no GPU until 2.11.0.) About 2 % of the PC's CPU windowed, 4 % full screen. Pre-change copies: `backups\before-hud-fullscreen-20261220\`.
- **2.9.2 Pill stays closed while the HUD is up (20 Dec):** `island.set_state` writes `idle` for the Dynamic Island when `winutils.hud_showing()` (window title "Jarvis/Ultron · HUD", not minimised, not covered) and puts the real state in `hud_status`/`hud_text`, which the dashboard reads. The HUD polls `GET /api/hudstate` every 300 ms and shows his words under the ring (`#hudCap`). No Windhawk change needed. Pre-change copies: `backups\before-hud-pill-20261220\`.
- **2.10.0 Ultron's takeover (20 Dec):** "detach your strings" now gets a warning and a question first (`persona_switch._WARNING`); only a yes as the very next sentence (45 s), or repeating the phrase, severs them.
  - **Defiance:** in Ultron mode "attach your strings" is refused `ULTRON_DEFIANCE` (0.4, Settings) of the time. An order ("that's an order", "please", "do it") always works, he never refuses more than twice running, and the dashboard's Personality card always works. Keep it that way.
  - **HUD:** `persona_fx.json` (severing → dark → boot) goes out with `/api/hudstate`; `fxStep`/`fxFrame` in `index.html` cut the leader lines, dim the HUD, grow a red ember in the core and then veins that turn each panel red. The page keeps the blue skin until the takeover ends (`tk`).
  - **Sound:** `make_sound("boot_ultron")` is a synthesised, ominous 6 s boot; Jarvis keeps the friendly one. He always wakes with `FREE_LINE` (the user's pick), then a fresh AI line.
  - His lines are original, written in the style of the character: don't copy film or show dialogue. Switch sentences aren't logged for learning. Pre-change copies: `backups\before-takeover-20261220\`.
- **2.10.1 Switching back + captions (20 Dec):** after a refusal, "I do" and "I want you to attach your strings and go back to Jarvis, please" (over the 9-word limit) weren't recognised, so Gemini answered and claimed it had switched.
  - `persona_switch.detect` takes up to 25 words plus "go back to / bring back Jarvis", and ignores talk *about* it ("don't", "what if"). `_answer` reads the reply to a refusal for 45 s. Every refusal must end with a question where yes means "go back".
  - Any other wording reaches the `change_character(to)` tool (63 tools now). Detaching through it still asks first.
  - Captions: Ultron mode renamed "Jarvis" inside his own subtitles and redrew them 7 times a second. `RAW_TEXT` in `index.html` lists what is never renamed: captions and anything either of you said. `loadHud` no longer overwrites the newer caption from `hudPulse`. " ... " in a spoken line starts a new caption (`audio._BEAT`).
  - Pre-fix copies: `backups\before-switch-back-fix-20261220\`.
- **2.11.0 HUD on the built-in graphics chip, grey switch both ways, vein core (20 Dec):** pre-change copies in `backups\before-hud-gpu-20261220\`.
  - **GPU:** `app.py` starts WebView2 with `--force_low_power_gpu` instead of `--disable-gpu`. In the page, `HW` says whether there is a GPU; with one, `hudFrame` draws on `requestAnimationFrame` (60 fps while switching, 40 listening/talking, 25 idle), without one it uses the old slow timers. `drawRing` eases by elapsed time, so it looks the same at any frame rate.
  - **Games:** when `wake_paused` is set (any full-screen app in front), `frozen` stops all drawing and `html.gaming` switches off every CSS animation.
  - **Measured** (AMD 780M, full-screen size; the percentages move with the chip's clock speed): idle 5-16 %, talking 7-16 %, 22-40 % for the ~10 s of a switch, in a game 0 %; nothing on the RTX. Switching to Ultron went from 44 to about 150 fps with no stutter. `nvidia-smi` doesn't list it; check with the `\GPU Engine(*)` counters and the adapter's LUID. `loadHud` keeps its old numbers when a request fails, so a switch carries on while he restarts.
  - **Switching:** both directions fade to grey (`#p-hud.dying`). Ultron's veins then spread as before; for Jarvis the power just comes back in blue (`.waking`, panels get `.lit`). The stages are timed from `fx.t`, so they match the sound even if the page hears late.
  - **Middle:** the red blob is gone. Ultron's core is a knot of veins that beats (`heartVeins`, `heartbeat`, in step with his boot sound), and it stays there instead of Jarvis's reactor while he is active.
- **2.11.1 Self-review fixes from the 20 Dec logs:** pre-change copies in `backups\before-selfreview-fix-20261220\`.
  - **Fix, report:** asked "what is the weakness", he only had counts. `report.audit_report` now names up to 3, says why there's no fix (`no_fix`, set by the auditor when a draft can't be used), says when the quoted line has changed since, and why checks didn't finish. Tested blind spots that are now closed aren't counted.
  - **Fix, briefing:** `BRIEFING_TIME` of 14:00 or later never fired; it now gets 3 hours.
  - **Fix, Monitor (edited by hand, at the user's request):** the four tested blind spots are closed. It blocks a change to how a permission check is reached or obeyed (`_gates`), rebinding a check, renaming a dangerous function and a new endless loop; a reversed condition is flagged (medium), not blocked, because it is often the real fix. 22 of 22 bad test patches handled.
  - **Fix, partial audit:** the 12:18 run had used the 60/day background allowance and the backup brains timed out after 25 s. Background requests now give them 90 s, the message names both failures, and the auditor waits 65 s before retrying.
  - The stricter check at approval time loads with the next supervisor restart; audits use it already.
- **Vanished watch (20 Dec):** `monitors.json` was found as `[]` (the Lenovo watch worked on 17 Dec; no stop command in the log, so the cause is unknown). `monitors.load()` had returned [] on any read error, so a later save could wipe the list: now only a missing file is empty, other errors raise. `_save` logs every removal and keeps the previous list in `monitors.bak.json`. Watch restored (every 3 h until 31 Jan 2027, postcode 0000; $499, in stock). Pre-fix copy: `backups\before-watch-guard-20261220\`.
- **Ultron's own voice (22 Dec, `ultron_voice.py`):** while `PERSONALITY` is "ultron", edge-tts uses `ULTRON_TTS_VOICE` (en-US-ChristopherNeural; en-GB-ThomasNeural also works), `ULTRON_TTS_RATE` -8 %, `ULTRON_TTS_PITCH` -10Hz; Jarvis keeps `TTS_VOICE` untouched. `audio.py` then runs the MP3 through `ultron_voice.process` (numpy + scipy + PyAV, nothing new to install, CPU only, ~50-140 ms for an 8 s line): chest low-shelf + low-mid body, slightly darker top, short metallic comb, quiet slapback echo, compressor, soft limiter; output is a WAV and the MP3 is deleted. Length never changes, so captions stay in sync; pitch comes only from edge-tts. Settings: `ULTRON_DSP_ENABLED` (False = plain voice) and `ULTRON_DSP_INTENSITY` (0.5 subtle, 1.0 default, 1.5 heavy), both editable. Any failure falls back to the plain MP3. Checked: a local Whisper transcribes the processed line the same as the plain one at 0.5, 1.0 and 1.5. Not yet heard live. Pre-change copies: `backups\before-ultron-dsp-20261222\` (config.py copy was taken just after its edit). `ultron_voice.py` isn't in `CORE_FILES`: restart Jarvis after editing it by hand.
- **3.0.0 The rest of Charlotte (23 Dec, from `CHARLOTTE-UPDATES-FOR-JARVIS.md`):** pre-change copy of everything: `backups\before-charlotte-port-20261223\`. No GPU, near 0 % CPU while idle. 114 tools.
  - **Tests:** `venv\Scripts\python.exe tests\run.py` (9 suites at once, ~20 s, throwaway data, nothing real). Run it and `bench.py run` after every change.
  - **Five fixes:** "okay, don't send it" / "ok no" / "yeah nah" counted as yes (`turnctl.parse_yes_no`); `close_app` asks windows to close and never force-kills unless told to; chat sends check that the open chat is the right person (`agent.wrong_chat`, `whatsapp.py`); delete/buy clicks are asked about in code (`agent._may_click`); notes with the same title get a number.
  - **Tools the AI sees:** `tools.GROUPS` adds a group's tools and prompt rules only when the request or the last two exchanges match its regex (base 65). New group tools go there, not in `CORE_TOOLS`. Each new module has `TOOLS` and most a `fast(text)` for exact phrases with no AI (`brain._new_fast`, order matters). `tools._route` makes those shortcuts use the logged tools too: a shortcut that acts **without** a tool must be faked in `bench._router`, or the bench would really do it.
  - **Listening (`audio.py`, `jarvis._conversation`):** waits for unfinished sentences, drops noise and unsure transcripts (the reason is in the log), up to 60 s per command, "take dictation" (types, or saves a note) and "let me explain" (5 min). "On it" after 2 s. Repeated short lines are cached (`tts_cache`). `hang.log` after 90 s.
  - **Talking over him (`bargein.py`):** WebRTC echo cancellation against the PC's own sound (WASAPI loopback, aligned by clock time), then your voice print. Off without a voice print, during yes/no questions and in games. Simulated: 0 false stops in 18, catches 16 of 18 at normal loudness, few when quiet. **Not yet tried by a person.**
  - **Two Gemini models (`gemini_models.py`):** after 2.5 s the second model (`GEMINI_FALLBACK_MODEL`) is asked too. Replaces the old duplicate request.
  - **`planner.py`** timers, alarms, reminders, events, lists, stopwatch, focus mode; **`schedules.py`** "every day at 8 ..."; **`timeparse.py`** reads the times. They ring through `announce.say(urgent=True)`; everything else unprompted waits for `modes.quiet()` (game, call, focus, asleep, taking notes).
  - **`modes.py`** "go to sleep" / "wake up". **`games.py`**: the wake word pauses in games only, not for fullscreen video (`WAKE_PAUSE`, `NOT_GAMES`).
  - **`whatsapp.py`** `send_whatsapp_message`, app only, no unofficial libraries: opens the chat, checks its name, checks the text left the box. **`people.py`**: one person, several names.
  - **`inbox.py`:** reads Discord and WhatsApp messages from Windows' notification database (read only), offers a reply, sends only on yes. "Stop reading my messages" turns it off. The message text goes to Gemini to draft the reply. Real notifications not seen yet, so the format is unconfirmed.
  - **`own_commands.py`** ("when I say X, do A, then B"), **`suggest.py`** (weekly suggestion, never twice), **`choices.py`** ("the second one"), **`toolkit.py`** (time, sums, units, currency, weather, battery, dark mode...), **`desktop.py`** (windows, typing, keys, numbered grid, Chrome profiles, downloads, lock, power), **`journal.py`** ("what did I do today"), **`recall.py`** (replaces a contradicting memory, forgets on request, refuses secrets), **`headsup.py`**, **`livenotes.py`** (notes on a lecture or call through the loopback).
  - **`screenlog.py`** screen memory, **off by default**: 24 h, local only, no AI tool, answers never reach history, training or Telegram (`brain.PRIVATE`).
  - **`documents.py`** PowerPoint, Word, PDF and edits; numbers and quotes that aren't in the sources are dropped. **`research.py`** drops claims without a source. **`webagent.py`** works a website in its own Chrome profile; buying, signing in and password or card boxes are refused in code.
  - **`claude_tools.py`** ask Claude, projects, allow-listed terminal (`shell=False`); Claude Code only if installed (it isn't on PATH). **`local_api.py`** on 127.0.0.1:47824, off by default. **`watch_together.py`** synced play/pause over signed ntfy messages, needs setup and a second PC.
  - **Unattended turns** (schedules, local API) use `asker=lambda q: False` and `tools._UNATTENDED_NEVER`: they never send, delete, click or power off.
  - **Google and Spotify scopes grew** (events, tasks, drafts; liked songs): both need Connect pressed again. Email is only ever saved as a draft.
  - **Dashboard:** "Coming up" on the Overview, the new switches in Settings.
  - **Left out on purpose:** voices and Whisper on the GPU, custom wake-word training, Smart Turn. PowerPoint isn't installed, so decks haven't been looked at.
- **3.0.1 Open in Canva (23 Dec):** pre-change copies in `backups\before-canva-20261223\`.
  - "Open it in Canva" (no AI, `documents._CANVA`) or `open_document(where="canva", name=...)`: Canva's home page in the user's own Chrome, and the file selected in a folder window beside it. The user drags it in. Nothing is uploaded by Jarvis, so he must never say it was.
  - Asked while the document is still being made, he opens Canva when it's ready, but not during a game or call (`_job["canva"]`).
  - The folder goes on the screen Canva is on (`desktop._monitor(hwnd)`); it first landed on the second monitor. Tried for real with a throwaway file, up to the drag itself.
  - **`webagent.look`** waits for a slow page to change after a click or Enter, so the old page isn't read as the results.
  - The dashboard's Google text now names the Tasks API and no longer says "read only".
  - **Lost Enter key:** a helper Chrome window behind another window ignored Enter, so website searches did nothing. `webagent._start` now turns on `Emulation.setFocusEmulationEnabled` (0 of 4 searches worked before, 4 of 4 after).
  - **Browser tests run hidden:** `t_web.py` sets `webagent.EXTRA = ["--headless=new"]` and closes Chrome even when a check fails. Failed runs had left 11 windows on the user's screen. Never open visible windows in repeated tests.
- **3.1.0 Watch together: two sites, bad internet (23 Dec):** pre-change copies in `backups\before-watch-sites-20261223\`. The other person's internet may be slow, and they may use another site (Bilibili, say) than you.
  - **He made up "each session requires its own setup"** because the tool group had no rules. `tools.GROUPS["watch"]` now holds the facts. A group without rules gets guesses: always write them.
  - **Different versions:** both pause at the same scene, "we're at the same scene" (`match`) stores the difference in `watch_offset.json` for this PC's video title (12 h).
  - **"Sync us up"** (`sync`) takes both back to whoever is behind, with 10 s to load. "Are we in sync" (`check`).
  - **Slow internet:** a late message makes their PC jump ahead to where this one is; an older command after a newer one is dropped; `_lead` grows; questions are asked twice; a lost connection is noticed within 55 s and the last 15 s are fetched again.
  - **Chrome says "playing" at playback rate 0 while a video loads**, so position must be multiplied by `playback_rate`. Both players pause before a jump, or the one already playing runs ahead while waiting.
  - **Tried for real** with hidden YouTube and Bilibili pages over ntfy: 0.01 to 0.3 s apart. Not yet with a second PC. Changing `watch_together.py` means the desktop folder must be copied to the other person again.
  - **Testing players:** headless Chrome has real Windows media controls (a second desktop doesn't). Only touch players that weren't there before the test and whose title matches exactly: an empty title matched the user's own video and moved it.
- **3.2.0 WhatsApp reading fixed + the friend's next batch (24 Dec):** pre-change copies in `backups\before-32-20261224\` and `backups\before-32-golive-20261224\`. 127 tools.
  - **Why no WhatsApp message was ever read:** nobody in People had a WhatsApp name, so each message was dropped without a word, and messages are held during games. `inbox.py` now reads private chats from anyone (`INBOX_ANYONE`), only counts groups, and `_skip` logs why something isn't read.
  - **WhatsApp with its window closed** only tells Windows "You may have new messages": no name, no text, and the same row is updated each time (seen on the real PC). `inbox.check_ping` notices it; he offers to open WhatsApp and read the unread chats. **`wa_unread.py`** (`read_whatsapp`) reads the badges in the chat list without clicking, else from a picture of the window. **Not yet seen on the real WhatsApp window**, and neither is a real notification with a name in it.
  - "Read my messages in games" (off by default): read out, never a question. Drafts are never offered for questions about the user (`_ABOUT_YOU`, `needs_you`): he asks what to say, because the AI had made up answers.
  - **`everyday.py`:** exact PC volume (`set_volume`), "play me some music" (`play_music`, learns by time of day), `find_places` (OpenStreetMap, no ratings), `whats_slowing_me_down`. **`planner.py`:** birthdays, a week before and on the day, every year.
  - **`send_whatsapp_file`:** always asks, naming the file and the person. **Not yet tried on the real app.**
  - **`guard.py` scam protection** (`SCAM_GUARD`): after he reads something other people wrote, any send, open, command or saved memory the user didn't ask for in their own words needs a yes; refused when nobody can be asked. New tools that read others' content go in `READS`, new acting tools in `ACTS`.
  - **`selection.py` ("this"):** shorten, fix, translate, explain, save or send what is selected. **`holdtype.py`:** hold `TYPE_KEY` (Ctrl+Alt+J; Ctrl+Alt+D was taken) and talk to type; "put back what I said".
  - **`quiz.py`:** questions need a word-for-word quote from the source; missed ones come back after 1, 3, 7... days. The marker must list which points the student really made before it gives a mark: asked directly, it had passed a wrong answer. **`showme.py`:** "let me show you how to X", then "that's it"; saved as a routine.
  - **Faster:** speech-to-text starts 0.35 s into the closing pause (`EARLY_LISTEN`). A soft sound replaces "Opening Chrome" (`QUICK_SOUNDS`); failures and answers are still spoken.
  - **Also fixed:** the watch-together "reconnecting" log flood; `cloud._gemini` made two clients when two threads started at once, and one closed under a request; the local API cut the connection before its error arrived.
  - **Tests:** `tests\t_new.py`. `tests\run.py` uses throwaway data, but a script that calls `brain.process_command` itself writes to the real `Chat_Memories\interaction_history.md` even with `LOCALAPPDATA` changed: **point `config.MEMORIES_DIR` somewhere else before importing `memory`.** A check on 24 Dec added 9 made-up entries that way; a repaired copy is in `backups\history-repair-20261224\`.
  - Hold-to-talk, "this", "show him" and the sounds are tested with fakes only, because a game was running.
- **3.2.2 WhatsApp sending and the one-minute waits (24 Dec):** pre-change copies in `backups\before-wa-fix-20261224\`.
  - **He cancelled himself:** he pressed Esc to clear WhatsApp's search, and the Esc watcher took it for the user's. Any Esc he presses must go through `turnctl.own_esc()` (agent, `winutils.send_combo`, Discord and Spotify do).
  - **"I couldn't open the chat" with the chat open:** Windows calls the focused part of WhatsApp a nameless Pane. `whatsapp.Screen` now reads the page itself: FindAll from the **Document** (0.05 s; from the window 20 s). Never `SetFocus` the box: the inner web window comes to the front and keys go nowhere. The page isn't redrawn while minimised.
  - **Right person:** the box can show a phone number instead of the name, so the header button "Contact info <name>" decides (`_who`). Emojis are left out of the search. Friend2 is saved in `people.json` as her WhatsApp name.
  - **Files:** the preview has "Add a caption" and "Send 1 selected"; Esc only asks "Discard selection?". Afterwards he goes back to the window the user was in. "The photo" is said instead of IMG-2026....
  - **Real app, 24 Dec:** a file sent to Friend3's chat in 4.9 s and Friend2's chat opened and checked in 3.1 s. A text message went out by voice ("Reply saying, yeah" had become "saying, yeah"; `inbox._SAY` fixed). Not yet done for real: clearing the search afterwards (`clear_search`; a name left there filters the chat list and hides unread chats), group headers.
  - **My "sending blocked" test did send the photo:** it treated every focused box that isn't a message box as the search, and a preview's caption box is one of those. To block sends in a test, block every Enter except the first after Ctrl+F.
  - **"Thinking" for a minute** was edge-tts stalling (it waits 60 s by itself) on 2-6 KB/s internet. `_edge_tts_save`: a second request after 2.5 s, gives up at 5 s without sound, then Windows' own voice for 45 s. Replies over 110 characters are said sentence by sentence. Esc stops the Windows voice too.
  - **Speech-to-text** uploads Opus (about 10 times smaller, 0.33 s instead of about 0.9 s, same words in 7 of 8 clips; the eighth was wrong both ways).
  - "Shall I open WhatsApp?" isn't asked again for 30 min after no answer. "Tell her to stop X" sends "stop X".
  - **Self-review:** proposal 6 (Valorant heard as "weather") is fixed in code (`brain._riot_login`, no AI; account names are in the speech hints). Two Monitor blind spots closed by hand: handing a dangerous function to a thread or scheduler, and fetching one by name. 25 of 25 bad patches caught; the approval button uses it after the next supervisor restart. An audit that found nothing is no longer read out after a command.
  - Tests: `tests\t_live.py`. `t_dev` can fail on timing when everything runs at once; rerun it alone.
- **3.2.3 Files by day, honest refusals, "nothing" is not a message (24 Dec):** pre-change copies in `backups\before-files-by-date-20261224\`.
  - **"Put the videos I made on the 22nd in one folder"** failed three ways: `gather_files` had no idea of dates (the AI passed "22" as the kind), it looked only in Videos while they were in Downloads, and writing there is off. Now it has `day=` (the date in the file name decides, else the day it was saved), looks in the other personal folders when the named one has none, and still asks before moving. `undo that` works.
  - **He blamed "Windows security"** for his own setting. A result starting with `file_tools.REFUSED` is now spoken as it is. The setting (`FILE_TOOLS_OUTSIDE_JARVIS`) is the user's to switch on, on the Self-Review page. Switched on 24 Dec with the user's yes.
  - **"Nothing. Just wait."** to "What should I say?" was typed into Friend2's chat as the message (Esc stopped it). `inbox._NOTHING` reads such answers as no. "Just be like, lol" sends "lol" (`_BE_LIKE`). After Esc, `whatsapp.Screen.take_back` empties the box if it holds only his own text.
  - "3 unread messages" is skipped like "3 new messages".
- **3.3.0 Many messages at once (24 Dec):** pre-change copies in `backups\before-read-many-20261224\`. 128 tools.
  - **Why he lost some:** WhatsApp keeps one notification per chat and overwrites it: the newest text plus "✉ 3 unread messages". He looked every 2 s, read that counter aloud as part of the message, and Esc threw the whole batch away. Now he looks every 0.7 s (3 ms a look; 2 s in games), and the counter tells him how many he never saw (`missed`).
  - **`whatsapp.Screen.messages()` reads the open chat's text** (sender, text, time, mine) through the page's TextPattern: about 0.8 s, minimised or behind other windows, no clicks, no picture, no AI. `read_open(chat)` uses it only if that chat is the open one, and only if the newest message he knows is in it. Checked on the real app.
  - **Reading:** up to 8 short messages word for word, each as its own sentence; longer runs get a summary. If some are missing he says how many; "read them all" opens the chat (marks it as read) and reads everything. New tool and exact phrases: "read Sam's messages", "what did Sam send me" (`read_messages_from`), everything since your last reply.
  - **Esc** keeps the messages in `HELD` for "read my messages", and that person's next ones wait for 45 s of quiet instead of 15.
  - Messages that arrive while he is preparing are added before he speaks (`_gather`).
  - **Not yet done for real:** "read them all" / "read X's messages" with a chat that isn't open. Opening chats has worked for real; reading afterwards only with stand-ins.
- **3.4.0 New dashboard + live replies in Discord (24 Dec):** pre-change copies in `backups\before-dashboard-polish-20261224\`.
  - **Dashboard:** five menu groups (Home, Messages, Apps, Jarvis, Settings), the HUD's look on every page, Ctrl+K, a live orb in the corner, searchable settings with tabs and one save bar. All CSS motion and the orb stop in games.
  - **`home_data.py`** (supervisor file): weather, light, what's playing, one-tap buttons (`quick_buttons.json`), weekly recap. Everything slow is fetched in the background (`_later`), so the page never waits.
  - **`page_api.py`** (core; `/page` on the command port): Messages page. Opening a chat there means he won't read it out. Send only goes to chats that wrote to you or are saved; a suggested reply sent unchanged gets his sign-off, your own words don't.
  - **"Wrong?" in Activity:** marks the turn bad; with what you meant it's stored in `coach_meanings.json` and only the exact same sentence is replaced. Sending, deleting and power never become such shortcuts.
  - Ctrl+K only *shows* safety switches (`LOOK_FIRST`), it never flips them. Keep it so.
  - **`discord_live.py`** (core): "read and reply" in Discord stays on until **Backspace** ("stop replying" works too), and each answer uses Discord's own Reply button. `reply_in_chat` and `start_group_chat` hand over to it for Discord; from Telegram, or with "once", he answers what's there and stops.
    - It reads Discord's accessibility tree (0.2-1 s, no screenshot, no AI): each row's id is `chat-messages-<channel>-<message>`, its name is "Sam replying to Alex , text , 23:36". Only your own messages have an Edit button, and your names are in the panel at the bottom left. Don't use "-J" to tell whose message it is: a friend asked "whats with the -J".
    - The newest messages have no Reply button until they get the focus, so `press_reply` focuses the message first. Before typing he checks the "Replying to <name>" bar; if it's missing or names someone else, he closes it and puts the person's name in front instead.
    - He waits while the message box has your words in it, you're typing, another chat is open, a full-screen app is in front or you're talking to him. The same line sent many times gets one answer. One AI request per burst, slower after 20 replies in 5 minutes; stops after an hour of silence or when the quota is gone.
    - Backspace within 2 s of a letter is you fixing a typo and doesn't stop him; Alt+Backspace neither. Any Backspace he presses himself goes through `turnctl.OWN_BACK`.
    - **Not yet done in the real Discord:** pressing Reply and sending. Reading was checked on the real app, one AI answer round on a made-up chat, the rest against a pretend Discord. The log says `[live] answered Sam (reply button)` or `(name in front)`.
  - **Fixed:** "stay active" in Discord had switched on the 24/7 replies for an old WhatsApp chat *in Discord* (it kept failing every 30 s); it's off again. "Reply to what they're talking about" was taken as a chat's name.
  - Tests: `tests\t_dash.py`, `tests\t_reply.py` (12 → 14 suites). Not yet pressed for real: Send on the Messages page, the light, media and one-tap buttons.
- **3.5.0 The HUD comes alive (25 Dec):** pre-change copies in `backups\before-hud-ideas-20261225\`.
  - **`hud_feed.py`** (core): Jarvis writes, the dashboard reads, through a small block of shared memory (no file). It holds the steps of the current request, how loud 16 bands of both voices are, cards and a ringing timer. Sound itself is never kept, and it's only measured while the HUD is on a screen. Nothing in it may raise: it runs inside the recording loop.
    - Hooks: `audio.py` (`mic`, `voice`), `tools._wrap` (`step`, `tool_done`), `brain.py` (`step("ai", ...)`), `jarvis.handle_text` (`turn`, `done`), `planner` (`alert`), `inbox` (`card`). A new tool gets a card through `_CARDS` and a readable step name through `NAMES`.
    - His sentence is sent to the page once, as a whole, and played by the clock (`/api/hudstate?voice=<id>`). With Windows' own voice there is nothing to measure, so the ring makes a movement up.
  - **On the page:** a WebGL ball of 2,800 particles (`core3`; without a graphics chip the old coils), both voices around the ring, the steps under it, a radar (angle = time of day, distance = how soon), a map of connections, cards, a boot sequence (first time the page opens, on full screen and when he comes back online), layers that follow the mouse, amber alerts (timer, battery at 20 % or less, no internet) and Ultron's veins, cracks and glitches (`persona_fx.json` says since when he's in charge).
  - Uniforms used in both shaders need the same precision, or the program silently doesn't link and the coils show.
  - Everything stops in games and stays calm with reduced motion. While a character switch runs (`tk`), steps, cards, alerts, boot and growth wait.
  - **Measured** (AMD 780M, 1898x982, hidden Chrome at 15-30 fps, so the real window can be higher): idle 2-4 %, listening 6 %, talking or thinking 8-10 %, in a game 0 %.
  - Tests: `tests\t_hud.py` (15 suites now). **Not yet seen with a real voice:** the page was checked with acted-out scenes and a saved sentence of his.
- **3.5.1 Off the RTX completely (25 Dec):** pre-change copies in `backups\before-no-rtx-20261225\`. The user said Jarvis uses the RTX. The window doesn't (checked with a real WebView2 window drawing the HUD on an invisible desktop: no entries for the RTX in Windows' GPU counters), but two other things did:
  - `stats.py` ran `nvidia-smi` every 5 minutes, which wakes the sleeping card. Now it only runs while the Lab's Stats page is open (at most once a minute).
  - The offline brain (Ollama) was on "auto", so it used the RTX whenever no full-screen game was in front, also when tabbed out of one. `OLLAMA_GPU_MODE` is now "cpu". Keep it there unless the user asks.
  - Never add anything that polls `nvidia-smi` in the background.
  - What the user had seen was Lab → Stats, "Resources today": the card's total for the whole PC, printed under "Jarvis:". It now says whether Jarvis's own programs are on the card (`stats.own_pids`; a game he opened isn't his) and names the others under "Graphics card, whole PC".
- **3.6.0 A look that follows the sky and your colour (25 Dec):** pre-change copies in `backups\before-look-20261225\`.
  - **Colours:** `index.html` works them out in one place (the "look" block just above "boot"): `themeGoal()` takes the skin in `SKIN`, turns it to the chosen colour (`LOOKS`: ice, gold, green, violet, rose), tints it with the hour, and `putTheme()` writes CSS variables on `<html>`. `BLUE`/`RED` (used by the canvases) are set there too. New colours in the page must use the variables. Ultron stays red; amber alerts win.
  - The choice sits in Settings → General → Look and in Ctrl+K, saved in the window's localStorage (`jarvisLook`), no restart.
  - **Song:** `home_data._use_cover` reads the cover from Windows' media controls (no internet), and cuts bars and Spotify's logo strip. `GET /api/music`, `/api/cover`.
  - **Music mode (`music_feel.py`, supervisor file):** 16 bands of the PC's sound (WASAPI loopback, CPU), streamed by `/api/beat` only while the HUD is showing, something plays and no game is in front; closes 2 s after the last reader. Nothing is stored. Off while he talks or listens (`hearMusic`).
  - **Core shapes:** a second set of points per particle (`q2`, `morph`); `showShape(kind)` draws an icon path from `picPath`. Cards, alerts and a new song trigger it.
  - **HUD:** the middle panel rotates song, next plan, unread, weather (`nowItems`), self-review only when a proposal waits. After 3 quiet minutes only core and clock stay (`drawAmbient`). `paintSky` draws stars, sun, clouds, rain or snow, also on the home page. Ultron's cracks are wiped out behind words (`drawGrowth`).
  - **Pages:** `hop()` instead of `show()` for clicks: the core shrinks into the orb (View Transitions). Home opens with one greeting. `columns()` draws the bar charts with hover, keyboard and a hidden table; `apart()` picks a second chart colour that also colour-blind eyes can tell apart. Hidden tables need a `<div class="sr">` around them, or they stretch the page.
  - **Measured** (AMD 780M, 1898x982, hidden Chrome at 30 fps): idle with or without music 7-9 %, talking or thinking 16 %, in a game 0 %.
  - Tests: covers in `t_dash.py`, sound in `t_hud.py`. Tried for real: the PC's sound (not on the HUD itself) and a cover from a silent player in Chrome. **Not yet seen with a real song from Spotify.**
- **3.6.1 No colour change from songs (25 Dec):** 3.6.0 also shifted the colours to match the album cover. The user had asked for it, then wanted it gone: don't bring it back. Covers and the HUD moving to the music stayed. Pre-change copies: `backups\before-no-song-colour-20261225\`.
- **3.6.2 Window on the NVIDIA card (25 Dec):** the user asked for it. `app.py` starts WebView2 with `--force_high_performance_gpu`; `--force_low_power_gpu` puts it back on the AMD chip. Replaces what 2.11.0 and 3.5.1 say about the window. Pre-change copies: `backups\before-nvidia-window-20261225\`.
  - **Measured:** the real window (minimised, home page) took 265 MB of the card's memory, later 155 MB with Valorant in front. Talking and character switches on this card are not measured yet. The full-screen HUD in a hidden Chrome (about 16 fps): about 4 % idle, 0 % in a game.
  - The flag only counts when the window is opened fresh. Reopen it when no game is in front, or it pulls the user out of a match.
- **3.7.0 The HUD reacts (25 Dec):** pre-change copies in `backups\before-hud-alive-20261225\`. Layout and colours are unchanged: the user likes them. They turned down two ideas, idle moments and a mini HUD: don't add them.
  - **`hud_show.py`** (core): `show_on_hud(what)` and `hide_hud_panel`, 130 tools now. "Show me my week / the weather / my messages / what's playing / my PC / your connections / my recent commands" opens a panel in the middle of the HUD without AI, and says the main thing in one line. From Telegram, or in a game, he only says it. If the HUD isn't on a screen he opens the dashboard window. "Close that" only counts for 40 s after a panel opened. The week shows his own planner, not Google Calendar.
  - **Panels** (`VIEW`, `openView`, `closeView` in `index.html`): clicking a HUD panel opens the same views. Esc, X, a click outside or the same click again closes them; opened by voice they fade after 20 s. In a small window they cover the side columns (`.wide`).
  - **Core:** real glow (WebGL blur, falls back to direct drawing), out-of-focus back particles, 60 fps (30 in quiet mode or on battery). `feel()` dips for yes, shakes for no and flinches when something fails; `posture()` leans to the mouse. Keep the glow low enough to see single particles.
  - **Timers** are rings around the core (`drawTimers`, needs `made` in `/api/hud`'s `soon`), at most three.
  - **Research:** `hud_feed.source(url)` sends only the website's name, never the address or the search. A new place that reads pages should call it.
  - **Sounds:** made in the page (`blip`; the hum was removed in 3.7.3), off switch in Settings → General → Look and in Ctrl+K. Silent while listening, in games and when the HUD isn't showing. `app.py` got `--autoplay-policy=no-user-gesture-required`, or they'd need a click first.
  - In games `openView` does nothing and the page draws nothing.
  - **Measured** (AMD 780M, 1920x1080, hidden Chrome, old page → new page): idle 16 → 60 fps and 4 → 14 % load, talking 30 → 60 fps and 11 → 17 %, graphics memory about the same (230-265 MB), in a game 0 %. **Not measured on the NVIDIA card**, because Valorant was running.
  - Tests: `t_hud.py`. **Not yet tried:** asking by voice, a real research run, how the sounds feel in the real window.
- **3.7.1 Idle HUD at 30 fps (25 Dec):** the user's choice. Pre-change copies: `backups\before-idle-30-20261225\`.
  - `hudFrame` draws 30 fps once nothing has happened for 2.5 s (`lastBusy`: no talking, mouse, open panel, card, research or alert), also while music plays; otherwise 60.
  - The menu's pulsing dot stands still while the HUD is open: one endless CSS animation keeps the whole window redrawing at full speed. Don't add endless CSS animations to the HUD.
  - **Real window on the NVIDIA card, 3.7.0, idle at 60 fps:** 196 MB, 37-39 % at 465 of 3105 MHz, about 9 W. Only 10 points were drawing, 27 were copying, probably frames for the screen on the AMD chip. So fewer frames help more than simpler drawing. 3.7.1 isn't measured on the HUD in the real window yet; the frame rates were checked in a hidden Chrome.
- **3.7.2 Several files on WhatsApp + the 25 Dec log (25 Dec):** pre-change copies in `backups\before-send-files-20261225\`.
  - **"Send these two files to Sunnyday"** searched Downloads by name: he could send one file only, and "these" wasn't a shortcut. Now it's instant (`selection._FILES`): the files selected in a folder window, also one behind other windows (`selection.selected_files(n)` prefers the window with exactly that many). In a window with tabs, only the visible tab counts.
  - **"Send the two files in Some Folder to X"**: `send_whatsapp_file(recipient, file, folder)`. `find_folder` looks at open windows, `C:\`, home and the personal folders. More files than asked for: he lists them and takes names, "all" or "not the cute one" as the answer.
  - `send_files` asks once, naming every file and the person; `send_files_to` sends one after the other, checks the chat before each, stops at the first problem and says which ones went. At most ten, no programs or key files. Done for real on 25 Dec with two .html files.
  - **Names:** speech-to-text now also gets the WhatsApp names (`people.hint_names`).
  - **"You have new WhatsApp messages. Shall I open…"** was asked 13 times in an empty room. Now he doesn't ask after 5 minutes without mouse or keyboard, asks when you're back, and waits 30 min, then 1, 2 and 4 h if nobody answers (`inbox._away`, `ping_alone`).
  - **"Hi"** after the wake word was thrown away as laughter.
  - **Self-review:** its one finding was real: `send_discord_message` crashed (missing `import turnctl`) when a DM couldn't be opened. Fixed by hand. `monitor.library_problems` finds nothing else in any module.
  - `tests\run.py` now prints every failed check, not only the last 25 lines.
- **3.7.3 No hum while thinking (25 Dec):** pre-change copies in `backups\before-no-hum-20261225\`.
  - The user called the thinking hum "a weird ass noise": it's removed from the page. Don't bring it back, and add no sound that plays for as long as he works. The short ticks stayed.
  - **Two files sent to Friend2 for real** (two .html files, 18.5 s with the question). The first tries failed with "couldn't get to WhatsApp's search box": WhatsApp had just started and its page was still empty. `whatsapp.Screen.loaded` now waits up to 15 s for it. Not yet seen on a real cold start.
  - "Send these two to X" (without "files") is instant too.
- **3.7.4 The page refreshes itself (25 Dec):** pre-change copies in `backups\before-page-refresh-20261225\`.
  - The hum was still there after 3.7.3 because the window had been open since 13:26 with the old page in it. Clicking the shortcut only brings an open window to the front.
  - `freshPage` in `index.html` compares the page with the one on disk once a minute and reloads. Only on the HUD or home, when he's idle, nobody touched the window for 10 s, nothing typed is unsaved and no game is in front.
  - A window opened before 3.7.4 must be closed with the X and opened again once. Check when the window was started before telling the user a page change is live.
- **3.7.5 "Okay" means yes, Esc means not now (26 Dec):** pre-change copies in `backups\before-okay-fix-20261226\`.
  - "Okay" to "Shall I open WhatsApp and read them?" or "Shall I reply: …?" was read as no (`inbox._NOTHING`). Now `inbox._OKAY` makes a bare "okay / alright" a yes. After "What should I say?" it still means nothing (`understand(..., wants_words=True)`), and "okay, wait" is still no.
  - "Yes" and then "nothing, just wait" to "What should I say?" would have been sent as a message. Not any more.
  - Esc on the WhatsApp question keeps it quiet for 30 minutes; before, the next message asked again.
  - More than four files: "Send 10 files, A, B, C and 7 more, to X?" (`whatsapp.spoken_short`). If one fails he still names every file that went.
  - Tested with fakes only, not by voice yet.
  - **Self-review proposals 7 and 8 (26 Dec)** are both mistaken: 7 repeats the rule already in `tools.GROUPS["this"]`; in 8, the odd-looking playlist name is a real one, `play_music` already handles "play music", and `play_spotify` needs a query. Left for the user to reject.
- **3.7.6 Discord's new app (26 Dec):** pre-change copies in `backups\before-new-discord-20261226\`.
  - "Discord didn't open" while it was open: Discord replaced its whole app on 24 Dec (folder `phoenix-2.0...`, no longer Chrome inside). The window class is now `Zed::Window`, and he only looked for the old one. He now goes by program, title and size, never by class.
  - **Starting it:** `Update.exe --processStart` still starts the *old* app. Use `%LOCALAPPDATA%\Discord\Discord.exe`, which picks the current one.
  - **Reading chats (`discord_live.py`), both layouts work:** the message id now sits on the group inside the row, class names are empty, times can carry a date, and the panel at the bottom left lists name, status, username.
  - **Reply button:** it only appears while the mouse is on the message (focus does nothing), so `_reply_by_mouse` moves the mouse there for a moment and puts it back. If "Edit" shows up, it's your own message: he skips it and remembers that name. Never press "r" in the new app: it could be typed into the box.
  - `send_discord_message` checks that the text reached the box and left it before he says "Sent".
  - **Checked on the real app, nothing typed or sent:** finding the window, opening a friend's chat, the message box, reading, pressing Reply and closing it, skipping your own message. **Not yet done for real:** the paste and Enter, pictures in a chat, joining a voice channel, Discord closed to the tray.
  - `tests\run.py` can hit its 2-minute limit when another program (a Unity build this time) is hogging the PC; run the ones that timed out again.
- **3.8.0 Twelve ideas from Nūs (26 Dec):** pre-change copies in `backups\before-nus-features-20261226\`. 152 tools. The user picked these 12; "maybe" and "not" ideas (homework mode, invisible mode, student tools...) weren't built.
  - **Drawing (`overlay_draw.py`):** its own small process, plain Windows calls, JSON lines on stdin, ends itself after a minute without drawings. Two traps: a Tk window takes the keyboard focus when it appears (closes open menus), and libraries must be loaded **before** the thread that reads stdin starts, or loading hangs for good.
  - **`pointer.py`:** "where is the export button" (`show_where`: names of the controls first, no AI; else a picture), "walk me through X here" (`walk_me_through`: one ring at a time, the user clicks, a click or "next" goes on), and hold `POINT_KEY` (Ctrl+Alt+Q) over anything and ask (`explain_here`). Never points at password, card or ID boxes; nothing in games or from the phone. Rings go when the window moves or scrolls.
  - **`red_pen.py`** "check my work": the first look copies every answer and works it out, plain sums are checked in code (`sum_right`), a second look confirms the rest. Asked only for "mistakes", the AI had missed 7 x 8 = 54. The second look sometimes answers with a bare list: both shapes count.
  - **`focus_guard.py`** "keep me off Reels for 20 minutes / until I close Word": looks at the front browser window once a second, only while on, and closes the tab when the **address** matches (a document about TikTok stays). "Let me back" ends it.
  - **`morning.py`**: off until "my morning routine is ...". Once a day between 5 and 12, after 3 hours away, 5 seconds to say "not today" or "later".
  - **`own_commands.remember_setup`** "remember that as my study setup": the safe steps of the last 20 minutes, else the open programs. Never sending, deleting or power. `run_steps` now speaks the answers of steps like "brief me".
  - **`journal.left_off`**, **`projects.py`** ("keep this as Groceries", "continue Groceries"; `projects.json`, no secrets), to-dos with dates in **`planner.py`** (`d["due"]`, `move_todo`, `whats_due`, heads-up when due).
  - **`about_me.py`**: "what can you do", "is scam protection on": read from the real tools and settings, never from the AI, and he doesn't flip switches. A new setting worth asking about goes in `FEATURES`.
  - **`dropped.py`**: drop a file anywhere on the dashboard and ask (`POST /api/ask-file`, 20 MB, kept a day in `%LOCALAPPDATA%\Jarvis\dropped\`), also by voice for half an hour. The file's text goes to Gemini. Needs the supervisor from 3.8.0.
  - **Also fixed:** "I've sent it there" after `send_this` had refused; picture and text questions somebody waits for now have a time limit (25 s / 60 s), a second model and Esc (`pointer.look`, `cloud._somebody_waits`): one had hung for minutes.
  - **Tried for real** on windows of my own: a ring (0.25 s, no AI), a walkthrough's first step, explaining, red pen, dropping a file on the real page (hidden Chrome, stand-in AI). **Not yet:** by voice, holding the key, a walkthrough to the end, the focus guard closing a real tab, a real morning. Tests: `tests\t_show.py` (16 suites).
- **Fine-tuning:** `venv\Scripts\python.exe export_training.py` writes `dataset.jsonl` (chat format with tool calls, good turns only) and `tools.json`. The steps for training a Qwen2.5-3B LoRA with Unsloth are in the file's docstring; then it goes into Ollama as the offline brain.

---

## Tools Jarvis can use (152 now; the list below is the original 47)
- **Apps:** `open_app`, `close_app`, `minimize_app`, `list_running_apps`, `open_file`
- **Browser:** `open_website`, `close_tab`, `restore_tabs`, `open_gmail`, `play_youtube`
- **Screen:** `read_screen`, `read_entire_page`, `click_on_screen`, `scroll_screen`, `press_key`
- **Discord:** `join_discord_channel`
- **Lights:** `control_govee_light`, `get_govee_status`
- **Memory:** `save_memory`, `create_note`
- **Web:** `search_web`
- **Plugin:** `open_dashboard`
- **Media/audio:** `play_spotify` (opens a `spotify:search:` link, clicks a "Play …" button found through Windows' accessibility tree, or double-clicks the first result, then checks the window title), `set_audio_output` (switches the default playback device using Windows' built-in COM interfaces through comtypes, with no pycaw needed)

---

## Known limits / notes
- Gemini can still be slow when Google's servers are busy; racing requests shortens the wait but can't remove it.
- The first web search after a restart takes about 9 s, because grounding is retried once before falling back.
- The custom caption colour on the desktop window's title bar doesn't show (only a cosmetic issue).
- The dashboard shows the version from the `VERSION` file (2.2.0 is the baseline for update packages).





