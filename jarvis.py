"""Jarvis - Windows voice assistant entry point.

Normally started and supervised by the dashboard (dashboard.py). Manual runs:
  venv\\Scripts\\pythonw.exe jarvis.py          silent voice mode
  venv\\Scripts\\python.exe  jarvis.py --text   type commands in the console
"""
import config  # noqa: F401  - must be first: fixes stdout/stderr under pythonw.exe

import json
import os
import secrets
import sys
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import activity
import audio
import brain
import island
import learning
import memory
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
        print(f"{memory.persona()}: {reply}")
        if streamed and streamer is not None:
            rest = streamer.unspoken() if streamer.failed else ""  # the streaming voice broke: finish normally
            if rest and not _hotkey_event.is_set():
                audio.speak(rest, _hotkey_event)
        elif not (streamer is not None and (streamer.cancelled or _hotkey_event.is_set())):
            audio.speak(reply, _hotkey_event)
    if readout and not _hotkey_event.is_set():
        audio.speak(readout, _hotkey_event)
    island.set_state("idle")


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


def handle_text(text: str, source: str, speak: bool = True, return_readout: bool = False):
    """Run one command through the brain, log it, and (optionally) speak the reply. Caller holds _turn_lock."""
    t0 = time.time()
    reply, readout = "", ""
    switch = order = ""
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
    activity.record_command(
        source=source, heard=text, reply=reply, outcome=outcome, brain=brain.LAST_BRAIN,
        tools=[name for name, _, _ in tools.TURN_LOG], latency_ms=int((time.time() - t0) * 1000),
        readout_words=len(readout.split()) if readout else 0,
    )
    try:  # training data for your own assistant (local only). Approvals are left out: he must never learn to claim one
        if not order and not switch:
            learning.log_turn(text, reply, list(tools.TURN_LOG), brain.LAST_BRAIN, outcome, source)
    except Exception as exc:
        print(f"[learning] couldn't log the turn: {exc}")
    if outcome == "done" and not switch and not order and not reply.rstrip().endswith("?"):
        news = _self_review_news()
        if news and speak:
            readout = f"{readout}\n{news}".strip()
        elif news:
            reply = f"{reply}\n\n{news}"
    if speak:
        _say(reply, readout, streamer, bool(streamer is not None and brain.STREAMED))
    elif streamer is not None:
        streamer.wait()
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


def run_voice_turn(stream, source: str, preset_text: str = "") -> None:
    with _turn_lock:
        _status["in_turn"] = True
        _hotkey_event.clear()
        turnctl.begin(source, stream)
        t0 = time.time()
        try:
            if preset_text:  # "Hey Ultron, open Chrome": the command came in the same breath as the wake phrase
                print(f"[{datetime.now():%H:%M:%S}] Heard: {preset_text!r}")
                reply = handle_text(preset_text, source)
                for _ in range(int(config.FOLLOWUP_ROUNDS)):
                    if turnctl.CANCEL.is_set() or not reply or not reply.rstrip().endswith("?"):
                        break
                    answer = turnctl.listen_for_followup(config.FOLLOWUP_SECONDS)
                    print(f"[{datetime.now():%H:%M:%S}] Follow-up: {answer!r}")
                    if not answer:
                        break
                    reply = handle_text(answer, source + "-followup")
                return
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
            text = audio.transcribe(wav)
            print(f"[{datetime.now():%H:%M:%S}] Heard: {text!r}")
            if not text:
                activity.record_command(source=source, heard="", reply="", outcome="not_understood", tools=[],
                                        latency_ms=int((time.time() - t0) * 1000), brain="")
                return
            reply = handle_text(text, source)
            # Jarvis asked something: listen for the answer without the wake word (a few rounds at most).
            for _ in range(int(config.FOLLOWUP_ROUNDS)):
                if turnctl.CANCEL.is_set() or not reply or not reply.rstrip().endswith("?"):
                    break
                answer = turnctl.listen_for_followup(config.FOLLOWUP_SECONDS)
                print(f"[{datetime.now():%H:%M:%S}] Follow-up: {answer!r}")
                if not answer:
                    break
                reply = handle_text(answer, source + "-followup")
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
            if self.path not in ("/command", "/listen") or self.headers.get("X-Jarvis-Token") != token:
                self.send_error(403)
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
                text = str(body.get("text", "")).strip()[:2000]
            except ValueError:
                self.send_error(400)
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
            activity.write_json_atomic(config.HEARTBEAT_FILE, {"pid": os.getpid(), "ts": time.time(), **_status})
        except Exception as exc:
            print(f"[heartbeat] {exc}")
        time.sleep(3)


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

                    if winutils.is_foreground_fullscreen():
                        if not _status["wake_paused"]:
                            print("[wake] fullscreen app detected - wake word paused (hotkey still active)")
                            _status["wake_paused"] = True
                        continue
                    if _status["wake_paused"]:
                        print("[wake] wake word resumed")
                        _status["wake_paused"] = False
                        oww.reset()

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
