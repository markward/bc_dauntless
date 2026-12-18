"""Developer dial group "instincts": tune each temperament live (/ L O).

Not persisted; changes go through ``temperaments.set_override`` and are
dropped by ``temperaments.reload()``. The ``temperament`` dial shows the
selected temperament's index; its name is the group label.
"""
from engine.instincts import temperaments
from engine.wings import dials as wing_dials

_WING_DIALS = (
    "desperate_hull", "ram_chance", "withdraw_odds", "withdraw_wing_frac",
    "odds_ratio", "guard_count", "heavy_fire_frac", "heavy_fire_attackers",
    "rotate_out_shield", "rotate_out_hull", "rotate_cap_frac", "leash_gu",
    "leash_slack_gu", "disable_threat", "secondary_share",
    "protect_member_frac", "regroup_gather_gu", "sacrifice")
_MULT_STEP = 0.1
_MULT_MAX = 5.0

_sel = 0


def reset() -> None:
    global _sel
    _sel = 0


def _decisions() -> list:
    from engine.wings import decisions
    return [d.name for d in decisions.registered()]


def _order() -> tuple:
    return (("temperament",) + tuple("x:" + d for d in _decisions())
            + _WING_DIALS)


def _tunable() -> tuple:
    """Default is tuned in the "wings" group, so it is not offered here."""
    return temperaments.names()[1:]


def _selected_name() -> str:
    return _tunable()[_sel]


def _effective_dials(t) -> dict:
    live = wing_dials.current()
    return {k: t.dials.get(k, live[k]) for k in live}


def get_dials() -> dict:
    t = temperaments.get(_selected_name())
    out = {"temperament": _sel}
    for d in _decisions():
        out["x:" + d] = float(t.score_mult.get(d, 1.0))
    eff = _effective_dials(t)
    for k in _WING_DIALS:
        out[k] = eff[k]
    return out


def _step(dial: str, direction: int) -> None:
    global _sel
    if dial == "temperament":
        _sel = (_sel + (1 if direction > 0 else -1)) % len(_tunable())
        return
    name = _selected_name()
    t = temperaments.get(name)
    if dial.startswith("x:"):
        cur = float(t.score_mult.get(dial[2:], 1.0))
        v = round(cur + (_MULT_STEP if direction > 0 else -_MULT_STEP), 4)
        temperaments.set_override(name, dial, min(_MULT_MAX, max(0.0, v)))
        return
    new = wing_dials.step(_effective_dials(t), dial, direction)
    temperaments.set_override(name, dial, new[dial])


def _label() -> str:
    return _selected_name()


def register() -> None:
    from engine import dev_dial_groups
    dev_dial_groups.register_group("instincts", _order(), get_dials, _step,
                                   _label)
