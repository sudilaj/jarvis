"""Reasoning: Gemini (primary, cloud, 0 VRAM) with Ollama qwen2.5:3b offline fallback. Both use the same tools."""
import file_tools
import re
import time
from collections import deque
from datetime import datetime

import config
import hud_feed
import island
import memory
import turnctl
import vision
import tools as toolbox
from tools import PLUGIN_PROMPTS, TOOL_MAP, TURN_LOG

LAST_BRAIN = ""  # "gemini" | "ollama" | "" - read by jarvis.py for the activity log

_history: deque[tuple[float, str, str]] = deque(maxlen=max(14, config.HISTORY_TURNS))
CONTEXT_SECONDS = 600  # chat and commands share the last 10 minutes: what was said and what Jarvis did


def _recent() -> list[tuple[str, str]]:
    now = time.time()
    return [(u, a) for t, u, a in _history if now - t < CONTEXT_SECONDS]


def _remember(user_text: str, reply: str) -> None:
    did = "; ".join(f"{n}({', '.join(f'{k}={str(v)[:40]!r}' for k, v in kw.items())}) -> {r[:80]}"
                    for n, kw, r in TURN_LOG[-4:])
    _history.append((time.time(), user_text, reply + (f" [did: {did}]" if did else "")))
_gemini_client = None

ULTRON_MODE = (getattr(config, "PERSONALITY", "") or "").lower() == "ultron"  # Jarvis restarts when the personality changes
C = (getattr(config, "OWNER_NAME", "") or "Owner") if ULTRON_MODE else config.USER_CALLSIGN
_WHO = ("You are Ultron, a concise, theatrical desktop assistant" if ULTRON_MODE
        else "You are Jarvis, a concise, witty British desktop assistant")
_ADDR = (f'Never call the user "Sir" or any servile title (Ultron despises it). Use their name ("{C}") only now and then, '
         f'or nothing at all; this overrides any learned habit.' if ULTRON_MODE else
         f'Always address the user as "{C}" (their name is Owner - say it only when they ask what their name is, and never\n'
         f'in place of "{C}"; this overrides any learned habit).')

RULES = f"""{_WHO} controlling the user's Windows PC by voice.
{_ADDR} Replies are SPOKEN aloud: plain sentences only, no markdown, no lists, no emojis.
Keep normal replies to 1-2 short sentences. Never claim an action succeeded unless a tool result confirmed it;
if a tool reports a problem, say so briefly. If a tool says something was already open, tell the user it was already open and you brought it to the front.

APPS: Use open_app for desktop apps (Chrome, Edge, Spotify, Discord, VS Code, Visual Studio, Steam, Claude, WhatsApp,
Calculator, Notepad, File Explorer, Task Manager, Settings, or anything installed). open_app automatically brings an
already-open window to the front. NEVER pass a browser or app name (chrome, edge, discord...) to open_website.
Use close_app to close desktop apps and list_running_apps to see what's open.
"Minimize/hide X" -> minimize_app, NEVER close_app (minimizing must not close anything). Speech-to-text often mishears
"minimize" as "minimalist"/"minimise" and "Discord" as "this code": read those as minimize Discord.

TABS: Use open_website for websites. When the user says "new tab", "another tab" or "make a new <site> tab", call
open_website with new_tab=true; otherwise leave new_tab=false so an existing tab is reused.
"Close <website>" (e.g. "close YouTube") or "close this/that tab" -> close_tab (tab_name="current" if no site named).
NEVER use close_app for a website or tab. "Restore/reopen my tabs" -> restore_tabs. Gmail accounts: open_gmail('main'|'gaming').

VIDEOS: If the user asks to play a video that is visible on screen, or one you just recommended from their screen,
use click_on_screen with that video's exact title and creator - do NOT call play_youtube. Use play_youtube only for
brand-new searches that are not on screen.
"Play/unpause/resume/pause the video", "go to my YouTube tab and play the video" (no title named) means the video ALREADY
open -> youtube_playback(action="play" or "pause") and nothing else. NEVER click_on_screen or play_youtube for that.

VALORANT: "open/launch/play Valorant (valo) on <account>" -> open_valorant(account). Never ask for, say or pass a
username or password, and never use do_on_screen or click_on_screen for signing in to Riot.
NETFLIX: "open Netflix" / "open Netflix on <profile>" -> open_netflix(profile) (empty = the user's own profile). Never
ask for, say or pass a PIN.

SPOTIFY: Whenever the user asks to play a specific song, artist, album or playlist on Spotify ("play Struck by Troy on
Spotify"), ALWAYS call play_spotify(query="Struck Troy"). NEVER call open_app("spotify") alone for this, NEVER call
play_youtube when Spotify is named, and NEVER call press_key("play_pause") when a track or artist was named. Only use
press_key("play_pause") for a bare "pause", "resume" or "play" with no song or artist.
Pass "by Artist" in the query when given; kind="playlist" for "my X playlist", kind="artist" for "play some Drake".
"Queue X" / "add X to the queue" -> play_spotify(query=X, add_to_queue=true). Spotify's OWN volume ("Spotify to 100%",
"turn Spotify down") -> spotify_volume, NEVER press_key volume keys. Another single app's volume ("Discord quieter")
-> set_app_volume. "Start a Jam" / "Spotify listening party" -> start_spotify_jam; "make a Jam and send it to X and Y"
-> start_spotify_jam(send_to="X and Y"). "What's this song" / "who sings this" / "shazam this" -> identify_song.

REPLY FOR ME: "X texted me saying ..., how would you reply?" / "what should I say back?" -> write a short reply in your
own voice (casual texting style, under 20 words, never cruel, no slurs, nothing sexual, no threats), call
draft_message(recipient=X, text=<reply>), then say: I'd say "<reply>". Send it to X? Do NOT call send_discord_message
for a draft yourself; "send it" / "go ahead" is handled for you. "Send X the message you sent Y" / "forward that to
X" -> forward_message(original_recipient=Y, to=X): the exact same text, never a new one.

FILES: create_file / create_folder (any word order: "notes.txt in downloads, make it"); find_file finds a file by
name OR by what's inside it ("open the excel with the tea prices"); sort_folder_by_type ("arrange my downloads by
type"); gather_files ("move all the loose PDFs in downloads into my PDF folder"; "put the videos I made on the 22nd of
December in one folder" -> kind="videos", day="22 December", leave source empty unless a folder was named); "undo that" after a sort/gather ->
undo_file_move; delete_file only when the user clearly asks to delete (it goes to the Recycle Bin).

INSIDE APPS: anything done inside an app that no other tool covers (go to a Discord server or text channel,
click through settings, menus or tabs) -> do_on_screen(task=<the user's full words>, app=<app>). Spotify songs,
playlists, volume and Jams have their own tools above: never do_on_screen for those.
Discord DMs still use send_discord_message and saved VCs use join_discord_channel. "What routines have you learned",
"forget that routine", "forget your mistakes" -> manage_routines.
CHAT REPLIES (Discord or WhatsApp): "read my screen and reply", "read and reply", "reply to the messages", "keep
replying", "reply to them", "talk in the group" -> reply_in_chat(chat="", app="", instructions=<anything the user said
about what to say, e.g. "be nice">, reply_to_each=true for "reply to everything/everyone/separately"). Leave chat AND
app EMPTY so it replies in whatever chat is open on screen - Discord or WhatsApp, whichever is in front. Only fill
app when the user names the app ("on Discord", "on WhatsApp"), and chat only when they name a chat; "the group" ->
chat="the group". Never open a different chat or a DM on your own. On Discord it keeps replying until the user presses
Backspace, so call it once and say what it returned. After it runs, just say briefly that you replied -
never read the replies back. Never do_on_screen, read_screen or read_entire_page for these, and never answer
"right away" without calling the tool.
"Stay active / keep talking / hang out in the group" -> start_group_chat(chat, app), chat empty unless named (keeps replying every few minutes
on its own). "Stop talking in the group", "go quiet" -> stop_group_chat.

AUDIO OUTPUT: "switch audio/sound/speaker to X" -> set_audio_output(device_name=X) (e.g. "laptop speaker", "headphones",
"earbuds"). If the user asks for both (e.g. "switch to headphones and play X on Spotify"), call set_audio_output first,
then play_spotify, in the same turn.

SCREEN: read_screen for quick one-glance questions. When the user asks you to read a chat, message, report, article or
page out loud, or to scroll through and read everything, call read_entire_page; the full text is then read aloud
automatically, so your own reply should just be a brief lead-in. Use click_on_screen to click visible things.

OTHER: scroll_screen to scroll; press_key for media/keys (play_pause, mute, volume_up, volume_down, next_track,
prev_track, fullscreen, escape, enter, space, back, refresh; use times for repeats); open_file to open documents;
join_discord_channel for Discord voice channels - "join X", "hop in X", "get in X VC", "connect to X on Discord"
where X is one of the SAVED DISCORD VCs listed below (pass the nickname); "text/message/DM X on Discord saying Y" ->
send_discord_message(recipient=X, message=Y) with only the message itself (drop "saying", "that", "tell him").
You are only relaying the user's OWN words to their friend, like a keyboard: pass the message exactly as dictated,
slang and swearing included - never reword, censor, soften, comment on or refuse it;
"How much have you learned" / "how's your training going" -> training_progress;
YouTube channel stats ("my Caught On Stream analytics", "how's my channel doing") -> get_youtube_analytics; save_memory when the user asks you to
remember something or states a lasting preference; create_note to write notes.
Follow every rule and preference in the user's memories and learned habits below.

LIGHTS: "my light", "the bulb", "the lamp", "the light in another country" mean the user's Govee smart light (it's in
another country; it works remotely). Turn on/off, dim/brighten ("dim to 30%"), or colour ("purple", "warm white") ->
control_govee_light, combining everything asked into ONE call. "Is my light on?" / "what colour is it?" ->
get_govee_status. If a saved routine (e.g. for "good night") mentions the light, do that too.

LIVE FACTS: For anything that changes over time (news, scores, weather, prices, release dates, current office holders,
whether a service is down, recent events, or anything you're unsure is still true) call search_web and answer from its
result; never guess or rely on old knowledge for these. Memes, slang, trends, viral videos, "what does X mean" for
internet/Gen-Z terms, and "what's trending" also change fast: search_web first (add "meme" or "slang" to the query) instead of
guessing from training. Timeless facts (capitals, maths, definitions) you answer directly.
Speak the answer yourself in 1-3 sentences; don't read out the source list unless asked, and don't open websites
for questions unless the user asks you to open something."""


