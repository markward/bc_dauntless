"""K3 dispatch: `cb.projectiles` (projectiles.update_all) runs through the
native torpedo kernel when native combat is on (native combat phase 3, Task
5; spec docs/superpowers/specs/2026-11-01-native-combat-k3-k4-design.md
§4.3-§4.5; map docs/reference/engine/native-combat/k3-k4-map.md §A5, §A6).

Each scenario runs on fresh real ships and torpedoes with native on (K3
decides in one walk; native_combat.run_k3 applies its DONE) through the
whole combat step (host_loop._advance_combat), and is held after every tick
to its case of tests/fixtures/k3_kernel_vectors.json.gz: the reference
arm's run (K3's and K4's frozen oracles with the frozen Python damage path)
on the same scene, recorded while the two agreed (_replay;
tests/helpers/beam_vectors.py). A case holds:

- every torpedo's position, velocity, age, guidance fields and mount key
  (floats by .hex()), and whether it is still in flight;
- the step's hits (points by .hex(): those the native step applies itself,
  native damage Task 4), and every hit as its HIT_PRESENT delivers it (all
  inputs by .hex(), and whether `shield_point is point`: a hit's shield
  point is read there, native App layer Stage 3c deleted `_bubble_entry`),
  the call log in order;
- the full ordered event log (every AddEvent: type by its App name, source,
  destination, tick; a weapon hit's damage, point and normal by .hex());
- the incoming-torpedo table's velocity for each torpedo while the table is
  live (the K3 kernel writes it, Stage 3c §3.3) and its answer to
  incoming_ids.

The run must also show that K3 really ran (its run count, no refusal).
Scenarios whose outcome the reference never shared since Stage 3b (a
refusal's outcome: the torpedo flies on, or a repeat is stepped once) run
native only, with no case (_native_only).
"""
from tests.helpers import ship_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import importlib
import math
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k3_begin"),
    reason="native K3 bindings not built")

from engine import host_io  # noqa: E402
from engine import host_loop  # noqa: E402
from engine.appc import articulation  # noqa: E402
from engine.appc import collisions  # noqa: E402
from engine.appc import combat  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import part_pose  # noqa: E402
from engine.appc import part_severance  # noqa: E402
from engine.appc import physical_parents  # noqa: E402
from engine.appc import projectiles  # noqa: E402
from engine.appc import sensor_detection  # noqa: E402
from engine.appc import subsystems  # noqa: E402
from tests.helpers import oracle_subsystem_mount as osm  # noqa: E402
from engine.appc import torpedo_scan  # noqa: E402
from engine.appc.events import WeaponHitEvent  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.projectiles import Torpedo  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.core import ids  # noqa: E402
from engine.systems import frames  # noqa: E402
from tests.helpers.fight_audio import isolate_fight_audio  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402
from tests.helpers import (oracle_apply_hit,  # noqa: E402
                           oracle_k3, oracle_k4)
from tests.helpers import game_clock  # noqa: E402
from tests.helpers.k3_fight import spy_hits, spy_k3_hits  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import art_members
from tests.helpers import event_posts  # noqa: E402
from tests.helpers import driver_hooks  # noqa: E402

DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _hx(v):
    """A float or a point by .hex(); None as it is; anything else with its
    type, so True and 1 (or 0 and False) never compare equal."""
    if v is None:
        return None
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, TGPoint3):
        return tuple(float(c).hex() for c in (v.x, v.y, v.z))
    if isinstance(v, tuple) and len(v) == 3 and all(
            isinstance(c, float) for c in v):
        return tuple(c.hex() for c in v)
    return ("%s" % type(v).__name__, v)


class World:
    """Real ships in one set, a pinned weapon clock, the logs.

    `ships` is ((name, hardpoint, (x, y, z), yaw[, script]), ...), built the
    same way in both arms so labels line up. Torpedoes are labelled T1, T2,
    ... in firing order. `after_hit` hooks run after each hit's HIT_PRESENT
    is delivered (a stand-in for an ET_WEAPON_HIT handler, at the tick
    boundary as handlers are since native damage M2)."""

    def __init__(self, mp, native, ships, tag):
        nc.reset()
        nc.configure({})
        assert nc._h.combat_live()
        if not native:
            # The reference arm (Stage 3b): the kernels' frozen oracles and
            # the frozen Python damage path (oracle_apply_hit). K0 and K2
            # are the C step in both arms (their oracles are recorded and
            # deleted: hygiene slices 2.4 and 2.5).
            for oracle in (oracle_k3, oracle_k4, oracle_apply_hit):
                oracle.install(mp)
        self.native = native
        isolate_fight_audio(mp)
        # The game clock itself (plan P2, B3): the K1 session reads it in C.
        self.clock = game_clock.pin(mp, 100.0)
        # The step scan reads the Ships roster, every set in the manager
        # (native App layer Stage 11+12 Task B2): only this world's set
        # while it runs (the others are put back by close()), so the
        # roster is the world's ships, as the oracle arm's list is.
        self._others = dict(App.g_kSetManager._sets)
        App.g_kSetManager._sets.clear()
        self.set = App.SetClass_Create()
        self.tag = tag
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = {}
        for name, hardpoint, at, yaw, *script in ships:
            ship = App.ShipClass_Create(name)
            if script:      # lets articulation resolve the hardpoint leaf
                ship.SetScript(script[0])
            _load_hardpoint(ship, hardpoint)
            ship.SetTranslateXYZ(*at)
            m = TGMatrix3()
            m.MakeZRotation(yaw)
            ship.SetMatrixRotation(m)
            ship.SetRadius(3.0)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
        mp.setattr(App, "Game_GetCurrentPlayer",
                   lambda p=self.ships["Galaxy"]: p)
        self.order = list(self.ships.values())
        # The step's ships_list: the Ships roster, the world's ships in
        # set order (the native scan reads the roster itself).
        self.listed = list(self.order)
        self.instances = None
        self.labels = {id(s): s.GetName() for s in self.order}
        self.torps = []
        self.by_objid = {}
        self.n = 0
        self.log = []
        self.calls = []
        self.events = []
        self.after_hit = []
        self.scan_rows = 0      # scan velocities compared (_scan_row)
        projectiles._active.clear()
        # The incoming-torpedo table live (as the AI's incoming_ids keeps it
        # in a fight), so velocity writes reach it.
        projectiles._scan_rebuild()
        self._spy(mp)

    def _spy(self, mp):
        update_all = projectiles.update_all
        # Every hit as its HIT_PRESENT delivers it (native damage Task 4: K3
        # applies its hits with no combat.apply_hit call, and a spy ON it
        # would be obeyed -- the hits handed back), the after_hit hooks after
        # each; K3's decided hits in both arms.
        spy_hits(mp, self.calls, lambda: self.n, self.label, _hx,
                 after=[lambda: [hook(self) for hook in list(self.after_hit)]])

        def hit_row(t, ship, point, normal):
            self.calls.append((
                "hit", self.n, self.label(t), self.label(ship),
                _hx(point), _hx(normal)))

        def update_spy(dt, ships, *, ship_instances=None):
            hits = update_all(dt, ships, ship_instances=ship_instances)
            for t, ship, point, normal in hits:
                hit_row(t, ship, point, normal)
            return hits

        mp.setattr(projectiles, "update_all", update_spy)
        spy_k3_hits(mp, hit_row)

        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            row = (evt.GetEventType(), self.label(evt.GetSource()),
                   self.label(evt.GetDestination()), self.n)
            if isinstance(evt, WeaponHitEvent):
                row += (_hx(evt.GetDamage()), _hx(evt.GetHitPoint()),
                        _hx(evt.GetNormal()))
            self.events.append(row)
            return _orig(evt)

        event_posts.observe(mp, add_event)

    def label(self, obj):
        if obj is None:
            return None
        hit = self.labels.get(id(obj))
        if hit is not None:
            return hit
        name = getattr(obj, "GetName", None)
        return (type(obj).__name__, name() if callable(name) else None)

    def fire(self, src, at, vel, target=None, offset=None, ttl=None,
             damage=50.0):
        t = Torpedo()
        _sm.put(t, _source_ship=src)
        t.SetTranslateXYZ(*at)
        obj_members.put(t, _velocity=TGPoint3(*vel))
        _sm.put(t, _damage=damage)
        if ttl is not None:
            t.SetLifetime(ttl)
        if target is not None:
            _sm.put(t, _target_ship=target)
            if offset is not None:
                t.SetTargetOffset(offset)
        label = "T%d" % (len(self.torps) + 1)
        self.labels[id(t)] = label
        self.torps.append(t)
        projectiles.register(t)
        self.by_objid[t.GetObjID()] = label
        return t

    def close(self):
        for t in list(projectiles._active):
            projectiles.expire(t)
        App.g_kSetManager.DeleteSet(self.tag)
        App.g_kSetManager._sets.update(self._others)

    def _torp_row(self, t):
        p = t.GetTranslate()
        key = _sm.get(t, '_mount_key')
        if key is not None:
            key = (self.label(key[0]), _hx(key[1]), _hx(key[2]),
                   _hx(key[3]), self.label(key[4]))
        return (self.label(t), t in projectiles._active, _hx(p),
                _hx(_sm.get(t, '_velocity')), _hx(_sm.get(t, '_age')),
                _hx(_sm.get(t, '_last_seen_target_pos')),
                _hx(_sm.get(t, '_last_target_vel')), key)

    def _scan_row(self):
        """Each in-flight torpedo's incoming-torpedo scan velocity, while
        the table is live (a dirty table's rows wait for its rebuild)."""
        if _h.torpedo_registry_probe()["scan_dirty"]:
            return None
        scan = torpedo_scan.get_scan()
        out = []
        for t in projectiles._active:
            if isinstance(t, Torpedo):
                v = scan.velocity(t.GetObjID())
                out.append((self.label(t), None if v is None else _hx(
                    tuple(float(c) for c in v))))
                self.scan_rows += v is not None
        return out

    def record(self):
        row = [self._torp_row(t) for t in self.torps]
        for s in self.order:
            # The slot itself: a ship with no row refuses its C getter
            # (C runtime phase 2 Task 13); the recorder reads either way.
            row.append((self.label(s),
                        _hx(float(s.GetHull().GetCondition()))))
        row.append(("scan", self._scan_row()))
        observer = self.ships.get("Vorcha")
        if observer is not None and type(projectiles._active) is \
                projectiles._ActiveList:
            row.append(("incoming", [
                self.by_objid.get(i, i) for i in
                projectiles.incoming_ids(observer, 3600.0, None, 0)]))
        self.log.append(row)

    def tick(self, before=None):
        self.n += 1
        self.clock[0] += DT
        if before is not None:
            before(self)
        host_loop._advance_combat(list(self.listed), DT,
                                  ship_instances=self.instances,
                                  push_render_data=False)
        host_loop._combat_tick_boundary()   # as the host does (native damage)
        self.record()


