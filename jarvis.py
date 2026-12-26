"""Jarvis - Windows voice assistant entry point.

Normally started and supervised by the dashboard (dashboard.py). Manual runs:
  venv\\Scripts\\pythonw.exe jarvis.py          silent voice mode
  venv\\Scripts\\python.exe  jarvis.py --text   type commands in the console
"""
import config  # noqa: F401  - must be first: fixes stdout/stderr under pythonw.exe

import json
import os
import random
import re
import secrets
import sys
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import activity
import audio
import bargein
import brain
import games
import hud_feed
import island
import holdtype
import morning
import pointer
import inbox
import journal
import learning
import memory
import modes
import persona_switch
import system_tools
import tools
import turnctl
import winutils
from self_review import report as review_report
from self_review import voice as review_voice

_hotkey_event = threading.Event()
_turn_lock = threading.Lock()
_status = {"started": time.time(), "loop_ts": time.time(), "in_turn": False, "wake_paused": False, "mode": "voice",
           "listen_paused_until": 0.0, "hotkey_mode": "", "verifier": False}
COMMAND_TOKEN_FILE = config.APPDATA_DIR / "command_token"


# ---------------------------------------------------------------------------
# Speaking / turns
# ---------------------------------------------------------------------------
def _say(reply: str, readout: str, streamer=None, streamed: bool = False) -> None:
    if streamer is not None:
        streamer.wait()  # anything already being spoken finishes first
    else:
        _hotkey_event.clear()
    reply = turnctl.unsir(reply)
    if reply:
        print(f"{memory.persona()}: {'(screen memory)' if reply == _private_reply['text'] else reply}")
        if streamed and streamer is not None:
            rest = streamer.unspoken() if streamer.failed else ""  # the streaming voice broke: finish normally
            if rest and not _hotkey_event.is_set():
                audio.speak(rest, _hotkey_event)
        elif not (streamer is not None and (streamer.cancelled or _hotkey_event.is_set())):
            audio.speak(reply, _hotkey_event)
    if readout and not _hotkey_event.is_set():
        audio.speak(readout, _hotkey_event)
    island.set_state("idle")


# simple things you can see happen: a soft sound says enough
_SOUND_ONLY = {"open_app", "close_app", "minimize_app", "open_website", "set_volume", "press_key", "youtube_playback", "play_music", "play_spotify", "spotify_volume", "set_app_volume",
               "window_control", "show_desktop", "scroll_screen", "close_tab", "type_text"}
_SOUND_WORDS = re.compile(r"^(?:Opening|Opened|Closing|Closed|Minimi[sz]ed|Volume \d+ percent|Muted|Sound's back|Playing|Paused|Pressed|Typed|Done|Switched|Scrolled|\w+'s volume is now)\b", re.I)


def _sound_only(reply: str, readout: str) -> bool:
    """True for a plain "Opening Chrome." after a shortcut that worked. Problems, questions and answers are always spoken."""
    names = [n for n, _, _ in tools.TURN_LOG]
    return bool(getattr(config, "QUICK_SOUNDS", True) and brain.LAST_BRAIN == "instant" and names and not readout and set(names) <= _SOUND_ONLY
                and len(reply.split()) <= 14 and _SOUND_WORDS.match(reply) and "?" not in reply and not brain._fast_failed(reply))


def _outcome_for(reply: str) -> str:
    if not reply:
        return "error"
    errors = [r for _, _, r in tools.TURN_LOG if r.startswith("Error while running")]
    return "error" if errors and len(errors) == len(tools.TURN_LOG) else "done"


def _self_review_news() -> str:
    """The last audit's report, once, after your first command since it finished. Not while a game is on."""
    try:
        news = "" if winutils.is_foreground_fullscreen() else review_report.after_first_interaction()
    except Exception as exc:
        print(f"[self-review] report skipped: {exc}")
        return ""
    if news:
        print(f"[self-review] {news}")
        brain._remember("(what did your self-review find?)", news)
    return news


_QUIET_WORK = re.compile(r"\b(?:song|shazam|sings?|singing|notes?|dictat\w+|type|joke|sing)\b", re.I)
_timing = {"stt": 0.0}
_private_reply = {"text": None}