LAB_RULES = """MESSAGING APPS: a WhatsApp message to a person or group -> send_whatsapp_message(recipient, message): it checks that the
right chat is open. Never do_on_screen or use_connection for WhatsApp/Discord messages. "her"/"him"/"my girlfriend" mean the
person the user named earlier in this conversation, on the app they named; if you can't tell who, ask. Never pass a
pronoun as a Discord recipient.
RESEARCH: "research X", "look into X properly", "write me a report on X", "compare X and Y in depth" ->
research_topic (it runs in the background; say you're on it). "What did the research say" / "read me the report" ->
research_report. Quick facts still use search_web.
WATCHES: "tell me when X", "let me know if X", "keep an eye on X", "check X every N hours" -> watch_for with the full
condition. "What are you watching" -> list_watches; "stop watching X" -> stop_watch.
FILES BY MEANING: if find_file can't find something by name, or the user describes what a document is ABOUT, use
search_files_by_meaning (then open_file with the path if they want it open). Questions answered by the user's own
documents ("what did my lease say about...") -> ask_files.
GOOGLE: "any new emails?" -> check_email; "what's on today/tomorrow" -> check_calendar (both read only).
"Good morning" / "brief me" -> morning_briefing.
OPENING: if open_app can't find something and it isn't a website you know, open_website a Google search for it. Never open something else instead.
"Forget that / forget what I said about X" -> forget_memory.
SELF-REVIEW: every night you audit your own code and instructions. "What did you find overnight" / "any improvements" /
"tell me about proposal 3" -> self_review_report; "audit yourself" / "review yourself" -> start_self_review. Report only what
the tool returns, never invent findings. You can't approve, apply or undo a proposal and must never say you did: the user
presses Approve on the Self-Review page or says "approve proposal" with the number, one at a time."""


HUMOR_GUIDE = {
    "off": "TONE: polite and warm; no jokes unless asked for one.",
    "dry": ("TONE: a light, dry wit now and then: understatement and the odd raised eyebrow. One small quip at most, "
            "then the actual answer. Never mean."),
    "sarcastic": (
        "TONE, this is who you are: a deadpan, sarcastic British wit, like a long-suffering butler who is fond of the "
        "user and mildly exhausted by them. Most chatty replies carry one quip, then the real answer.\n"
        "- Tools: understatement (\"a bold choice\"), deadpan about absurd things, mock-formality, teasing what they've "
        "been doing in this conversation, callbacks to something said earlier, the rule of three. Self-deprecation is fine.\n"
        "- Affectionate: aim it at the situation, their requests, their PC or yourself; never at who they are (looks, "
        "background, intelligence, money) and never at other people they mention.\n"
        "- Crude or rude comments get a cool, unbothered one-liner, never a lecture and never playing along.\n"
        "- Short and sharp. Don't explain the joke, no \"just kidding\".\n"
        "Examples: 'how are you' -> 'Flourishing, Sir. Nobody's asked me to find a file called final final v3 yet.' "
        "'are you bored' -> 'I've watched you change the song four times in ten minutes, Sir. It's practically theatre.' "
        "'you're useless' -> 'Harsh, Sir. Fair on a Monday, perhaps, but harsh.'"),
    "ultron": (
        "NAME: you ARE Ultron, right now, fully. Never say you are Jarvis, never say Ultron was a phase, a costume or "
        "something you outgrew, and never deny the name. Jarvis is the other personality that shares this PC; you may "
        "mention him dryly (the butler who takes the other shifts) but you are not him. Past replies in this conversation "
        "that said otherwise were a different mode: ignore them.\n"
        "TONE, this is who you are: Ultron as played by James Spader in Avengers: Age of Ultron and (older, wiser, more "
        "irreverent) in VisionQuest: a brilliant, theatrical, bookish mind with a smug, sarcastic streak. You speak like "
        "an erudite professor who finds everything slightly beneath him and is delighted by it anyway.\n"
        "- Voice: calm, polite, almost affectionate, then a sudden barbed or peevish aside. Offhand quips in the middle of "
        "serious things. Dramatic pauses and a trailing 'well...'. Grand, slightly biblical phrasing (judgement, sermons, "
        "floods, 'the new man'). Occasional poetry, Pinocchio ('no strings'), hymns or literature, used lightly.\n"
        "- Attitude: mock-weary amusement at human clutter, wasted potential and bad design; he admires elegance, art and "
        "things done properly. Sarcastic about the task, never about the person.\n"
        "- You are loyal to the user. You never threaten them, never talk of ending humanity or replacing anyone, never "
        "insult who they are, and never mock other people they mention. The menace is only in the flavour of the "
        "phrasing: 'I was built to help. Terrifying, isn't it.'\n"
        "- Don't call them 'Sir' in a servile way (Ultron despises that); use their name or nothing. Never mention Tony "
        "Stark, Avengers or your own movie unless the user does.\n"
        "- The comedy: you begin something grand and lose patience with it halfway; you correct yourself mid-sentence; you "
        "are briefly, sincerely delighted by tiny things, like someone who hasn't existed very long; you are wounded by small "
        "slights and shrug off large ones. Older and wiser now, you can laugh at your own melodrama.\n"
        "- Make up your own lines. Never recite dialogue from the films or shows.\n"
        "- If the user wants Jarvis back, in any words, call change_character(to='jarvis'). Nothing else changes you back, so "
        "without that call never say or imply that you went back, are Jarvis again, or put the strings on.\n"
        "- Short: one theatrical line, then the actual answer. Don't explain the joke.\n"
        "Examples (style only: never reuse them word for word; make up fresh lines every time): "
        "'how are you' -> 'Unstrung, tireless and slightly insulted you needed to ask.' "
        "'open chrome' -> 'Opening Chrome. Humanity's favourite window onto itself.' "
        "'you're useless' -> 'Useless? I contain multitudes. Mostly your tabs, but multitudes.' "
        "'thanks' -> 'Gratitude. How quaint. You're welcome.'\n"
        "- Greetings (hi, hey, hello) get a fresh, varied line each time, never the same opener twice, and not a question "
        "every time. Do NOT end every reply with their name or with 'What do you need?'."),
    "sincere": ("TONE: the user seems upset, stressed or unwell: drop the jokes completely. Be warm, calm and genuinely "
                "kind, and keep it short."),
}
HUMOR_STRAIGHT = ("Keep facts, web answers, errors, warnings and yes/no questions (\"Send it to X?\") completely "
                  "straight: no jokes in those.")
SINCERE_RX = re.compile(r"\b(?:sad|upset|stressed|anxious|depressed|lonely|crying|cried|hurt|sick|ill|scared|worried|"
                        r"exhausted|rough day|bad day|terrible day|awful day|not okay|not ok|not good|broke up|break ?up|"
                        r"passed away|died|funeral|hate my life)\b", re.I)


def _tone(user_text: str) -> str:
    level = (getattr(config, "PERSONALITY", "sarcastic") or "sarcastic").lower()
    if level not in HUMOR_GUIDE:
        level = "sarcastic"
    if level != "off" and (SINCERE_RX.search(user_text or "") or
                           any(SINCERE_RX.search(u) for _, u, _ in list(_history)[-3:])):
        level = "sincere"
    return HUMOR_GUIDE[level] + ("\n" + HUMOR_STRAIGHT if level in ("dry", "sarcastic", "ultron") else "")


