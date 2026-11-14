"""The native collision step is bit-exact with the frozen Python loop
(native App layer, Stage 1, Task 5; spec docs/superpowers/specs/
2026-11-12-native-app-stage1-collisions-design.md section 5).

Each test builds one seeded scene twice (tests/helpers/collision_diff.py):
the oracle arm runs tests/helpers/collision_oracle.tick_collisions (today's
Python loop, frozen), the native arm runs collisions.tick_collisions with the
native step on. Positions, overlays, the frame's hits, every event and every
apply_hit argument are compared bitwise, frame by frame. Each test also
checks its scene did what it is for (a contact, a grind, an ASK), so a scene
that never touches cannot pass vacuously.

A mismatch is an operand-order or read-timing difference in the native
step: find it, never loosen the comparison.
"""
import math

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import collision_state, debris_chunk  # noqa: E402
from engine.appc import hull_bounds as hb  # noqa: E402
from engine.appc.debris_chunk import DebrisChunk  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.planet import Planet_Create  # noqa: E402
from tests.helpers import collision_diff as cd  # noqa: E402
from tests.helpers.shielded_ship import make_shielded_ship  # noqa: E402

DT = cd.DT
_X = TGPoint3(1.0, 0.0, 0.0)
_Y = TGPoint3(0.0, 1.0, 0.0)
_Z = TGPoint3(0.0, 0.0, 1.0)


# ── Scene parts ──────────────────────────────────────────────────────────────

def _set(name="Diff"):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    return pSet


def _nif(spheres):
    """(cx, cy, cz, r) in SHIP units -> the raw NIF units
    cache_hull_bound_spheres takes."""
    from engine.host_loop import BC_MODEL_SCALE
    inv = 1.0 / BC_MODEL_SCALE
    return [(cx * inv, cy * inv, cz * inv, r * inv)
            for cx, cy, cz, r in spheres]


def _ship(pSet, name, pos, vel=(0.0, 0.0, 0.0), radius=2.0, mass=1000.0,
          hull=1.0e6, pieces=None, shields_up=False, half=None, rng=None):
    kw = {"half": half} if half is not None else {}
    s = make_shielded_ship(name, hull_max=hull, shields_up=shields_up,
                           radius=radius, **kw)
    s.SetMass(mass)
    s.SetTranslateXYZ(*pos)
    if rng is not None:
        m = TGMatrix3()
        m.MakeRotation(rng.uniform(-math.pi, math.pi),
                       TGPoint3(0.267, 0.534, 0.801))
        s.SetMatrixRotation(m)
    s.SetVelocity(TGPoint3(*vel))
    if pieces is not None:
        hb.cache_hull_bound_spheres(s, _nif(pieces))
    pSet.AddObjectToSet(s, name)
    return s


def _rock(pSet, name, pos, vel=(0.0, 0.0, 0.0), radius=1.0, mass=100.0,
          hull=1.0e6):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(radius, name=name, hull=hull, mass=mass)
    r.SetTranslateXYZ(*pos)
    r.SetVelocity(TGPoint3(*vel))
    pSet.AddObjectToSet(r, name)
    return r


def _drive(objs, spin=False):
    """A beat: each mobile object moves by its velocity (and, with `spin`,
    turns by its body-frame angular velocity: R . D, the convention)."""
    def beat(_frame):
        for o in objs:
            if o.IsImmobile():
                continue
            v = o.GetVelocity()
            p = o.GetTranslate()
            o.SetTranslateXYZ(p.x + v.x * DT, p.y + v.y * DT, p.z + v.z * DT)
            w = getattr(o, "_current_angular_velocity", None)
            if spin and w is not None:
                D = TGMatrix3()
                D.MakeRotation(w.z * DT, _Z)
                o.SetMatrixRotation(o.GetWorldRotation().MultMatrix(D))
    return beat


def _ok(build, frames):
    diff = cd.run(build, frames=frames)
    assert diff is None, diff


def _impacts():
    return [row for row in cd.calls("apply_hit")
            if dict(row[3]).get("decal_dent") == ("f", (1.0).hex())]


