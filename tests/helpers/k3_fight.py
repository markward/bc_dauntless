"""Shared pieces of the K3/K4 differentials (native combat phase 3, Task 6;
spec docs/superpowers/specs/2026-11-01-native-combat-k3-k4-design.md §7):
tests/integration/test_native_k3_differential.py (headless) and
tests/host/test_native_k3_differential.py (real instances).

A differential builds a scene, then wires a ``Recorder`` into it: the
recorder labels every ship and torpedo by first sight (the recorded
reference created them in the same order), spies on the calls a torpedo
step makes, and
records after every tick everything Task 5's dispatch test compares
(tests/unit/test_native_k3_dispatch.py) -- every torpedo in flight (or that
left flight this tick): position, velocity, age, guidance fields, mount key
(floats by .hex()); the K3 step's hits; every hit as its
HIT_PRESENT delivers it (spy_hits: its shield point too), and in
the same log every beam contact, hit VFX spawn and shield hit (the
presentation: spy_presentation, round trips Task 5; compared per tick as a
multiset, compare_calls); the
incoming-torpedo table's velocity per torpedo (while the table is live)
and its incoming_ids answer -- plus what the phase adds: every ship's death, hull and
shield faces, ``damage_eligibility._current`` (see eligibility_view: ids
are process history, so ties are named by rank) together with whether
every ship it holds is the player or one of the step's listed ships (until
hygiene slice 2.6, whether it equalled K4's frozen oracle on the same
objects: the recorded view now holds the oracle's verdict; the column is
kept, near-tautological, because it is part of the recorded trace), and every ship
pair's can_detect lock-break latch; and the whole ordered event log with each weapon hit's
payload -- less the queued kinds (weapon events, bank sounds), which go to a
per-tick ordered list of their own (``Recorder.queued``,
tests/helpers/effect_split.py): with native on, the tick's effect scope
delivers them at the boundary.

A ``K3Tally`` wraps ``combat_k3_next``: the DONE record
the kernel returns is classified BEFORE Python acts on it (the Python
attributes still hold the pre-tick values then), so the branch counts say
what the KERNEL decided, not what the scene was built to make likely.

Scene helpers both files share: ``seed_every_rng``, ``subsystems``, ``face``,
``nebula_around``.

Posed parts (Task 5) reuses the record for its own differentials
(tests/helpers/posed_fight.py): ``Recorder(extra=...)`` appends a scene's
own rows each tick, ``weapon_rows`` is the K1 differential's fire-control
record, and ``posed_fallbacks`` / ``posed_branches`` read the kernels'
posed counters.
A differential's audio and crew throttles are isolated by
tests/helpers/fight_audio.isolate_fight_audio.
"""
from tests.helpers import event_posts
from tests.helpers import sub_members as _sm
import math
import random

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import combat
from tests.helpers import combat_geometry_twins as geo_twins
from engine.appc import damage_eligibility
from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc import sensor_detection as sd
from engine.appc import torpedo_scan
from engine.appc import weapon_subsystems as ws
from engine.appc.events import WeaponHitEvent
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.projectiles import Torpedo
from engine.appc.sets import SetClass
from engine.appc.subsystems import ShipSubsystem
from engine.systems import frames
from tests.helpers import system_frames
from tests.helpers import effect_split
from tests.helpers import register_spy
from tests.helpers import state_probe

_ZERO = (0.0, 0.0, 0.0)


def seed_every_rng(seed):
    """Every RNG a fight draws on (the K1 differential's list): the module
    `random`, the SDK's App.g_kSystemWrapper.GetRandomNumber, the engine's
    process-lifetime random-unit-vector stream and the
    presentation generator (engine/appc/presentation_rng.py)."""
    from engine.appc import presentation_rng
    from engine.appc.math import reset_random_unit_vector_rng
    random.seed(seed)
    App.g_kSystemWrapper.SetRandomSeed(seed)
    reset_random_unit_vector_rng()
    presentation_rng.reset()


def subsystems(ship):
    """The ship's subsystems a shot may aim at (power, sensors, impulse,
    shields), those it has."""
    return [s for s in (ship.GetPowerSubsystem(), ship.GetSensorSubsystem(),
                        ship.GetImpulseEngineSubsystem(), ship.GetShields())
            if s is not None]


def nebula_around(ship, name, radius):
    """A dense MetaNebula sphere of `radius` centred on `ship`, added to its
    set as `name`: concealment ~1 at the ship (gain 1, floor -1 saturate the
    fbm), so every can_detect AT it breaks its lock (the latch) and guided
    shots at it fly on their frozen last-seen point. No creation damage."""
    p = ship.GetWorldLocation()
    n = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    n.SetupDamage(0.0, 0.0)
    n.AddNebulaSphere(p.x, p.y, p.z, radius)
    n.SetFbmDials(0.02, 1.0, -1.0)
    ship.GetContainingSet().AddObjectToSet(n, name)
    return n


def face(ship, target):
    """Turn `ship` (about Z) to face `target`."""
    a, b = ship.GetTranslate(), target.GetTranslate()
    m = TGMatrix3()
    m.MakeZRotation(math.atan2(-(b.x - a.x), b.y - a.y))
    ship.SetMatrixRotation(m)


def hx(v):
    """A value with its type; floats by .hex(), points by their hexes."""
    if v is None:
        return None
    if isinstance(v, float):
        return ("float", v.hex())
    if isinstance(v, TGPoint3):
        return ("TGPoint3",) + tuple(float(c).hex() for c in (v.x, v.y, v.z))
    if isinstance(v, tuple) and len(v) == 3 and all(
            isinstance(c, float) for c in v):
        return ("seq",) + tuple(c.hex() for c in v)
    return (type(v).__name__, v)


def fire(src, at, vel, target=None, offset=None, ttl=None, guidance=None,
         accel=None, damage=20.0):
    """A torpedo launched by hand (as test_native_k3_dispatch's World.fire):
    from `src`, at `at` in its set, flying `vel`, homing on `target` (at the
    target-local `offset`, if given), with the SDK setters for TTL, guidance
    window and turn rate. Registered, so it joins the source's set."""
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    t.SetTranslateXYZ(*at)
    _sm.put(t, _velocity=TGPoint3(*vel))
    t.SetDamage(damage)
    if ttl is not None:
        t.SetLifetime(ttl)
    if guidance is not None:
        t.SetGuidanceLifetime(guidance)
    if accel is not None:
        t.SetMaxAngularAccel(accel)
    if target is not None:
        _sm.put(t, _target_ship=target)
        if offset is not None:
            t.SetTargetOffset(offset)
    projectiles.register(t)
    return t


