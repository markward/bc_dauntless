"""Developer-mode facade for engine/host_loop callers.

Reads the per-process boolean exposed by the C++ host as
_dauntless_host.developer_mode. Uses getattr with a False default so a stale
.so without the attribute degrades to "production mode" rather than raising.
"""
import logging
from typing import Callable

import _dauntless_host

_logger = logging.getLogger(__name__)

# Mapping of GLFW key code -> (handler, description). Populated by
# register_dev_keybinding() in engine/dev_keybindings.py and elsewhere.
# dispatch_dev_key() consults this table only when is_enabled() is True.
_dev_keybindings: dict[int, tuple[Callable, str]] = {}


def is_enabled() -> bool:
    """True iff the binary was launched with --developer."""
    return bool(getattr(_dauntless_host, "developer_mode", False))


# ── swallowed-exception observability (dev mode only) ──────────────────────
# `dev_mode.log_swallowed("<operation>", exc)` surfaces an otherwise-silent
# swallowed exception. Many ``except Exception: pass`` sites in the engine are
# deliberate robustness shims (optional SDK methods, teardown that must not
# throw); they are correct to swallow but invisible when something genuinely
# misbehaves. In production it is a no-op (one attribute read of
# `_dauntless_host.developer_mode`, then return: no I/O, no formatting).
# Under ``--developer`` it counts the swallow per (context, exception type)
# and logs the context and exception at WARNING via stdlib ``logging`` (this
# module's `_logger`) WITH the full traceback, once per key: a swallowed
# AttributeError inside SendActivationEvent once silently killed an entire
# E1M1 mission sequence (2026-07-12) and had to be reproduced by hand to
# locate. Repeats are counted, not logged (some sites are per-frame);
# swallowed_summary_lines() surfaces the counts at exit. `context` is a
# short, specific operation name -- what a developer will search for.
#
# The body and its table are C (native/src/host/dev_log.h; Ruling OVR-1
# slice 4c): native code (the death walk, the C death bodies) calls it
# directly; these names are its bindings for Python callers.
#   log_swallowed(context, exc)  the log (above)
#   reset_swallowed()            clear the recorded swallow counts
#   swallowed_counts()           {(context, exception type): occurrences},
#                                a fresh dict; empty in production
#   swallowed_summary_lines()    the ranked at-exit summary
log_swallowed = _dauntless_host.dev_log_swallowed
reset_swallowed = _dauntless_host.dev_reset_swallowed
swallowed_counts = _dauntless_host.dev_swallowed_counts
swallowed_summary_lines = _dauntless_host.dev_swallowed_summary_lines


def register_dev_keybinding(key: int, handler: Callable, description: str) -> None:
    """Register a handler that runs when `key` is pressed in dev mode.

    `key` is a GLFW key code (see _dauntless_host.keys.KEY_*).
    `description` is shown in the pause menu's developer section.
    Re-registering the same key replaces the prior entry.
    """
    _dev_keybindings[key] = (handler, description)


def dispatch_dev_key(key: int) -> bool:
    """Run the handler registered for `key`. Returns True if a handler ran.

    Returns False when dev mode is off, the key is unregistered, or both.
    The host loop calls this from its input switch before falling through
    to normal gameplay handling.
    """
    if not is_enabled():
        return False
    entry = _dev_keybindings.get(key)
    if entry is None:
        return False
    entry[0]()
    return True


def keybinding_descriptions() -> list[tuple[int, str]]:
    """Return registered (key, description) pairs sorted by key code.

    Used by the pause menu to render the developer section.
    """
    return sorted((k, desc) for k, (_, desc) in _dev_keybindings.items())


# Ordered list of dev-mode pause-menu entries. Distinct from
# _dev_keybindings — a keybinding fires on key press and is not
# inherently a menu row; a menu entry has a clickable label and a
# handler. Caller-controlled order; duplicates not de-duped.
_dev_pause_menu_entries: list[tuple[str, Callable]] = []


def register_dev_pause_menu_entry(label: str, handler: Callable) -> None:
    """Register a dev-only pause-menu row.

    Rows added here appear in default_pause_menu when dev_mode is on.
    They appear in registration order, after the normal Exit / Cancel
    rows, with no visible separator between sections.
    """
    _dev_pause_menu_entries.append((label, handler))


def dev_pause_menu_entries() -> list[tuple[str, Callable]]:
    """Return registered (label, handler) pairs in registration order.

    Read by default_pause_menu when dev mode is enabled. Callers must
    not mutate the returned list — it is a live reference to the
    registry.
    """
    return _dev_pause_menu_entries


def enable_stub_telemetry() -> None:
    """Default stub-observability telemetry ON under --developer.

    No-op in production so the stub layer stays byte-identical. The env var
    ``DAUNTLESS_STUB_TELEMETRY`` is an explicit override in both directions and
    already took effect at import (``stub_telemetry.ENABLED``), so when it is
    set we honor that and do nothing here — including ``=0`` to force-disable
    even under --developer (the escape hatch for frame-timing / VFX profiling).
    We only supply the --developer default when the env var is unset.
    """
    if not is_enabled():
        return
    import os
    if os.environ.get("DAUNTLESS_STUB_TELEMETRY") is not None:
        return  # explicit env setting wins; already applied at import
    from engine.core import stub_telemetry
    stub_telemetry.set_enabled(True)


def dev_only(fn: Callable) -> Callable:
    """Wrap `fn` so it executes only in dev mode (else returns None).

    Intended for temporary behaviour overrides — e.g. forcing invulnerability
    while testing AI, bypassing a damage gate while iterating on a script.
    Wrapping with @dev_only keeps the override callable from leaking into
    production play without per-call `if dev_mode.is_enabled()` boilerplate.
    """
    def wrapper(*args, **kwargs):
        if not is_enabled():
            return None
        return fn(*args, **kwargs)
    return wrapper
