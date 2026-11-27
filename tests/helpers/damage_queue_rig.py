"""A small real world for the damage-system queue tests (native App layer
Stage 9+10 Task C3; spec docs/superpowers/specs/2026-11-19-native-app-
stage9-10-design.md §6.2 C3).

The queues are native and lay their records through the host's own binding
bodies, reading the ships' rows (pose, mounts, radius, containing set), so a
duck-typed fake ship and an int "instance id" no longer reach them. Here:
real ``ShipClass`` ships (``sdk_ai_world._equipped_ship`` plus a warp core)
in one registered set "Q", real headless Galaxy instances
(``headless_models.Models``; the test SKIPS without the BC install, as every
asset-backed test does) in an owning ``fake_instances`` map, and the native
observer (``_dauntless_host.dq_set_observer``) recording every mesh query,
record and shockwave as ``(name, args)``. Our design (test plumbing).
"""
from __future__ import annotations
from tests.helpers import sub_members as _sm

import contextlib


class Rig:
    def __init__(self, mp, models):
        from tests.helpers import fake_instances
        self.mp = mp
        self.models = models
        self.instances = fake_instances.make()
        self.calls = []
        self.wear = []
        self.n = 0

    # ── ships ──────────────────────────────────────────────────────────────

    def ship(self, x=0.0, y=0.0, z=0.0, radius=2.0, core=(0.0, -0.5, 0.1),
             rot_z=None, name=None):
        """A real equipped ship at (x, y, z) in set "Q" with a warp core
        ``Core`` mounted at `core` (None: no core)."""
        import App
        from engine.appc.math import TGMatrix3, TGPoint3
        from engine.appc.subsystems import PowerSubsystem
        from tests.helpers.sdk_ai_world import _equipped_ship
        ship = _equipped_ship(x, y)
        ship.SetTranslateXYZ(x, y, z)
        ship.SetRadius(radius)
        if core is not None:
            c = PowerSubsystem("Core")
            c.SetMaxCondition(100.0)
            c.SetCondition(100.0)
            c.SetRadius(0.6)
            ship.SetPowerSubsystem(c)
            _sm.put(c, _position=TGPoint3(*core))
        if rot_z is not None:
            rot = TGMatrix3()
            rot.MakeZRotation(rot_z)
            ship.SetMatrixRotation(rot)
        App.g_kSetManager._sets["Q"].AddObjectToSet(ship, name or "S%d" % self.n)
        self.n += 1
        return ship

    def realise(self, ship):
        iid = self.models.place(ship, "galaxy")
        self.instances[ship] = iid
        return iid

    def unrealise(self, ship):
        self.instances.pop(ship, None)

    # ── what the queues did ────────────────────────────────────────────────

    def named(self, name):
        return [args for n, args in self.calls if n == name]


@contextlib.contextmanager
def rig(mp):
    """``with rig(monkeypatch) as r:`` the world up, the queues empty, the
    observer and an ``after_wear`` spy (``r.wear``: (ship, iid, has_map))
    installed; all of it torn down after."""
    import App
    import _dauntless_host as _h
    from engine.appc import internal_blast, visible_damage
    from engine.appc import warp_core_breach
    from tests.helpers import part_check
    from tests.helpers.headless_models import Models
    for m in (warp_core_breach, visible_damage, internal_blast):
        m.reset()
    pset = App.SetClass_Create()
    pset.SetName("Q")
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets["Q"] = pset
    try:
        with Models(mp) as models:
            r = Rig(mp, models)
            _h.dq_set_observer(lambda name, *args: r.calls.append((name, args)))
            # The part check: its C callers' observer in place of the C
            # after_wear, and the module patch (tests/helpers/part_check.py).
            part_check.after_wear(
                mp, lambda ship, iid, ship_instances=None: r.wear.append(
                    (ship, iid, ship_instances is not None)))
            mp.setattr("builtins.print", lambda *a, **k: None)
            yield r
    finally:
        _h.dq_set_observer(None)
        for m in (warp_core_breach, visible_damage, internal_blast):
            m.reset()
        App.g_kSetManager._sets.clear()
