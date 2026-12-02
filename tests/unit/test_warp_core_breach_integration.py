"""End-to-end: a critical death applies the dying ship's faithful splash
damage (BC m_splashDamage) to a neighbour, and the warp-core breach that a
hull-death cascade arms is VFX-only. Exercises objects.py routing +
subsystem_cascade + ship_death + splash_damage + warp_core_breach together,
with combat.apply_hit captured."""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h
from engine.appc.objects import DamageableObject
from engine.appc import warp_core_breach, subsystem_cascade, ship_death
from engine.appc.math import TGMatrix3, TGPoint3
from tests.helpers.one_set import share_one_set
from tests.helpers.death_throes import MAX_THROES_DURATION


_detonated: list = []


class _Sub:
    def __init__(self, name, cond=100.0, critical=False, pos=None,
                 max_condition=None):
        self.name = name
        self._c = cond
        self._max = max_condition if max_condition is not None else cond
        self._crit = critical
        self._pos = pos or TGPoint3(0.0, 0.0, 0.0)
        _sm.put(self, _destroyed=False)

    def GetCondition(self):    return self._c
    def SetCondition(self, v): self._c = v
    def GetMaxCondition(self): return self._max
    def IsCritical(self):      return 1 if self._crit else 0
    def GetPosition(self):     return self._pos
    def SetDestroyed(self, v): _sm.put(self, _destroyed=bool(v))
    def IsDestroyed(self):     return _sm.get(self, '_destroyed')


class _Ship(DamageableObject):
    def __init__(self, name, loc, hull, power, others, radius=1.0):
        super().__init__()
        self._name = name
        self._loc = loc
        _sm.put(self, _radius=radius)
        self._hull = hull
        self._power = power
        self._others = list(others)

    def GetName(self):           return self._name
    def GetWorldLocation(self):  return self._loc
    def GetWorldRotation(self):  return TGMatrix3()
    def GetRadius(self):         return _sm.get(self, '_radius')
    def GetHull(self):           return self._hull
    def GetPowerSubsystem(self): return self._power
    def GetSubsystems(self):     return [self._hull, self._power, *self._others]
    def IsDestroyBrokenSystems(self): return 1
    # IsDying / IsDead / SetDying / SetDead inherited from DamageableObject, so
    # ship_death.begin's idempotency guard actually engages (SetDying(True) makes
    # IsDying() read 1) — the cascade zeroing further criticals must NOT re-fire
    # the death (and re-splash).


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    warp_core_breach.reset()
    subsystem_cascade.reset()
    ship_death.reset()
    # The native drain's C detonate reads the ships' rows, which these
    # duck-typed ships' Python getters (GetPowerSubsystem, GetWorldLocation)
    # are not. Each detonation is recorded IN PLACE of it through the
    # drain's TEST-ONLY seam (dq_set_detonate_observer; the drain calls the
    # C detonate directly, OVR-1 fix round 2 F4c): the breach's own VFX and
    # its no-damage rule are tests/unit/test_warp_core_breach.py's, on real
    # ships.
    import _dauntless_host as _h
    _detonated.clear()
    _h.dq_set_detonate_observer(
        lambda ship, ship_instances, body: _detonated.append(ship))
    try:
        yield
    finally:
        _h.dq_set_detonate_observer(None)
    warp_core_breach.reset()
    subsystem_cascade.reset()
    ship_death.reset()


def test_critical_death_splashes_neighbour_breach_is_vfx_only(monkeypatch):
    # Source ship at origin with authored splash (as loadspacehelper sets on
    # every real ship); neighbour 0.5 away inside the splash radius.
    src = _Ship("A", TGPoint3(0, 0, 0),
                hull=_Sub("Hull", cond=20.0, critical=True),
                power=_Sub("WarpCore", cond=100.0, critical=True,
                           max_condition=5000.0),
                others=[_Sub("Sensors", cond=100.0)])
    src.SetSplashDamage(3000.0, 10.0)
    nbr = _Ship("B", TGPoint3(0.5, 0, 0),
                hull=_Sub("Hull", cond=9999.0, critical=True),
                power=_Sub("WarpCore", cond=9999.0, critical=True,
                           max_condition=5000.0),
                others=[], radius=0.5)

    import engine.appc.ship_iter as ship_iter
    monkeypatch.setattr(ship_iter, "iter_ships", lambda *a, **k: [src, nbr])
    share_one_set(src, nbr)     # splash reaches only its own FRAME (engine.systems.frames)

    import engine.appc.combat as combat
    hits = []
    monkeypatch.setattr(combat, "apply_hit",
                        lambda ship, damage, hp, source, **kw: hits.append((ship, damage)))

    # Hull (critical) dies -> ship_death.begin(src) fires at the blast moment,
    # applying src's splash to the neighbour. The neighbour is damaged by the
    # SPLASH, not by the warp-core breach.
    src.DamageSystem(src.GetHull(), 20.0)
    from engine.appc import effect_queue
    effect_queue.boundary()             # the tick boundary (ruling M5)

    targets = [h[0] for h in hits]
    assert nbr in targets and src not in targets

    # The hull-death cascade arms the warp-core breach; draining it must add NO
    # further damage (breach is VFX-only now).
    n_before = len(hits)
    subsystem_cascade.advance(_h.SUBSYS_CASCADE_DELAY * 2.0)
    effect_queue.boundary()             # the cascade's warp-core crossing arms here
    warp_core_breach.advance(0.0)
    assert len(hits) == n_before
    assert _detonated == [src], "the cascade armed the dying ship's breach"