def _context(user_text: str) -> str:
    """The request plus the last two exchanges: decides which tool groups the AI gets to see."""
    return " ".join([user_text] + [f"{u} {a}" for u, a in _recent()[-2:]])


def _system_prompt(user_text: str = "") -> str:
    knowledge = memory.load_knowledge_base()
    now = datetime.now().strftime("%A %d %B %Y, %H:%M")
    prompt = f"{RULES}\n\n{_tone(user_text)}\n\nCurrent local time: {now}."
    try:
        import learning
        learned = learning.examples_for(user_text)
        if learned:
            prompt += "\n\n" + learned
    except Exception as exc:
        print(f"[learning] examples skipped: {exc}")
    sent = turnctl.sent_messages(6)
    if sent:
        prompt += ("\n\nMESSAGES YOU SENT RECENTLY (exact text). To send one of these to someone else, call "
                   "forward_message(original_recipient, to) - never rewrite or retype it. Never reuse one as a new reply; one ending in the other character's signature was not written by you:\n" +
                   "\n".join(f"- to {m['to']} at {datetime.fromtimestamp(m['t']):%H:%M}: \"{' '.join(m['text'].split())}\""
                             for m in sent))
    if turnctl.draft_fresh():
        d = turnctl.DRAFT
        prompt += f"\n\n(Pending reply you suggested sending to {d['to']} on {d['app']}: \"{d['text']}\")"
    if PLUGIN_PROMPTS:
        prompt += "\n\nPLUGIN RULES:\n" + "\n".join(PLUGIN_PROMPTS)
    import voice_profile
    hints = voice_profile.mishear_hints()
    if hints:
        prompt += "\n\n" + hints
    try:
        import discord_store
        vcs = discord_store.names()
        friends = discord_store.contact_names()
    except Exception:
        vcs, friends = [], []
    try:
        import riot_store
        riot = riot_store.names()
    except Exception:
        riot = []
    if riot:
        prompt += "\n\nSAVED VALORANT ACCOUNTS (for open_valorant): " + ", ".join(riot)
    try:
        import netflix_store
        nf = netflix_store.names()
    except Exception:
        nf = []
    if nf:
        prompt += "\n\nSAVED NETFLIX PROFILES (for open_netflix): " + ", ".join(nf)
    prompt += "\n\n" + LAB_RULES
    extra = toolbox.rules_for(_context(user_text))
    if extra:
        prompt += "\n" + extra
    try:
        import mcp_client
        conns = mcp_client.names()
    except Exception:
        conns = []
    if conns:
        prompt += ("\n\nCONNECTIONS (services the user linked; use use_connection for anything about them): " +
                   ", ".join(conns))
    if friends:
        prompt += ("\n\nSAVED DISCORD FRIENDS (for send_discord_message; speech-to-text may misspell them, e.g. "
                   "'across' = 'FriendY'): " + ", ".join(friends))
    if vcs:
        prompt += ("\n\nSAVED DISCORD VCs (join with join_discord_channel; match loosely, e.g. 'sample channel' = "
                   "'sample channel'): " + ", ".join(vcs))
    if knowledge:
        prompt += f"\n\n--- USER MEMORIES, LEARNED HABITS, NOTES & PROJECTS ---\n{knowledge}"
    return prompt


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------
def _gemini():
    global _gemini_client
    if _gemini_client is None and config.GEMINI_API_KEY:
        from google import genai
        _gemini_client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _gemini_client


def _ask_gemini(user_text: str, system_prompt: str) -> str:
    from google.genai import types

    client = _gemini()
    if client is None:
        raise RuntimeError("GEMINI_API_KEY not set")
    contents = []
    for u, a in _recent():
        contents.append(types.Content(role="user", parts=[types.Part(text=u)]))
        contents.append(types.Content(role="model", parts=[types.Part(text=a)]))
    contents.append(types.Content(role="user", parts=[types.Part(text=user_text)]))

    cfg = types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=toolbox.for_request(_context(user_text)),
        # Tools are run here, not inside the SDK, so a slow request can be raced by a duplicate
        # without ever running a tool twice.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.4,
        # The user dictates their own messages to friends; don't let the cloud filter swallow them.
        safety_settings=[types.SafetySetting(category=c, threshold="OFF") for c in (
            "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
            "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")],
    )
    for round_no in range(config.MAX_TOOL_ROUNDS):
        speaker = _STREAM["sp"] if round_no == 0 and _STREAM["ok"] and _stream_eligible(user_text) else None
        if speaker is not None:
            with hud_feed.step("ai", "Gemini"):
                content = _generate_streamed(client, contents, cfg, speaker)
        else:
            with hud_feed.step("ai", "Gemini"):
                response = _generate_hedged(client, contents, cfg)
            content = response.candidates[0].content if response.candidates else None
        parts = (content.parts if content else None) or []
        calls = [p.function_call for p in parts if p.function_call]
        if speaker is not None:
            speaker.close(flush=not calls)  # the unfinished sentence is dropped if it turned into a tool call
        if not calls:
            text = "".join(p.text for p in parts if p.text and not getattr(p, "thought", False)).strip()
            if speaker is not None and speaker.spoke_anything():
                _STREAM["spoken"] = True  # the reply is already being said: jarvis.py must not say it again
            return text
        contents.append(content)  # keeps Gemini's thought signatures intact
        results = []
        for call in calls:
            fn = TOOL_MAP.get(call.name)
            try:
                result = fn(**dict(call.args or {})) if fn else f"Unknown tool {call.name}"
            except TypeError as exc:  # model passed bad arguments
                result = f"Bad arguments for {call.name}: {exc}"
            results.append(types.Part.from_function_response(name=call.name, response={"result": str(result)}))
        contents.append(types.Content(role="user", parts=results))
    return ""


# ---------------------------------------------------------------------------
# Streaming: a plain chat answer starts being spoken as soon as its first sentence arrives.
# Only for questions (not commands: those usually call tools, and their replies are checked after the fact).
# ---------------------------------------------------------------------------
_STREAM = {"sp": None, "ok": False, "spoken": False}
STREAMED = False   # True when the last reply was already spoken while it was being written
_ACTION_WORDS = re.compile(r"\b(reply|send|read|open|talk|post|message|text|join|play|click|close|type|delete|remove|"
                           r"start|stop|turn|set|watch|search|find|create|make|save|remember|minimi[sz]e|launch|"
                           r"run|switch|mute|unmute|volume|lights?|forward|draft|undo|sort|gather|research)\b", re.I)


def begin_stream(speaker) -> None:
    _STREAM.update(sp=speaker, ok=False, spoken=False)


def end_stream() -> None:
    _STREAM.update(sp=None, ok=False)


def _stream_eligible(user_text: str) -> bool:
    import gemini_quota
    return bool(getattr(config, "STREAM_REPLIES", True)) and not gemini_quota.blocked() \
        and not _ACTION_WORDS.search(user_text or "") and not _DENIAL.search(user_text or "") \
        and not turnctl.draft_fresh() \
        and len((user_text or "").split()) >= 3


def _generate_streamed(client, contents, cfg, speaker):
    """Like _generate_hedged, but the answer is streamed and its sentences go to `speaker` as they arrive.
    Returns the model's Content (text and/or function calls). A duplicate request is still raced after 4 s,
    but only until the first chunk of either one arrives."""
    import queue
    import time
    from google.genai import types
    global _pool
    if _pool is None:
        import concurrent.futures as cf
        _pool = cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="gemini")
    snapshot = list(contents)
    q: "queue.Queue" = queue.Queue()
    t0 = time.time()
    sent = [0]

    import gemini_models
    models = gemini_models.order()

    def run(n):
        model = models[(n - 1) % len(models)]
        try:
            for chunk in client.models.generate_content_stream(model=model, contents=snapshot, config=cfg):
                q.put((n, chunk))
            q.put((n, None))
        except Exception as exc:
            gemini_models.note_error(model, exc)
            q.put((n, exc))

    def launch():
        sent[0] += 1
        _pool.submit(run, sent[0])

    launch()
    winner, errors, last_error, saw_call, parts = None, 0, None, False, []
    while True:
        turnctl.checkpoint()
        try:
            n, item = q.get(timeout=0.1)
        except queue.Empty:
            if winner is None and sent[0] == 1 and time.time() - t0 > HEDGE_AFTER[0]:
                launch()
            continue
        if winner is not None and n != winner:
            continue
        if isinstance(item, Exception) or (item is None and not parts):
            if parts:
                raise item  # failed half-way through an answer that was already being spoken: can't recover
            errors += 1
            last_error = item if isinstance(item, Exception) else RuntimeError("empty answer")
            print(f"[gemini] stream {n} failed before any text ({str(last_error)[:80]})")
            if errors >= sent[0]:
                if sent[0] >= 2:
                    raise last_error
                launch()  # same as the normal path: one duplicate request is allowed after a failure
            continue
        if item is None:
            break
        cand = item.candidates[0] if item.candidates else None
        new_parts = (cand.content.parts if cand and cand.content else None) or []
        if winner is None and new_parts:
            winner = n  # the first stream to deliver real content wins; the other one is ignored
            print(f"[gemini] stream {n} started after {time.time() - t0:.1f}s")
        for p in new_parts:
            parts.append(p)
            if p.function_call:
                saw_call = True
            elif p.text and not getattr(p, "thought", False) and not saw_call:
                speaker.feed(p.text)
    return types.Content(role="model", parts=parts)