def _arm(monkeypatch, native, script, ticks, ships, setup):
    with monkeypatch.context() as mp:
        w = World(mp, native, ships or GALAXY_VORCHA, "k3_%d" % native)
        try:
            if setup is not None:
                setup(w, mp)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            if native:
                w.counts = nc.counts()
                assert not _h.combat_k3_open()
        finally:
            w.close()
    assert len(w.log) == ticks
    return w


def _trace(w):
    """What the deleted comparison compared, as a fight_vectors.Trace: the
    per-tick record, the call log in order (each call's tick its second
    element) and the event log, each event type by its App name."""
    tr = fv.Trace()
    tr.per_tick("row", w.log)
    tr.stream("calls", w.calls, 1)
    tr.stream("events", [(bv.event_name(e[0]),) + tuple(e[1:])
                         for e in w.events], 3)
    return tr


def _replay(monkeypatch, script, ticks, ships=None, setup=None):
    """Run `script(world, tick)` before each of `ticks` ticks natively and
    hold the run to this test's case of
    tests/fixtures/k3_kernel_vectors.json.gz (tests/helpers/
    beam_vectors.py). A recording run fights the reference arm first (K3's
    and K4's frozen oracles with the frozen damage path). Returns (native
    world, its counts)."""
    got = {}

    def live():
        got["nat"] = _arm(monkeypatch, True, script, ticks, ships, setup)
        return _trace(got["nat"])

    def reference():
        return _trace(_arm(monkeypatch, False, script, ticks, ships, setup))

    bv.hold("k3_kernel", bv.case_name(), live, reference)
    nat = got["nat"]
    return nat, nat.counts


def _calls(world, kind):
    return [c for c in world.calls if c[0] == kind]


def _refusals(counts):
    return {k: n for k, n in counts["k3_refusals"].items() if n}


def _k3_ran(counts):
    assert counts.get("k3_runs", 0) > 0, counts
    # Stage 3b: nothing refused, no hit refused by the damage chain.
    assert _refusals(counts) == {}, counts["k3_refusals"]


def _native_only(monkeypatch, script, ticks, ships=None, setup=None):
    """`script` under native on only (a refusal's outcome the Python
    reference does not share). Returns (world, counts)."""
    with monkeypatch.context() as mp:
        w = World(mp, True, ships or GALAXY_VORCHA, "k3_native_only")
        try:
            if setup is not None:
                setup(w, mp)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            counts = nc.counts()
            assert not _h.combat_k3_open()
        finally:
            w.close()
    return w, counts


GALAXY_VORCHA = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
                 ("Vorcha", "vorcha", (10.0, 120.0, 8.0), math.pi))
# With ship scripts: articulation resolves the hardpoint leaves, so a posed
# target's part slots can be resolved (and its steer point is native).
SCRIPTED_GALAXY_VORCHA = (
    ("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0, "ships.Galaxy"),
    ("Vorcha", "vorcha", (10.0, 120.0, 8.0), math.pi, "ships.Vorcha"))
#: A Bird of Prey between them, across the shots' path.
BOP_IN_THE_PATH = SCRIPTED_GALAXY_VORCHA + (
    ("BoP", "birdofprey", (10.0, 40.0, 8.0), 0.0, "ships.BirdOfPrey"),)
#: The steer-point ASK reasons a posed target with a current slot must
#: never give.
_POSED_STEER_REASONS = ("posed_target", "part_stale", "mount_stale")


def _steer_reasons(counts, names):
    why = counts["k3_steer_reasons"]
    return sum(why.get(n, 0) for n in names)


def _move_vorcha(w, t):
    """The Vor'cha drifts: its velocity feeds the guided torpedoes' lead."""
    v = w.ships["Vorcha"]
    vel = TGPoint3(1.5, -0.75 + 0.01 * t, 0.5)
    p = v.GetWorldLocation()
    v.SetTranslateXYZ(p.x + vel.x * DT, p.y + vel.y * DT, p.z + vel.z * DT)
    v.SetVelocity(vel)


def _volley(w, t):
    g, v = w.ships["Galaxy"], w.ships["Vorcha"]
    _move_vorcha(w, t)
    if t == 0:
        w.fire(g, (0.5, 4.0, 0.0), (2.0, 59.0, 3.0), target=v)
        w.fire(g, (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0), target=v,
               offset=v.GetShields().GetPosition())
        w.fire(g, (0.0, 4.0, 0.5), (0.0, 60.0, 0.0))          # dumbfire
        w.fire(g, (0.0, 4.0, -0.5), (25.0, 50.0, -5.0), target=v)
    elif t == 30:
        w.fire(v, (10.0, 115.0, 8.0), (0.0, -60.0, 0.0), target=g,
               offset=g.GetShields().GetPosition())
        w.fire(v, (11.0, 115.0, 8.0), (1.0, -60.0, 2.0), target=g)


# ── Scenarios ────────────────────────────────────────────────────────────────

def test_volley_matches(monkeypatch):
    """Guided shots (one at a subsystem offset), a dumbfire and a wide shot
    that turns, from both ships at a drifting target: steer, advance, hit."""
    nat, counts = _replay(monkeypatch, _volley, 200)
    assert _calls(nat, "hit") and _calls(nat, "hit_present")
    assert any(e[0] == App.ET_WEAPON_HIT for e in nat.events)
    assert any(e[0] == App.ET_TORPEDO_EXITED_SET for e in nat.events)
    assert nat.scan_rows > 0
    _k3_ran(counts)
    # The offset shots' mounts attributed natively (round trips, Task 4).
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] >= 2, counts