def test_neighbour_breach_does_not_rearm_lingering_wreck(monkeypatch):
    """A dead hulk must not be re-armed or re-detonated when a neighbouring
    ship's warp core breaches nearby.

    Safety invariants under test:
    - The wreck remains in _breached exactly once (single-fire guard).
    - arm(wreck) after detonation is a no-op (_breached guard).
    - the wreck keeps its single hulk entry before AND after the neighbour
      breach (begin() is idempotent on dying/dead ships).
    - The neighbour detonation terminates (no infinite loop / hang).
    """

    # -- Subclass that tracks dying/dead state so ship_death.begin() honours
    # the idempotency guard (begin checks IsDying() / IsDead() via _out_of_action).
    class _StatefulShip(_Ship):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._dying = False
            self._dead = False

        def IsDying(self):        return 1 if self._dying else 0
        def IsDead(self):         return 1 if self._dead else 0
        def SetDying(self, v):    self._dying = bool(v)
        def SetDead(self):        self._dead = True

    # Wreck: already dead, warp core at 0, located near the neighbour.
    wreck = _StatefulShip(
        "Wreck",
        TGPoint3(0.0, 0.0, 0.0),
        hull=_Sub("Hull", cond=0.0, critical=True),
        power=_Sub("WarpCore", cond=0.0, critical=True, max_condition=5000.0),
        others=[],
        radius=0.5,
    )

    # Neighbour: healthy ship that will breach, placed within blast radius.
    nbr = _StatefulShip(
        "Neighbour",
        TGPoint3(0.8, 0.0, 0.0),
        hull=_Sub("Hull", cond=9999.0, critical=True),
        power=_Sub("WarpCore", cond=100.0, critical=True, max_condition=5000.0),
        others=[],
        radius=0.5,
    )

    import engine.appc.ship_iter as ship_iter
    monkeypatch.setattr(ship_iter, "iter_ships", lambda *a, **k: [nbr, wreck])

    import engine.appc.combat as combat
    hits = []
    monkeypatch.setattr(
        combat, "apply_hit",
        lambda ship, damage, hp, source, **kw: hits.append((ship, damage)),
    )

    ship_death.reset()
    try:
        # --- Step 1: put the wreck through ship_death into the linger phase ---
        ship_death.begin(wreck)
        # Advance past the full throes window so the wreck becomes a hulk.
        ship_death.advance(MAX_THROES_DURATION)

        def _hulk_entries():
            return [e for e in ship_death.entries() if e["ship"] is wreck]

        # Precondition: wreck is now a dead hulk with exactly one registry entry.
        assert [e["phase"] for e in _hulk_entries()] == ["hulk"], (
            "wreck should be a hulk after the throes"
        )
        # The death walk calls DamageableObject's C SetDead (Ruling OVR-1
        # slice 4g, option A: the subclass's SetDead override is a Python
        # caller's only), so the dead flag is the engine's own.
        assert DamageableObject.IsDead(wreck), \
            "the wreck should be dead after throes expire"

        # --- Step 2: arm the wreck to represent its own prior warp-core breach
        # (the zero-crossing hook would have done this; we do it explicitly here
        # to represent the state the real engine would be in at this point).
        warp_core_breach.arm(wreck)
        # Drain the queue so the wreck is now in _breached (already detonated).
        warp_core_breach.advance(0.0)
        assert wreck in warp_core_breach.breached(), (
            "wreck must be in _breached after its own detonation"
        )

        # --- Step 3: neighbour ship breaches; wreck is in the blast radius ---
        warp_core_breach.arm(nbr)
        warp_core_breach.advance(0.0)   # must terminate; no hang

        # --- Invariant assertions ---

        # The wreck must NOT be re-armed: it appears in _breached exactly once
        # (sets cannot have duplicates, but also arm() must not queue it again).
        assert warp_core_breach.breached().count(wreck) == 1, (
            "wreck should still be in _breached, once"
        )
        assert _detonated == [wreck, nbr], "each detonated once"
        # arm() on an already-breached ship is a pure no-op: calling it again
        # must not add it to _armed.
        pre_armed_len = len(warp_core_breach.armed())
        warp_core_breach.arm(wreck)
        assert len(warp_core_breach.armed()) == pre_armed_len, (
            "arm(wreck) after detonation must not enqueue it again"
        )

        # The wreck must still be the same single hulk after the neighbour
        # breach — ship_death.begin() must not have restarted its sequence.
        assert [e["phase"] for e in _hulk_entries()] == ["hulk"], (
            "wreck must remain a single hulk entry after neighbour breach"
        )

        # What must NOT have happened is a second arm/detonate cycle on the wreck.
        # The _breached guard ensures that; the assertions above already cover it.
        # (combat.apply_hit may be called on the wreck from the neighbour's blast —
        # that is correct behaviour; what we forbid is a fresh arm() + detonate().)

    finally:
        ship_death.reset()