def _grinds():
    return [row for row in cd.calls("apply_hit")
            if dict(row[3]).get("decal_dent") == ("f", (0.0).hex())]


def _events(kind):
    return [row for row in cd.calls("event") if row[2] == kind]


# ── The scenes ───────────────────────────────────────────────────────────────

def test_head_on_ram():
    def build(rng):
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0),
                  pieces=[(0.0, 0.0, 0.0, 1.5), (0.0, 1.2, 0.0, 0.8)], rng=rng)
        b = _ship(s, "B", (4.5, 0.3, 0.0), (-3.0, 0.0, 0.0),
                  pieces=[(0.0, 0.0, 0.0, 1.5)], rng=rng)
        c = _ship(s, "Bystander", (40.0, 0.0, 0.0))
        return cd.Scene([a, b, c], beat=_drive([a, b, c]))
    _ok(build, 60)
    assert _impacts(), "no impact"
    assert _events(App.ET_OBJECT_COLLISION)


def test_glancing_ram_with_spin():
    """A ship spinning in place sweeps an off-centre wing piece into a heavy
    one (no closing speed: the sweep, omega x r, grinds), while a third,
    itself spinning, glances off the heavy ship's far side (an impact)."""
    def build(rng):
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
                  pieces=[(0.0, 0.0, 0.0, 1.0), (1.6, 0.0, 0.0, 0.7)])
        turn = TGMatrix3()
        turn.MakeRotation(-0.6, _Z)
        a.SetMatrixRotation(turn)
        a._current_angular_velocity = TGPoint3(0.0, 0.0, 3.0)
        b = _ship(s, "B", (3.0, 0.4, 0.0), (0.0, 0.0, 0.0), mass=5000.0,
                  rng=rng, pieces=[(0.0, 0.0, 0.0, 1.4)])
        b._current_angular_velocity = TGPoint3(0.2, -0.4, 0.9)
        c = _ship(s, "C", (6.5, 2.2, 0.0), (-2.0, 0.0, 0.0), rng=rng,
                  pieces=[(0.0, 0.0, 0.0, 1.4)])
        c._current_angular_velocity = TGPoint3(0.0, 0.5, -1.2)
        return cd.Scene([a, b, c], beat=_drive([a, b, c], spin=True))
    _ok(build, 90)
    assert _impacts()
    assert _grinds(), "the spin never ground"


def test_resting_grind():
    """Two hulls overlapping, one sliding along the other with no closing
    speed: a grind every frame, no impact."""
    def build(rng):
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), mass=500.0)
        b = _ship(s, "B", (3.0, 0.0, 0.0), (0.0, 0.0, 0.0), mass=800.0)
        return cd.Scene([a, b], beat=_drive([a, b]))
    _ok(build, 120)
    assert len(_grinds()) > 100
    assert not _impacts()


def test_rock_vs_shielded_ship_scenes():
    """Four cases, each in its own (unmapped) set so they never pair across:
    a bubble hit, a rock inside the hull sphere but outside the bubble (a
    miss), a rock already inside the bubble (the hull contact, cascading),
    and shields down (the plain hull contact)."""
    def build(rng):
        objs = []
        half = (1.0, 3.0, 0.5)
        # bubble hit: the rock flies at the bow.
        s1 = _set("Hit")
        objs += [_ship(s1, "Ship1", (0.0, 0.0, 0.0), shields_up=True,
                       half=half, radius=2.0),
                 _rock(s1, "Rock1", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))]
        # miss: inside the hull sphere's reach, off the bubble's waist.
        s2 = _set("Miss")
        objs += [_ship(s2, "Ship2", (0.0, 0.0, 0.0), shields_up=True,
                       half=half, radius=4.0),
                 _rock(s2, "Rock2", (2.3, 0.0, 2.3), (0.0, 0.0, 0.0),
                       radius=0.5)]
        # inside the bubble: the hull contact, the ship cascading.
        s3 = _set("Inside")
        objs += [_ship(s3, "Ship3", (0.0, 0.0, 0.0), shields_up=True,
                       half=half, radius=2.0),
                 _rock(s3, "Rock3", (0.0, 2.2, 0.0), (0.0, -1.0, 0.0),
                       radius=0.6)]
        # shields down: the hull contact, both bypassing.
        s4 = _set("Down")
        objs += [_ship(s4, "Ship4", (0.0, 0.0, 0.0), shields_up=False,
                       half=half, radius=2.0),
                 _rock(s4, "Rock4", (2.8, 0.0, 0.0), (-3.0, 0.0, 0.0))]
        return cd.Scene(objs, beat=_drive(objs))
    _ok(build, 60)
    hits = cd.calls("apply_hit")
    targets = {row[2][0][1] for row in hits}
    assert {"obj:Ship1", "obj:Ship3", "obj:Ship4"} <= targets, targets
    assert "obj:Ship2" not in targets and "obj:Rock2" not in targets
    shielded = [row for row in hits
                if dict(row[3]).get("bypass_shields") is False]
    assert shielded, "no hit cascaded through shields"