def test_ttl_and_hit_expire_order(monkeypatch):
    """One tick ends a TTL shot and a hit shot fired BEFORE it: both
    EXITED_SET events come TTL first, then the hit, then its WEAPON_HIT."""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            p = v.GetWorldLocation()
            w.fire(g, (p.x, p.y - 6.5, p.z), (0.0, 60.0, 0.0))     # hits
            w.fire(g, (-50.0, 0.0, 0.0), (0.0, 60.0, 0.0), ttl=DT * 3.5)

    nat, counts = _replay(monkeypatch, script, 6)
    exits = [e for e in nat.events if e[0] == App.ET_TORPEDO_EXITED_SET]
    assert [(e[1], e[3]) for e in exits] == [("T2", 4), ("T1", 4)], exits
    order = [e[0] for e in nat.events if e[3] == 4]
    assert order.index(App.ET_WEAPON_HIT) > order.index(
        App.ET_TORPEDO_EXITED_SET), order
    _k3_ran(counts)


def _shield_box(w, mp):
    ship_members.put(w.ships["Vorcha"], _shield_hull_box=((0.0, 0.5, 0.0), (1.2, 2.5, 0.6)))


def test_bubble_hit_point_is_shield_point(monkeypatch):
    """A shot into a raised bubble detonates ON it: the hit's point and its
    shield_point are ONE object as its HIT_PRESENT delivers them (the
    fallback tier, headless), in both arms."""

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            p = v.GetWorldLocation()
            w.fire(g, (p.x + 0.2, p.y - 12.0, p.z), (0.0, 60.0, 0.0))

    nat, counts = _replay(monkeypatch, script, 20, setup=_shield_box)
    assert len(_calls(nat, "hit")) == 1
    (applied,) = _calls(nat, "hit_present")
    assert applied[9] is not None and applied[10] is True, applied
    _k3_ran(counts)


def test_handler_launch_moves_next_tick(monkeypatch):
    """A torpedo launched by a hit's handler (at the hit's delivery, after
    the step) is not moved until the next tick, in both arms."""

    def setup(w, mp):
        def launch(world):
            if not world.__dict__.get("launched"):
                world.launched = world.n
                v, g = world.ships["Vorcha"], world.ships["Galaxy"]
                world.fire(v, (10.0, 110.0, 8.0), (0.0, -60.0, 0.0),
                           target=g)
        w.after_hit.append(launch)

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            p = v.GetWorldLocation()
            w.fire(g, (p.x, p.y - 6.0, p.z), (0.0, 60.0, 0.0))

    nat, counts = _replay(monkeypatch, script, 30, setup=setup)
    n = nat.launched
    t2 = [r for r in nat.log[n - 1] if r[0] == "T2"][0]
    assert t2[2] == _hx((10.0, 110.0, 8.0)) and t2[4] == _hx(0.0), t2
    t2_next = [r for r in nat.log[n] if r[0] == "T2"][0]
    assert t2_next[2] != t2[2]
    _k3_ran(counts)


def test_a_plain_list_active_runs_natively(monkeypatch):
    """`_active` replaced by a plain list (tests do it): nothing keeps its
    rows in step, so the driver rebuilds the table every step and the
    kernel decides, equal to Python (Stage 3b §4.6: no stand-down)."""

    def setup(w, mp):
        mp.setattr(projectiles, "_active", [])

    nat, counts = _replay(monkeypatch, _volley, 60, setup=setup)
    assert any(r[1] for r in nat.log[-1] if str(r[0]).startswith("T"))
    assert counts["k3_runs"] == 60, counts
    _k3_ran(counts)


def _patched_fn(module, name):
    real = getattr(module, name)

    def setup(w, mp):
        mp.setattr(module, name, lambda *a, **k: real(*a, **k))
    return setup


# Every function (and constant) K3 stands in for (map §A8.3.9): a patch of
# one leaves the step native (Part A, phase 6 A3). (projectiles' own
# _guide, _steer_point, _target_visible, _broadphase and _shifted went with
# the Python step, Stage 3b: tests/helpers/oracle_k3.py; and
# subsystems.target_offset_world left engine/ in hygiene slice 2.0, so it
# has no engine name to patch: tests/helpers/oracle_subsystem_mount.py.)
_SNAPSHOT_FUNCTIONS = (
    (combat, "sphere_hit"), (combat, "_resolve_hit_point"),
    (combat, "shield_bubble_entry"), (combat, "shields_block"),
    (combat, "bubble_bound_radius"), (combat, "ray_sphere_entry"),
    (combat, "cloak_shields_suspended"), (combat, "_hull_box_for"),
    (combat, "_body_frame_delta"), (collisions, "world_radius"),
    (frames, "offset_between"), (frames, "containing_set"),
    (frames, "shifted"), (subsystems, "_is_offline"),
    (part_severance, "authored_mount_subsystem"),
    (part_severance, "_mounted_subsystems"),
    (sensor_detection, "can_detect"), (host_io, "ray_trace_mesh"),
    (ids, "implements"),
)


@pytest.mark.parametrize("module, name", _SNAPSHOT_FUNCTIONS,
                         ids=["%s.%s" % (m.__name__, n)
                              for m, n in _SNAPSHOT_FUNCTIONS])
def test_a_patched_stood_in_function_is_not_honoured(
        monkeypatch, module, name):
    _nat, counts = _replay(monkeypatch, _volley, 12,
                           setup=_patched_fn(module, name))
    _k3_ran(counts)


@pytest.mark.parametrize("module, name, value", (
    (projectiles, "_LEAD_ACCEL_K", 0.25),
    (sensor_detection, "ENHANCED_SENSOR_CONTEST",
     not sensor_detection.ENHANCED_SENSOR_CONTEST),
), ids=["_LEAD_ACCEL_K", "ENHANCED_SENSOR_CONTEST"])
def test_a_changed_constant_reaches_the_kernel_when_pushed(
        monkeypatch, module, name, value):
    """A constant the kernel was pushed at resync, changed since and
    re-pushed (push_globals): the step stays native and matches Python's
    with the new value. (Changed and NOT pushed, the kernel keeps the old
    one: Part A, phase 6 A3, there is no snapshot compare.)"""

    def setup(w, mp):
        mp.setattr(module, name, value)
        if module is projectiles:
            # The reference arm's frozen oracle holds its own copy of the
            # constant (tests/helpers/oracle_k3.py): changed with it.
            mp.setattr(oracle_k3, name, value)
        nc.push_globals()

    _nat, counts = _replay(monkeypatch, _volley, 12, setup=setup)
    _k3_ran(counts)


def test_a_foreign_ship_velocity_getter_is_not_honoured(monkeypatch):
    """GetVelocityTG (the target's lead) is read from the mirror: a ship
    class resolving it to non-engine code leaves the step native (Part A,
    phase 6 A3; the static override guard still covers ENGINE classes)."""

    def setup(w, mp):
        real = ShipClass.GetVelocityTG
        mp.setattr(ShipClass, "GetVelocityTG",
                   lambda self: real(self))

    _nat, counts = _replay(monkeypatch, _volley, 12, setup=setup)
    _k3_ran(counts)


def test_a_torpedo_subclass_overriding_translate_is_not_honoured(
        monkeypatch):
    """A torpedo whose class overrides GetTranslate (a mod's subclass): the
    kernel reads the store's position regardless (Part A, phase 6 A3), so
    the step stays native (the override here returns the store's)."""

    class OddTorpedo(Torpedo):
        def GetTranslate(self):
            return Torpedo.GetTranslate(self)

    def script(w, t):
        if t == 0:
            g = w.ships["Galaxy"]
            odd = OddTorpedo()
            _sm.put(odd, _source_ship=g)
            odd.SetTranslateXYZ(0.0, 4.0, 0.0)
            obj_members.put(odd, _velocity=TGPoint3(0.0, 60.0, 0.0))
            w.labels[id(odd)] = "T1"
            w.torps.append(odd)
            projectiles.register(odd)
            w.by_objid[odd.GetObjID()] = "T1"

    _nat, counts = _replay(monkeypatch, script, 10)
    _k3_ran(counts)