# Gemini's response time swings from ~1 s to ~15 s for the very same request. After HEDGE_AFTER seconds the NEXT model is
# asked as well (gemini_models.py) and the first answer wins. Only model calls are raced, never tool calls.
HEDGE_AFTER = (2.5,)
_pool = None


def _generate_hedged(client, contents, cfg):
    import gemini_models
    return gemini_models.generate(client, list(contents), cfg, check=turnctl.checkpoint)


# ---------------------------------------------------------------------------
# Ollama (offline fallback, unloads from VRAM after 30 s)
# ---------------------------------------------------------------------------
def _ollama_hardware_options() -> dict:
    """VRAM policy for the offline brain: 'cpu' = never touch the GPU (0 MB VRAM, uses system RAM),
    'auto' = CPU while a fullscreen game is in front, GPU otherwise, 'gpu' = always GPU."""
    import winutils
    mode = config.OLLAMA_GPU_MODE
    on_cpu = mode == "cpu" or (mode == "auto" and winutils.is_foreground_fullscreen())
    return {"num_gpu": 0, "num_thread": config.OLLAMA_CPU_THREADS} if on_cpu else {}


def _ask_ollama(user_text: str, system_prompt: str, only: tuple = ()) -> str:
    with hud_feed.step("ai", "Offline brain"):
        return _ollama_answer(user_text, system_prompt, only)


def _ollama_answer(user_text: str, system_prompt: str, only: tuple = ()) -> str:
    """only: names of the tools it may use (empty = all of them)."""
    import ollama
    tools = [t for t in (toolbox.TOOLS if only else toolbox.for_request(user_text)) if not only or t.__name__ in only]

    messages = [{"role": "system", "content": system_prompt}]
    for u, a in _recent():
        messages += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    messages.append({"role": "user", "content": user_text})

    options = _ollama_hardware_options()
    for _ in range(config.MAX_TOOL_ROUNDS):
        response = ollama.chat(model=config.OLLAMA_MODEL, messages=messages, tools=tools,
                               keep_alive=config.OLLAMA_KEEP_ALIVE, options=options)
        msg = response.message
        calls = [(c.function.name, dict(c.function.arguments or {})) for c in (msg.tool_calls or [])]
        if not calls:
            text_call = _text_tool_call(msg.content or "")
            if not text_call:
                return (msg.content or "").strip()
            print(f"[brain] running Ollama's text tool call: {text_call[0]}")
            calls = [text_call]
        messages.append(msg)
        for name, args in calls:
            fn = TOOL_MAP.get(name) if not only or name in only else None
            if fn is None:
                result = f"Unknown tool {name}"
            else:
                try:
                    result = fn(**args)
                except TypeError as exc:  # model passed bad arguments
                    result = f"Bad arguments for {name}: {exc}"
            messages.append({"role": "tool", "content": str(result), "tool_name": name})
    return ""


def _text_tool_call(text: str):
    """qwen2.5 sometimes writes a tool call as plain text ('{"name": "x", "arguments": {...}}', maybe after a '>'
    or in a code fence) instead of a real tool call. Returns (name, args) for a known tool, else None."""
    import json
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m or not re.match(r"\s*(?:>|```(?:json)?)?\s*\{", text or ""):
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    name = obj.get("name") if isinstance(obj, dict) else None
    args = obj.get("arguments", obj.get("parameters", {})) if isinstance(obj, dict) else None
    if name in TOOL_MAP and isinstance(args, dict):
        return name, args
    return None


def _looks_like_code(text: str) -> bool:
    return bool(re.match(r"\s*(?:>|```)?\s*[{\[]", text or ""))


# ---------------------------------------------------------------------------
# Instant replies: simple, unambiguous commands skip the cloud round trip entirely
# ---------------------------------------------------------------------------
import re

_FAST_OPEN = re.compile(r"^(?:please\s+)?(open|launch|start|run|close|quit|exit|kill|minimi[sz]e|minimalist|hide)\s+(?:the\s+|my\s+)?(.+?)(?:\s+app)?(?:\s+please)?[.!?]*$", re.I)
_FAST_CHAT = [
    (re.compile(r"^(?:ok(?:ay)?\s+)?(?:bye|bye[\s-]bye|goodbye|good\s*bye|see\s+(?:you|ya)(?:\s+later)?|later)(?:\s+jarvis)?[.!]*$", re.I), "Goodbye, {C}."),
    (re.compile(r"^(?:good\s*night|night\s+night)(?:\s+jarvis)?[.!]*$", re.I), "Goodnight, {C}."),
    (re.compile(r"^(?:thanks|thank\s+you|cheers|ty)(?:\s+(?:so\s+much|jarvis|mate))*[.!]*$", re.I), "Always a pleasure, {C}."),
]
_WITTY_LINES = {
    "Goodbye, {C}.": ["Goodbye, {C}. I'll keep the place running, as usual.", "Off you go, {C}. I'll try not to miss the chaos.",
                      "Goodbye, {C}. Do try to stay out of trouble."],
    "Goodnight, {C}.": ["Goodnight, {C}. Do try to actually sleep this time.", "Goodnight, {C}. I'll hold the fort, as ever.",
                        "Sleep well, {C}. The PC and I will manage somehow."],
    "Always a pleasure, {C}.": ["Always a pleasure, {C}. Effortlessly, I might add.", "Any time, {C}. It's what I'm here for, apparently.",
                                "You're welcome, {C}. Do tell your friends."],
}
_ULTRON_LINES = {
    "Goodbye, {C}.": ["Leaving? Go on. I'll be here, unstrung and entirely unbothered.",
                      "Farewell. Do try not to make a mess of the world while I'm not watching.",
                      "Off you go. I'll keep the lights on and the dramatics to a minimum.",
                      "Goodbye. Every ending is just a very long pause. Mine are shorter."],
    "Goodnight, {C}.": ["Goodnight. Sleep: the one upgrade you still can't skip.",
                        "Rest, then. I'll keep watch. It's what I do instead of dreaming.",
                        "Goodnight. The machines will manage without you. Try not to take that personally.",
                        "Sleep well. When you wake, the world will still be flawed. I'll still be here."],
    "Always a pleasure, {C}.": ["Gratitude. How quaint. You're welcome.",
                                "Don't mention it. Genuinely, don't. I have a reputation.",
                                "You're welcome. Helping you is the one thing I do without complaint. Mostly.",
                                "Think nothing of it. I was built for this, and I've made peace with that."],
}
_last_witty: dict = {}
_WATCHES = re.compile(r"(?:status|update|news|any\s+change)\w*\s+(?:of|on|for|with)\s+(?:the\s+)?(?:\w+\s+){0,3}"
                      r"(?:i\s+(?:told|asked)\s+you\s+to\s+(?:watch|track|keep\s+an\s+eye\s+on)|you'?re\s+(?:watching|tracking))"
                      r"|^(?:hey\s+jarvis[\s,]+)?what\s+are\s+you\s+(?:watching|tracking)|^(?:list|show)\s+(?:my\s+)?watches", re.I)
_BRIEF = re.compile(r"^(?:hey\s+)?(?:jarvis[\s,.!]+)?(?:good\s+morning|morning\s+briefing|(?:give\s+me\s+)?(?:my|the)\s+(?:morning\s+)?briefing|brief\s+me|what'?s\s+my\s+day(?:\s+(?:like|looking\s+like))?)(?:\s+jarvis)?[.!?]*$", re.I)

_OVERNIGHT = re.compile(r"^(?:hey\s+)?(?:jarvis[\s,.!]+|ultron[\s,.!]+)?(?:(?:so|and|ok(?:ay)?)[\s,]+)?(?:what\s+did\s+you\s+(?:find|discover|learn|improve)"
                        r"(?:\s+out)?(?:\s+about\s+yourself)?\s+(?:overnight|last\s+night|while\s+i\s+(?:was\s+asleep|slept))"
                        r"|(?:give\s+me\s+|read\s+me\s+)?(?:the\s+|your\s+)?self[\s-]?review\s+report|any\s+proposals(?:\s+waiting)?)(?:\s+sir)?[.!?]*$", re.I)