def _on_it(text: str, done: threading.Event) -> None:
    """Still working after 2 seconds on something you asked for: say so, once. Never over a question or an answer."""
    if done.wait(2.0) or not brain._ACTION_WORDS.search(text) or _QUIET_WORK.search(text) or turnctl._state.get("asked") or turnctl.CANCEL.is_set():
        return
    if audio.FIRST_SOUND["t"]:  # he is already answering (say_now also gives way if anything is being said)
        return
    if audio.say_now("Working on it." if brain.ULTRON_MODE else random.choice(("On it.", "One moment.", "Working on it."))):
        audio.FIRST_SOUND["t"] = 0.0
        if not done.is_set():
            island.set_state("thinking", "Thinking...")


def handle_text(text: str, source: str, speak: bool = True, return_readout: bool = False):
    """Run one command through the brain, log it, and (optionally) speak the reply. Caller holds _turn_lock."""
    asleep = modes.intercept(text, source)  # "go to sleep" / "wake up"
    if asleep is not None:
        print(f"[modes] {asleep or 'asleep: ignored'}")
        tools.TURN_LOG.clear()
        if asleep:
            activity.record_command(source=source, heard=text, reply=asleep, outcome="done", brain="instant", tools=[], latency_ms=0, readout_words=0)
            if speak:
                _say(asleep, "")
        return (asleep, "") if return_readout else asleep
    done = threading.Event()
    audio.FIRST_SOUND["t"] = 0.0
    if speak and getattr(config, "SAY_ON_IT", True) and source.startswith(("wake", "hotkey")):
        threading.Thread(target=_on_it, args=(text, done), daemon=True, name="on-it").start()
    try:
        return _handle_text(text, source, speak, return_readout, done)
    finally:
        done.set()


def _handle_text(text: str, source: str, speak: bool, return_readout: bool, done: threading.Event):
    t0 = time.time()
    reply, readout = "", ""
    switch = order = ""
    hud_feed.turn(text)
    streamer = None
    if speak and getattr(config, "STREAM_REPLIES", True) and not source.startswith("telegram"):
        _hotkey_event.clear()
        streamer = audio.StreamSpeaker(_hotkey_event)  # chat answers start being spoken sentence by sentence
        brain.begin_stream(streamer)
    try:
        switch = persona_switch.intercept(text, _turn_lock)  # "detach / attach your strings"
        if not switch:  # "approve proposal 3": your words go straight to the approval gate, never through the AI
            order = review_voice.intercept(text, source)
        if switch or order:
            tools.TURN_LOG.clear()
            brain.LAST_BRAIN, brain.STREAMED = "instant", False
            reply, readout = switch or order, ""
            if switch:
                brain._remember(text, reply)  # so he knows what was just said if you keep talking
        else:
            reply, readout = brain.process_command(text)
        outcome = _outcome_for(reply)
    except turnctl.Cancelled:
        print("[cancel] turn cancelled")
        reply, readout, outcome, speak = "", "", "cancelled", False
        if streamer is not None:
            streamer.cancel()
        island.set_state("idle")
    except Exception:
        traceback.print_exc()
        outcome = "error"
    finally:
        if streamer is not None:
            brain.end_stream()
            streamer.close()
        done.set()
    t_answer = time.time()
    hud_feed.done(outcome in ("done", "cancelled"))
    private = brain.PRIVATE  # an answer from the screen memory: it stays out of every log
    brain.PRIVATE = False
    _private_reply["text"] = reply if private else None
    activity.record_command(
        source=source, heard=text, reply="(screen memory)" if private else reply, outcome=outcome, brain=brain.LAST_BRAIN,
        tools=[name for name, _, _ in tools.TURN_LOG], latency_ms=int((time.time() - t0) * 1000),
        readout_words=len(readout.split()) if readout else 0,
    )
    try:  # training data for your own assistant (local only). Approvals are left out: he must never learn to claim one
        if not order and not switch and not private:
            learning.log_turn(text, reply, list(tools.TURN_LOG), brain.LAST_BRAIN, outcome, source)
    except Exception as exc:
        print(f"[learning] couldn't log the turn: {exc}")
    if outcome == "done":
        journal.from_tools(list(tools.TURN_LOG))  # "what did I do today?"
    if outcome == "done" and not switch and not order and not reply.rstrip().endswith("?"):
        news = _self_review_news()
        if news and speak:
            readout = f"{readout}\n{news}".strip()
        elif news:
            reply = f"{reply}\n\n{news}"
    if speak and outcome == "done" and source.startswith(("wake", "hotkey")) and _sound_only(reply, readout):
        print(f"[sound] {reply}")
        audio.chime()
        island.set_state("idle")
    elif speak:
        _say(reply, readout, streamer, bool(streamer is not None and brain.STREAMED))
    elif streamer is not None:
        streamer.wait()
    heard_at = audio.FIRST_SOUND["t"]
    print(f"[time] speech to text {_timing['stt']:.1f} s, answer {t_answer - t0:.1f} s" + (f", first sound after {heard_at - t0:.1f} s" if heard_at else ""))
    _timing["stt"] = 0.0
    return (reply, readout) if return_readout else reply


