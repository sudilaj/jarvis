"""Unified diffs: make one, read one, apply one exactly. Pure text functions, nothing here touches a file.

The applier is strict on purpose: every context and removed line must match, and a hunk that moved is only accepted
when there is exactly one place it can go. Anything else raises PatchError instead of guessing.
"""
import difflib
import re

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_NO_EOL = "\\ No newline at end of file"


class PatchError(ValueError):
    pass


def _lines(text: str) -> list[str]:
    """Split on \\n only (str.splitlines also splits on form feeds and other odd characters)."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def make_diff(old: str, new: str, rel: str) -> str:
    out = []
    for line in difflib.unified_diff(_lines(old), _lines(new),
                                     f"a/{rel}", f"b/{rel}", n=3):
        out.append(line if line.endswith("\n") else f"{line}\n{_NO_EOL}\n")
    return "".join(out)


def targets(diff: str) -> list[str]:
    """Every file named in the headers (a/ and b/ prefixes removed)."""
    names, lines = [], diff.split("\n")
    for i, line in enumerate(lines):
        # a header is a ---/+++ pair right before a hunk; a removed line starting with "-- " is not one
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            for h in (line, lines[i + 1]):
                name = re.sub(r"^[ab]/", "", h[4:].split("\t")[0].strip())
                if name not in names:
                    names.append(name)
    return names


def changed_lines(diff: str) -> tuple[list[str], list[str]]:
    """(added, removed) lines without their +/- marks."""
    added, removed = [], []
    for _, _, body in _hunks(diff):
        for tag, text in body:
            (added if tag == "+" else removed if tag == "-" else []).append(text.rstrip("\n"))
    return added, removed


def _hunks(diff: str) -> list[tuple[int, int, list[tuple[str, str]]]]:
    lines = diff.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) < 3 or not lines[0].startswith("--- ") or not lines[1].startswith("+++ "):
        raise PatchError("that isn't a unified diff for one file")
    hunks, i = [], 2
    while i < len(lines):
        m = _HUNK.match(lines[i])
        if not m:
            raise PatchError(f"unexpected line in the diff: {lines[i][:60]!r}")
        a_start, a_len = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        b_len = int(m.group(4) if m.group(4) is not None else 1)
        i += 1
        body, a, b = [], 0, 0
        while a < a_len or b < b_len:
            if i >= len(lines):
                raise PatchError("the diff is cut off")
            tag, text = lines[i][:1] or " ", lines[i][1:]
            if tag not in " +-":
                raise PatchError(f"unexpected line in the diff: {lines[i][:60]!r}")
            a += tag in " -"
            b += tag in " +"
            i += 1
            no_eol = i < len(lines) and lines[i] == _NO_EOL
            i += no_eol
            body.append((tag, text if no_eol else text + "\n"))
        if a != a_len or b != b_len:
            raise PatchError("a hunk's line counts don't add up")
        hunks.append((a_start, int(m.group(3)), body))
    if not hunks:
        raise PatchError("the diff is empty")
    return hunks


def apply_diff(text: str, diff: str, reverse: bool = False) -> str:
    lines = _lines(text)
    out, pos, shift = [], 0, 0
    for a_start, b_start, body in _hunks(diff):
        if reverse:
            body = [({"+": "-", "-": "+"}.get(t, t), s) for t, s in body]
        before = [s for t, s in body if t in " -"]
        nominal = max(0, (b_start if reverse else a_start) - 1)
        want = nominal + shift
        if want < pos or lines[want:want + len(before)] != before:
            spots = [i for i in range(pos, len(lines) - len(before) + 1) if lines[i:i + len(before)] == before] \
                if before else []
            if len(spots) != 1:
                raise PatchError("the file has changed since this proposal was written, so it no longer fits")
            want = spots[0]
        out += lines[pos:want] + [s for t, s in body if t in " +"]
        pos = want + len(before)
        shift = want - nominal
    return "".join(out + lines[pos:])