def test_forced_part_pose_target_steers_natively(monkeypatch):
    """Shots at a subsystem of a ship with a part forced off its NIF pose
    (no mount on it: the slot reads "no part", the offset itself): the
    first guided tick attributes the mount natively (round trips, Task 4;
    was an ASK steer_point), and the steer point is the kernel's. (Was
    test_posed_target_asks_and_matches -- an ASK steer_point every guided
    tick -- before posed parts went native.)"""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            articulation.force_part_pose(
                g, "probe part",
                part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0))
            w.fire(v, (10.0, 115.0, 8.0), (0.0, -60.0, 0.0), target=g,
                   offset=g.GetShields().GetPosition())
            w.fire(v, (11.0, 115.0, 8.0), (2.0, -60.0, 1.0), target=g)

    nat, counts = _replay(monkeypatch, script, 130,
                          ships=SCRIPTED_GALAXY_VORCHA)
    assert _calls(nat, "hit")
    _k3_ran(counts)
    # The one offset shot attributed natively; no steer ASK at all.
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] == 1, counts
    assert counts["k3_posed_steers"] > 30, counts
    assert _steer_reasons(counts, _POSED_STEER_REASONS) == 0, counts


def test_write_log_keeps_scan_velocity(monkeypatch):
    """A guided shot's velocity reaches the incoming-torpedo table at DONE
    (the kernel writes the scan row itself, Stage 3c §3.3) exactly as the
    `_velocity` setter does in the reference arm: every torpedo's scan
    velocity and the table's incoming_ids answers compare per tick, and
    both shots' turned velocities reach it in the native arm; the Bird of
    Prey's shot guided from its row (Stage 3b, §4.3). Until Stage 11+12
    Task B2 the Bird of Prey was in the set but left out of ships_list;
    the scan now reads the Ships roster, where every ship of a managed set
    is (as the host's list always had it), so both arms list it. A target
    outside the scan is test_native_k3_bindings'
    test_the_scan_frames_a_target_outside_it."""

    def script(w, t):
        _move_vorcha(w, t)
        if t == 0:
            g, v, b = (w.ships["Galaxy"], w.ships["Vorcha"],
                       w.ships["Bop"])
            w.fire(g, (0.0, 4.0, 0.0), (6.0, 59.0, 2.0), target=v)
            w.fire(g, (0.0, -4.0, 0.0), (5.0, -59.0, 1.0), target=b)

    ships = GALAXY_VORCHA + (("Bop", "birdofprey", (-20.0, -150.0, 5.0),
                              0.0),)
    nat, counts = _replay(monkeypatch, script, 90, ships=ships)
    launch = {"T1": _hx((6.0, 59.0, 2.0)), "T2": _hx((5.0, -59.0, 1.0))}
    turned = {lbl for row in nat.log for r in row
              if r[0] == "scan" and r[1] is not None
              for lbl, v in r[1] if v is not None and v != launch.get(lbl)}
    assert {"T1", "T2"} <= turned, turned
    _k3_ran(counts)


def test_a_plain_instances_dict_runs_natively(monkeypatch):
    """`ship_instances` that is not a TrackedInstances: its table is sent
    every step and the kernel decides, as K2's (Stage 3b §4.6)."""

    def setup(w, mp):
        w.instances = {}

    _nat, counts = _replay(monkeypatch, _volley, 20, setup=setup)
    assert counts["k3_runs"] == 20, counts
    _k3_ran(counts)


def test_a_duplicate_torpedo_is_stepped_once(monkeypatch):
    """A torpedo in `_active` twice (Python advances it twice a tick): the
    table holds it once, so the kernel steps it once and refuses the
    repeated entry (`table`), every tick until it is gone; the other
    torpedo still steps every tick. Native only: Python's reference steps the
    repeat twice."""

    def script(w, t):
        g = w.ships["Galaxy"]
        if t == 0:
            w.dup = w.fire(g, (40.0, 0.0, 0.0), (0.0, 0.0, 30.0))
            projectiles._active.append(w.dup)
            w.fire(g, (0.0, 4.0, 0.0), (1.0, 60.0, 0.0),
                   target=w.ships["Vorcha"])
        elif t == 10:
            projectiles._active.remove(w.dup)     # one copy left

    nat, counts = _native_only(monkeypatch, script, 20)
    assert counts["k3_runs"] == 20, counts
    assert _refusals(counts) == {"table": 10}, counts["k3_refusals"]
    # Stepped once a tick: 20 ticks at 30 GU/s along z.
    z = 0.0
    for _ in range(20):
        z = z + 30.0 * DT
    row = [r for r in nat.log[-1] if r[0] == "T1"][0]
    assert row[2] == _hx(TGPoint3(40.0, 0.0, z)), row
    age = 0.0
    for _ in range(20):
        age += DT
    t2 = [r for r in nat.log[-1] if r[0] == "T2"][0]
    assert t2[1] is True and t2[4] == _hx(age), t2    # stepped every tick


