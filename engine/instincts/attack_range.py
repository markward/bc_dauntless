"""Preferred range per temperament (spec
docs/superpowers/specs/2026-11-13-species-instincts-design.md §10.1).

A temperament's `range` entry changes how a Quick Battle wing member's stock
attack AI is BUILT; nothing is read at run time:
- `{"style": "close", "scale": s}`: every `Conditions.ConditionInRange`
  distance created while the ship's AI is built is multiplied by `s`.
- `{"style": "keep", "reach": r}`: the ship is built with FedAttack in place
  of NonFedAttack (same arguments) and every distance is multiplied by
  `s = r x longest / STOCK_TOO_FAR_GU`, `longest` being its longest phaser /
  pulse bank (engine.wings.tree.longest_beam_range), so FedAttack's "too
  far" lands on r x longest on average. No such bank: stock (logged).

`building(ship)` is the scope, entered by engine.quickbattle.wings_qb around
one member's QB AI CreateAI. Instincts Off, a Default temperament or no
`range`: a no-op, nothing patched. Otherwise, for that scope only (restored
on every exit, exceptions included):
- `App.ConditionScript_Create` scales the distance argument of
  ConditionInRange (every other condition untouched);
- `NonFedAttack.CreateAI` runs `FedAttack.CreateAI` for a `keep` ship.
  BasicAttack picks its module with a bare `__import__("NonFedAttack")`,
  which our SDK loaders rewrite to `importlib.import_module("NonFedAttack")`;
  the bare name is the SAME module object as `AI.Compound.NonFedAttack`
  (tools/mission_harness._SDKFinder: an _AliasLoader, or a fresh load also
  registered under the dotted name), so patching its CreateAI attribute
  catches BasicAttack's call however it was imported;
- `App.BuilderAI_Create` records each BuilderAI made, and every one made
  in the scope (and any their blocks make) is ACTIVATED before the scope
  ends. BC's attack AIs create their ConditionInRange conditions inside
  BuilderAI blocks, which our AI walk otherwise runs lazily at the tree's
  first visit, after CreateAI has returned and the scope is gone.

A ship with a cloak flies `CloakAttack` (CloakAttackWrapper runs the
BasicAttack branch only while the cloak is disabled): a hit-and-run cycle
that runs in until within 50 GU, breaks off to 100 GU, cloaks and comes
back (intercepting beyond 200). For a `keep` ship its distances are scaled
by `keep_gu / CLOAK_NEAR_GU` instead, so the run's nearest point is the
keep distance (r x longest) and it breaks off to twice that; the reach
scale would have pulled the run IN (a Warbird's 0.44: 22 / 44 GU, Mark's
2026-12-02 play test). Told apart by the BuilderAI's module name (the SDK's
third argument, the calling module's `__name__`); every ConditionInRange
CloakAttack makes is in its builder blocks. `close` scales it like the rest.

Nested scopes: one for the ship already being built (CloakAttackWrapper
builds BasicAttack inside BasicAttack for the SAME ship) changes nothing;
one for another ship applies that ship's own profile (or none) until it
ends. Logged once per ship: `[instincts] <ship> range <style> x<s>
(longest <g> GU)`."""
from __future__ import annotations

import contextlib
import importlib
import logging
import sys

from engine.instincts import switch, temperaments
from engine.ship_catalog import species_of

_log = logging.getLogger(__name__)

IN_RANGE = "Conditions.ConditionInRange"
_NONFED = "AI.Compound.NonFedAttack"
_FED = "AI.Compound.FedAttack"

# FedAttack's stock "too far" distance, on average: 100.0 + Random(-15, 10),
# and the SDK's Random lambda adds |fMin| (GetRandomNumber(25000) / 1000 + 15),
# so 115-140 GU, mean 127.5 (AI/Compound/FedAttack.py:17 in the SDK).
STOCK_TOO_FAR_GU = 127.5
# CloakAttack's nearest stock distance: its torpedo run ends inside 50 GU
# (AI/Compound/CloakAttack.py BuilderCreate9 in the SDK).
CLOAK_NEAR_GU = 50.0
_CLOAK_MODULE = "CloakAttack"
_stack: list = []      # (ship name, style or None, scale), innermost last
_saved = None          # (App, ConditionScript_Create, BuilderAI_Create,
                       #  [(module, its CreateAI)]) while a scope is open
_built: list = []      # (BuilderAI node, its module name) made inside the
                       # open scopes
_module_scale = None   # (ship name, scale) while that `keep` ship's
                       # CloakAttack builder is activated, else None
_logged: set = set()   # ship names whose range line was said


def reset() -> None:
    """A new battle: say each ship's range line again."""
    _logged.clear()


def _log_once(name, msg, key=None) -> None:
    key = name if key is None else key
    if key in _logged:
        return
    _logged.add(key)
    switch.log("%s %s" % (name, msg))


def _longest(ship):
    from engine.wings import tree
    try:
        return tree.longest_beam_range(ship)
    except Exception:  # noqa: BLE001 - a range never breaks a build
        _log.exception("instincts: no beam reach read for %s", ship.GetName())
        return None