def _shield_hits_on(name):
    """The apply_hit calls on `name` that cascade through its shields, with
    the shield point they were given."""
    return [r for r in cd.calls("apply_hit")
            if r[2][0][1] == name
            and dict(r[3]).get("bypass_shields") is False]


def test_rock_first_vs_shielded_ship():
    """The rock is A, the shielded ship B (the rock joins the set first): a
    bubble contact with the ship as B, whose shield point is the bubble
    point (shifted back by the zero offset: the point itself)."""
    def build(rng):
        s = _set()
        rock = _rock(s, "Rock", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))
        ship = _ship(s, "Ship", (0.0, 0.0, 0.0), shields_up=True,
                     half=(1.0, 3.0, 0.5), radius=2.0)
        return cd.Scene([rock, ship], beat=_drive([rock, ship]))
    _ok(build, 60)
    hits = _shield_hits_on("obj:Ship")
    assert hits, "the ship as B never met the rock at its bubble"
    assert all(dict(r[3])["shield_point"] is not None for r in hits)


def test_rock_first_vs_shielded_ship_cross_region():
    """The same, across two regions of one system: the rock in Ona1 (A), the
    ship in Ona2 (B). B's shield point is the bubble point shifted back into
    Ona2 by -b_offset."""
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region

    def build(rng):
        ona1 = load_region("Ona", "Ona1")
        ona2 = load_region("Ona", "Ona2")
        off = frames.offset_between(ona1, ona2)
        rock = _rock(ona1, "Rock", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))
        ship = _ship(ona2, "Ship", (-off[0], -off[1], -off[2]),
                     shields_up=True, half=(1.0, 3.0, 0.5), radius=2.0)
        return cd.Scene([rock, ship], beat=_drive([rock, ship]))
    _ok(build, 60)
    hits = _shield_hits_on("obj:Ship")
    assert hits, "the ship as B never met the rock at its bubble"
    assert all(dict(r[3])["shield_point"] is not None for r in hits)


def test_starbase_bay_concavity():
    """A ship parked in a starbase's docking bay, pieces cached on both: the
    root spheres overlap, no piece does, so nothing touches. HEADLESS
    EQUIVALENT: a real FedStarbase's pieces come from model_bounds() on a
    rendered instance, so the bay here is the synthetic one of
    tests/unit/test_hull_bounds.py (two structures either side of a gap)."""
    def build(rng):
        s = _set()
        base = _ship(s, "Starbase", (0.0, 0.0, 0.0), radius=160.0,
                     mass=1.0e6,
                     pieces=[(0.0, 120.0, 0.0, 40.0), (0.0, -120.0, 0.0, 40.0),
                             (60.0, 0.0, 0.0, 20.0)])
        base.SetStatic(1)
        ship = _ship(s, "Docked", (0.0, 0.0, 0.0), (0.0, 0.0, 0.4),
                     radius=2.0, pieces=[(0.0, 0.0, 0.0, 1.0)])
        return cd.Scene([base, ship], beat=_drive([base, ship]))
    _ok(build, 60)
    assert cd.calls("apply_hit") == []