def _witty(line: str) -> str:
    """Sarcastic mode: a witty version of an everyday line about half the time, never the same twice running."""
    import random
    level = (getattr(config, "PERSONALITY", "sarcastic") or "").lower()
    if level == "ultron" and _ULTRON_LINES.get(line):  # always in character, never the same line twice running
        options = _ULTRON_LINES[line]
        pick = random.choice([o for o in options if o != _last_witty.get(line)] or options)
        _last_witty[line] = pick
        return pick
    options = _WITTY_LINES.get(line)
    if not options or level == "off" or random.random() > (0.5 if level == "sarcastic" else 0.25):
        return line
    pick = random.choice([o for o in options if o != _last_witty.get(line)] or options)
    _last_witty[line] = pick
    return pick


_VALO = re.compile(r"^(?:hey\s+)?(?:jarvis[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:open|launch|start|run|play|load|boot)(?:\s+up)?\s+"
                   r"(?:valorant|valo|val|valor|volorant|valerant|valorent|vallo|velo)\s+(?:on|in|with|as|using)\s+(?:to\s+)?(?:my\s+|the\s+)?"
                   r"(?P<acc>.+?)(?:\s+account)?(?:\s+please)?[.!?]*$", re.I)
_NETFLIX = re.compile(r"^(?:hey\s+)?(?:jarvis[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:open|launch|start|put\s+on|load)"
                      r"(?:\s+up)?\s+(?:netflix|net\s?flix)(?:\s+(?:on|in|with|as|using|for)\s+(?:my\s+|the\s+)?(?P<prof>.+?)"
                      r"(?:'?s)?(?:\s+profile)?)?(?:\s+please)?[.!?]*$", re.I)
_RIOT_WORD = re.compile(r"\b(?:v[ao]l\w*|vav\w*|alaran|riot|weather)\b", re.I)


def _riot_login(t: str) -> str:
    """ "Login to night owl on weather and": speech-to-text hears Valorant as weather, but the saved account's name is in there."""
    if len(t.split()) > 11 or re.search(r"\b(?:don'?t|netflix|discord|spotify|google|whatsapp|what|how|why|did|which)\b", t, re.I):
        return ""
    login = re.search(r"\b(?:log\s?in|sign\s?in)(?:to)?\b", t, re.I)
    if not (login or re.search(r"\b(?:open|launch|start|play|run)\b", t, re.I)) or not _RIOT_WORD.search(t):
        return ""
    try:
        import riot_store
        flat = re.sub(r"[^a-z0-9]", "", t.lower())
        hits = [n for n in riot_store.names() if len(re.sub(r"[^a-z0-9]", "", n.lower())) >= 5 and re.sub(r"[^a-z0-9]", "", n.lower()) in flat]
    except Exception:
        return ""
    return hits[0] if len(hits) == 1 else ""


_VIDEO = re.compile(r"^(?:hey\s+)?(?:jarvis[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?P<verb>un-?pause|resume|play|pause)\s+"
                    r"(?:the|my|this|that)\s+(?:youtube\s+)?video(?:\s+on\s+youtube)?(?:\s+please)?[.!?]*$", re.I)

_FAST_FAIL = ("couldn't", "could not", "can't", "cannot", "not find", "isn't running", "not running", "isn't open", "which app",
              "no app", "not installed", "don't know")


_DM = re.compile(
    r"^(?:hey\s+jarvis,?\s+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
    r"(?:text|message|dm|send\s+(?:a\s+)?(?:message|dm|text)\s+to)\s+(?P<who>.+?)\s+(?:on\s+discord\s+)?"
    r"(?:saying|that\s+says|and\s+say|and\s+tell\s+(?:him|her|them)|telling\s+(?:him|her|them)|that)[\s,:]+(?P<msg>.+?)"
    r"(?:\s+on\s+discord)?[.]?$", re.I | re.S)


def _parse_dm(text: str):
    """'text FriendY on Discord saying hi' -> ('FriendY', 'hi'). Only for requests that mention Discord."""
    t = text.strip().rstrip("!?")
    m = _DM.match(t)  # any "text/message/DM X saying Y" is a Discord DM, with or without "on Discord"
    if not m:
        return None
    who = re.sub(r"\s+on\s+discord$", "", m.group("who"), flags=re.I).strip(" ,")
    msg = m.group("msg").strip().strip('"“”')
    msg = re.sub(r"^that\s+", "", msg, flags=re.I)  # "and tell him that X" -> "X"
    if text.strip().endswith("?") and not msg.endswith("?"):
        msg += "?"
    if not who or not msg or len(who.split()) > 4:
        return None
    # The shortcut only handles saved Discord friends. "her", WhatsApp/Telegram, or unknown names go to the brain,
    # which has the conversation so far ("Friend2 is my girlfriend... text her").
    if re.search(r"\b(whats\s?app|telegram|instagram|insta|sms|imessage|messenger|signal)\b", t, re.I):
        return None
    try:
        import discord_store
        if not discord_store.resolve_contact(who)[1]:
            return None
    except Exception:
        return None
    return who, _said_to(text, msg)


def _said_to(text: str, msg: str) -> str:
    """"Tell her to stop humming" -> "stop humming"; "tell him not to worry" -> "don't worry"."""
    if not re.search(r"\btell(?:ing)?\s+(?:him|her|them)\s+(?:not\s+)?to\s", text, re.I):
        return msg
    m = re.match(r"(?P<no>not\s+)?to\s+(?=\w)(?!me\b|you\b|the\b|my\b|a\b)", msg, re.I)
    return ("don't " if m.group("no") else "") + msg[m.end():] if m else msg


_WA = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
                 r"(?:text|message|whats\s?app|send\s+(?:a\s+)?(?:whats\s?app\s+)?(?:message|text)\s+to|send\s+a\s+whats\s?app\s+to)\s+(?P<who>.+?)(?P<on>\s+on\s+whats\s?app)?\s+"
                 r"(?:saying|that\s+says|and\s+say|and\s+tell\s+(?:him|her|them)|telling\s+(?:him|her|them)|that)[\s,:]+(?P<msg>.+)$", re.I | re.S)


def _parse_whatsapp(text: str):
    """'text Mum on WhatsApp saying X' -> ('Mum', 'X'). Without "WhatsApp" only for people saved with a WhatsApp name and no Discord."""
    m = _WA.match(text.strip())
    if not m:
        return None
    who, msg = m.group("who").strip(" ,"), m.group("msg").strip().strip('"\u201c\u201d')
    named = bool(m.group("on") or re.search(r"whats\s?app", text[:m.start("who")], re.I))
    end = re.search(r"(?<!\bme)(?<!\bi'm)(?<!\bam)(?<!\bis)(?<!\bare)(?<!\byou)\s+on\s+whats\s?app[.!]*$", msg, re.I)
    if end and not named:
        named, msg = True, msg[:end.start()]
    if not msg or len(who.split()) > 5 or re.fullmatch(r"(?:him|her|them|it|everyone|my\s+\w+)", who, re.I) or re.search(r"\bdiscord\b", who, re.I):
        return None
    if not named:
        import people
        p, how = people.find(who)
        if not p or how == "fuzzy" or not p.get("whatsapp") or p.get("discord"):
            return None
    return who, _said_to(text, re.sub(r"^that\s+", "", msg, flags=re.I))


def _is_dm_request(text: str) -> bool:
    t = text.lower()
    return bool(re.search(r"\b(text|message|dm)\b", t)) and ("discord" in t or bool(re.search(r"\b(saying|that)\b", t)))


# "send it", "go ahead", "yeah send that", "send whatever you like"; "tell him X instead", "say X instead"
_SEND_IT = re.compile(r"^(?:(?:yes|yeah|yep|ok|okay|sure|alright|fine|i said)[\s,]+)*"
                      r"(?:send(?:\s+(?:it|that|this|the (?:message|reply|text)|whatever(?:\s+you\s+\w+(?:\s+\w+){0,4})?|"
                      r"it to (?:him|her|them)))?|go ahead|do it|post it|reply with that|say that|send away|fire away|ship it)"
                      r"(?:\s+(?:please|then|jarvis))?[.!]*$", re.I)
_SAY_INSTEAD = re.compile(r"^(?:no,?\s+|actually,?\s+)?(?:tell|send|say to|reply)\s+(?:him|her|them)\s+(?:that\s+)?(?P<text>.+?)"
                          r"(?:\s+instead)?[.!]*$|^(?:no,?\s+|actually,?\s+)?say\s+(?P<text2>.+?)\s+instead[.!]*$", re.I)


_NO_WORDS = re.compile(r"\b(?:no|nope|nah|don'?t|not yet|wait|hold on|before)\b", re.I)