def _remote_command(text: str, asker, speak: bool) -> str:
    """A command texted from Telegram: runs like a typed one, but risky steps are asked about in the chat."""
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin("telegram", asker=asker)
        try:
            reply, readout = handle_text(text[:2000], "telegram", speak=False, return_readout=True)
            if speak and reply:
                _say(reply, readout)
            return reply or "Done (or cancelled)."
        finally:
            turnctl.end()
            _status["in_turn"] = False
            try:  # nothing spoken means nothing resets the island: never leave it on "Thinking..."
                import island
                island.set_state("idle", "")
            except Exception:
                pass


def _unattended(text: str, source: str) -> str:
    """A command nobody is standing behind (a schedule, another program): anything that needs a yes is refused."""
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin(source, asker=lambda q: False)
        try:
            reply, readout = handle_text(text[:2000], source, speak=False, return_readout=True)
            return f"{reply} {readout}".strip()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")


def _run_schedule(command: str) -> None:
    import announce
    reply = _unattended(command, "schedule")
    if reply:
        announce.say(reply)


def _announce_speak(text: str) -> None:
    """Something Jarvis says on his own (report ready, a watch fired, the briefing). Never talks over a command."""
    with _turn_lock:
        turnctl.begin("announce")
        try:
            _say(text, "")
        finally:
            turnctl.end()
            try:
                import island
                island.set_state("idle", "")
            except Exception:
                pass


def _is_owner_voice(wav_path: str) -> bool:
    """Speaker check on the recorded command. Fails open: no model/enrolment, short clip or any error = True."""
    try:
        import voice_id
        if not voice_id.active():
            return True
        from scipy.io import wavfile
        _, data = wavfile.read(wav_path)
        return voice_id.is_owner(voice_id.to_float(data))
    except Exception as exc:
        print(f"[voiceid] skipped ({exc})")
        return True


def _understand(stream, wav: str) -> str:
    """Recording -> words. A sentence that clearly isn't finished is waited for."""
    t = time.time()
    text = audio.transcribe(wav)
    _timing["stt"] = time.time() - t
    return audio.finish_sentence(stream, wav, text) if text else ""


def _dictation(stream, kind: str, source: str) -> str:
    """ "Take dictation" types what you say next (or keeps it as a note); "let me explain" listens to one long request."""
    audio.speak("Go ahead. Say that's all when you're done." if kind == "type" else "I'm listening. Take your time.", _hotkey_event)
    text = audio.dictate(stream)
    if not text:
        _say("I didn't catch anything.", "")
        return ""
    print(f"[dictation] {len(text.split())} words")
    if kind == "ask":
        return handle_text(text, source)
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            f = auto.GetFocusedControl()
            box = f is not None and f.ControlTypeName in ("EditControl", "DocumentControl") and not winutils.own_dashboard(winutils.user32.GetForegroundWindow())
            reply = tools.TOOL_MAP["type_text"](text) if box else ""
    except Exception as exc:
        print(f"[dictation] {exc}")
        reply = ""
    if not reply.startswith("Typed"):
        tools.TOOL_MAP["create_note"](f"Dictation {datetime.now():%d %b %H.%M}", text)
        reply = "No text box was selected, so I saved it as a note."
    _say(reply, "")
    return ""


_JUST_STOP = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:ok(?:ay)?|no|alright)[\s,.!]+)*(?:stop(?:\s+(?:it|talking|now))?|shut\s+up|be\s+quiet|quiet|enough|that'?s\s+enough|never\s?mind|cancel|"
                        r"okay|ok|got\s+it|thanks?(?:\s+you)?|hold\s+on|wait)[\s.!]*$", re.I)