def aim_velocity(src_xyz, dst_xyz, speed, spread=(0.0, 0.0, 0.0)):
    """`speed` along src -> dst + spread."""
    d = [dst_xyz[i] + spread[i] - src_xyz[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    return tuple(c / n * speed for c in d)


def xyz(p):
    return (p.x, p.y, p.z)


def _radius(ship) -> float:
    return float(ship.GetRadius()) if hasattr(ship, "GetRadius") else 0.0


def _k4_scores(player, ships):
    """{id(ship): score} for every listed ship but the player, or None
    without a player: K4's score (damage_eligibility's weights, the
    proximity by frame, the radius over the list's largest), which the view
    names ties by. Only a label: the view a fight records is held to its
    vector, so a change here shows as a moved fight."""
    if player is None:
        return None
    max_r = max((_radius(s) for s in ships), default=0.0) or 1.0
    out = {}
    for s in ships:
        if id(s) == id(player):
            continue
        prox = 1.0 / (1.0 + system_frames.system_distance(s, player))
        out[id(s)] = (damage_eligibility.PROX_WEIGHT * prox
                      + damage_eligibility.SIZE_WEIGHT * (_radius(s) / max_r))
    return out


def eligibility_view(player, ships, eligible, label):
    """``damage_eligibility._current`` in a form two arms can compare, and
    what it shows about the cut. Ids differ between the arms, so a ship that
    ties another's score exactly is named by its tie (the score's hex) and its
    RANK in id order inside it: both arms then name the ship each picked by
    the id() tie-break alike, and a kernel that broke the tie another way
    names another rank. Returns (sorted names, tie_at_cut, cross_frame):
    whether the cut fell inside an exact tie (only the tie-break decides who
    is in) and how many listed ships score no proximity (another frame)."""
    ships = list(ships)
    scores = _k4_scores(player, ships)
    if scores is None:
        return sorted(label(s) for s in ships if id(s) in eligible), False, 0
    groups = {}
    for s in ships:
        if id(s) in scores:
            groups.setdefault(scores[id(s)], []).append(s)
    names = {}
    for score, members in groups.items():
        if len(members) == 1:
            names[id(members[0])] = label(members[0])
            continue
        for rank, s in enumerate(sorted(members, key=id)):
            names[id(s)] = "tie%s#%d" % (score.hex(), rank)
    names[id(player)] = label(player)
    view = sorted(names.get(i, "?") for i in eligible)
    max_count = damage_eligibility.DEFAULT_MAX_ELIGIBLE
    ordered = sorted(scores.values(), reverse=True)
    cut = max_count - 1         # the player's slot first
    tie = 0 < cut < len(ordered) and ordered[cut - 1] == ordered[cut]
    cross = sum(1 for s in ships if id(s) in scores
                and system_frames.system_distance(s, player) == math.inf)
    return view, tie, cross


class ShieldedContact(tuple):
    """A spy's beam_contact row for a contact that acted on shields up on a
    target with an instance id: its whole presentation is the shield_hit it
    makes (spec 2026-11-02 §4.4; the K2 drain has made every one natively
    since, and with no beam_contact call at all since Stage 9+10 Task E1).
    compare_calls and the golden rows leave these rows out and compare the
    shield hits. Still a tuple: a test reading the log sees it as any other
    row."""

    __slots__ = ()


class RestRow(tuple):
    """A presentation row a K2 RESTING CONTACT made natively: the shield
    hit or hit VFX the drain presented for it (native/src/host/
    k2_present.h), reported by the presentation observer. By value it IS
    the row the deleted Python spies logged (hit_vfx.spawn / the drain's
    shield capture), so the golden rows keep it (split_calls). compare_calls
    leaves it out: the K2 oracle presented no rest (its presentation was
    cut, spec 2026-11-19 §8.2; R11's vectors hold it), so a recorded fight
    holds a rest by its inputs only -- the "beam_contact" row, made from the
    observer's "k2_rest" (spy_rest_contacts)."""

    __slots__ = ()


def contact_row(row, acted, ship_instances, ship):
    """A beam_contact spy's `row`, marked ShieldedContact when `acted` and
    the target has an instance id -- exactly when a shield_hit row stands
    for it (beam_contact pushed a splash only then). A shielded contact on a
    target with none presents nothing, and its row stays compared."""
    if acted and ship_instances is not None \
            and ship_instances.get(ship) is not None:
        return ShieldedContact(row)
    return row


def _xyz_point(v):
    return None if v is None else TGPoint3(*v)


_OWN = object()


def spy_rest_contacts(mp, fn, ship_instances=_OWN):
    """Every K2 resting contact, as the kwargs hit_feedback.beam_contact
    took (deleted by Stage 9+10 Task E1): ``fn(**kw)`` with ship (the
    target), source, point, normal, shield_point (TGPoint3s or None),
    tick_damage, ship_instances, weapon_type "phaser", radius and
    shields_block, as K2 passed it: the native drain reports "k2_rest" to
    the presentation observer. (The reference arm's frozen oracle,
    tests/helpers/oracle_k2.py, reported its rests through its own hook; it
    is deleted by hygiene slice 2.5.) `ship_instances` is the map the
    kwargs carry (the world's own, for an identity compare); not given: a
    one-entry dict {target: iid} when the rest had an instance id, else
    {}."""
    from tests.helpers import presentation_observer

    def on(kind, *a):
        if kind != "k2_rest":
            return
        (_bank, target, ship, point, normal, shield_point, tick_damage,
         radius, shields, iid) = a
        si = ship_instances
        if si is _OWN:
            si = {} if iid is None else {target: iid}
        fn(ship=target, source=ship, point=TGPoint3(*point),
           normal=_xyz_point(normal), shield_point=_xyz_point(shield_point),
           tick_damage=tick_damage, ship_instances=si, weapon_type="phaser",
           radius=radius, shields_block=shields)

    presentation_observer.add(mp, on)


def capture_native_shield_hits(mp, on_item):
    """Every shield splash the K2 drain presents natively, handed to
    `on_item(item)` in queue order as the drain makes it (the presentation
    observer's "shield_hit", Stage 9+10 Task E1): item = (bank, target, iid,
    view_xyz, relative_xyz | None, rgba, intensity, radius), view_xyz being
    exactly the point host_io.shield_hit would have been given. Captures
    add up: each one installed sees every splash."""
    from tests.helpers import presentation_observer

    def on(kind, *a):
        if kind == "shield_hit":
            on_item(a)

    presentation_observer.add(mp, on)


def spy_hits(mp, calls, tick, label, hexer=None, after=None):
    """Every hit, as both arms make it (native damage Task 4: K2 applies a
    damage pulse in its walk and K3 its hits after the step's expiries, so
    combat.apply_hit is no longer called for them natively -- and a spy ON
    it would be obeyed: the kernels hand a patched apply_hit's hits back).

    - "hit_present" rows: each HIT_PRESENT as it is delivered (at the tick
      boundary in both arms), every input the hit gave its presentation:
      (tick, ship, damage, point, source, normal, weapon_type, radius,
      shield_point, shield_point IS point, absorbed shields / subsystem /
      hull, the primary subsystem, its transition, persist_decal,
      allow_structural_wear, ship_instances given, tangent, decal radius and
      dent, single_impact, shield radius, the sorted keyword names); `after`
      hooks run after each (a stand-in for a hit's handler, now at the
      boundary). Since Stage 9+10 Task D5 the delivery is native
      (native/src/host/hit_present.h): the row is rebuilt from the TEST-ONLY
      presentation observer's "hit_present" (the deleted
      hit_feedback.present's keyword inputs, points as (x, y, z) rebuilt
      into TGPoint3s, ship_instances as whether the hit was given a map),
      the SAME tuple the base spy on hit_feedback.present logged, and the
      hooks run on its "hit_present_done".
    - "hit" rows are the K3 hits update_all decided, logged by the caller's
      update_all spy (Python's step returns them) and by spy_k3_hits (the
      native step applies them itself)."""
    from tests.helpers import presentation_observer
    hexer = hexer or hx

    def on(kind, *a):
        if kind == "hit_present":
            kw, sp_is_point = a
            point = TGPoint3(*kw["point"])
            sp = (point if sp_is_point
                  else _xyz_point(kw["shield_point"]))
            calls.append((
                "hit_present", tick(), label(kw["ship"]),
                hexer(kw["damage"]), hexer(point), label(kw["source"]),
                hexer(_xyz_point(kw["normal"])), hexer(kw["weapon_type"]),
                hexer(kw["radius"]), hexer(sp),
                sp is not None and sp is point,
                hexer(kw["absorbed_shields"]),
                hexer(kw["absorbed_subsystem"]),
                hexer(kw["absorbed_hull"]), label(kw["subsystem"]),
                repr(kw["sub_transition"]), kw["persist_decal"],
                kw["allow_structural_wear"], bool(kw["ship_instances"]),
                hexer(_xyz_point(kw["tangent"])), hexer(kw["decal_radius"]),
                hexer(kw["decal_dent"]), kw["single_impact"],
                hexer(kw["shield_radius"]), sorted(kw)))
        elif kind == "hit_present_done":
            for hook in list(after or ()):
                hook()

    presentation_observer.add(mp, on)


def spy_k3_hits(mp, row):
    """The native K3 step's hits, each through `row(torpedo, ship, point,
    normal)` -- the row an update_all spy logged for Python's returned
    hits. Read off the DONE record as
    combat_k3_next returns it (torpedoes resolved before any expire drops
    their rows; a bubble hit's point is the bubble, the fallback tier's
    hit_is_bubble) and logged when the C driver applies the step's hits,
    after the expiries (the TEST-ONLY driver hooks "k3.next" and
    "k3.apply_hits", tests/helpers/driver_hooks.py: the driver is C since T20
    slice 20-I2b and calls the bindings' bodies, never the bindings by
    name). (Until hygiene slice 2.6, K3's frozen oracle's hits too, as its
    install handed them to its apply_hits.) The shield point a hit is presented with is the HIT_PRESENT row's
    (spy_hits; Stage 3c: no `_bubble_entry`)."""
    from tests.helpers import driver_hooks
    pending = []
    real_next = driver_hooks.current("k3.next") or _h.combat_k3_next

    def next_spy(trace=False):
        rec = real_next(trace=trace)
        rows = nc._h.torpedo_registry_probe()["k3_rows"]
        pending[:] = [(rows[th], sh, bubble if is_bubble else point, normal)
                      for th, sh, point, _tier, normal, bubble, is_bubble
                      in rec[3]]
        return rec

    driver_hooks.hook(mp, "k3.next", next_spy)
    apply = driver_hooks.current("k3.apply_hits") or _h.combat_k3_apply_hits

    def apply_spy(pulse, _orig=apply):
        for t, sh, point, normal in pending:
            # The ship as the hits' applier context resolves it (the walk's
            # pins, then the row object table): a live ship's row object.
            row(t, _h.combat_row_object(sh), TGPoint3(*point),
                None if normal is None else TGPoint3(*normal))
        pending.clear()
        return _orig(pulse)

    driver_hooks.hook(mp, "k3.apply_hits", apply_spy)


def step_hits(dt, ships, ship_instances=None):
    """One C torpedo step (projectiles.update_all: K3, which applies its
    hits itself and returns none) and the hits it applied, as (torpedo,
    ship, point, normal) rows in the order it applied them
    (spy_k3_hits)."""
    import pytest
    hits = []
    mp = pytest.MonkeyPatch()
    try:
        spy_k3_hits(mp, lambda t, ship, point, normal: hits.append(
            (t, ship, point, normal)))
        assert projectiles.update_all(dt, ships,
                                      ship_instances=ship_instances) == []
    finally:
        mp.undo()
    return hits


def guide(t, dt):
    """One C guidance step of torpedo `t` (projectile_geometry.cc
    guide_torpedo, through combat_test_guide_torpedo), its writes made in
    the kernel's write order; registered first if it is not in the torpedo
    table. Returns the fields written."""
    if state_probe.read(t, "_k3_row", None) is None:
        at = t.GetContainingSet()
        projectiles.register(t)
        if at is not None:
            from tests.helpers import obj_members
            obj_members.set_containing_set(t, at)
    if state_probe.read(t, "_k3_row", None) is None:
        _h.torpedo_table_rebuild(projectiles._active)
    drift, occ = _h.sensor_clocks()
    r = _h.combat_test_guide_torpedo(state_probe.read(t, "_k3_row"), dt,
                                     False, drift, occ)
    assert r[0] == "done", r
    for name, v in r[1]:
        _sm.put(t, **{name: TGPoint3(*v)})
    return [name for name, _v in r[1]]


#: sorted(kw) of the presentation calls the base spies wrapped, as each
#: native report's row carries it (Stage 9+10 Task E1): beam_contact's
#: kwargs bar shields_block (host_loop._phaser_contact's call), and
#: hit_vfx.spawn's kwargs as _hull_impact_visual passed them.
BEAM_CONTACT_KW = ["normal", "point", "radius", "shield_point", "ship",
                   "ship_instances", "source", "tick_damage", "weapon_type"]
HIT_VFX_KW = ["body_normal", "body_point", "instance_id", "normal", "pSet",
              "severity", "spark_count", "weapon_kind"]


def _hx_point(v):
    """hx() of a TGPoint3 rebuilt from an (x, y, z) report, or None."""
    return None if v is None else hx(TGPoint3(*v))


def spy_presentation(mp, calls, tick, label, contacts=True):
    """Every hit VFX spawn and every shield hit, with their arguments, into
    the compared call log `calls`, in the order they happen (`tick()` the
    arm's tick, `label` its labeller); with `contacts`, every K2 resting
    contact too (spy_rest_contacts: beam_contact's arguments and the
    shields_block it acted on; headless, a contact on a shielded ship
    presents nothing, so the contact itself is what shows it; a shielded one
    on a target with an instance id is a ShieldedContact, left out for the
    shield hit that stands for it).

    A Python caller's spawn or shield hit is its call (the hit_vfx.spawn
    and host_io.shield_hit spies); the K2 drain's are native since Stage
    9+10 Task E1 and HIT_PRESENT's since Task D5, and come from the
    presentation observer as the SAME rows the deleted spies logged (a K2
    rest's are RestRows: the golden rows keep them, compare_calls leaves
    them out; a HIT_PRESENT's are plain rows, as its Python calls' were). What a beam contact or a hit PRESENTS:
    a K2 resting contact is presented at the drain after the step's last
    record (spec 2026-11-02 §4.3-4.4), so presentation is compared per tick
    as a multiset (compare_calls; ruling Q1), while the game-state calls
    logged into the same list keep their order. The instance id is
    compared only as present or not: two loads realize alike but number
    their instances independently."""
    from engine import host_io
    from engine.appc import hit_vfx
    from tests.helpers import presentation_observer
    spawn, shield_hit = hit_vfx.spawn, host_io.shield_hit

    def contact_spy(**kw):
        if "shields_block" in kw:
            acted = kw["shields_block"]
        else:
            acted = bool(combat.shields_block(kw["ship"]))
        calls.append(contact_row(
            ("beam_contact", tick(), label(kw["ship"]), label(kw["source"]),
             hx(kw["point"]), hx(kw["normal"]), hx(kw["shield_point"]),
             hx(kw["tick_damage"]), hx(kw.get("weapon_type")),
             hx(kw.get("radius")), hx(bool(acted)),
             sorted(k for k in kw if k != "shields_block")), acted,
            kw["ship_instances"], kw["ship"]))

    def spawn_spy(position, *args, **kw):
        normal = args[0] if args else kw.get("normal")
        severity = args[1] if len(args) > 1 else kw.get("severity")
        body = kw.get("body_point")
        calls.append(("vfx", tick(), hx(position), hx(normal),
                      repr(severity), kw.get("instance_id") is not None,
                      None if body is None else hx(tuple(map(float, body))),
                      kw.get("weapon_kind"), kw.get("spark_count"),
                      label(kw.get("pSet")), sorted(kw)))
        return spawn(position, *args, **kw)

    def shield_spy(iid, point, *args, **kw):
        calls.append(("shield_hit", tick(), iid is not None,
                      hx(tuple(map(float, point))),
                      tuple(hx(float(a)) if isinstance(a, (int, float))
                            else repr(a) for a in args),
                      sorted(kw)))
        return shield_hit(iid, point, *args, **kw)

    # Which native body the reports belong to: a K2 rest's ("k2_rest"
    # first) are RestRows, a HIT_PRESENT's ("hit_present" first; Stage 9+10
    # Task D5) are the plain rows the base spies logged for
    # hit_feedback.dispatch's own hit_vfx.spawn / host_io.shield_hit calls.
    source = [None]

    def native(kind, *a):
        if kind == "k2_rest":
            source[0] = "rest"
        elif kind == "hit_present":
            source[0] = "hit"
        elif kind == "hit_present_done":
            source[0] = None
        elif kind == "hit_shield":
            # The row shield_spy logged for dispatch's positional call
            # shield_hit(iid, point, rgba, intensity, radius).
            iid, view, _rel, rgba, intensity, radius = a
            calls.append((
                "shield_hit", tick(), iid is not None,
                hx(tuple(map(float, view))),
                (repr(tuple(rgba)), hx(float(intensity)),
                 hx(float(radius))), []))
        elif kind == "shield_hit":
            # The row shield_spy logged for beam_contact's positional call
            # shield_hit(iid, point, rgba, intensity, radius).
            _b, _t, iid, view, _rel, rgba, intensity, radius = a
            calls.append(RestRow((
                "shield_hit", tick(), iid is not None,
                hx(tuple(map(float, view))),
                (repr(tuple(rgba)), hx(float(intensity)),
                 hx(float(radius))), [])))
        elif kind == "hit_vfx":
            # The row spawn_spy logged for _hull_impact_visual's call.
            (position, normal, severity, iid, body, _body_normal,
             weapon_kind, spark_count, pSet) = a
            row = ("vfx", tick(), _hx_point(position), _hx_point(normal),
                   repr(hit_vfx.Severity(severity)), iid is not None,
                   None if body is None else hx(tuple(map(float, body))),
                   weapon_kind, spark_count, label(pSet), list(HIT_VFX_KW))
            calls.append(RestRow(row) if source[0] == "rest" else row)

    def first_sight(**kw):
        # An unshielded rest's hull flash names its target's set: the
        # deleted beam_contact's hit_vfx.spawn made `label` see the set
        # there, in EVERY arm, and `label` numbers unnamed objects by first
        # sight ("SetClass#n"). The native arm's RestRow vfx row still
        # labels it at that moment; the oracle (its presentation cut) no
        # longer would, so this labels it in both arms at the rest, keeping
        # the numbering the base arms had (a no-op where the set is known).
        acted = kw["shields_block"] if "shields_block" in kw \
            else bool(combat.shields_block(kw["ship"]))
        if not acted:
            label(frames.containing_set(kw["ship"]))

    mp.setattr(hit_vfx, "spawn", spawn_spy)
    mp.setattr(host_io, "shield_hit", shield_spy)
    if _h is not None:
        presentation_observer.add(mp, native)
        spy_rest_contacts(mp, first_sight)
        if contacts:
            spy_rest_contacts(mp, contact_spy)


#: The presentation calls spy_presentation logs: no order inside a tick
#: (ruling Q1, spec 2026-11-02 §5).
PRESENTATION = ("beam_contact", "vfx", "shield_hit")


def presented(calls):
    """How many presentation calls (beam contacts, VFX spawns, shield hits)
    `calls` holds."""
    return sum(1 for c in calls if c[0] in PRESENTATION)


def split_calls(calls):
    """(every other call, in order; {tick: that tick's presentation calls,
    sorted}). A call's second element is its tick. A ShieldedContact is in
    neither: its shield hit stands for it."""
    ordered, shown = [], {}
    for c in calls:
        if isinstance(c, ShieldedContact):
            continue
        if c[0] in PRESENTATION:
            shown.setdefault(c[1], []).append(c)
        else:
            ordered.append(c)
    return ordered, {t: sorted(v, key=repr) for t, v in shown.items()}


def compare_calls(ref_calls, nat_calls):
    """The game-state calls equal in order; each tick's presentation equal
    as a multiset (ruling Q1), shielded beam contacts left out (their shield
    hits compare: ShieldedContact)."""
    ref, ref_shown = split_calls(
        [c for c in ref_calls if not isinstance(c, RestRow)])
    nat, nat_shown = split_calls(
        [c for c in nat_calls if not isinstance(c, RestRow)])
    for i, (x, y) in enumerate(zip(ref, nat)):
        assert x == y, "call %d differs:\n python %r\n native %r" % (i, x, y)
    assert len(ref) == len(nat)
    assert sorted(ref_shown) == sorted(nat_shown), (sorted(ref_shown),
                                                    sorted(nat_shown))
    for t in ref_shown:
        assert ref_shown[t] == nat_shown[t], (
            "tick %d presentation differs:\n python %r\n native %r" % (
                t, ref_shown[t], nat_shown[t]))


def _place_in_ship(ship, sub):
    """`sub`'s name, made unique within `ship` by its place among the
    subsystems of that name in the ship's own walk order (the same in both
    arms): "Phaser[1]" for the second of two "Phaser" banks."""
    from engine.appc.subsystems import iter_subsystems
    name = sub.GetName()
    same = [s for s in iter_subsystems(ship) if s.GetName() == name]
    if len(same) < 2:
        return name
    for i, s in enumerate(same):
        if s is sub:
            return "%s[%d]" % (name, i)
    return name


def _claim(labels, obj, name):
    """Give `obj` the label `name`; one taken by another object is a
    collision two arms could compare equal through (task review M6)."""
    assert name not in labels.values(), (
        "recorder label %r names two objects" % name)
    labels[id(obj)] = name
    return name


class Recorder:
    """The per-tick record, the call log and the event log of one arm (see
    the module docstring). `ships` are labelled by name; anything else by
    first sight. `observer` answers incoming_ids every tick."""

    def __init__(self, mp, ships, observer, ship_instances=None,
                 native=False, extra=None):
        self.native = native
        # A callable returning more rows for this tick (appended last): what
        # a differential compares beyond this record (posed parts: weapon
        # state, part poses and mount positions -- posed_fight.py).
        self.extra = extra
        self.ships = list(ships)
        self.observer = observer
        self.ship_instances = ship_instances
        self.labels = {id(s): s.GetName() for s in self.ships}
        self.held = []
        self.named = []          # weapons labelled by name (held alive)
        self.torps = []          # every torpedo seen, first-sight order
        self.torp_ids = set()
        self.live = set()        # id()s in flight after the last record
        self.tick = 0
        self.log = []
        self.calls = []
        self.events = []
        self.scan_rows = 0       # scan velocities compared (_scan_rows)
        self.k4 = {"tie_at_cut": 0, "cross_frame": 0}
        self.eligible = None
        self.tally = None
        # Every True can_detect lock-break latch recorded (pair x tick): the
        # "latched" row compares something only while this grows.
        self.latched = 0
        # Every registration the spy saw (the launch's and a hand launch's):
        # check_registered.
        self.registered = 0
        self.queued = effect_split.Queued(mp, self.label, lambda: self.tick)
        self._spy(mp)

    # ── Labels ───────────────────────────────────────────────────────────────

    def label(self, obj):
        if obj is None:
            return None
        name = self.labels.get(id(obj))
        if name is None and isinstance(obj, ShipSubsystem):
            # A recorded ship's subsystem (a weapon, a weapon system), by
            # name: its first sight is often an event delivered at the tick
            # boundary -- a weapon event native delivers there, a damage
            # event both arms deliver there (native damage M2), in an order
            # against the native arm's boundary launches that differs from
            # the reference's mid-step ones. Held apart from the numbered
            # objects, so it never shifts a number.
            owner = obj._owning_ship()
            ship = self.labels.get(id(owner))
            if ship is not None:
                name = _claim(self.labels, obj, "%s/%s" % (
                    ship, _place_in_ship(owner, obj)))
                self.named.append(obj)
        if name is None and isinstance(obj, SetClass):
            # A set, by name, for the same reason (a death's events, which
            # both arms deliver at the boundary, name the ship's set).
            name = _claim(self.labels, obj, "set:%s" % obj.GetName())
            self.named.append(obj)
        if name is None:
            name = self.labels[id(obj)] = "%s#%d" % (type(obj).__name__,
                                                     len(self.held))
            self.held.append(obj)
        if isinstance(obj, Torpedo) and id(obj) not in self.torp_ids:
            self.torp_ids.add(id(obj))
            self.torps.append(obj)
        return name

    def payload(self, evt):
        if not isinstance(evt, WeaponHitEvent):
            return None
        return (hx(evt.GetDamage()), hx(evt.GetHitPoint()),
                hx(evt.GetNormal()), hx(evt.GetRadius()),
                hx(evt.IsHullHit()), hx(evt.GetWeaponType()),
                self.label(evt.GetSubsystem()), self.label(evt.GetTarget()))

    # ── Spies ────────────────────────────────────────────────────────────────

    def _spy(self, mp):
        update_all = projectiles.update_all
        # Every hit as delivered, and K3's decided hits in both arms
        # (spy_hits: the kernels apply theirs without combat.apply_hit).
        spy_hits(mp, self.calls, lambda: self.tick, self.label)

        def hit_row(t, ship, point, normal):
            self.calls.append((
                "hit", self.tick, self.label(t), self.label(ship),
                hx(point), hx(normal)))

        def update_spy(dt, ships, *, ship_instances=None):
            hits = update_all(dt, ships, ship_instances=ship_instances)
            for t, ship, point, normal in hits:
                hit_row(t, ship, point, normal)
            return hits

        mp.setattr(projectiles, "update_all", update_spy)
        spy_k3_hits(mp, hit_row)

        def registered(torpedo, *args):
            # Numbered at launch: with native on, its ET_TORPEDO_FIRED (its
            # first sight before) is delivered at the tick boundary, after
            # objects the rest of the step labels. (A launch K1 deferred is
            # registered there too, with its fire-time set: `args`.) At the
            # launch's registration through its observer, and a hand
            # launch's (`fire`) through the module attribute
            # (tests/helpers/register_spy.py). Counted: a registration the
            # spy missed is labelled at first sight in BOTH arms alike, so
            # the comparison would not show it; check_registered does.
            self.label(torpedo)
            self.registered += 1

        register_spy.after(mp, registered)
        # The presentation calls, in the same log as the apply_hits: their
        # order among the hits is compared (a K2 resting contact's, batched
        # since round trips Task 3, included).
        spy_presentation(mp, self.calls, lambda: self.tick, self.label)

        update = damage_eligibility.update

        def eligibility_spy(ships, _orig=update):
            _orig(ships)
            try:
                game = App.Game_GetCurrentGame()
                player = game.GetPlayer() if game is not None else None
            except Exception:
                player = None
            current = damage_eligibility._current
            view, tie, cross = eligibility_view(player, ships, current,
                                                self.label)
            # Every ship K4 stored is the player or one of this step's
            # listed ships (the scan reads the roster, not the list). The
            # oracle's verdict on the same objects is the recorded view.
            listed = {id(s) for s in ships}
            if player is not None:
                listed.add(id(player))
            same = current <= listed
            self.eligible = (view, same)
            if tie:
                self.k4["tie_at_cut"] += 1
            if cross:
                self.k4["cross_frame"] += 1

        mp.setattr(damage_eligibility, "update", eligibility_spy)

        by_objid = {}
        self._by_objid = by_objid

        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            src = evt.GetSource()
            row = (evt.GetEventType(), self.label(src),
                   self.label(evt.GetDestination()), self.tick,
                   self.payload(evt))
            if isinstance(src, Torpedo):
                by_objid[src.GetObjID()] = self.label(src)
            if self.queued.takes(evt):
                self.queued.rows.append(row)
            else:
                self.events.append(row)
            return _orig(evt)

        event_posts.observe(mp, add_event)

    # ── Record ───────────────────────────────────────────────────────────────

    def bound(self, ship):
        """The ship's broadphase bound: the Python reference's
        (tests/helpers/combat_geometry_twins.py bubble_bound_radius), or in
        the native arm the KERNEL's (the value its ship cache holds; the
        broadphase is conservative, so a bound one ulp off would never show
        in a hit -- it is compared here instead)."""
        if not self.native:
            return hx(geo_twins.bubble_bound_radius(ship))
        try:
            return hx(_h.combat_test_bubble_bound_radius(nc._h.handle_of(ship)))
        except ValueError:
            return "ask"

    def _torp_row(self, t):
        key = state_probe.read(t, "_mount_key")
        if key is not None:
            key = (self.label(key[0]), hx(key[1]), hx(key[2]), hx(key[3]),
                   self.label(key[4]))
        return (self.label(t), t in projectiles._active,
                hx(t.GetTranslate()), hx(state_probe.read(t, "_velocity")),
                hx(state_probe.read(t, "_age")),
                hx(state_probe.read(t, "_last_seen_target_pos")),
                hx(state_probe.read(t, "_last_target_vel")), key,
                # Owned by the torpedo row since Stage 7b Task 5: an
                # attribute read (the dict holds it only row-less).
                self.label(state_probe.read(t, "_target_ship", None)))

    def _scan_rows(self):
        """Each in-flight torpedo's incoming-torpedo scan velocity, while
        the scan is live (not dirty: a dirty scan's rows wait for their
        rebuild): Python's setter writes it in the reference arm, the K3
        kernel in the native one (Stage 3c §3.3)."""
        if nc._h.torpedo_registry_probe()["scan_dirty"]:
            return None
        scan = torpedo_scan.get_scan()
        out = []
        for t in projectiles._active:
            if isinstance(t, Torpedo):
                v = scan.velocity(t.GetObjID())
                out.append((self.label(t), None if v is None else hx(
                    tuple(float(c) for c in v))))
                if v is not None:
                    self.scan_rows += 1
        return out

    def record(self):
        for t in projectiles._active:
            self.label(t)
            self._by_objid.setdefault(t.GetObjID(), self.label(t))
        active = {id(t) for t in projectiles._active}
        row = [self._torp_row(t) for t in self.torps
               if id(t) in active or id(t) in self.live]
        self.live = active
        for s in self.ships:
            hull = s.GetHull()
            shields = s.GetShields()
            row.append((s.GetName(), hx(s.IsDead()),
                        None if hull is None else hx(
                            float(hull.GetCondition())),
                        None if shields is None else tuple(
                            hx(float(shields.GetCurShields(f)))
                            for f in range(6))))
        row.append(("eligible",) + self.eligible)
        row.append(("bounds", [self.bound(s) for s in self.ships]))
        latched = [sd._latched(a, b) for a in self.ships
                   for b in self.ships if a is not b]
        self.latched += sum(1 for v in latched if v)
        row.append(("latched", latched))
        row.append(("scan", self._scan_rows()))
        if type(projectiles._active) is projectiles._ActiveList:
            row.append(("incoming", [
                self._by_objid.get(i, i) for i in projectiles.incoming_ids(
                    self.observer, 3600.0, None, 0)]))
        if self.extra is not None:
            row.extend(self.extra())
        self.log.append(row)


class K3Tally:
    """Wraps combat_k3_next in the native arm: classifies the DONE record the
    kernel returns (one a session since Stage 3b) before Python acts on it.

    Read straight off the record: "ttl" and "ttl_and_hit_same_tick" (DONE's
    expired list less its hits), "hit", "tier:<tier>", "normal", "bubble",
    "hit_is_bubble" and "same_ship_hits" (DONE's hit tuples), and
    "refused:<name>" (DONE's refused_new, each reason once).

    Classified from PYTHON-side state (the torpedo's pre-tick attributes,
    frames.offset_between, the target's IsDead and pose) together with the
    write record's last-seen / velocity: "unguided", "window_end",
    "ballistic_frame", "ballistic_dead", "source_other_frame(_unseen)",
    "guided_visible", "cross_region_homing", "guided_invisible",
    "guided_no_turn" and "cross_region_hit" (the hit ship's and torpedo's
    frames).

    Read off the KERNEL's own counters (combat_k3_counts, posed parts Task
    4): "steer_point:posed" the steer points the kernel decided NATIVELY at
    a posed target's mount or Manual Aim pick (k3_posed_steers); and
    "steer_point:native_mount" the `_mount_key` writes DONE carried (the
    kernel attributed the mount itself: round trips, Task 4),
    cross-checked against k3_native_attributions."""

    def __init__(self, orig):
        self.orig = orig
        self.n = {}
        c = _h.combat_k3_counts()
        self.posed_steers = c["k3_posed_steers"]
        self.native_mounts = c["k3_native_attributions"]

    def bump(self, key, by=1):
        self.n[key] = self.n.get(key, 0) + by

    def __call__(self, trace=False):
        # The ages before the walk: the row owns `_age` (Stage 3c), and the
        # walk's DONE has already advanced it when the record comes back.
        self.ages = {h: state_probe.read(t, "_age")
                     for h, t in nc._h.torpedo_registry_probe()["k3_rows"].items()}
        # Traced: the write log is built only for a caller that asks (the
        # production walk reads none of it).
        rec = self.orig(trace=True)
        self.on_done(rec)
        return rec

    def on_done(self, rec):
        _kind, writes, expired, hits, fresh = rec
        for name in fresh:
            self.bump("refused:" + name)
        c = _h.combat_k3_counts()
        posed = c["k3_posed_steers"]
        self.bump("steer_point:posed", posed - self.posed_steers)
        self.posed_steers = posed
        mounts = sum(1 for w in writes if w[5] is not None)
        assert mounts == c["k3_native_attributions"] - self.native_mounts, \
            (mounts, c["k3_native_attributions"], self.native_mounts)
        self.native_mounts = c["k3_native_attributions"]
        self.bump("steer_point:native_mount", mounts)
        rows = nc._h.torpedo_registry_probe()["k3_rows"]
        for h, _age, seen, _tvel, vel, _mount in writes:
            t = rows[h]
            self.classify(t, h, seen, vel)
        hit_torps = {th for th, *_rest in hits}
        ttl = [h for h in expired if h not in hit_torps]
        self.bump("ttl", len(ttl))
        if ttl and hit_torps:
            self.bump("ttl_and_hit_same_tick")
        ships = {}
        for th, sh, _p, tier, normal, bubble, is_bubble in hits:
            self.bump("hit")
            self.bump("tier:" + tier)
            if normal is not None:
                self.bump("normal")
            if bubble is not None:
                self.bump("bubble")
            if is_bubble:
                self.bump("hit_is_bubble")
            ships[sh] = ships.get(sh, 0) + 1
            t, ship = rows[th], nc.row_object(sh)
            off = frames.offset_between(frames.containing_set(ship),
                                        frames.containing_set(t))
            if off is not None and off != _ZERO:
                self.bump("cross_region_hit")
        for n in ships.values():
            if n > 1:
                self.bump("same_ship_hits")

    def classify(self, t, h, seen, vel):
        # `_target_ship` / `_guidance_lifetime`: owned by the torpedo row
        # since Stage 7b Task 5, so attribute reads.
        target = state_probe.read(t, "_target_ship", None)
        if target is None:
            self.bump("unguided")
            return
        if not self.ages[h] < state_probe.read(t, "_guidance_lifetime"):
            self.bump("window_end")
            return
        tset = frames.containing_set(t)
        gset = frames.containing_set(target)
        off = frames.offset_between(tset, gset)
        if off is None:
            self.bump("ballistic_frame")
            return
        if target.IsDead():
            self.bump("ballistic_dead")
            return
        src = state_probe.read(t, "_source_ship")
        if src is not None and frames.offset_between(
                frames.containing_set(src), gset) is None:
            # _target_visible's `off is None`: can_detect still asks.
            self.bump("source_other_frame")
            if seen is None:
                self.bump("source_other_frame_unseen")
        if seen is not None:
            self.bump("guided_visible")
            if off != _ZERO:
                self.bump("cross_region_homing")
        elif vel is not None:
            self.bump("guided_invisible")
        else:
            self.bump("guided_no_turn")


def compare(ref, nat):
    """Every per-tick row, call and event equal (floats by .hex();
    presentation per tick as a multiset, compare_calls)."""
    assert len(ref.log) == len(nat.log)
    for tick, (a, b) in enumerate(zip(ref.log, nat.log), start=1):
        assert len(a) == len(b), "tick %d: %d rows vs %d" % (tick, len(a),
                                                            len(b))
        for x, y in zip(a, b):
            assert x == y, "tick %d differs:\n python %r\n native %r" % (
                tick, x, y)
    compare_calls(ref.calls, nat.calls)
    for i, (x, y) in enumerate(zip(ref.events, nat.events)):
        assert x == y, "event %d differs:\n python %r\n native %r" % (i, x, y)
    assert len(ref.events) == len(nat.events)
    effect_split.compare(ref.queued, nat.queued)


def trace(rec):
    """What compare compares of one arm's Recorder, as a
    fight_vectors.Trace: the per-tick rows, the calls (compare_calls'
    view), the event log and the queued rows. Its scenes fire no owned
    watcher (effect_split.Queued.assert_observed)."""
    from tests.helpers import fight_vectors as fv
    rec.queued.assert_observed(owned=False)
    tr = fv.Trace()
    tr.per_tick("row", rec.log)
    tr.calls(rec.calls)
    tr.stream("events", rec.events, 3)
    tr.stream("queued", rec.queued.rows, 3)
    return tr


def check_registered(rec):
    """Every torpedo the arm saw was numbered at its registration (the
    spy's count is the torpedoes labelled), and tube launches were among
    them (ET_TORPEDO_FIRED from a torpedo, each one registered). A
    registration the spy missed would be labelled at first sight in both
    arms alike, which the comparison cannot see (checkpoint A sweep A8a)."""
    fired = sum(1 for e in list(rec.events) + list(rec.queued.rows)
                if e[0] == App.ET_TORPEDO_FIRED and isinstance(e[1], str)
                and e[1].startswith("Torpedo#"))
    assert fired > 0, "no tube launch"
    assert rec.registered == len(rec.torps) >= fired, (
        rec.registered, len(rec.torps), fired)


def check_no_refusals(counts, tally):
    """The native arm of a stock fight: K3 refused nothing -- no
    k3_refusals, no guide / steer detail, no refused_new seen by the tally
    -- and the scan left no ship out. (Stage 3b: what K3 cannot decide is a
    counted refusal; a stock fight reaches none.)"""
    bad = {k: v for k, v in counts["k3_refusals"].items() if v}
    assert bad == {}, bad
    assert not any(counts["k3_guide_reasons"].values()), counts
    assert not any(counts["k3_steer_reasons"].values()), counts
    assert not any(k.startswith("refused:") for k in tally.n), tally.n
    assert not any(counts["scan_excluded"].values()), counts


def weapon_rows(label, systems, weapons):
    """Every weapon system's and weapon's fire-control state (the K1
    fight's record, tests/helpers/k1_fight.py):
    floats by .hex(), objects by `label`, a weapon's `_target_offset` by its
    hexes and by WHICH weapon first held that same object, and the former
    missed-wake column (always False since weapon sleep went, Stage 3b; kept
    so the golden A/B's rows keep their shape against a base from before:
    tests/helpers/golden_fight.py)."""
    from engine.appc import weapon_subsystems as ws
    rows = []
    for g in systems:
        def d(name, default=None, g=g):
            return state_probe.read(g, name, default)
        rows.append((label(g), hx(g.IsFiring()), hx(d("_fire_held")),
                     hx(d("_force_update")),
                     hx(d("_last_weapon_idx")),
                     hx(d("_last_group_fired")),
                     label(d("_held_target")),
                     [label(t) for t in d("_target_list", ())]))
    first = {}
    for i, w in enumerate(weapons):
        def d(name, default=None, w=w):
            return state_probe.read(w, name, default)
        energy = isinstance(w, ws._EnergyWeaponFireMixin)
        tube = isinstance(w, ws.TorpedoTube)
        off = d("_target_offset")
        if off is not None:
            first.setdefault(id(off), i)
        rows.append((
            label(w), hx(w.IsFiring()), label(d("_target")),
            hx(d("_fire_timer", 0.0)), hx(d("_depleted")),
            hx(d("_dwell")), hx(d("_beam_on_countdown")),
            w.GetChargeLevel().hex() if energy else None,
            hx(d("_cooldown_remaining")),
            hx(w.GetNumReady()) if tube else None,
            hx(off) if isinstance(off, TGPoint3) else repr(off),
            None if off is None else first[id(off)],
            False))     # the former missed-wake column (see above)
    return rows


# Posed parts (spec docs/superpowers/specs/2026-11-01-native-combat-posed-
# parts-design.md §4.5): every posed hand-back a differential with posed
# ships must see at 0, and the native posed-branch counters it must see run.

#: (counter path, reason) pairs that are 0 in a fight whose posed ships have
#: their slots resolved at every step boundary. Since aim points became
#: plain body points (fire control native only, M5) an offset no mount
#: claims is no hand-back at all, in K1, K2 or K3.
_POSED_ZERO = (
    [("k1_no_fire", None, why) for why in ("part_stale", "decision")]
    + [("k2_refusals", None, why)
       for why in ("part_stale", "aim_point")]
    + [("k3_steer_reasons", None, why)
       for why in ("posed_target", "part_stale", "mount_stale")])


def _read(counts, key, sub, why):
    c = counts[key]
    return (c[sub] if sub is not None else c)[why]


def posed_fallbacks(counts):
    """{name: n} of every posed hand-back that must be 0 (_POSED_ZERO)."""
    return {"%s%s/%s" % (key, "" if sub is None else "[%s]" % sub, why):
            _read(counts, key, sub, why) for key, sub, why in _POSED_ZERO}


def round_trips(counts):
    """The round-trip-removal counters (plan 2026-11-01-native-combat-round-
    trips): K1 walks started with no WALK_START record and its logged beam
    sustains and idle bank stops (Tasks 1-2), K2 resting contacts batched
    and offline system stops logged (Task 3), K3 mounts attributed natively
    (Task 4)."""
    logged = counts["k1_logged"]
    return {"k1_logged/walk_start": logged["walk_start"],
            "k1_logged/beam_sustain": logged["beam_sustain"],
            "k1_logged/idle_bank_stop": logged["idle_bank_stop"],
            "k2_batched_contacts": counts["k2_batched_contacts"],
            "k2_logged_system_stop": counts["k2_logged_system_stop"],
            "k3_native_attributions": counts["k3_native_attributions"]}


def weapon_state_paths(counts):
    """The native weapon-state counters (spec 2026-11-02-native-weapon-
    state-design.md §5): weapons K0 stepped natively. (No write is applied
    in C any more: the rows own every field the kernels write, Stage 3b,
    and every value the damage chain writes, Stage 3d. The one-call scalar
    push's counter, `fast_pushes`, went with the descriptors in T20 slice
    20-G1: no production scalar descriptor was left -- Ruling CPA-79.)"""
    return {"k0_steps": counts["k0_steps"]}


def check_weapon_state_paths(counts):
    """Each native weapon-state path ran in the native arm of a fight."""
    paths = weapon_state_paths(counts)
    for key, n in paths.items():
        assert n > 0, (key, paths)


def check_native_attributions(counts, tally):
    """Round trips Task 4 in a fight: torpedo mounts were attributed by the
    kernel (k3_native_attributions), every one rode a DONE `_mount_key`
    write the tally counted, and no attribution was refused
    (``unattributed``)."""
    native = counts["k3_native_attributions"]
    assert native > 0, counts
    assert tally.n.get("steer_point:native_mount", 0) == native, (
        native, tally.n)
    assert counts["k3_steer_reasons"]["unattributed"] == 0, counts


def posed_branches(counts):
    """The native posed branches: a posed ship's systems walked (K1), a Fire
    aimed at a posed target's offset (K1 `_RESOLVE`), a posed ship's banks
    (K2), a lock on a posed ship's subsystem (K2) and a torpedo steered at a
    posed target's mount or pick (K3)."""
    return {"k1_posed/walks": counts["k1_posed"]["walks"],
            "k1_posed/target_aims": counts["k1_posed"]["target_aims"],
            "k2_posed/banks": counts["k2_posed"]["banks"],
            "k2_posed/lock_aims": counts["k2_posed"]["lock_aims"],
            "k3_posed_steers": counts["k3_posed_steers"]}