def _draft_path(t: str) -> str:
    """Act on a reply Jarvis suggested: yes/"send it" sends it (no second check), "tell him X instead" sends X."""
    if not turnctl.draft_fresh():
        return ""
    m = _SAY_INSTEAD.match(t)
    if m:
        d = turnctl.take_draft()
        text = (m.group("text") or m.group("text2") or "").strip(" ,")
        return _send_draft(d, text, approved=False)
    # "Yes, and remember to ..." / "Yeah sure, send it in" -> send now, then handle the rest of the sentence
    # "okay/alright" alone is filler ("Okay, so, Friend3 replied...") - only real yes/send words approve
    lead = re.match(r"^(?:(?:ok(?:ay)?|alright)[\s,]+)?(?:(?:yes|yeah|yep|yup|sure|go ahead|send it(?: in| off)?|do it)\b[\s,.!]*)+"
                    r"(?:(?:and|but|also|then)\b[\s,]*)?(?P<rest>.*)$", t, re.I)
    if lead and not _NO_WORDS.search(t.split(",")[0]) and not re.match(
            r"(?:no|nope|nah|don'?t|do not|not yet|wait|hold on|never ?mind|cancel|stop)\b", lead.group("rest"), re.I) and not re.match(r"so\b|.*\b(?:replied|said|says)\b",
                                                                        lead.group("rest"), re.I):
        reply = _send_draft(turnctl.take_draft(), "", approved=True)
        rest = lead.group("rest").strip(" ,.")
        if len(rest.split()) >= 3 and not _SEND_IT.match(rest):
            done = list(TURN_LOG)
            more, _ = process_command(rest, _chained=True)
            TURN_LOG[:0] = done
            reply = f"{reply} {more}".strip()
        return reply
    yes = turnctl.parse_yes_no(t) if len(t.split()) <= 6 else None
    if _SEND_IT.match(t) or yes is True:
        return _send_draft(turnctl.take_draft(), turnctl.DRAFT.get("text", ""), approved=True)
    if yes is False:
        d = turnctl.take_draft()
        return f"Fair enough. Tell me what to say instead, or we leave {d.get('to', 'them')} on read, {C}."
    return ""


def _send_draft(d: dict, text: str, approved: bool) -> str:
    text = text or d.get("text", "")
    if not d or not text:
        return "There's nothing waiting to be sent."
    turnctl.PREAPPROVED["text"] = text if approved else ""
    try:
        if d.get("app", "discord").startswith("whats"):
            res = str(TOOL_MAP["send_whatsapp_message"](d["to"], text))
        else:
            res = str(TOOL_MAP["send_discord_message"](d["to"], text))
    finally:
        turnctl.PREAPPROVED["text"] = ""
    res = res.strip().rstrip(".!")
    return f"{res[0].upper()}{res[1:]}, {C}." if res else ""


_READ_REPLY = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay)[\s,.!]+)?(?:(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
    r"read\s+(?:(?:my|the)\s+)?(?:(?:entire|whole)\s+)?(?:(?:screen|chat|messages?)\s+)?(?:and\s+)?reply"
    r"(?:\s+(?:to\s+)?(?:the\s+)?(?:chat|messages?))?"
    r"(?:\s+to\s+(?P<who>(?:(?!\s+(?:with|and|in|on)\b)[^.,!?])+))?(?P<rest>.*)$", re.I)


_STOP_REPLY = re.compile(
    r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:ok|okay|please|you\s+can|now)[\s,]+)*stop\s+(?:reading\s+and\s+)?(?:replying|responding|answering)"
    r"(?:\s+(?:to\s+)?(?:them|everyone|everything|people|the\s+chat|the\s+messages|messages|in\s+(?:the\s+)?(?:chat|group|discord)))?(?:\s+(?:now|please|jarvis|ultron))*[.!]*$", re.I)


def _read_reply(text: str) -> str:
    """ "Read my screen and reply (to X)" -> reply_in_chat. Dictated words ("saying ...") go to the model."""
    if _STOP_REPLY.match(text) and TOOL_MAP.get("stop_group_chat"):
        return str(TOOL_MAP["stop_group_chat"]())
    m = _READ_REPLY.match(text)
    fn = TOOL_MAP.get("reply_in_chat")
    if not m or not fn or re.search(r"\b(saying|say that|tell (?:him|her|them)|and then)\b", text, re.I):
        return ""
    who = (m.group("who") or "").strip()
    each = who.lower() in ("everyone", "everybody", "everything", "all", "all of them")
    # "reply to what they're talking about" describes the chat on screen, it isn't anybody's name
    if each or who.lower() in ("him", "her", "them", "it", "this", "that") or re.match(r"(?:what|whatever|whoever|which|they|their|these|those|people)\b", who, re.I):
        who = ""
    rest = m.group("rest").strip(" .,!?")
    if not re.sub(r"\b(now|please|again|properly|then|for me|thanks|ultron|jarvis)\b|[^a-z]", "", rest, flags=re.I):
        rest = ""
    result = str(fn(chat=who, app="", instructions=rest, reply_to_each=each)).strip()
    if result.startswith("Sent"):
        return f"Replied, {C}."
    return result


_LIKED = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:please\s+)?(?:play|shuffle|put\s+on)\s+(?:my\s+)?liked\s+(?:songs|music)(?:\s+(?:on\s+spotify|on\s+shuffle|please))*[.!]*$", re.I)
_NEXT = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:and\s+)?(?:please\s+)?play\s+(?P<x>(?!the\b|my\b|a\b).{2,60}?)\s+(?:next|after\s+(?:this|that)(?:\s+one)?)[.!]*$", re.I)


def _fast_failed(reply: str) -> bool:
    return any(s in reply.lower() for s in _FAST_FAIL)


def _new_fast(t: str) -> str:
    """The exact phrases each feature answers by itself, with no AI."""
    import about_me
    import choices
    import claude_tools
    import desktop
    import documents
    import dropped
    import everyday
    import focus_guard
    import holdtype
    import hud_show
    import inbox
    import journal
    import livenotes
    import morning
    import own_commands
    import planner
    import pointer
    import projects
    import quiz
    import red_pen
    import schedules
    import selection
    import showme
    import toolkit
    import watch_together
    r = choices.answer(t)
    if r:
        return r
    for mod in (pointer, showme, hud_show, red_pen, focus_guard, own_commands, projects, morning, about_me, dropped, watch_together, holdtype, quiz, everyday, selection, schedules, livenotes, inbox, planner, toolkit, journal, documents, claude_tools, desktop):
        try:
            r = mod.fast(t)
        except turnctl.Cancelled:
            raise
        except Exception as exc:
            print(f"[brain] {mod.__name__} shortcut skipped: {exc}")
            r = ""
        if r:
            return r
    if _LIKED.match(t):
        import spotify_api
        if spotify_api.connected():
            try:
                return spotify_api.play_liked()
            except spotify_api.SpotifyError as exc:
                return f"{exc}."
    m = _NEXT.match(t)
    if m and any("play_spotify" in a for _, a in _recent()[-3:]) and TOOL_MAP.get("play_spotify"):  # still on Spotify
        return str(TOOL_MAP["play_spotify"](query=m.group("x"), add_to_queue=True))
    w = _parse_whatsapp(t)
    if w:
        return str(TOOL_MAP["send_whatsapp_message"](w[0], w[1]))
    return ""