def test_e1m2_scaled_asteroids(monkeypatch):
    """E1M2's SetScale(3) rocks driven into Haven (the planet) and the
    Facility (the station), the mission's own handlers listening
    (PlanetCollision, ObjectCollision). HEADLESS EQUIVALENT: radii seeded
    from the hull subsystems (no model is realized headless)."""
    from tests.helpers import bc_assets
    bc_assets.require_game_dir("scripts")
    from engine import host_loop
    from tests.helpers.fresh_world import _fresh_world

    def build(rng):
        import MissionLib
        _fresh_world()
        _m, _e, _g, mod = host_loop._init_mission(
            "Maelstrom.Episode1.E1M2.E1M2")
        player = MissionLib.GetPlayer()
        vesuvi = player.GetContainingSet()
        rocks = [vesuvi.GetObject("Debris%d" % i) for i in range(1, 7)]
        if any(r is None for r in rocks):
            mod.CreateDebris()
            rocks = [vesuvi.GetObject("Debris%d" % i) for i in range(1, 7)]
        haven = vesuvi.GetObject("Haven")
        facility = vesuvi.GetObject("Facility")
        assert haven is not None and facility is not None
        # Headless nothing realizes a model, so the rocks and the Facility
        # have no radius (they would not even be collidable): seed each from
        # its hull subsystem, as the live realize step seeds it from the
        # model. The rocks keep the mission's SetScale(3).
        for o in rocks + [facility]:
            if o.GetRadius() <= 0.0:
                o.SetRadius(o.GetHull().GetRadius())
        movers = []
        for rock, target in ((rocks[0], haven), (rocks[1], facility),
                             (rocks[2], facility)):
            # Just outside the pair's contact reach (a planet or station's
            # boundary is 0.8 of its radius, a rock's its whole radius),
            # closing at 6 GU/s.
            t = target.GetWorldLocation()
            d = 0.8 * target.GetRadius() + rock.GetRadius() + 0.3
            ux, uy = (0.6, 0.8) if target is haven else (-0.8, 0.6)
            if rock is rocks[2]:
                ux, uy = (0.0, -1.0)
            rock.SetTranslateXYZ(t.x + ux * d, t.y + uy * d, t.z)
            rock.SetVelocity(TGPoint3(-ux * 6.0, -uy * 6.0, 0.0))
            movers.append(rock)
        return cd.Scene(movers + [haven, facility], beat=_drive(movers))
    _ok(build, 60)
    assert _events(App.ET_PLANET_COLLISION), "no rock struck Haven"
    assert [e for e in _events(App.ET_OBJECT_COLLISION)
            if e[4] == "obj:Facility"], "no rock struck the Facility"


def test_cross_region_pair():
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region

    def build(rng):
        ona1 = load_region("Ona", "Ona1")
        ona2 = load_region("Ona", "Ona2")
        off = frames.offset_between(ona1, ona2)
        a = _ship(ona1, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0), radius=3.0,
                  pieces=[(0.0, 0.0, 0.0, 2.0)])
        b = _ship(ona2, "B", (-off[0] + 5.0, -off[1] + 0.5, -off[2]),
                  (-2.0, 0.0, 0.0), radius=3.0,
                  pieces=[(0.0, 0.0, 0.0, 2.0)])
        # Equal LOCAL numbers in the other region: never a contact.
        c = _ship(ona2, "C", (0.0, 0.0, 0.0), radius=3.0)
        return cd.Scene([a, b, c], beat=_drive([a, b, c]))
    _ok(build, 60)
    assert _events(App.ET_OBJECT_COLLISION)
    assert not [r for r in cd.calls("apply_hit") if r[2][0][1] == "obj:C"]


class _NullRenderer:
    def set_visible(self, *a):
        pass

    def set_world_transform(self, *a):
        pass

    def destroy_instance(self, *a):
        pass


