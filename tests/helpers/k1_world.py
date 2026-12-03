"""THE K1 WORLD: the K1 dispatch tests' scene and its readers (moved
verbatim out of tests/unit/test_native_k1_dispatch.py, C runtime phase 2
hygiene Task 5 slice 5T, so test_k1_sdk_routes_native no longer imports a
test module). Three modules still import the dispatch module itself
(test_native_k1_no_fire, test_stage3e_property_ok,
test_native_sdk_weapon_routes): they need its recordings and scenes too.

`World` builds real ships in one set with a pinned weapon clock and records
each system's and each bank's state and the weapon event log every tick;
`_Launches` watches one arm's torpedo launches. `_norm`, `_t` and `_hx` put
values in the recordings' form; `_weapons(system)` lists a system's banks.
"""
import importlib
import json
import sys

import App

from engine import host_loop
from engine.appc import native_combat as nc
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGMatrix3, TGPoint3
from engine.core import step_memo
from tests.helpers import event_posts
from tests.helpers import game_clock
from tests.helpers import register_spy
from tests.helpers import sub_members as _sm


DT = 1.0 / 60.0


_EVENT_NAMES = {
    App.ET_WEAPON_FIRED: "fired",
    App.ET_TORPEDO_FIRED: "torpedo_fired",
    App.ET_WEAPON_FIRE_FAILED: "fire_failed",   # is ET_CANT_FIRE
    App.ET_TORPEDO_AMMO_CONSUMED: "ammo_consumed",
}


def _norm(v):
    """`v` as the recording holds it (JSON: tuples are lists)."""
    return json.loads(json.dumps(v))


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _groups(ship):
    return [g for g in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                        ship.GetTractorBeamSystem(), ship.GetTorpedoSystem())
            if g is not None]


class World:
    """Real ships in one set, a pinned weapon clock, the event log.

    `ships` is ((name, hardpoint, (x, y, z), yaw[, script]), ...). Built the
    same way as the recordings' Python runs, so labels (ship name /
    subsystem name) line up. A script (e.g. "ships.BirdOfPrey") lets
    articulation resolve the ship's hardpoint leaf, so a posed ship's part
    slots can be resolved. Fire control has no other copy than the native
    one (M3), so there is no arm to choose."""

    def __init__(self, mp, ships, tag, player=None):
        self.mp = mp        # the arm's patches (undone when the arm ends)
        nc.reset()
        nc.configure({})
        assert nc._h.combat_live()
        # The game clock itself (plan P2): the K1 session reads it in C.
        self.clock = game_clock.pin(mp, 100.0)
        self.set = App.SetClass_Create()
        self.tag = tag
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = {}
        for name, hardpoint, at, yaw, *script in ships:
            ship = App.ShipClass_Create(name)
            if script:
                ship.SetScript(script[0])
            _load_hardpoint(ship, hardpoint)
            ship.SetTranslateXYZ(*at)
            m = TGMatrix3()
            m.MakeZRotation(yaw)
            ship.SetMatrixRotation(m)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
        if player is not None:
            mp.setattr(App, "Game_GetCurrentPlayer",
                       lambda p=self.ships[player]: p)
        self.order = list(self.ships.values())
        self.systems = [g for s in self.order for g in _groups(s)]
        self.leaves = [g.GetWeapon(i) for g in self.systems
                       for i in range(g.GetNumWeapons())]
        self.labels = {}
        for s in self.order:
            self.labels[id(s)] = s.GetName()
        for g in self.systems:
            self.labels[id(g)] = "%s/%s" % (g.GetParentShip().GetName(),
                                            g.GetName())
        for w in self.leaves:
            self.labels[id(w)] = "%s/%s" % (w.GetParentSubsystem()
                                            .GetParentShip().GetName(),
                                            w.GetName())
        self.n = 0
        self.log = []
        self.events = []
        self.hooks = []
        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            kind = _EVENT_NAMES.get(evt.GetEventType())
            if kind is not None:
                self.events.append((kind, self.label(evt.GetSource()),
                                    self.label(evt.GetDestination()), self.n))
            result = _orig(evt)
            for hook in list(self.hooks):
                hook(evt)
            return result

        event_posts.observe(mp, add_event)

    def label(self, obj):
        if obj is None:
            return None
        return self.labels.get(id(obj), type(obj).__name__)

    def close(self):
        App.g_kSetManager.DeleteSet(self.tag)

    def record(self):
        """The rows. Fields are read as attributes: the weapon fields are
        owned by the C++ row since Stage 3b (spec 2026-11-13 §3). The leaf
        row's former last column -- whether a bank's offset was its
        system's `_held_offset` OBJECT (ruling P5) -- is gone: an owned
        offset reads a fresh point (spec §3.2), so no shared object exists
        (Mark's ruling 2026-11-13: drop the column, re-record)."""
        row = []
        for g in self.systems:
            f = lambda name, g=g: _sm.get(g, name, None)  # noqa: E731
            row.append((self.label(g), _t(g.IsFiring()), _t(f("_fire_held")),
                        _t(f("_force_update")),
                        _t(f("_last_weapon_idx")),
                        _t(f("_last_group_fired")),
                        _t(f("_group_fire_mode")),
                        [self.label(t) for t in (f("_target_list") or ())]))
        for w in self.leaves:
            f = lambda name, w=w: _sm.get(w, name, None)  # noqa: E731
            energy = isinstance(w, ws._EnergyWeaponFireMixin)
            tube = isinstance(w, ws.TorpedoTube)
            off = f("_target_offset")
            row.append((
                self.label(w), _t(w.IsFiring()), f("_target") is None,
                self.label(f("_target")),
                _t(_sm.get(w, '_fire_timer', 0.0)),
                _t(f("_depleted")),
                w.GetChargeLevel().hex() if energy else None,
                _t(w.GetNumReady()) if tube else None,
                None if off is None else (
                    tuple(float(c).hex() for c in (off.x, off.y, off.z))
                    if isinstance(off, TGPoint3) else repr(off)),
            ))
        self.log.append(row)

    def tick(self, before=None):
        """One host tick: weapons' own update, then the held-weapon pump in
        a combat step block (as _advance_combat runs it)."""
        self.n += 1
        self.clock[0] += DT
        if before is not None:
            before(self)
        for s in self.order:
            # Charged and reloaded by the C K0 step, ship by ship (the walk
            # this recording always ran; K1 is what it pins).
            nc.k0_weapons([s], DT)
        with step_memo.combat_step():
            host_loop._pump_held_weapons(list(self.order), DT)
        self.record()


