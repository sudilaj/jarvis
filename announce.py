"""Things Jarvis tells you on his own (a research report is ready, a watch was triggered, the morning briefing).

- Sent to Telegram straight away if it's linked.
- Spoken at the PC when nothing else is happening: never during a voice turn, and held back while a fullscreen
  game is in front (spoken once you're out of it, or dropped after 3 hours).
- jarvis.main registers the speaker (it takes the turn lock, so it can't talk over a command).
"""
import threading
import time
from collections import deque

_queue: deque = deque(maxlen=20)
_speaker = None
_cv = threading.Condition()
HOLD_SECONDS = 3 * 3600
RECENT: deque = deque(maxlen=30)  # for the dashboard


def set_speaker(fn) -> None:
    global _speaker
    _speaker = fn
    threading.Thread(target=_loop, daemon=True, name="announce").start()


def say(text: str, phone: bool = True, speak: bool = True, urgent: bool = False) -> None:
    """urgent: something the user asked to be told at this moment (timers, alarms, reminders). It isn't held back."""
    text = (text or "").strip()
    if not text:
        return
    RECENT.append({"t": time.time(), "text": text})
    print(f"[announce] {text[:160]}")
    if phone:
        try:
            import telegram_bot
            telegram_bot.notify(text)
        except Exception as exc:
            print(f"[announce] telegram skipped: {exc}")
    if speak and _speaker:
        with _cv:
            _queue.append((time.time(), text, urgent))
            _cv.notify()


def _loop() -> None:
    import modes
    import turnctl
    while True:
        with _cv:
            while not _queue:
                _cv.wait()
            item = next((q for q in _queue if q[2]), _queue[0])
        t, text, urgent = item
        if time.time() - t > HOLD_SECONDS:
            _queue.remove(item)
            continue
        if turnctl.busy() or (not urgent and modes.quiet()):  # game, call, focus mode, asleep, taking notes
            with _cv:
                _cv.wait(0.5 if urgent else 10)  # a new urgent one wakes it at once
            continue
        _queue.remove(item)
        try:
            _speaker(text)
        except Exception as exc:
            print(f"[announce] couldn't speak: {exc}")