def test_debris_chunk_strike():
    def build(rng):
        s = _set()
        parent = _ship(s, "Parent", (-50.0, 0.0, 0.0))
        target = _ship(s, "Target", (0.0, 0.0, 0.0), radius=2.0)
        m = TGMatrix3()
        chunks = []
        for i, (pos, vel) in enumerate((((4.0, 0.2, 0.0), (-3.0, 0.0, 0.0)),
                                        ((0.0, 4.2, 0.1), (0.0, -2.5, 0.0)))):
            c = DebrisChunk(0, parent, 3, 40.0, 0.8, 1.0,
                            TGPoint3(0.0, 0.0, 0.0), TGPoint3(*pos), m,
                            TGPoint3(*vel), TGPoint3(0.1, 0.3, -0.2),
                            0x7C100000 + i)
            c._containing_set = s
            c.__dict__["_diff_label"] = "chunk%d" % i
            collision_state.set_overlay(c, None)
            debris_chunk._live.append(c)
            chunks.append(c)
        renderer = _NullRenderer()
        mover = _drive([parent, target])

        def beat(f):
            mover(f)
            debris_chunk.tick(DT, renderer)
        return cd.Scene([parent, target] + chunks, beat=beat)
    _ok(build, 60)
    assert [r for r in cd.calls("apply_hit") if r[2][0][1] == "obj:Target"]
    # A chunk party posts no ET_OBJECT_COLLISION.
    assert not _events(App.ET_OBJECT_COLLISION)


def test_immobile_ship():
    def build(rng):
        s = _set()
        anchor = _ship(s, "Anchor", (0.0, 0.0, 0.0), radius=3.0)
        anchor.SetStatic(1)
        post = _ship(s, "Post", (0.0, 9.0, 0.0), radius=2.0)
        post.SetStationary(1)
        mover = _ship(s, "Mover", (5.0, 0.0, 0.0), (-4.0, 0.0, 0.0))
        other = _ship(s, "Other", (0.0, 13.0, 0.0), (0.0, -3.0, 0.0))
        objs = [anchor, post, mover, other]
        return cd.Scene(objs, beat=_drive(objs))
    _ok(build, 60)
    targets = {r[2][0][1] for r in cd.calls("apply_hit")}
    assert {"obj:Mover", "obj:Other"} <= targets
    assert "obj:Anchor" not in targets and "obj:Post" not in targets


_HANDLER = {}


def _disable_c_on_collision(_dest, evt):
    """ET_OBJECT_COLLISION handler (module-level: the event manager names it
    by its dotted path): the first collision exempts C from B."""
    c, b = _HANDLER.get("c"), _HANDLER.get("b")
    if c is not None and not _HANDLER.get("done"):
        _HANDLER["done"] = True
        c.EnableCollisionsWith(b, 0)


def test_handler_disables_collisions_mid_frame():
    """A meets B (pair (0, 1)) and C overlaps B (pair (1, 2), later in the
    same frame); the first ET_OBJECT_COLLISION's handler calls
    C.EnableCollisionsWith(B, 0), so the later pair is skipped THAT frame,
    as the Python loop reads the mask live."""
    def build(rng):
        _HANDLER.clear()
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
        b = _ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
        c = _ship(s, "C", (3.0, 3.0, 0.0), (0.0, -2.0, 0.0))
        _HANDLER.update(b=b, c=c)
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_OBJECT_COLLISION, None,
            __name__ + "._disable_c_on_collision")
        return cd.Scene([a, b, c], beat=_drive([a, b, c]))
    _ok(build, 30)
    first = [r for r in cd.calls("apply_hit") if r[1] == 0]
    assert first and not [r for r in first if r[2][0][1] == "obj:C"]


def test_lethal_impact_keeps_later_pairs():
    def build(rng):
        s = _set()
        glass = _ship(s, "Glass", (0.0, 0.0, 0.0), (6.0, 0.0, 0.0),
                      hull=1.0)
        wall = _ship(s, "Wall", (3.0, 0.0, 0.0), (-6.0, 0.0, 0.0))
        late = _ship(s, "Late", (0.0, 3.0, 0.0), (0.0, -3.0, 0.0))
        objs = [glass, wall, late]
        return cd.Scene(objs, beat=_drive(objs))
    _ok(build, 30)
    first = {r[2][0][1] for r in cd.calls("apply_hit") if r[1] == 0}
    assert {"obj:Glass", "obj:Wall", "obj:Late"} <= first, first


