"""Species temperaments: decision score multipliers, wing dial overrides and
a preferred range (`range`, spec §10.1: engine/instincts/attack_range.py).

Data lives in temperaments.json / species_map.json beside this file; unknown
keys are rejected. Loaded lazily; ``set_override`` is live-only tuning.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

_NAMES = ("Default", "Federation", "Klingon", "Romulan", "Cardassian",
          "Kessok", "Ferengi", "Dominion", "Borg")

_loaded = None  # (dict name -> Temperament, dict folded species -> name)


@dataclass(frozen=True)
class Temperament:
    name: str
    score_mult: Mapping[str, float]
    dials: Mapping[str, float]
    range: Optional[Mapping] = None


def _read(name: str) -> dict:
    with open(Path(__file__).with_name(name), encoding="utf-8") as f:
        return json.load(f)


def _check_mult(temp: str, decision: str, value, known) -> None:
    if decision not in known:
        raise ValueError("temperament %s: unknown decision %r" % (temp, decision))
    if not isinstance(value, (int, float)) or value < 0:
        raise ValueError("temperament %s: score_mult %s must be >= 0, got %r"
                         % (temp, decision, value))


def _check_dial(temp: str, key: str, value) -> None:
    from engine.wings import dials
    if key not in dials.DEFAULTS:
        raise ValueError("temperament %s: unknown dial %r" % (temp, key))
    if not isinstance(value, (int, float)):
        raise ValueError("temperament %s: dial %s must be a number, got %r"
                         % (temp, key, value))
    if value < dials._MIN[key] or (key in dials._MAX and value > dials._MAX[key]):
        raise ValueError("temperament %s: dial %s=%r outside [%s, %s]"
                         % (temp, key, value, dials._MIN[key],
                            dials._MAX.get(key, "inf")))


def _check_rotate(temp: str, dial_map) -> None:
    from engine.wings import dials
    out = dial_map.get("rotate_out_shield", dials.DEFAULTS["rotate_out_shield"])
    inn = dial_map.get("rotate_in_shield", dials.DEFAULTS["rotate_in_shield"])
    if out > inn:
        raise ValueError("temperament %s: rotate_out_shield %r exceeds "
                         "rotate_in_shield %r" % (temp, out, inn))


# range style -> (its one number's key, lowest (excluded), highest (included))
_RANGE_STYLES = {"close": ("scale", 0.0, 4.0), "keep": ("reach", 0.0, 1.0)}


def _check_range(temp: str, rng) -> None:
    if not isinstance(rng, dict):
        raise ValueError("temperament %s: range must be an object, got %r"
                         % (temp, rng))
    style = rng.get("style")
    if style not in _RANGE_STYLES:
        raise ValueError("temperament %s: range style must be one of %s, got %r"
                         % (temp, sorted(_RANGE_STYLES), style))
    key, lo, hi = _RANGE_STYLES[style]
    extra = set(rng) - {"style", key}
    if extra:
        raise ValueError("temperament %s: unknown range key %r"
                         % (temp, sorted(extra)[0]))
    value = rng.get(key)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not lo < value <= hi):
        raise ValueError("temperament %s: range %s must be in (%s, %s], got %r"
                         % (temp, key, lo, hi, value))


def _decision_names() -> set:
    from engine.wings import decisions
    return {d.name for d in decisions.registered()}


def _load():
    global _loaded
    if _loaded is not None:
        return _loaded
    raw = _read("temperaments.json")
    if set(raw) != set(_NAMES):
        raise ValueError("temperaments.json must hold exactly %s; got %s"
                         % (sorted(_NAMES), sorted(raw)))
    known = _decision_names()
    temps = {}
    for name in _NAMES:
        body = raw[name]
        if name == "Default" and body:
            raise ValueError('temperament Default must be empty: Default is '
                             'tuned in the "wings" dial group')
        extra = set(body) - {"score_mult", "dials", "range"}
        if extra:
            raise ValueError("temperament %s: unknown key %r" % (name, sorted(extra)[0]))
        mult = dict(body.get("score_mult", {}))
        dl = dict(body.get("dials", {}))
        for k, v in mult.items():
            _check_mult(name, k, v, known)
        for k, v in dl.items():
            _check_dial(name, k, v)
        _check_rotate(name, dl)
        rng = body.get("range")
        if rng is not None:
            _check_range(name, rng)
            rng = dict(rng)
        temps[name] = Temperament(name, mult, dl, rng)
    smap = {}
    for sp, tn in _read("species_map.json").items():
        if tn not in temps:
            raise ValueError("species_map.json: %s -> unknown temperament %r" % (sp, tn))
        smap[sp.casefold()] = tn
    _loaded = (temps, smap)
    return _loaded


def reload() -> None:
    global _loaded
    _loaded = None


def names() -> tuple:
    return _NAMES


def get(name: str) -> Temperament:
    temps = _load()[0]
    return temps.get(name, temps["Default"])


def for_species(species: str) -> str:
    return _load()[1].get(str(species).casefold(), "Default")


def set_override(name: str, key: str, value: float) -> None:
    """Live tuning only (not persisted); wiped by reload()."""
    temps = _load()[0]
    if name not in temps:
        raise ValueError("unknown temperament %r" % name)
    if name == "Default":
        raise ValueError('Default is tuned in the "wings" dial group, '
                         'not as a temperament override')
    t = temps[name]
    mult, dl = dict(t.score_mult), dict(t.dials)
    if key.startswith("x:"):
        _check_mult(name, key[2:], value, _decision_names())
        mult[key[2:]] = value
    else:
        _check_dial(name, key, value)
        dl[key] = value
        _check_rotate(name, dl)
    temps[name] = Temperament(name, mult, dl, t.range)
