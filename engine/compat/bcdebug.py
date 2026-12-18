"""`bcdebug`: Kobayashi Maru's debug-log module, served by Dauntless.

KM ("2006 by Defiant, Kobayashi Maru project") ships `scripts/bcdebug.py`.
Its tooling added `from bcdebug import debug` to the top of its scripts
(942 files in KM 2011.10) and `debug(__name__ + ", <function>")` to the
start of their functions. Mods built from KM-processed files carry the
import even when they never call it: the Enterprise F's Foundation plugin
does, and failed to load wherever KM was not installed.

KM's copy cannot run here: its first statement is `import nt` (Windows
only). So Dauntless claims the name (engine/compat/claimed.py): ours loads
whether or not a mod bundles KM's copy.

KM's surface, as its scripts reach it:
- `debug(s)`: appended `s` to scripts/Custom/bcdebug.log, but only with
  `DEBUG` edited to 1; KM shipped 0, so for players it did nothing.
- `debug_save(s)`: the same behind a lock that KM commented out; nothing
  in KM calls it.
- `DEBUG`: the switch; nothing outside the module reads or sets it.

What ours does with `debug(s)` (our design, not KM's behaviour):
- A function-entry marker -- `"<module>, <identifier>"`, what KM's tooling
  inserted, ~7,800 calls, many in AI code that runs often -- is dropped.
- Anything else is a message someone wrote by hand ("MISSING SHIP: %s",
  "Commanding officer not found"): shown once on stderr as
  `[bcdebug] <message>`, up to `_MAX_SHOWN` distinct messages.
- It never raises: KM's never did with DEBUG at 0.
"""
import sys

DEBUG = 0

_MAX_SHOWN = 100
_shown = set()


def _is_entry_marker(text):
    head, sep, tail = text.rpartition(", ")
    return bool(sep) and bool(head) and tail.isidentifier() and not any(
        c.isspace() for c in head)


def debug(s):
    try:
        text = s if isinstance(s, str) else str(s)
    except Exception:
        return
    if not text or text in _shown or _is_entry_marker(text):
        return
    if len(_shown) >= _MAX_SHOWN:
        if len(_shown) == _MAX_SHOWN:
            _shown.add(None)   # the cap line is printed once
            print("[bcdebug] further messages not shown (%d shown)"
                  % _MAX_SHOWN, file=sys.stderr)
        return
    _shown.add(text)
    print("[bcdebug] %s" % text, file=sys.stderr)


debug_save = debug