def test_nan_position():
    nan, inf = float("nan"), float("inf")

    def build(rng):
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
        b = _ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
        lost = _ship(s, "Lost", (nan, 0.0, 0.0))
        far = _ship(s, "Far", (inf, 0.0, 0.0))
        objs = [a, b, lost, far]
        return cd.Scene(objs, beat=_drive(objs))
    _ok(build, 20)
    assert _impacts()


def test_dev_disable_collisions_still_decays(monkeypatch):
    import engine.dev_combat_cheats as cheats
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    cheats.reset()

    def build(rng):
        cheats.reset()
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
        b = _ship(s, "B", (3.1, 0.0, 0.0), (-3.0, 0.0, 0.0))
        drive = _drive([a, b])

        def beat(f):
            if f == 3:
                cheats.set_disable_collisions(True)
            drive(f)
        return cd.Scene([a, b], beat=beat)
    try:
        _ok(build, 40)
    finally:
        cheats.reset()
    assert [r for r in cd.calls("apply_hit") if r[1] < 3]
    assert not [r for r in cd.calls("apply_hit") if r[1] >= 3]


class _DuckShields:
    """A shield generator the mirror cannot name (a mod's own Python
    object): the native shields_block twin falls back on it, so a rock
    meeting this ship is a pair the native geometry cannot decide."""

    def HasShields(self):
        return True

    def IsOn(self):
        return False

    def IsDisabled(self):
        return False

    def IsDestroyed(self):
        return False


def test_ask_pair_is_resolved_in_python():
    """ASK (design section 6 call 9): the pair goes to Python's
    _respond_pair whole, from the step's snapshot, at its place in the walk;
    the pairs before and after it stay native."""
    def build(rng):
        s = _set()
        a = _ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
        b = _ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
        duck = _ship(s, "Duck", (0.0, 20.0, 0.0), radius=2.0)
        duck._shield_subsystem = _DuckShields()
        rock = _rock(s, "Rock", (2.4, 20.0, 0.0), (-3.0, 0.0, 0.0))
        c = _ship(s, "C", (0.0, 40.0, 0.0), (0.0, 2.0, 0.0))
        d = _ship(s, "D", (0.0, 43.1, 0.0), (0.0, -2.0, 0.0))
        objs = [a, b, duck, rock, c, d]
        return cd.Scene(objs, beat=_drive(objs), expect_asks=30)
    _ok(build, 30)
    assert cd.native_counts()["asks"] > 0, cd.native_counts()
    targets = {r[2][0][1] for r in cd.calls("apply_hit") if r[1] == 0}
    assert {"obj:A", "obj:Duck", "obj:Rock", "obj:D"} <= targets, targets


def test_far_rock_never_reaches_the_shield_check():
    """A rock and a ship that cannot touch are culled before shields_block
    (the bubble bound plus the rock's contact radius, and the plain contact
    sum): the duck-shielded ship, whose shields_block twin would fall back,
    takes no ASK while the rock is far. A near pair still resolves."""
    def build(rng):
        s = _set()
        duck = _ship(s, "Duck", (0.0, 0.0, 0.0), radius=2.0)
        duck._shield_subsystem = _DuckShields()
        rock = _rock(s, "Rock", (0.0, 30.0, 0.0), (0.0, -1.0, 0.0))
        a = _ship(s, "A", (0.0, 60.0, 0.0), (2.0, 0.0, 0.0))
        b = _ship(s, "B", (3.1, 60.0, 0.0), (-2.0, 0.0, 0.0))
        objs = [duck, rock, a, b]
        return cd.Scene(objs, beat=_drive(objs))
    _ok(build, 30)
    assert cd.native_counts()["asks"] == 0, cd.native_counts()
    assert _impacts()


def test_nan_scale_shielded_ship_vs_rock():
    """A shielded ship with a NaN GetScale(): its hull box scales to NaN
    (NaN passes the scale guard), so Python's _bubble_contact returns a NaN
    hit for a rock well clear of the ship -- NaN impulse, NaN damage. The
    far-pair cull must not drop that pair: it refuses whenever a term it
    relies on is not finite."""
    def build(rng):
        s = _set()
        ship = _ship(s, "Ship", (0.0, 0.0, 0.0), shields_up=True,
                     half=(1.0, 3.0, 0.5), radius=2.0)
        ship.SetScale(float("nan"))
        rock = _rock(s, "Rock", (0.0, 8.0, 0.0), (0.0, -1.0, 0.0))
        return cd.Scene([ship, rock], beat=_drive([ship, rock]))
    _ok(build, 10)
    assert _impacts(), "no NaN bubble hit: the scene lost its point"


