""""Approve proposal 3" by voice or typed. Runs before the AI sees the sentence, and there is no tool for it, so no model,
web page or message can approve anything: only your own words, naming the number, do."""
import re

from self_review import applier, store

_ALMOST = re.compile(r"^(?:(?:hey|ok|okay|yes|please|jarvis|ultron)[\s,.!]+)*(approve|apply|accept|reject|decline|roll ?back|undo)\s+"
                     r"(?:(?:the|that|this|it|all|your|last|first|next|those|these|of)\s+)*"
                     r"(?:proposals?(?:\s+(?:number\s+)?[a-z]+)?|improvements?)[\s.!]*$", re.I)


def intercept(text: str, source: str) -> str:
    """The reply if this is an order about a proposal, else ''."""
    order = applier.parse_spoken(text)
    if not order:
        m = _ALMOST.match((text or "").strip())
        waiting = store.list_manifests("pending")
        if not m:
            return ""
        if not waiting:
            return "There are no proposals waiting."
        listed = ", ".join(str(p["id"]) for p in waiting)
        return f"I need the number, so there can be no misunderstanding. Waiting: {listed}. " \
               f"Say, for example, {m.group(1).lower()} proposal {waiting[0]['id']}."
    if source.startswith("telegram"):
        return "Proposals can only be approved at the PC: on the dashboard or by voice."
    action, pid = order
    approval = {"via": "typed" if source in ("typed", "text") else "voice", "text": text}
    if action == "reject":
        return applier.reject(pid, approval)["message"]
    r = applier.approve(pid, approval) if action == "approve" else applier.rollback(pid, approval)
    return r["message"] + (" I'll restart to load it, and undo it by myself if I don't come back properly." if r["ok"] else "")