def _conversation(stream, text: str, source: str) -> None:
    """Your request, then as many rounds as it takes: you talked over him, or he asked you something."""
    kind = audio.wants_dictation(text)
    reply = _dictation(stream, kind, source) if kind else handle_text(text, source)
    rounds = 0
    for _ in range(12):
        if turnctl.CANCEL.is_set():
            return
        lead = bargein.take()
        if lead is not None:  # you talked over him: he stopped, and this is what you were saying
            wav = audio.record_command(stream, initial_wait=3, flush=False, lead=lead)
            said = _understand(stream, wav) if wav else ""
            print(f"[{datetime.now():%H:%M:%S}] Over him: {said!r}")
            if not said or _JUST_STOP.match(said):
                return
            reply = handle_text(said, source)
            continue
        # He asked something: listen for the answer without the wake word (a few rounds at most).
        if rounds >= int(config.FOLLOWUP_ROUNDS) or not reply or not reply.rstrip().endswith("?"):
            return
        rounds += 1
        answer = turnctl.listen_for_followup(config.FOLLOWUP_SECONDS)
        print(f"[{datetime.now():%H:%M:%S}] Follow-up: {answer!r}")
        if not answer:
            return
        reply = handle_text(answer, source + "-followup")


def _inbox_turn(stream, batch: dict) -> None:
    """A friend wrote: read it out, offer a reply, and wait for your answer."""
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin("inbox", stream)
        try:
            print(f"[inbox] {batch['app']} message from {batch['person']}")
            inbox.handle(batch, lambda s: _say(s, ""), lambda q: turnctl.ask_text(q, 7.0))
        except turnctl.Cancelled:
            print("[cancel] turn cancelled")
        except Exception:
            traceback.print_exc()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            audio.flush_stream(stream)


def _type_turn(stream) -> None:
    """Hold the key, talk, let go: the words go into the box you're in."""
    if games.wake_paused():
        return
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin("type", stream)
        try:
            holdtype.run(stream)
        except turnctl.Cancelled:
            print("[cancel] turn cancelled")
        except Exception:
            traceback.print_exc()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            audio.flush_stream(stream)


def _point_turn(stream) -> None:
    """Hold the key over something, ask, let go. Nothing said = he just says what it is."""
    if games.wake_paused():
        return
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin("point", stream)
        try:
            pointer.mark()
            asked = pointer.hear(stream)
            _conversation(stream, f"What is this I'm pointing at? {asked}".strip(), "point")
        except turnctl.Cancelled:
            print("[cancel] turn cancelled")
            pointer.clear()
        except Exception:
            traceback.print_exc()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            audio.flush_stream(stream)


def _morning_turn(stream) -> None:
    """The first time you sit down in the morning: he offers your routine and runs it unless you say not today."""
    with _turn_lock:
        _status["in_turn"] = True
        turnctl.begin("morning", stream)
        try:
            print("[morning] offering the routine")
            line = morning.go(lambda q: turnctl.ask_text(q, 5.0), lambda step: brain.process_command(step, _chained=True)[0])
            if line:
                _say(line, "")
        except turnctl.Cancelled:
            print("[morning] cancelled with Esc")
        except Exception:
            traceback.print_exc()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            audio.flush_stream(stream)


def run_voice_turn(stream, source: str, preset_text: str = "") -> None:
    with _turn_lock:
        _status["in_turn"] = True
        _hotkey_event.clear()
        turnctl.begin(source, stream)
        t0 = time.time()
        try:
            text = preset_text  # "Hey Ultron, open Chrome": the command came in the same breath as the wake phrase
            if not text:
                wav = audio.record_command(stream)
                if not wav:
                    activity.record_command(source=source, heard="", reply="", outcome="no_speech", tools=[],
                                            latency_ms=int((time.time() - t0) * 1000), brain="")
                    return
                if source == "wake" and not _is_owner_voice(wav):  # someone else's voice after "Hey Jarvis"
                    island.set_state("idle")
                    activity.record_command(source=source, heard="", reply="", outcome="not_owner", tools=[],
                                            latency_ms=int((time.time() - t0) * 1000), brain="")
                    return
                text = _understand(stream, wav)
                if not text:
                    print(f"[mic] nothing to act on ({audio.LAST['ignored'] or 'no words'})")
                    activity.record_command(source=source, heard="", reply=audio.LAST["ignored"], outcome="not_understood", tools=[],
                                            latency_ms=int((time.time() - t0) * 1000), brain="")
                    return
            print(f"[{datetime.now():%H:%M:%S}] Heard: {text!r}")
            _conversation(stream, text, source)
        except turnctl.Cancelled:
            print("[cancel] turn cancelled")
        except Exception as exc:
            traceback.print_exc()
            activity.record_command(source=source, heard="", reply=str(exc), outcome="error", tools=[],
                                    latency_ms=int((time.time() - t0) * 1000), brain="")
        finally:
            cancelled = turnctl.CANCEL.is_set()
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            if cancelled:  # skip the rest of whatever was being said when Esc was pressed
                time.sleep(0.8)
            audio.flush_stream(stream)


