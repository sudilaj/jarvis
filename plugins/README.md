# Jarvis features (plugins)

Drop a `.py` file onto the **Updates** page of the dashboard, or save it straight into this folder.
Jarvis checks it, backs up what was there, restarts, and rolls back automatically if it breaks.

## The format

```python
"""One line describing the feature (shown in the dashboard)."""
import webbrowser


def open_weather(city: str = "Your City") -> str:
    """Opens the weather forecast for a city.

    Args:
        city: The city name, e.g. 'London'.
    """
    webbrowser.open(f"https://www.google.com/search?q=weather+{city}")
    return f"Opened the weather for {city}."


TOOLS = [open_weather]                      # required: the functions Jarvis may call
PROMPT = "Use open_weather for weather."    # optional: extra rule for the brain
```

Rules (the dashboard rejects the file otherwise):

- `TOOLS` must list your functions.
- Every function needs a docstring; the brain reads it to decide when to call it.
  Describe each argument under `Args:`.
- Every parameter needs a type hint: `str`, `int`, `float` or `bool`. No `*args`/`**kwargs`.
- Return a short string saying what happened. Jarvis turns it into a spoken reply.
- Don't reuse a name a built-in tool already has (`open_app`, `close_tab`, ...).
- Don't use `from __future__ import annotations`.

If you drop a file with the same name as a core module (e.g. `browser_tools.py`), it replaces that
module instead, with the same check, backup and rollback.

Files ending in `.py.disabled` are switched off. Files starting with `_` are ignored.
