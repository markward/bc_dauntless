"""Bridge crew hit-sway dials (spec 2026-12-12-bridge-crew-hit-sway-design).

Play-test values, OUR design (BC has no such sway). Read at use by
engine/bridge_hit_reactions.py on every hit. Tuned live with the shared
/ L O keys once Developer Options -> Diagnostics -> "Dial keys" selects
"crew sway" (engine/dev_dial_groups.py). Not persisted.
"""
DEFAULTS: dict = {
    "sway_scale": 2.0,        # multiplies every band's peak lean (Mark 2026-12-12: doubled)
    "rise_s": 0.15,           # seconds to reach the peak
    "settle_s": 1.0,          # seconds to ease back to rest
    "big_chance_scale": 1.0,  # multiplies each band's big-clip chance
    "min_gap_s": 0.5,         # per-officer gap between nudges (burst guard)
}
DIAL_ORDER: tuple = tuple(DEFAULTS)
_STEP = {"sway_scale": 0.1, "rise_s": 0.01, "settle_s": 0.05,
         "big_chance_scale": 0.1, "min_gap_s": 0.05}
_MIN = {"sway_scale": 0.0, "rise_s": 0.05, "settle_s": 0.3,
        "big_chance_scale": 0.0, "min_gap_s": 0.0}

_dials: dict = dict(DEFAULTS)


def reset() -> None:
    global _dials
    _dials = dict(DEFAULTS)


def current() -> dict:
    return dict(_dials)


def _step(name: str, direction: int) -> None:
    v = _dials[name] + (_STEP[name] if direction > 0 else -_STEP[name])
    _dials[name] = max(_MIN[name], round(v, 4))


def register() -> None:
    from engine import dev_dial_groups
    dev_dial_groups.register_group("crew sway", DIAL_ORDER, current, _step)