def test_unrepresentable_body_hands_the_pairs_to_python_which_fails_loudly():
    """A body the native snapshot cannot take (a spin the row holds as
    unrepresentable, state 2) sends the frame's pairs to Python
    (python_frames). Since Stage 3c the spin is owned by the row and Python
    writes only a TGPoint3 (anything else raises TypeError), so the state
    can come only from a direct native write; Python's read of it then
    raises a clear TypeError, never a silent "no spin". (Before 3c a
    non-TGPoint3 spin was a Python value Python could read, and the frame
    ran there; that value can no longer exist.)"""
    from engine.appc import native_collisions
    from engine.appc import native_combat as nc
    s = _set()
    a = _ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    with pytest.raises(TypeError):
        a._current_angular_velocity = (0.0, 0.0, 0.7)
    _h.combat_set_fv(a.__dict__["_nslot"],
                     nc._fid("_current_angular_velocity"),
                     [0.0, 0.0, 0.0, 0.0])
    with pytest.raises(TypeError, match="unrepresentable"):
        a._current_angular_velocity
    native_collisions.reset_counts()
    with pytest.raises(TypeError, match="unrepresentable"):
        native_collisions.tick(DT)
    assert native_collisions.counts()["python_frames"] == 1
    assert b._current_angular_velocity.z == 0.0     # its neighbour reads


def test_combat_stress_64(monkeypatch, tmp_path):
    """combat_stress at 64 AI ships, headless through the mission harness
    (headless_mission.load), 300 frames: per frame one GameLoop tick (AI,
    motion, subsystems), then the collision stage. Six pairs of ships start
    overlapping, so the walk meets real contacts among the 64.

    LOCKSTEP, NOT TWO ARMS (collision_diff.run_lockstep): two fresh loads of
    this fight diverge by themselves, oracle against oracle (an
    ET_AI_CONDITION_CHANGED against an ET_TORPEDO_FIRED around frame 62,
    with no collision yet), so each frame runs both steps on one world
    instead, with the events and damage recorded, compared, and then
    delivered by a real native run."""
    from tests.helpers import bc_assets, headless_mission
    from tests.helpers.fight_audio import isolate_fight_audio
    from tests.helpers.k1_fight import _deterministic_loop, _seed_every_rng
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    # Headless nothing realizes a model: the mission seeds its nominal hull
    # radius only under this flag, and a zero radius is not collidable.
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "64")
    _deterministic_loop(monkeypatch)

    def build(rng):
        from engine import host_loop
        from engine.appc import native_combat as nc
        from engine.appc.ship_iter import iter_ships
        from engine.core import step_memo
        from engine.core.loop import GameLoop
        nc.reset()
        nc.configure()
        App.g_kTimerManager._time = 0.0
        _seed_every_rng(cd.SEED)
        isolate_fight_audio(monkeypatch)
        headless_mission.load("engine.dev_missions.combat_stress")
        host_loop._reset_sensor_state()
        step_memo.forget()
        loop = GameLoop()
        ships = list(iter_ships())
        assert len(ships) >= 64
        for n in range(6):
            a, b = ships[2 * n + 1], ships[2 * n + 2]
            p = a.GetTranslate()
            reach = 0.8 * (a.GetRadius() + b.GetRadius())
            b.SetTranslateXYZ(p.x + reach * 0.9, p.y, p.z)
            b.SetVelocity(TGPoint3(-1.0, 0.0, 0.0))

        def beat(_f):
            loop.tick()
        return cd.Scene(ships, beat=beat)
    diff = cd.run_lockstep(build, frames=300)
    assert diff is None, diff
    assert cd.LOCKSTEP["contacts"] > 0, cd.LOCKSTEP