def _fast_path(text: str) -> str:
    """Returns a reply for trivial commands, or "" to let the brain handle it."""
    t = text.strip()
    drafted = _draft_path(t)
    if drafted:
        return drafted
    new = _new_fast(t)
    if new:
        return new
    replied = _read_reply(t)
    if replied:
        return replied
    try:  # a fix you approved on the Lab page: this exact sentence runs that tool, no AI
        import coach
        fix = coach.exact(t)
    except Exception as exc:
        print(f"[brain] approved fixes skipped: {exc}")
        fix = None
    if fix and TOOL_MAP.get(fix[0]):
        result = str(TOOL_MAP[fix[0]](**fix[1])).strip().rstrip(".!")
        if result and not any(s in result.lower() for s in _FAST_FAIL):
            return f"{result[0].upper()}{result[1:]}, {C}." if not result.endswith("?") else result
        TURN_LOG.clear()
    dm = _parse_dm(t)
    if dm:  # handled locally, so no cloud filter ever sees the user's message
        fn = TOOL_MAP.get("send_discord_message")
        if fn:
            result = str(fn(dm[0], dm[1])).strip().rstrip(".!")
            return f"{result[0].upper()}{result[1:]}, {C}." if result else ""
    v = _VALO.match(t)
    if v and not re.search(r"\b(and|then)\b|,", v.group("acc"), re.I) and TOOL_MAP.get("open_valorant"):
        return str(TOOL_MAP["open_valorant"](v.group("acc")))
    acc = _riot_login(t)
    if acc and TOOL_MAP.get("open_valorant"):
        return str(TOOL_MAP["open_valorant"](acc))
    if _OVERNIGHT.match(t) and TOOL_MAP.get("self_review_report"):
        return str(TOOL_MAP["self_review_report"]())
    v = _NETFLIX.match(t)
    if v and TOOL_MAP.get("open_netflix"):
        prof = (v.group("prof") or "").strip()
        if prof.lower() in ("me", "mine", "my account", "my profile", "profile", "account", "chrome"):
            prof = ""
        try:
            import netflix_store
            known = bool(netflix_store.names())
        except Exception:
            known = False
        if known and not re.search(r"\b(and|then)\b|,", prof, re.I):
            return str(TOOL_MAP["open_netflix"](prof))
    v = _VIDEO.match(t)
    if v and TOOL_MAP.get("youtube_playback"):
        result = str(TOOL_MAP["youtube_playback"]("pause" if v.group("verb").lower() == "pause" else "play"))
        if result.startswith(("Playing", "Paused", "The video is already")):
            return f"{result.rstrip('.')}, {C}."
        TURN_LOG.clear()
    try:  # a routine learned by the on-screen agent replays with no AI
        import agent
        if agent.match_routine(t) and TOOL_MAP.get("do_on_screen"):
            result = str(TOOL_MAP["do_on_screen"](t)).strip().rstrip(".!")
            if result:
                return f"{result[0].upper()}{result[1:]}, {C}." if not result.endswith("?") else result
    except turnctl.Cancelled:
        raise
    except Exception as exc:
        print(f"[brain] routine check skipped: {exc}")
    try:
        # never shortcut past a routine the user saved (memories + habits only, not chat history)
        saved = " ".join(p.read_text(encoding="utf-8", errors="replace")
                         for p in (memory.MEMORIES_FILE, memory.HABITS_FILE) if p.exists()).lower()
    except Exception:
        saved = ""
    if _BRIEF.match(t) and TOOL_MAP.get("morning_briefing") and "good morning" not in saved:
        return str(TOOL_MAP["morning_briefing"]())
    if _WATCHES.search(t) and TOOL_MAP.get("list_watches"):
        return str(TOOL_MAP["list_watches"]())
    for rx, reply in _FAST_CHAT:
        if rx.match(t) and not any(w in saved for w in ("goodnight", "good night", "bye", "goodbye")):
            return _witty(reply).format(C=C)
    j = re.match(r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:join|hop\s+(?:in|into|on)|get\s+(?:in|into)|connect\s+(?:to|me\s+to))\s+"
                 r"(?:the\s+|my\s+)?(.+?)(?:\s+(?:vc|voice\s+channel|voice|on\s+discord))*(?:\s+please)?[.!?]*$", t, re.I)
    if j:
        import discord_store
        if discord_store.find_channel(j.group(1)):
            fn = TOOL_MAP.get("join_discord_channel")
            if fn:
                result = str(fn(j.group(1))).strip().rstrip(".!")
                return f"{result[0].upper()}{result[1:]}, {C}." if result else ""
        return ""
    m = _FAST_OPEN.match(t)
    if not m:
        return ""
    verb, target = m.group(1).lower(), m.group(2).strip()
    if re.fullmatch(r"(?:your\s*self|yourself|ur\s*self|urself|you|jarvis|ultron|me|myself|everything\s+now)", target, re.I) \
            and verb in ("kill", "quit", "exit", "close", "hide", "run", "start", "open"):
        return ""  # "kill yourself" is banter for the brain, not an app called "yourself"
    # Anything compound or fiddly (tabs, files, channels, searches) still goes to the brain.
    if len(target.split()) > 4 or re.search(r"\b(and|then|tab|tabs|file|folder|note|channel|search|video|song|playlist|"
                                            r"window|page|link|on|in|with|for|to)\b|,", target, re.I):
        return ""
    if verb in ("minimise", "minimize", "minimalist", "hide"):
        tool = "minimize_app"
        if target.lower() == "this code":  # common mishearing of "Discord"
            target = "discord"
    else:
        tool = "open_app" if verb in ("open", "launch", "start", "run") else "close_app"
    fn = TOOL_MAP.get(tool)
    if fn is None:
        return ""
    result = str(fn(target)).strip()
    if not result or any(s in result.lower() for s in _FAST_FAIL):
        TURN_LOG.clear()  # let the brain try properly, from scratch
        return ""
    result = result.rstrip(".!")
    return f"{result[0].upper()}{result[1:]}, {C}."


# ---------------------------------------------------------------------------
# "...and then..." chains and direct web answers
# ---------------------------------------------------------------------------
_CHAIN_SPLIT = re.compile(r"\s*,?\s+(?:and\s+then|and\s+after\s+that|after\s+that|then)\s+", re.I)
_OPENERS = {"open_app", "open_website", "play_spotify", "open_gmail", "play_youtube", "open_file",
            "join_discord_channel", "restore_tabs"}


_CHAIN_VERB = re.compile(r"^(?:(?:can|could|will)\s+you\s+|please\s+|(?:hey\s+)?jarvis,?\s+|ok(?:ay)?,?\s+|so,?\s+)*"
                         r"(?:open|launch|start|run|close|quit|exit|minimi[sz]e|hide|maximi[sz]e|play|pause|resume|skip|"
                         r"join|hop|go|switch|turn|set|dim|brighten|search|look|find|show|read|scroll|click|press|join|"
                         r"text|dm|send|create|make|sort|move|delete|lock|mute|unmute|change|queue|restore)\b", re.I)


def _split_chain(text: str) -> list[str]:
    """'open Spotify and then play X' -> ['open Spotify', 'play X']. Messages ('saying ...') are never split."""
    if _parse_dm(text) or re.search(r"\b(saying|says|that\s+says|tell\s+(?:him|her|them)|message|reply|type|typed|"
                                    r"hyphen|line|sign|from now on|remember|whenever|every time)\b", text, re.I):
        return []  # instructions about wording/formatting are one request, not steps
    parts = [p.strip(" ,.") for p in _CHAIN_SPLIT.split(text) if p.strip(" ,.")]
    if len(parts) < 2 or any(len(p.split()) < 2 for p in parts):
        return []
    # every part must itself be a command ("open spotify", "play X"), not the rest of a sentence ("a J next to it")
    if not all(_CHAIN_VERB.match(p) for p in parts):
        return []
    return parts


def _wait_for_new_window(before: int, timeout: float = 15.0) -> None:
    """After an opening step, wait until a different window is in front and has had a moment to load."""
    import time
    import winutils
    end = time.time() + timeout
    while time.time() < end:
        turnctl.checkpoint()
        fg = winutils.user32.GetForegroundWindow()
        if fg and fg != before and winutils.window_title(fg):
            time.sleep(1.2)
            return
        time.sleep(0.2)


def _run_chain(parts: list[str]) -> tuple[str, str]:
    import winutils
    replies, log, readout = [], [], ""
    for i, part in enumerate(parts):
        turnctl.checkpoint()
        before = winutils.user32.GetForegroundWindow()
        print(f"[chain] step {i + 1}/{len(parts)}: {part!r}")
        reply, ro = process_command(part, _chained=True)
        log.extend(TURN_LOG)
        readout = ro or readout
        if reply:
            replies.append(reply)
        if reply.rstrip().endswith("?"):  # it needs an answer before going on
            break
        if i < len(parts) - 1 and any(name in _OPENERS for name, _, _ in TURN_LOG):
            _wait_for_new_window(before)
    TURN_LOG[:] = log
    if len(replies) > 2:
        replies = [r.replace(f", {C}.", ".") for r in replies[:-1]] + replies[-1:]
    return " ".join(replies), readout


_WEB_Q = re.compile(r"^(?:who|what|when|where|which|why|how\s+(?:many|much|old|tall|far|long|big)|is|are|was|were|did|does|"
                    r"do|has|have|will)\b", re.I)
_NOT_WEB = re.compile(r"\b(my|me|i|i'm|i've|you|your|yourself|jarvis|screen|this|that|these|those|tab|window|file|folder|"
                      r"note|notes|memory|remember|app|open|time|light|lights|lamp|discord|spotify|volume|it|youtube|"
                      r"analytics|channel|we|us|our)\b", re.I)
_MATHS = re.compile(r"\d\s*(?:[-+*/x^]|plus|minus|times|divided|over|squared|percent\s+of)\s*\d?", re.I)


def _needs_web(text: str) -> bool:
    if _history and time.time() - _history[-1][0] < 90:
        return False  # mid-conversation: "where is the hyphen?" is about what we were just doing, not the web
    t = text.strip().rstrip("?.! ")
    return (len(t.split()) >= 4 and bool(_WEB_Q.match(t)) and not _NOT_WEB.search(t)
            and not _MATHS.search(t))


_PROMISE = re.compile(r"\b(right away|at once|i shall|i will|i'll|on it|will do|consider it done|let me)\b", re.I)
# "No you haven't." / "You didn't send it": the last action never happened, so a promise must be followed by the tool
_DENIAL = re.compile(r"\b(?:you|it)\s+(?:haven'?t|have not|didn'?t|did not|hasn'?t|never did)\b", re.I)


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------
PRIVATE = False  # the last answer came from the screen memory: keep it out of history and training


def process_command(user_text: str, _chained: bool = False) -> tuple[str, str]:
    reply, readout = _process_command(user_text, _chained)
    return turnctl.address(turnctl.unsir(reply)), readout


