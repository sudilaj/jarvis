"""Dynamic Island state bridge: atomic JSON writes to %LOCALAPPDATA%\\Jarvis\\state.json."""
import json
import os
import threading
import time

import config
import winutils
from config import STATE_FILE

VALID_STATUSES = ("idle", "listening", "thinking", "speaking")
_lock = threading.Lock()


def set_state(status: str, text: str = "") -> None:
    if status not in VALID_STATUSES:
        status = "idle"
    persona = "ultron" if (getattr(config, "PERSONALITY", "") or "").lower() == "ultron" else "jarvis"
    text = (text or "")[:240]
    payload = {"status": status, "text": text, "persona": persona}  # the pill colours itself by persona
    try:
        if status != "idle" and winutils.hud_showing():  # the HUD shows it already: keep the pill closed
            payload.update(status="idle", text="", hud_status=status, hud_text=text)
    except Exception as exc:
        print(f"[island] couldn't check for the HUD: {exc}")
    tmp = str(STATE_FILE) + ".tmp"
    with _lock:
        for attempt in range(5):
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                os.replace(tmp, STATE_FILE)
                return
            except PermissionError:
                # The island may briefly hold the file open while reading it.
                time.sleep(0.02 * (attempt + 1))
            except Exception as exc:
                print(f"[island] state write failed: {exc}")
                return