def _t(v):
    """A value with its type, so a bool written where Python writes an int
    (or a float where it writes an int) differs; floats by .hex()."""
    if isinstance(v, float):
        return ("float", v.hex())
    return (type(v).__name__, v)


def _weapons(system):
    return [system.GetWeapon(i) for i in range(system.GetNumWeapons())]


_LAUNCH_EVENTS = {
    App.ET_TORPEDO_ENTERED_SET: "entered",
    App.ET_TORPEDO_FIRED: "torpedo_fired",
    App.ET_WEAPON_FIRED: "fired",
    App.ET_TORPEDO_AMMO_CONSUMED: "ammo_consumed",
}


def _hx(p):
    if p is None:
        return None
    if isinstance(p, TGPoint3):
        p = (p.x, p.y, p.z)
    return tuple(float(c).hex() for c in p)


class _Launches:
    """One arm's launches: every spawned torpedo (numbered in creation
    order, labelled "T<n>"), the launch events in order, and each torpedo's
    fields (`spawned`) as they were when it entered its set."""

    def __init__(self, w):
        self.w = w
        self.torps = []
        self.events = []
        self.spawned = []
        register_spy.before(w.mp, lambda torp, *a: self.torps.append(torp))
        w.hooks.append(self._hook)

    def label(self, obj):
        for i, t in enumerate(self.torps):
            if t is obj:
                return "T%d" % i
        return self.w.label(obj)

    def _hook(self, evt):
        kind = _LAUNCH_EVENTS.get(evt.GetEventType())
        if kind is None:
            return
        self.events.append((kind, self.label(evt.GetSource()),
                            self.label(evt.GetDestination()), self.w.n))
        if kind == "entered":
            self.spawned.append(self.fields(evt.GetDestination()))

    def fields(self, t):
        """Every value the spawn sets, by .hex()."""
        g = lambda name: _sm.get(t, name, None)  # noqa: E731
        return (
            self.label(t), _hx(t.GetTranslate()), _hx(_sm.get(t, '_velocity')),
            _t(g("_damage")), _t(g("_damage_radius_factor")),
            _t(g("_ttl")), _t(g("_guidance_lifetime")),
            _t(g("_guidance_initial")), _t(g("_max_angular_accel")),
            self.label(g("_target_ship")), _hx(g("_target_offset")),
            self.label(_sm.get(t, '_source_ship')),
            t.GetContainingSet() is self.w.set,
            g("_core_texture"), _t(g("_is_disruptor")),
        )