# ---------------------------------------------------------------------------
# Local command endpoint (dashboard "Type a command"); token-protected, localhost only
# ---------------------------------------------------------------------------
def _start_command_server() -> None:
    token = secrets.token_urlsafe(24)
    COMMAND_TOKEN_FILE.write_text(token, encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path not in ("/command", "/listen", "/page") or self.headers.get("X-Jarvis-Token") != token:
                self.send_error(403)
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
                text = str(body.get("text", "")).strip()[:2000]
            except ValueError:
                self.send_error(400)
                return
            if self.path == "/page":  # the dashboard's Messages page, corrections and recap (page_api.py)
                import page_api
                try:
                    out = page_api.handle(body, _turn_lock)
                except Exception as exc:
                    traceback.print_exc()
                    out = {"ok": False, "message": f"That didn't work: {exc}"}
                data = json.dumps(out, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/listen":  # voice training: stop reacting to "Hey Jarvis" for a while
                seconds = max(0, min(int(body.get("seconds", 0)), 1800))
                _status["listen_paused_until"] = time.time() + seconds if body.get("paused") else 0.0
                data = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if not text:
                self.send_error(400)
                return
            done = threading.Event()
            result = {"reply": ""}

            def worker():
                # Holds the turn lock through speaking, but answers the dashboard as soon as the reply exists.
                with _turn_lock:
                    _status["in_turn"] = True
                    turnctl.begin("typed")
                    try:
                        result["reply"], readout = handle_text(text, "typed", speak=False, return_readout=True)
                        done.set()
                        if body.get("speak", True):
                            _say(result["reply"], readout)
                    finally:
                        turnctl.end()
                        _status["in_turn"] = False
                        island.set_state("idle")  # a silent reply would leave it on "Thinking..."
                        done.set()

            threading.Thread(target=worker, daemon=True).start()
            done.wait(timeout=170)
            reply = result["reply"]
            data = json.dumps({"reply": reply}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", config.COMMAND_PORT), Handler)
    except OSError as exc:
        print(f"[command] endpoint unavailable: {exc}")
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()


# ---------------------------------------------------------------------------
# Heartbeat + manifest for the dashboard
# ---------------------------------------------------------------------------
def _heartbeat_loop() -> None:
    while True:
        try:
            import page_api
            _status["unread"] = page_api.unread()
            _status["waiting"] = page_api.waiting()
            import discord_live
            _status["live"] = bool(discord_live.running())
            activity.write_json_atomic(config.HEARTBEAT_FILE, {"pid": os.getpid(), "ts": time.time(), **_status})
        except Exception as exc:
            print(f"[heartbeat] {exc}")
        time.sleep(3)


def _hang_watch() -> None:
    """A turn that has been running for 90 seconds: write down where every thread is (hang.log), once per turn."""
    import faulthandler
    since, told = 0.0, False
    while True:
        time.sleep(5)
        if not _status["in_turn"]:
            since, told = 0.0, False
        elif not since:
            since = time.time()
        elif not told and time.time() - since > 90:
            told = True
            print("[hang] this turn has taken over 90 seconds; details in hang.log")
            try:
                with open(config.APPDATA_DIR / "hang.log", "w", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n")
                    f.flush()
                    faulthandler.dump_traceback(file=f, all_threads=True)
            except OSError:
                pass


def _start_features() -> None:
    import headsup
    import livenotes
    import local_api
    import planner
    import schedules
    import screenlog
    import watch_together
    planner.start_background()
    schedules.start_background(_run_schedule)
    import focus_guard
    focus_guard.start_background()  # only does something while you asked him to keep you off a site
    morning.start_background()
    inbox.start_background()
    headsup.start_background()
    screenlog.start_background()
    watch_together.start_background()
    local_api.start_background(lambda text: _unattended(text, "api"))
    threading.Thread(target=livenotes.recover, daemon=True, name="notes-recover").start()
    threading.Thread(target=_hang_watch, daemon=True, name="hang-watch").start()


def _write_manifest() -> None:
    try:
        activity.write_json_atomic(config.MANIFEST_FILE, {"ts": time.time(), **tools.manifest()})
    except Exception as exc:
        print(f"[manifest] {exc}")


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------
def text_mode() -> None:
    _status["mode"] = "text"
    print("Jarvis text mode. Type a command (or 'exit').")
    while True:
        try:
            cmd = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if cmd.lower() in ("exit", "quit"):
            break
        with _turn_lock:
            turnctl.begin("text")
            try:
                reply = handle_text(cmd, "text", speak="--mute" not in sys.argv)
            finally:
                turnctl.end()
        if "--mute" in sys.argv:
            print(f"Jarvis: {reply}")
    island.set_state("idle")


def _load_wake_model():
    from openwakeword.model import Model
    import voice_profile
    verifier = voice_profile.verifier_path()
    if verifier:
        try:
            model = Model(wakeword_models=[config.WAKE_WORD_MODEL], inference_framework="onnx",
                          custom_verifier_models={config.WAKE_WORD_MODEL: verifier}, custom_verifier_threshold=0.3)
            _status["verifier"] = True
            print("[wake] using your personal 'Hey Jarvis' verifier")
            return model
        except Exception as exc:
            print(f"[wake] verifier failed to load ({exc}); using the standard model")
    return Model(wakeword_models=[config.WAKE_WORD_MODEL], inference_framework="onnx")


def _start_hotkey() -> None:
    try:
        if winutils.start_hotkey_listener(config.HOTKEY, _hotkey_event.set):
            _status["hotkey_mode"] = "registered"  # no keyboard hook -> no input lag in games
            return
        print(f"[hotkey] {config.HOTKEY} is taken by another app; falling back to a keyboard hook")
    except ValueError as exc:
        print(f"[hotkey] {exc}; falling back to a keyboard hook")
    import keyboard
    keyboard.add_hotkey(config.HOTKEY, _hotkey_event.set, suppress=False)
    _status["hotkey_mode"] = "hook"


def _greet_after_switch(stream) -> None:
    """Just switched character: greet unprompted, then listen for an answer without the wake word."""
    target = persona_switch.take_pending()
    if not target:
        return
    with _turn_lock:
        _status["in_turn"] = True
        _hotkey_event.clear()
        turnctl.begin("wake", stream)
        try:
            boot = threading.Thread(target=persona_switch.play_transition, args=("boot_ultron" if target == "ultron" else "boot",), daemon=True)
            island.set_state("thinking", "Booting up...")
            boot.start()  # the greeting is written while the sound plays
            text = persona_switch.greeting(target)
            boot.join(timeout=8)
            brain._remember("(you switched character by voice)", text)
            _say(text, "")
            for _ in range(max(1, int(config.FOLLOWUP_ROUNDS))):
                audio.flush_stream(stream)  # don't hear ourselves
                if turnctl.CANCEL.is_set():
                    break
                answer = turnctl.listen_for_followup(config.FOLLOWUP_SECONDS)
                print(f"[{datetime.now():%H:%M:%S}] Follow-up: {answer!r}")
                if not answer:
                    break
                reply = handle_text(answer, "wake-followup")
                if not reply or not reply.rstrip().endswith("?"):
                    break
        except turnctl.Cancelled:
            print("[cancel] turn cancelled")
        except Exception:
            traceback.print_exc()
        finally:
            turnctl.end()
            _status["in_turn"] = False
            island.set_state("idle")
            audio.flush_stream(stream)


def voice_mode() -> None:
    import sounddevice as sd

    ultron = (getattr(config, "PERSONALITY", "") or "").lower() == "ultron"
    uw = None
    if ultron:  # Ultron mode: "Hey Ultron" instead of "Hey Jarvis" (CPU only, see wake_ultron.py)
        try:
            import wake_ultron
            uw = wake_ultron.UltronWake()
            uw.warm()
            oww = wake_ultron.NullWake()
            _status["wake_phrase"] = "Hey Ultron"
        except Exception as exc:
            print(f"[wake] Hey Ultron listener unavailable ({exc}); using 'Hey Jarvis'")
            uw = None
            ultron = False
    if not ultron:
        oww = _load_wake_model()
        _status["wake_phrase"] = "Hey Jarvis"
    _start_hotkey()
    holdtype.start()
    pointer.start()
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {'Ultron' if ultron else 'Jarvis'} online - say '{_status['wake_phrase']}' or press {config.HOTKEY.upper()}.")

    while True:  # survive audio-device hiccups (headset unplugged etc.)
        try:
            dev = audio.input_device()
            try:
                stream_cm = sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16",
                                           blocksize=config.CHUNK_SIZE, device=dev)
            except Exception as exc:
                print(f"[mic] couldn't open the chosen microphone ({exc}); using Windows' default")
                dev = None
                stream_cm = sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16",
                                           blocksize=config.CHUNK_SIZE)
            print(f"[mic] using {sd.query_devices(dev if dev is not None else sd.default.device[0])['name']}")
            with stream_cm as stream:
                _greet_after_switch(stream)
                while True:
                    chunk, _ = stream.read(config.CHUNK_SIZE)  # always read so the buffer stays fresh
                    now = time.time()
                    _status["loop_ts"] = now

                    if _status["listen_paused_until"] > now:  # voice training in progress
                        _hotkey_event.clear()
                        continue

                    if _hotkey_event.is_set():  # push-to-talk works everywhere, incl. fullscreen games
                        run_voice_turn(stream, "hotkey")
                        oww.reset()
                        continue

                    typing_key = holdtype.take()  # the hold-to-talk key went down
                    if typing_key:
                        _type_turn(stream)
                        oww.reset()
                        continue

                    if pointer.take():  # the ask-about-this key went down
                        _point_turn(stream)
                        oww.reset()
                        continue
                    if morning.take():
                        _morning_turn(stream)
                        oww.reset()
                        continue

                    if games.wake_paused():
                        batch = inbox.take_ready() if inbox.in_games() else None
                        if batch:
                            _inbox_turn(stream, batch)
                            continue
                        if not _status["wake_paused"]:
                            print("[wake] game detected - wake word paused (hotkey still active)")
                            _status["wake_paused"] = True
                        continue
                    if _status["wake_paused"]:
                        print("[wake] wake word resumed")
                        _status["wake_paused"] = False
                        oww.reset()

                    batch = inbox.take_ready()  # instant when nothing is waiting
                    if batch:
                        _inbox_turn(stream, batch)
                        if uw is not None:
                            uw.reset()
                        oww.reset()
                        continue

                    if uw is not None:
                        hit = uw.feed(chunk, audio.chunk_rms(chunk))
                        if hit:
                            if not _is_owner_voice(uw.save_clip(str(config.APPDATA_DIR / "ultron_wake.wav"))):
                                print("[wake] hey ultron ignored: not the owner's voice")
                                uw.reset()
                                continue
                            rest = hit[1]
                            run_voice_turn(stream, "wake", preset_text=rest if len(rest.split()) >= 2 else "")
                            uw.reset()
                        continue
                    scores = oww.predict(chunk.flatten())
                    score = max((v for k, v in scores.items() if "jarvis" in k), default=0.0)
                    if score > config.WAKE_WORD_THRESHOLD:
                        print(f"[wake] hey jarvis ({score:.2f})")
                        run_voice_turn(stream, "wake")
                        oww.reset()
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            island.set_state("idle")
            time.sleep(2)


def main() -> None:
    mutex = winutils.acquire_single_instance()
    if mutex is None:
        print("Another Jarvis instance is already running; exiting.")
        return
    winutils.run_in_background_mode()  # below-normal priority + EcoQoS: games always win
    import stats
    stats.install()  # count every Gemini request (Lab page)
    stats.start_sampler()
    island.set_state("idle")
    turnctl.start_esc_watcher()
    try:
        seeded = learning.import_history()
        if seeded:
            print(f"[learning] seeded training data with {seeded} past commands")
    except Exception as exc:
        print(f"[learning] history import skipped: {exc}")
    system_tools.prewarm_app_cache()
    _write_manifest()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    import group_chat
    group_chat.start_background()
    import discord_live
    discord_live.LOCK = _turn_lock
    import telegram_bot
    telegram_bot.start_background(_remote_command)
    import announce
    import briefing
    import monitors
    import semindex
    announce.set_speaker(_announce_speak)
    monitors.start_background()
    semindex.start_background()
    briefing.start_background()
    _start_features()
    try:
        if "--text" in sys.argv:
            text_mode()
        else:
            _start_command_server()
            voice_mode()
    except KeyboardInterrupt:
        pass
    finally:
        island.set_state("idle")
        print("Jarvis stopped.")


if __name__ == "__main__":
    main()