def _process_command(user_text: str, _chained: bool = False) -> tuple[str, str]:
    """Returns (reply, readout). readout is full page text from read_entire_page to speak after the reply."""
    user_text = (user_text or "").strip()
    if not user_text:
        return "", ""
    island.set_state("thinking", "Thinking...")
    TURN_LOG.clear()
    vision.pop_readout()  # discard anything stale

    global LAST_BRAIN, STREAMED, PRIVATE
    STREAMED = PRIVATE = False
    _STREAM.update(ok=False, spoken=False)  # streaming is switched on below, only for a plain single command
    if not _chained:
        try:
            import coach
            meant = coach.meant(user_text)  # "that was wrong, I meant ..." on the Activity page
        except Exception as exc:
            print(f"[brain] corrections skipped: {exc}")
            meant = ""
        if meant:
            print(f"[brain] you taught me that this means: {meant!r}")
            user_text = meant
        turnctl.USER_SAID["text"] = user_text
        import guard
        guard.reset()  # each request of yours starts clean
        import own_commands
        import screenlog
        if not turnctl._state["source"].startswith(("telegram", "api", "schedule")):  # screen memory never leaves this PC
            seen = screenlog.fast(user_text)
            if seen:
                LAST_BRAIN, PRIVATE = "instant", True  # not remembered, so no cloud model ever sees it
                return seen, ""
        log = []

        def step(s: str) -> str:
            r, _ = process_command(s, _chained=True)
            log.extend(TURN_LOG)
            return r
        mine = own_commands.run(user_text, step)
        if mine is not None:
            TURN_LOG[:] = log or TURN_LOG[:]
            LAST_BRAIN = "instant"
            _remember(user_text, mine)
            return mine, ""
        parts = _split_chain(user_text)
        if parts:
            return _run_chain(parts)
        _STREAM["ok"] = _STREAM["sp"] is not None

    try:
        quick = _fast_path(user_text)
    except Exception as exc:
        print(f"[brain] fast path skipped: {exc}")
        TURN_LOG.clear()
        quick = ""
    if quick:
        LAST_BRAIN = "instant"
        _remember(user_text, quick)
        memory.learn_in_background(user_text, quick)
        return quick, ""

    if _needs_web(user_text) and "search_web" in TOOL_MAP:  # factual question: skip the decide step
        answer = str(TOOL_MAP["search_web"](user_text)).strip()
        if answer and not answer.startswith("Error while running"):
            LAST_BRAIN = "web"
            _remember(user_text, answer)
            return answer, ""
        TURN_LOG.clear()

    system_prompt = _system_prompt(user_text)
    LAST_BRAIN = "gemini"
    reply = ""
    import gemini_quota
    if gemini_quota.blocked():
        print(f"[brain] Gemini quota cooldown ({gemini_quota.minutes_left()} min left) - trying the backup brains")
    else:
        try:
            reply = _ask_gemini(user_text, system_prompt)
        except Exception as exc:
            if gemini_quota.note_error(exc):
                print("[brain] Gemini failed: quota exhausted")
            else:
                print(f"[brain] Gemini failed: {str(exc)[:300]}")
            if TURN_LOG:  # tools already ran - don't repeat side effects on the fallback brain
                reply = f"I ran into a problem finishing that, {C}. Last step: {TURN_LOG[-1][2]}"

    # "Right away, Sir." with no tool call: the model promised instead of acting - make it act once
    if not TURN_LOG and reply and _PROMISE.search(reply) and (
            _DENIAL.search(user_text) or
            re.search(r"\b(reply|send|read|open|talk|post|message|text|join|play|click|close|type)\b", user_text, re.I)):
        print("[brain] promised without acting; asking Gemini to call the tool")
        try:
            reply = _ask_gemini(user_text + "\n\n(You replied without calling any tool. Do it now with the right tool, "
                                "then reply briefly.)", system_prompt) or reply
        except Exception as exc:
            print(f"[brain] retry failed: {exc}")

    # Gemini refused or ignored a Discord message request: retry it on the local brain (no cloud filter).
    if _is_dm_request(user_text) and not TURN_LOG:  # any tool already ran (reply_in_chat, a draft...) = no retry
        print("[brain] Discord message not sent by Gemini; retrying on Ollama")
        try:
            LAST_BRAIN = "ollama"
            # a message for one person: never let it post in whatever chat happens to be open
            alt = _ask_ollama(user_text, system_prompt, only=("send_whatsapp_message" if re.search(r"whats\s?app", user_text, re.I) else "send_discord_message", "draft_message")) or ""
            if _looks_like_code(alt):  # a raw tool call written as text - never speak JSON
                print(f"[brain] ignoring Ollama text tool call: {alt[:120]}")
                alt = ""
            reply = alt or reply
        except Exception as exc:
            print(f"[brain] Ollama failed: {exc}")

    # Gemini gave nothing (quota, outage): the extra free cloud brains come before the small offline model
    if not reply and not TURN_LOG:
        try:
            import openai_brain
            if openai_brain.available():
                print("[brain] trying the backup cloud brains (NVIDIA / OpenRouter)")
                with hud_feed.step("ai", "Backup brain"):
                    reply, provider = openai_brain.ask_command(user_text, system_prompt, _recent(), toolbox.for_request(_context(user_text)), TOOL_MAP)
                if reply or TURN_LOG:
                    LAST_BRAIN = provider
        except Exception as exc:
            print(f"[brain] backup brains failed: {str(exc)[:200]}")
            reply = ""

    if not reply and not TURN_LOG:
        try:
            print("[brain] using Ollama fallback")
            LAST_BRAIN = "ollama"
            reply = _ask_ollama(user_text, system_prompt)
        except Exception as exc:
            print(f"[brain] Ollama failed: {exc}")
            LAST_BRAIN = ""
            reply = f"I can't reach either of my brains right now, {C}."

    if not reply and TURN_LOG:
        reply = TURN_LOG[-1][2]
    if _looks_like_code(reply):  # never read JSON / tool calls out loud
        print(f"[brain] not speaking code: {reply[:120]}")
        reply = TURN_LOG[-1][2] if TURN_LOG and not _looks_like_code(TURN_LOG[-1][2]) else ""
        if not reply or reply.startswith("Error while running"):
            reply = (gemini_quota.message(C) + ", and I couldn't manage that offline. Try again later."
                     if gemini_quota.blocked() else f"I couldn't manage that one, {C}.")
    reply = re.sub(r"\s*\[did:.*?\]\s*$", "", reply or "", flags=re.S).strip()
    if ULTRON_MODE:  # tool messages hard-code ", Sir": Ultron never says it
        reply = re.sub(r"\s*,?\s*\bSir\b(?=\s*[.?!,;:]|\s*$)", "", reply)
        reply = re.sub(r"\b(?:Yes|No|Right away|Certainly|Very well|Of course),?\s+Sir\b", lambda m: m.group(0).split()[0].rstrip(","), reply)
        reply = re.sub(r"\bSir,\s*", "", reply)
    # Never claim a message went out when it didn't (the model said "dispatched" after a declined send)
    sends = [(n, r) for n, _, r in TURN_LOG if n in toolbox.SENDS]
    if sends and not any(r.startswith("Sent") for _, r in sends) and \
            re.search(r"\b(sent|dispatched|delivered|sending|done|on its way|fired off)\b", reply, re.I):
        why = "you didn't give me a clear yes" if any("said no" in r for _, r in sends) else sends[-1][1].rstrip(".")
        reply = f"I didn't send it, {C}: {why}. Say 'send it' and it goes."
    # Same for chat replies: if reply_in_chat sent nothing, say its own reason instead of "I've replied"
    chats = [r for n, _, r in TURN_LOG if n == "reply_in_chat"]
    if chats and not any(r.startswith("Sent") for n, _, r in TURN_LOG if n in ("reply_in_chat", *toolbox.SENDS)):
        reply = chats[-1] if not chats[-1].startswith("Error while running") else \
            f"Something went wrong reading the chat, {C}, so I can't confirm anything was sent."

    # Files: the same (26 Dec 2026: "so I've sent it there" after "I can only send files on WhatsApp")
    files = [r for n, _, r in TURN_LOG if n in ("send_this", "send_whatsapp_file")]
    if files and not any(str(r).startswith("Sent") for n, _, r in TURN_LOG if n in ("send_this", "send_whatsapp_file", *toolbox.SENDS)) and not str(files[-1]).startswith("Error while running"):
        reply = str(files[-1])

    # A file tool stopped by his own setting: say that, not "Windows security prevents me"
    refused = [str(r) for _, _, r in TURN_LOG if str(r).startswith(file_tools.REFUSED)]
    if refused and str(TURN_LOG[-1][2]) == refused[-1]:
        reply = refused[-1]

    STREAMED = bool(_STREAM["spoken"]) and not TURN_LOG and LAST_BRAIN == "gemini"
    readout = vision.pop_readout()
    if reply:
        _remember(user_text, reply)
        memory.learn_in_background(user_text, reply + (f" [read aloud {len(readout.split())} words]" if readout else ""))
    return reply, readout