def profile_for(ship):
    """(style, scale) for `ship`'s temperament range, or None: instincts
    Off, a Default temperament, no `range` entry, or `keep` with no phaser
    or pulse bank."""
    if ship is None or not switch.enabled():
        return None
    rng = temperaments.get(temperaments.for_species(species_of(ship))).range
    if not rng:
        return None
    name = ship.GetName()
    longest = _longest(ship)
    if rng["style"] == "close":
        prof = ("close", float(rng["scale"]))
    elif longest is None:
        _log_once(name, "range keep: no phaser or pulse bank, stock distances")
        return None
    else:
        prof = ("keep", float(rng["reach"]) * longest / STOCK_TOO_FAR_GU)
    _log_once(name, "range %s x%g (longest %s GU)"
              % (prof[0], prof[1], "%g" % longest if longest else "none"))
    return prof


def keep_gu(profile):
    """A `keep` profile's reach in GU (r x longest), else None."""
    if profile is None or profile[0] != "keep":
        return None
    return profile[1] * STOCK_TOO_FAR_GU


def _activate(node) -> None:
    import _dauntless_host
    _dauntless_host.aitree_activate_builder(node)


def _cloak_scale(top, module):
    """The scale for a `keep` ship's CloakAttack builder, else None."""
    if top is None or top[1] != "keep" or not isinstance(module, str):
        return None
    if module.rsplit(".", 1)[-1] != _CLOAK_MODULE:
        return None
    near = keep_gu(top[1:])
    _log_once(top[0], "cloak attack x%g (nearest %g GU)"
              % (near / CLOAK_NEAR_GU, near), key=(top[0], "cloak"))
    return near / CLOAK_NEAR_GU


def _activate_recorded(node, module) -> None:
    global _module_scale
    outer = _module_scale
    scale = _cloak_scale(_top(), module)
    if scale is not None:
        _module_scale = (_top()[0], scale)
    try:
        _activate(node)
    finally:
        _module_scale = outer


def _top():
    return _stack[-1] if _stack else None


def _install() -> None:
    global _saved
    import App
    create, builder = App.ConditionScript_Create, App.BuilderAI_Create
    modules = []
    try:
        nonfed = importlib.import_module(_NONFED)
    except Exception:  # noqa: BLE001
        _log.exception("instincts: %s not importable; keep ranges build "
                       "NonFedAttack", _NONFED)
        nonfed = None
    for module in {id(m): m for m in (nonfed, sys.modules.get("NonFedAttack"))
                   if m is not None}.values():
        orig = getattr(module, "CreateAI", None)
        if orig is None:        # a mod's NonFedAttack without one: leave it
            continue

        def CreateAI(pShip, *targets, _orig=orig, **kw):
            top = _top()
            if top is not None and top[1] == "keep":
                return importlib.import_module(_FED).CreateAI(pShip, *targets, **kw)
            return _orig(pShip, *targets, **kw)
        module.CreateAI = CreateAI
        modules.append((module, orig))

    def ConditionScript_Create(module_name, *args, **kw):
        top = _top()
        # ("ConditionInRange", distance, target, owner): only the owner's
        # own conditions -- an AI built for another ship inside this scope
        # without a scope of its own keeps stock distances.
        if (top is not None and top[1] is not None and module_name == IN_RANGE
                and len(args) >= 4 and args[3] == top[0]
                and not isinstance(args[1], bool)
                and isinstance(args[1], (int, float))):
            # The cloak scale is its own ship's only: a scope opened for
            # another ship inside the activation keeps that ship's scale.
            scale = (_module_scale[1] if _module_scale is not None
                     and _module_scale[0] == top[0] else top[2])
            args = (args[0], args[1] * scale) + args[2:]
        return create(module_name, *args, **kw)

    def BuilderAI_Create(*args, **kw):
        node = builder(*args, **kw)
        top = _top()
        # Only the profiled ship's own builders are built early.
        if (top is not None and top[1] is not None and args
                and _name(args[0]) == top[0]):
            _built.append((node, args[2] if len(args) > 2 else None))
        return node

    App.ConditionScript_Create = ConditionScript_Create
    App.BuilderAI_Create = BuilderAI_Create
    _saved = (App, create, builder, modules)


def _uninstall() -> None:
    global _saved
    App, create, builder, modules = _saved
    _saved = None
    App.ConditionScript_Create = create
    App.BuilderAI_Create = builder
    for module, orig in reversed(modules):
        module.CreateAI = orig


def _profile(ship):
    try:
        return profile_for(ship)
    except Exception:  # noqa: BLE001 - instincts never break a build
        _log.exception("instincts: no range profile for %s", _name(ship))
        return None


def _name(ship):
    try:
        return ship.GetName() if ship is not None else None
    except Exception:  # noqa: BLE001
        return None


@contextlib.contextmanager
def building(ship):
    """The range scope for one build of `ship`'s AI; yields its profile
    (None: nothing patched). Module docstring."""
    name = _name(ship)
    top = _top()
    if top is not None and top[0] == name:
        yield top[1:] if top[1] is not None else None
        return
    prof = _profile(ship)
    if prof is None and top is None:
        yield None
        return
    outer = top is None
    if outer:
        _install()
    _stack.append((name,) + (prof if prof is not None else (None, 1.0)))
    mark = len(_built)
    try:
        yield prof
        i = mark
        while i < len(_built):      # activation may make more builders
            _activate_recorded(*_built[i])
            i += 1
    finally:
        del _built[mark:]
        _stack.pop()
        if outer:
            _uninstall()
