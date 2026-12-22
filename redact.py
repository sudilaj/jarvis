"""Hides secrets in text before it leaves this PC for a cloud AI (idea taken from OpenUltron's secret redaction).

clean(text) blanks out API keys, tokens, passwords written next to a label, card numbers (Luhn-checked) and
one-time codes. It is applied to tool results, the on-screen agent's window text and background AI prompts.
Images (screenshots sent to Gemini vision) can't be filtered this way.
"""
import re

_PLACEHOLDER = "[hidden]"

# Well-known secret shapes
_KEY_SHAPES = re.compile(
    r"AIza[0-9A-Za-z_\-]{30,}"                      # Google API key
    r"|sk-[A-Za-z0-9_\-]{20,}"                      # OpenAI-style
    r"|gsk_[A-Za-z0-9]{20,}"                        # Groq
    r"|nvapi-[A-Za-z0-9_\-]{20,}"                   # NVIDIA
    r"|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"               # Slack
    r"|AKIA[0-9A-Z]{16}"                            # AWS
    r"|\b\d{8,10}:[A-Za-z0-9_\-]{35}\b"             # Telegram bot token
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"  # JWT
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_BEARER = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/\-]{20,}=*")
# "password: hunter2", "api key = abc..."
_LABELLED = re.compile(r"(?i)\b(pass(?:word|wd)?|pwd|secret|(?:access|auth|api|refresh)[ _-]?(?:token|key)|token)"
                       r"(\s*(?:is|=|:)\s*)(?!\[hidden\])([^\s,;\"']{4,})")
# "your verification code is 482913", "482913 is your code"
_OTP_AFTER = re.compile(r"(?i)\b((?:verification|security|login|sign[- ]?in|one[- ]time|auth(?:entication)?|confirmation)?\s*"
                        r"(?:code|otp|passcode)\b[^\d\n]{0,25})(\d{4,8})\b")
_OTP_BEFORE = re.compile(r"(?i)\b(\d{4,8})(\s+is\s+your\s+[\w ]{0,30}?(?:code|otp|passcode))")
_CARD = re.compile(r"(?<![\d.])\d(?:[ -]?\d){12,18}(?![\d.])")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return _PLACEHOLDER if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)


def clean(text) -> str:
    """The text with secrets replaced by [hidden]. Safe on any input; never raises."""
    if not text:
        return text if isinstance(text, str) else ""
    try:
        try:
            import config
            enabled = getattr(config, "REDACT_SECRETS", True)
        except Exception:
            enabled = True  # can't read the setting: stay safe and redact
        if not enabled:
            return str(text)
        s = str(text)
        s = _KEY_SHAPES.sub(_PLACEHOLDER, s)
        s = _BEARER.sub(lambda m: m.group(1) + _PLACEHOLDER, s)
        s = _LABELLED.sub(lambda m: m.group(1) + m.group(2) + _PLACEHOLDER, s)
        s = _OTP_AFTER.sub(lambda m: m.group(1) + _PLACEHOLDER, s)
        s = _OTP_BEFORE.sub(lambda m: _PLACEHOLDER + m.group(2), s)
        s = _CARD.sub(_card, s)
        return s
    except Exception:
        return str(text)


if __name__ == "__main__":
    samples = [
        "my key AIzaSyA1234567890abcdefghijklmnopqrstuv ok",
        "password: hunter22 and token=abcd1234",
        "Your verification code is 482913. Do not share.",
        "482913 is your Discord code",
        "card 4111 1111 1111 1111 exp 12/29",
        "order 20261216123456 shipped",
        "Bearer abcdefghijklmnopqrstuvwxyz123456",
        "Open Discord and say hi to Friend3 at 7:30",
    ]
    for t in samples:
        print(clean(t))
