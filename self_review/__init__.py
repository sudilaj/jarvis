"""Self-review: Jarvis audits himself overnight and writes proposals. Nothing changes until you approve it.

sandbox.py  the write boundary (protected)          monitor.py  checks every proposal and itself (protected)
applier.py  the only code that patches live files, and only after your approval (protected)
auditor.py  the audit itself, run as a separate read-only process
store.py    the proposal queue on disk + live settings   report.py  what Jarvis says about the results
voice.py    "approve proposal 3"                          checks.py  automated tests: python -m self_review.checks
"""
