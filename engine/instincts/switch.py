"""Per-battle species-instincts switch."""
import os
import sys

_battle = False


def enabled() -> bool:
    return os.environ.get("DAUNTLESS_INSTINCTS") != "0" and _battle


def set_battle(on: bool) -> None:
    global _battle
    _battle = bool(on)


def reset() -> None:
    set_battle(False)


def log(msg: str) -> None:
    if os.environ.get("DAUNTLESS_INSTINCTS_LOG") == "1":
        print("[instincts] %s" % msg, file=sys.stderr)