def test_update_all_outside_a_step_scans_itself(monkeypatch):
    """update_all called outside a combat step (no current step scan for
    this ships_list): the driver takes the scan itself and K3 runs."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_noscan")
        try:
            _volley(w, 0)
            projectiles.update_all(DT, list(w.order))
        finally:
            nc.clear_step()
            w.close()
    c = nc.counts()
    assert c["k3_runs"] == 1 and _refusals(c) == {}, c


def test_a_stale_native_scan_is_retaken(monkeypatch):
    """`_step` is this step's scan, but the native step state was
    re-scanned since (its serial no longer matches): the driver re-scans
    (the tick's held roster read) before the kernel walks it."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_stale")
        try:
            _volley(w, 0)
            st = nc.step_scan()
            assert st.ok
            _h.combat_step_scan(nc._kind("Object"), nc._KIND_SHIFT)
            assert _h.combat_step_serial() != st.serial
            projectiles.update_all(DT, w.listed)
            c = nc.counts()
            assert c["k3_runs"] == 1 and _refusals(c) == {}, c
            held = _h.test_step_state()["step"]
            assert held is not st and held.ships is st.ships
            assert _h.combat_step_dump()["ships"] == [
                handle_of(s) for s in w.listed]
        finally:
            nc.clear_step()
            w.close()


def test_step_scan_rebuilds_a_dirty_torpedo_table(monkeypatch):
    """A dirty torpedo table is rebuilt at the top of step_scan, BEFORE the
    native scan checks the rows, so every torpedo's set is in the step's
    sets and framed at scan time (not asked for one by one later)."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_dirty_scan")
        try:
            _volley(w, 0)
            nc.torpedo_table_mark_dirty()
            assert nc._h.torpedo_table_is_dirty()
            st = nc.step_scan()
            assert st.ok
            assert not nc._h.torpedo_table_is_dirty()
            assert list(_h.combat_torp_handles()) == [
                t.__dict__["_k3_row"] for t in projectiles._active]
        finally:
            nc.clear_step()
            w.close()


def test_step_scan_frames_a_torpedo_the_table_rebuild_adds(monkeypatch):
    """CC-5 (step_scan's order, T20 slice 20-I2b): the torpedo table is
    made current BEFORE the native scan reads its rows. A torpedo the table
    has no row for yet (a plain `_active`, so nothing keeps the rows in
    step) in a set no ship is in: its set is in the step's sets only when
    the rebuild came first."""
    from engine.appc.sets import SetClass
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_table_first")
        try:
            mp.setattr(projectiles, "_active", [])
            far = SetClass()
            far.SetName("K3TableFar")
            t = w.fire(w.ships["Galaxy"], (0.0, 4.0, 0.0), (0.0, 60.0, 0.0))
            w.set.RemoveObjectFromSet(t.GetName())
            far.AddObjectToSet(t, t.GetName())
            assert "_k3_row" not in t.__dict__
            nc.clear_step()
            st = nc.step_scan()
            assert "_k3_row" in t.__dict__
            assert handle_of(far) in st.sets, st.sets
        finally:
            nc.clear_step()
            w.close()


def test_the_k3_driver_drains_then_takes_the_scan_then_the_table(
        monkeypatch):
    """CC-5 (THE K3 STEP's order, T20 slice 20-I2b): THE DRAIN first, then
    THE CURRENT SCAN (re-taken here: none is held), whose part resolve
    still sees the table dirty -- the driver makes the table current AFTER
    the scan is taken. The drain (C since T20 slice 20-F2, combat_drain.h)
    is seen through a queued record's own writer, which K3's drain runs
    (gated on the drain's C site counter); the resolve is the scan's own
    (gated on its C site counter)."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_order")
        try:
            _volley(w, 0)
            nc.clear_step()
            events = []
            real_resolve = nc.resolve_stale_part_slots
            at = _h.test_part_resolve_sites()["step_scan"]
            drained_at = _h.test_drain_sites()["k3"]

            class _Owner:
                pass
            owner = _Owner()

            def drain(o, a):
                if _h.test_drain_sites()["k3"] > drained_at:
                    events.append(("drain",))
            _h.offmain_defer_call(owner, drain, None, "k3_order")

            def resolve(ships):
                if _h.test_part_resolve_sites()["step_scan"] > at:
                    events.append(("resolve",
                                   _h.torpedo_table_is_dirty()))
                return real_resolve(ships)
            driver_hooks.hook(mp, "parts.resolve_stale", resolve)
            nc.torpedo_table_mark_dirty()
            assert nc.run_k3(DT, w.listed, None) == []
            assert events == [("drain",), ("resolve", True)], events
            assert not _h.torpedo_table_is_dirty()
            assert nc.counts()["k3_runs"] == 1
        finally:
            nc.clear_step()
            w.close()


def test_the_k3_driver_expires_before_it_applies_the_hits(monkeypatch):
    """CC-5 (THE K3 STEP's order): every expiry of a step (TTL first, then
    the hit shots: their ET_TORPEDO_EXITED_SET posts, seen by the TEST-ONLY
    post observer) comes before the step's hits are applied (the driver's
    "k3.apply_hits" hook point), and the hits' step-memo forget comes after
    the apply (step_memo.forget_tables by name)."""
    from engine.core import step_memo
    log = []

    def setup(w, mp):
        def exited(evt, _orig):
            if evt.GetEventType() == App.ET_TORPEDO_EXITED_SET:
                log.append(("exited", w.n, w.label(evt.GetDestination())))
            return _orig(evt)
        event_posts.observe(mp, exited)
        inner = driver_hooks.current("k3.apply_hits") or \
            _h.combat_k3_apply_hits

        def apply(pulse):
            log.append(("apply", w.n))
            return inner(pulse)
        driver_hooks.hook(mp, "k3.apply_hits", apply)
        real_forget = step_memo.forget_tables

        def forget():
            log.append(("forget", w.n))
            return real_forget()
        mp.setattr(step_memo, "forget_tables", forget)

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            p = v.GetWorldLocation()
            w.fire(g, (p.x, p.y - 6.5, p.z), (0.0, 60.0, 0.0))     # hits
            w.fire(g, (-50.0, 0.0, 0.0), (0.0, 60.0, 0.0), ttl=DT * 3.5)

    _nat, counts = _native_only(monkeypatch, script, 6, setup=setup)
    tick = [e for e in log if e[1] == 4 and e[0] != "forget"]
    assert tick == [("exited", 4, "T2"), ("exited", 4, "T1"),
                    ("apply", 4)], log
    at = log.index(("apply", 4))
    assert ("forget", 4) in log[at:], log
    assert counts["k3_native_hits"] == 1, counts


def test_every_expired_handle_is_read_before_any_expire(monkeypatch):
    """CC-5 (THE K3 STEP): every expired handle is turned into its torpedo
    BEFORE the first expire(). Two shots expire on one tick; the first's
    ET_TORPEDO_EXITED_SET (seen as posted, a stand-in for a handler)
    expires the second itself, which frees its row: the driver still holds
    the second torpedo, whose own expire() is then a no-op, and the step
    completes."""
    log = []

    def setup(w, mp):
        def exited(evt, _orig):
            r = _orig(evt)
            if evt.GetEventType() == App.ET_TORPEDO_EXITED_SET:
                t = evt.GetDestination()
                log.append((w.n, w.label(t)))
                if w.label(t) == "T1" and w.torps[1] in projectiles._active:
                    projectiles.expire(w.torps[1])
            return r
        event_posts.observe(mp, exited)

    def script(w, t):
        g = w.ships["Galaxy"]
        if t == 0:
            w.fire(g, (-50.0, 0.0, 0.0), (0.0, 60.0, 0.0), ttl=DT * 2.5)
            w.fire(g, (-60.0, 0.0, 0.0), (0.0, 60.0, 0.0), ttl=DT * 2.5)

    _nat, counts = _native_only(monkeypatch, script, 5, setup=setup)
    assert [e for e in log if e[1] in ("T1", "T2")] == [(3, "T1"), (3, "T2")]
    assert counts["k3_runs"] >= 3, counts


def test_the_walks_refusals_are_logged_before_the_expiries(monkeypatch):
    """CC-5 (THE K3 STEP): the walk's refusals counted for the first time
    are logged (THE ONCE TABLE, C: its TEST-ONLY observer) BEFORE the step's
    expiries: at the `table` refusal's line (a torpedo listed twice) the
    shot expiring on that same step is still in flight."""
    seen = []

    def setup(w, mp):
        from tests.helpers import once_log

        def log_once(key, message):
            if key == ("k3_refusal", "table"):
                seen.append(w.ttl in projectiles._active)
        once_log.observe(mp, log_once)

    def script(w, t):
        g = w.ships["Galaxy"]
        if t == 0:
            w.dup = w.fire(g, (40.0, 0.0, 0.0), (0.0, 0.0, 30.0))
            projectiles._active.append(w.dup)
            w.ttl = w.fire(g, (-50.0, 0.0, 0.0), (0.0, 60.0, 0.0),
                           ttl=DT * 0.5)

    _nat, counts = _native_only(monkeypatch, script, 2, setup=setup)
    assert seen == [True], seen
    assert counts["k3_refusals"]["table"] >= 1, counts


def test_step_scan_cleared_after_the_step(monkeypatch):
    """The step's scan (holding ships_list) does not outlive the step."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_clear")
        try:
            w.tick(before=lambda w: _volley(w, 0))
            assert _h.test_step_state()["step"] is None
            assert nc.counts()["k3_runs"] == 1
        finally:
            w.close()


def test_step_scan_cleared_when_update_all_raises(monkeypatch):
    """host_loop's try/finally: an exception from projectiles.update_all
    inside the combat step still drops the step's scan (it holds
    ships_list) and empties the native step state."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_raise_step")
        try:
            _volley(w, 0)
            seen = []

            def boom(dt, ships, *, ship_instances=None):
                seen.append(_h.test_step_state()["step"])
                raise ZeroDivisionError("boom")
            mp.setattr(projectiles, "update_all", boom)
            with pytest.raises(ZeroDivisionError):
                host_loop._advance_combat(list(w.listed), DT,
                                          push_render_data=False)
            assert seen and seen[0] is not None and seen[0].ok
            assert _h.test_step_state()["step"] is None
            assert not _h.combat_step_dump()["taken"]
        finally:
            w.close()


def test_mission_swap_clears_the_step_scan(monkeypatch):
    """HostController._drain_pending_swap drops a step scan left over from
    the old mission (it holds the old ships_list)."""
    from engine.host_loop import HostController, MissionSession

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_swap")
        try:
            assert nc.step_scan().ok
            assert _h.combat_step_dump()["taken"]
            h = HostController()
            h.renderer = _FakeRenderer()
            h.loader = _StubLoader()
            h.session = MissionSession(mission_name="prev")
            h.swap_mission("Next.Mission")
            h._drain_pending_swap()
            assert _h.test_step_state()["step"] is None
            assert not _h.combat_step_dump()["taken"]
        finally:
            w.close()


def test_a_targets_raising_getter_is_never_called(monkeypatch):
    """A target whose GetVelocityTG raises (a mod's override): the walk
    reads the target's row and never calls it (the Appc contract; no Python
    runs mid-walk), so the step completes. (Until Stage 11+12 Task B2 it
    was outside ships_list; the scan now reads the Ships roster, which
    lists it.)"""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_raise")
        try:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            stray = ShipClass()
            stray.SetName("Stray")
            stray.SetTranslateXYZ(0.0, 50.0, 0.0)
            w.set.AddObjectToSet(stray, "Stray")

            def boom():
                raise ZeroDivisionError("boom")
            stray.GetVelocityTG = boom
            first = w.fire(g, (0.0, 4.0, 0.0), (0.0, 60.0, 0.0), target=v)
            second = w.fire(g, (1.0, 4.0, 0.0), (0.0, 60.0, 0.0),
                            target=stray)
            before = _hx(first.GetTranslate())
            nc.step_scan()
            assert projectiles.update_all(DT, w.listed) == []
            assert not _h.combat_k3_open()
            assert _hx(first.GetTranslate()) != before
            assert _sm.get(second, '_age') == DT
            assert _refusals(nc.counts()) == {}
            w.set.RemoveObjectFromSet("Stray")
        finally:
            nc.clear_step()
            w.close()


def test_a_kernel_error_abandons_and_reraises(monkeypatch):
    """An exception from the walk (a protocol error) abandons the session
    and propagates; nothing was applied (the kernel writes at DONE)."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_kernel_raise")
        try:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            first = w.fire(g, (0.0, 4.0, 0.0), (0.0, 60.0, 0.0), target=v)
            before = _hx(first.GetTranslate())

            def boom():
                raise RuntimeError("combat K3: protocol")
            # The driver is C (T20 slice 20-I2b): its "k3.next" hook point
            # stands where it called combat_k3_next.
            driver_hooks.hook(mp, "k3.next", boom)
            nc.step_scan()
            with pytest.raises(RuntimeError, match="protocol"):
                projectiles.update_all(DT, w.listed)
            assert not _h.combat_k3_open()
            assert _hx(first.GetTranslate()) == before
            assert _sm.get(first, '_age') == 0.0
        finally:
            nc.clear_step()
            w.close()


def test_exception_right_after_begin_leaves_no_open_session(monkeypatch):
    """An exception right after combat_k3_begin opened the session (the C
    driver's fault point "k3.after_begin", at the top of the walk's own try,
    cxx_errors.h THE FAULT SEAM; T20 slice 20-I2b) must not leak an open
    session -- every later begin would throw. The next step runs through K3
    as normal."""
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_begin_raise")
        try:
            _volley(w, 0)
            _h.cxx_set_fault("k3.after_begin", "boom")
            nc.step_scan()
            try:
                with pytest.raises(RuntimeError, match="boom"):
                    projectiles.update_all(DT, w.listed)
            finally:
                _h.cxx_set_fault(None)
                nc.clear_step()
            assert not _h.combat_k3_open()
            runs = nc.counts().get("k3_runs", 0)
            w.tick()
            assert not _h.combat_k3_open()
            assert nc.counts()["k3_runs"] == runs + 1, nc.counts()
        finally:
            w.close()


def test_reset_clears_step_and_k3_state(monkeypatch):
    with monkeypatch.context() as mp:
        w = World(mp, True, GALAXY_VORCHA, "k3_reset")
        try:
            _volley(w, 0)
            nc.step_scan()
            before = _h.combat_step_serial()
            nc.reset()
            assert _h.test_step_state()["step"] is None
            assert _h.combat_step_serial() != before
            assert not _h.combat_step_dump()["taken"]
            c = nc.counts()
            assert c["k3_runs"] == 0
            assert all(n == 0 for n in c["k3_refusals"].values())
            assert all(n == 0 for n in c["scan_excluded"].values())
        finally:
            w.close()


def test_available_needs_the_k3_and_step_bindings(monkeypatch):
    for name in ("combat_step_scan", "combat_k4_eligible", "combat_k3_begin",
                 "combat_step_serial"):
        with monkeypatch.context() as mp:
            mp.delattr(_h, name)
            assert not (not nc.missing_bindings()), name
    assert (not nc.missing_bindings())


# ── Posed parts (native-combat posed parts, Task 4) ─────────────────────────


def test_posed_target_steer_point_native(monkeypatch):
    """Shots locked on a Bird of Prey's wing cannons with the wings swung
    for cruise: each shot's mount attributed natively (round trips, Task 4;
    was one ASK each), the steer point is the posed mount, computed
    natively -- per tick equal to Python."""
    moved = []

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            cannons = bop.GetPulseWeaponSystem()
            for i, vel in ((0, (0.0, -60.0, 0.0)), (1, (1.0, -60.0, 0.5))):
                cannon = cannons.GetWeapon(i)
                p = cannon.GetPosition()
                q = articulation.part_transform_point(
                    bop, (p.x, p.y, p.z),
                    prop=physical_parents.property_of(cannon))
                moved.append(tuple(q) != (p.x, p.y, p.z))
                w.fire(v, (10.0 + i, 115.0, 8.0), vel, target=bop,
                       offset=cannon.GetPosition())

    nat, counts = _replay(monkeypatch, script, 130,
                          ships=BOP_IN_THE_PATH)
    assert moved and all(moved), moved
    assert any(c[3] == "BoP" for c in _calls(nat, "hit")), nat.calls
    _k3_ran(counts)
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] == 2, counts
    assert counts["k3_posed_steers"] > 30, counts
    assert _steer_reasons(counts, _POSED_STEER_REASONS) == 0, counts


def test_a_stale_slot_is_refused_part_stale(monkeypatch):
    """With no step boundary resolving the slots, the posed target's mount
    slot stays unresolved: the steer point is refused (steer_point, counted
    part_stale) every guided tick and the torpedo flies on -- never a stale
    part read, never a Python steer. Native only: the Python reference
    steers and hits."""
    # No step boundary resolves: the drivers' sweep replaced at its
    # interpose point (the C sweep is called directly, T20 slice 20-I3a).
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", lambda ships: None)

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            cannon = bop.GetPulseWeaponSystem().GetWeapon(0)
            w.fire(v, (10.0, 115.0, 8.0), (0.0, -60.0, 0.0), target=bop,
                   offset=cannon.GetPosition())

    nat, counts = _native_only(monkeypatch, script, 130,
                               ships=BOP_IN_THE_PATH)
    why = counts["k3_steer_reasons"]
    assert why.get("part_stale", 0) > 30, counts
    assert why.get("posed_target", 0) == 0, counts
    assert counts["k3_posed_steers"] == 0, counts
    assert counts["k3_refusals"]["steer_point"] == why["part_stale"], counts
    assert not any(c[3] == "BoP" for c in _calls(nat, "hit")), nat.calls


# ── Manual Aim on a posed target (posed parts, Task 4b) ──────────────────────


def _wing_pick(bop, part="left wing", frac=(0.5, 0.5, 0.5)):
    """A Manual Aim pick on a Bird of Prey wing: a point inside that part's
    box the box rule gives to it, and no subsystem's mount (so _RESOLVE
    finds none and the pick is authored=False)."""
    from engine.appc import part_severance
    lo, hi = articulation.part_boxes_for("birdofprey")[part]
    p = tuple(a + f * (b - a) for a, b, f in zip(lo, hi, frac))
    assert art_members.live_part(bop, None, p, False, None) == part, p
    assert part_severance.authored_mount_subsystem(bop, p) is None, p
    return p


def _manual_moved(bop, p):
    return tuple(articulation.part_transform_point(bop, p,
                                                   authored=False)) != p


def test_manual_aim_on_posed_target_steers_natively(monkeypatch):
    """Torpedoes the Vor'cha fired at its Manual Aim pick on a Bird of
    Prey's wing (no mount there: `_mount_key` attributes None): once
    attributed, the steer point is the pick as a plain body point (fire
    control native only, M5), natively."""
    moved = []

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            v.SetTarget(bop)
            p = _wing_pick(bop)
            moved.append(_manual_moved(bop, p))
            v.set_manual_target_offset(TGPoint3(*p))
            for i, vel in ((0, (0.0, -60.0, 0.0)), (1, (1.0, -60.0, 0.5))):
                w.fire(v, (10.0 + i, 115.0, 8.0), vel, target=bop,
                       offset=TGPoint3(*p))

    nat, counts = _replay(monkeypatch, script, 130,
                          ships=BOP_IN_THE_PATH)
    assert moved and all(moved), moved
    assert any(c[3] == "BoP" for c in _calls(nat, "hit")), nat.calls
    _k3_ran(counts)
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] == 2, counts
    assert counts["k3_posed_steers"] > 30, counts
    assert _steer_reasons(counts, _POSED_STEER_REASONS) == 0, counts


def test_picked_spot_steers_at_body_point_natively(monkeypatch):
    """Fire control native only, M5 ("we dont need torpedoes to track
    articulated parts moving mid flight"): torpedoes fired at a picked spot
    on a Bird of Prey's wing (no mount) while the wings are at cruise; the
    wings then go back to the NIF pose and later to warp. Each shot steers
    at the pick as a plain body point for its whole flight -- natively, with
    no steer ASK -- and per tick equal to Python. A shot locked on a wing
    cannon (a mount) in the same scene still follows the wing."""
    seen = {}

    def script(w, t):
        v, bop = w.ships["Vorcha"], w.ships["BoP"]
        if t == 0:
            articulation.force_pose(bop, "cruise")
            p = _wing_pick(bop)
            seen["p"] = p
            # The box rule would move it at cruise: the test is not vacuous.
            seen["moved"] = _manual_moved(bop, p)
            for i, vel in ((0, (0.0, -60.0, 0.0)), (1, (1.0, -60.0, 0.5))):
                w.fire(v, (10.0 + i, 115.0, 8.0), vel, target=bop,
                       offset=TGPoint3(*p))
            cannon = bop.GetPulseWeaponSystem().GetWeapon(0)
            w.fire(v, (9.0, 115.0, 8.0), (-1.0, -60.0, 0.0), target=bop,
                   offset=cannon.GetPosition())
        elif t in (10, 20, 50):
            if t == 20:
                articulation.force_pose(bop, None)
            elif t == 50:
                articulation.force_pose(bop, "warp")
            # The kernel's steer point (projectile_geometry.cc
            # steer_point_native): the pick itself, whatever the pose.
            p = seen["p"]
            got = _h.combat_test_steer_point(handle_of(bop), p, -1,
                                             (0.0, 0.0, 0.0))
            seen.setdefault(("plain", w.native), []).append(
                _hx(TGPoint3(*got)) == _hx(osm.body_point_world(bop, p)))

    nat, counts = _replay(monkeypatch, script, 130,
                          ships=BOP_IN_THE_PATH)
    assert seen.get("moved") is True, seen
    assert seen.get(("plain", True)) == [True] * 3, seen     # 3 ticks
    assert any(c[3] == "BoP" for c in _calls(nat, "hit")), nat.calls
    _k3_ran(counts)
    # Every shot's mount attributed natively; no steer ASK at all.
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] == 3, counts
    assert _steer_reasons(counts, _POSED_STEER_REASONS) == 0, counts
    assert counts["k3_posed_steers"] > 30, counts


# ── Native mount attribution (round trips, Task 4) ──────────────────────────
#
# A shot's first guided tick at a new (target, offset) attributes the mount
# (`_steer_point`: `_mount_key = (target, x, y, z,
# authored_mount_subsystem(...))`). The kernel does it natively for a
# ShipClass target whose mount order it can read, and the row takes the
# `_mount_key` at DONE (owned, Stage 3c: no Python write). A mount it cannot tell
# (kMountUnknown), or a non-ShipClass target's, is the steer_point refusal.


def _quiet_mount_pushes(w, mp):
    """Count the Python `_mount_key` writes made INSIDE update_all (a
    Python `_steer_point` writing the key). The key is the torpedo record's
    (C runtime phase 2 Task 11c) and its one Python writer is the raw
    record write (`_dauntless_host.torpedo_set_members`, the oracle's)."""
    w.mount_pushes = []
    inside = [False]
    setter = _h.torpedo_set_members
    update_all = projectiles.update_all

    def push_spy(t, **members):
        if inside[0] and "_mount_key" in members:
            w.mount_pushes.append((w.n, w.label(t)))
        return setter(t, **members)

    def update_spy(dt, ships, *, ship_instances=None):
        inside[0] = True
        try:
            return update_all(dt, ships, ship_instances=ship_instances)
        finally:
            inside[0] = False

    mp.setattr(_h, "torpedo_set_members", push_spy)
    mp.setattr(projectiles, "update_all", update_spy)


def _expire_reads_mount_key(w, mp):
    """Each expire()'s ET_TORPEDO_EXITED_SET, as it is posted (the TEST-ONLY
    post observer, tests/helpers/event_posts.py: a stand-in for a handler),
    reads the torpedo's `_mount_key` into the compared call log. (Until T20
    slice 20-I2b a spy on projectiles.expire did; the C driver calls
    expire's C body directly.)"""

    def exited(evt, _orig):
        if evt.GetEventType() == App.ET_TORPEDO_EXITED_SET:
            t = evt.GetDestination()
            key = _sm.get(t, '_mount_key')
            w.calls.append(("expire", w.n, w.label(t), None if key is None
                            else (w.label(key[0]), _hx(key[1]), _hx(key[2]),
                                  _hx(key[3]), w.label(key[4]))))
        return _orig(evt)

    event_posts.observe(mp, exited)


def test_unattributed_steer_is_native(monkeypatch):
    """Shots at a subsystem's mount and at a spot no mount claims, from both
    ships: no steer_point ASK at all -- the kernel attributes each mount
    itself and the row holds the key (owned: read back as Python's tuple
    of the target and mount OBJECTS, identity, and the offset's own
    floats), the row's mount
    fields in step (no re-attribution next tick). One shot reaches its TTL
    on its first guided tick: expire() already sees its `_mount_key`.
    Per tick equal to Python."""
    seen = {}

    def setup(w, mp):
        _quiet_mount_pushes(w, mp)
        _expire_reads_mount_key(w, mp)

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        _move_vorcha(w, t)
        if t == 0:
            w.fire(g, (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0), target=v,
                   offset=v.GetShields().GetPosition())
            w.fire(g, (0.5, 4.0, 0.0), (2.0, 59.0, 3.0), target=v,
                   offset=TGPoint3(0.25, -1.5, 0.75))       # no mount
            w.fire(g, (0.0, 4.0, 0.5), (0.0, 60.0, 0.0), target=v,
                   offset=v.GetShields().GetPosition(), ttl=DT * 0.5)
            w.fire(v, (10.0, 115.0, 8.0), (0.0, -60.0, 0.0), target=g,
                   offset=g.GetShields().GetPosition())
            # Two mounts at one point: a child of an earlier system moved
            # onto a later top-level system's mount. The first in mount
            # order (the child) is the attribution.
            tops = [s for s in v.GetSubsystems()
                    if s is not None and s is not v.GetHull()]
            parent = next(s for s in tops if _sm.get(s, '_children', None))
            child = _sm.get(parent, '_children')[-1]
            later = tops[tops.index(parent) + 1]
            at = later.GetPosition()
            _sm.put(child, _position=TGPoint3(at.x, at.y, at.z))
            seen["shared"] = (child, later)
            w.fire(g, (0.25, 4.0, -0.25), (1.0, 59.5, 2.0), target=v,
                   offset=later.GetPosition())
        elif t == 1:
            t1, t2, _t3, t4, t5 = w.torps
            k1, k2, k4 = _sm.get(t1, '_mount_key'), _sm.get(t2, '_mount_key'), _sm.get(t4, '_mount_key')
            child, later = seen["shared"]
            assert child.GetName() != later.GetName()
            seen[w.native] = (
                k1[0] is v and k1[4] is v.GetShields(),
                k2[0] is v and k2[4] is None,
                k4[0] is g and k4[4] is g.GetShields(),
                _sm.get(t5, '_mount_key')[4] is child,
                tuple(type(c) for c in k1[1:4]))
            if w.native:
                row = _h.combat_torp_dump(t1._k3_row)
                o = _sm.get(t1, '_target_offset')
                seen["row"] = (
                    row["mount_attributed"],
                    row["mount_sub"] == handle_of(v.GetShields()),
                    _hx(tuple(row["mount_offset"])) == _hx(o))
                seen["key"] = _hx(tuple(k1[1:4])) == _hx(o)

    nat, counts = _replay(monkeypatch, script, 40, setup=setup)
    _k3_ran(counts)
    # The TTL shot's expire() already sees its `_mount_key` (the recorded
    # call log holds the row).
    assert any(c[0] == "expire" and c[3] is not None for c in nat.calls), \
        [c for c in nat.calls if c[0] == "expire"]
    assert seen[True] == (True,) * 4 + ((float,) * 3,), seen
    assert seen["row"] == (1, True, True) and seen["key"], seen
    assert counts["k3_refusals"]["steer_point"] == 0, counts
    assert counts["k3_native_attributions"] == 5, counts
    # The native arm's key is the row's: no Python write inside update_all.
    assert nat.mount_pushes == [], nat.mount_pushes
    expires = [c for c in nat.calls if c[0] == "expire"]
    assert expires and expires[0][3] is not None, expires


class _Unnamed:
    """A mounted subsystem the mirror cannot name (no row): -2 in the
    mount order, so the kernel cannot tell the mount (kMountUnknown)."""

    def __init__(self, p):
        self._p = p

    def GetPosition(self):
        return TGPoint3(*self._p)


def test_an_unknown_mount_is_refused_steer_point(monkeypatch):
    """A Vor'cha whose first mount-order entry is a subsystem the mirror
    cannot name: the kernel cannot attribute the shot's offset (the
    unnamed one might match), so the steer point is refused (steer_point,
    unattributed) on every guided tick and the torpedo flies on with no
    `_mount_key`. Native only: the Python reference attributes it."""

    def script(w, t):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        if t == 0:
            first = next(s for s in v.GetSubsystems()
                         if s is not None and s is not v.GetHull())
            _sm.put(first, _children=[_Unnamed((31.5, 32.5, 33.5))] + list(
                _sm.get(first, '_children')))
            nc.push_mount_order(v)
            w.fire(g, (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0), target=v,
                   offset=v.GetShields().GetPosition())

    nat, counts = _native_only(monkeypatch, script, 20)
    why = counts["k3_steer_reasons"]["unattributed"]
    assert why == 20, counts
    assert counts["k3_refusals"]["steer_point"] == why, counts
    assert counts["k3_native_attributions"] == 0, counts
    assert _sm.get(nat.torps[0], '_mount_key') is None


def test_a_non_ship_target_with_an_offset_steers_at_its_body_point(
        monkeypatch):
    """A guided shot with an offset at a target that is not a ShipClass (a
    hulk, outside the step scan): guided from its row (Stage 3b §4.3), the
    offset a plain body point (no mount order: kNoMount, as K1 and K2 aim
    at one), steered natively every tick with no refusal and no
    attribution (no `_mount_key` written). Equal to Python in flight; only
    Python writes `_mount_key = (hulk, x, y, z, None)`. (The kernel-level
    answer is the ProjectileGeometry.GuideAttributesTheMountNatively
    gtest.)"""
    from engine.appc.objects import DamageableObject

    def setup(w, mp):
        hulk = DamageableObject()
        hulk.SetTranslateXYZ(-10.0, 120.0, 0.0)
        hulk.SetRadius(3.0)
        w.set.AddObjectToSet(hulk, "Hulk")
        w.labels[id(hulk)] = "Hulk"
        w.ships["Hulk"] = hulk

    def script(w, t):
        if t == 0:
            w.fire(w.ships["Galaxy"], (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0),
                   target=w.ships["Hulk"], offset=TGPoint3(0.5, 0.25, 0.0))

    logs = {}
    for native in (False, True):
        with monkeypatch.context() as mp:
            w = World(mp, native, GALAXY_VORCHA, "k3_hulk_%d" % native)
            try:
                setup(w, mp)
                for t in range(20):
                    w.tick(before=lambda w, t=t: script(w, t))
                logs[native] = [[r[:7] for r in row if r[0] == "T1"]
                                for row in w.log]
                key = _sm.get(w.torps[0], '_mount_key')
                if native:
                    counts = nc.counts()
                    assert key is None, key
                else:
                    assert key is not None and key[4] is None, key
            finally:
                w.close()
    assert logs[True] == logs[False]
    assert logs[True][-1][0][3] != _hx(TGPoint3(-3.0, 59.5, 1.0))  # turned
    assert _refusals(counts) == {}, counts["k3_refusals"]
    assert counts["k3_native_attributions"] == 0, counts


# ── THE HITS (native damage, Task 4) ────────────────────────────────────────
#
# K3 applies its hits itself, in one post-walk batch (every scenario above
# asserts none is refused, _k3_ran); what it cannot apply is refused
# (tests/unit/test_native_k3_refusals.py).


def test_a_spy_on_apply_hit_is_not_obeyed(monkeypatch):
    """A patched combat.apply_hit is no longer obeyed (Stage 3b §4.2, the
    Appc contract; the gate went with K2's, Task 3): every hit lands
    natively, the patch never called in the native arm. A Python caller
    reaches the patch (the setup's identity check)."""
    seen = []

    def setup(w, mp):
        stock = combat.apply_hit

        def spy(*args, _w=w, **kw):
            seen.append(_w.native)
            return stock(*args, **kw)
        mp.setattr(combat, "apply_hit", spy)
        assert combat.apply_hit is spy

    _nat, counts = _replay(monkeypatch, _volley, 200,
                           setup=setup)
    assert counts["k3_native_hits"] > 0, counts
    assert _refusals(counts) == {}, counts["k3_refusals"]
    assert seen.count(True) == 0, seen


def test_a_patched_damage_method_on_the_target_is_not_honoured(monkeypatch):
    """Spec Part A (phase 6 follow-up 3: no per-tick patch scan): the
    Galaxy shadows IsImmuneToDamage (a ShipClass method the hit stands in
    for) on its instance, and its shield generator ApplyDamage (a
    ShieldSubsystem one: the shielded hit drains a face through it).
    Neither is obeyed natively: every hit lands natively (no hand-back) and
    the native arm never calls either (a Python caller reaches both: the
    setup's identity check). Both spies return the stock answer."""
    seen = []

    def setup(w, mp):
        ship = w.ships["Galaxy"]
        shields = ship.GetShields()
        for obj, name in ((ship, "IsImmuneToDamage"),
                          (shields, "ApplyDamage")):
            # ApplyDamage went with combat._apply_hit (C runtime phase 2
            # Task 12): its stock answer is the frozen reference's ramp,
            # which the reference arm calls the instance patch in place of.
            from tests.helpers import oracle_apply_hit
            stock = (getattr(type(obj), name, None)
                     or oracle_apply_hit.shield_apply_damage)

            def patched(*a, _o=obj, _stock=stock, _w=w, _n=name):
                seen.append((_n, _w.native))
                return _stock(_o, *a)
            mp.setattr(obj, name, patched, raising=False)
            # A Python caller reaches the patch.
            assert getattr(obj, name) is patched

    _nat, counts = _replay(monkeypatch, _volley, 200,
                           setup=setup)
    _k3_ran(counts)
    assert counts["k3_native_hits"] > 0, counts
    assert all(not native for _n, native in seen), seen


def test_a_patched_torpedo_damage_radius_is_not_honoured(monkeypatch):
    """weapon_splash_radius reads GetDamageRadiusFactor on the torpedo. An
    instance attribute there is no longer obeyed natively (spec Part A,
    phase 6 follow-up 3): the hit lands natively with the mirrored DRF and
    the native arm never calls it (a Python caller reaches the patch: the
    script's identity check). The spy returns the stock answer."""
    seen = []

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            p = v.GetWorldLocation()
            torp = w.fire(g, (p.x, p.y - 6.0, p.z), (0.0, 60.0, 0.0))
            stock = type(torp).GetDamageRadiusFactor

            def patched(_t=torp, _w=w):
                seen.append(_w.native)
                return stock(_t)
            torp.GetDamageRadiusFactor = patched
            assert torp.GetDamageRadiusFactor is patched

    nat, counts = _replay(monkeypatch, script, 20)
    _k3_ran(counts)
    assert counts["k3_native_hits"] == 1, counts
    assert True not in seen, seen
    (_hit,) = _calls(nat, "hit_present")
