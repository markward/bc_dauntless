"""Native App layer Stage 5b, Task 3 (spec docs/superpowers/specs/2026-11-16-
native-app-stage5b-fire-design.md B1, B2, B5, B10, B13; plan Task 3):
StartFiring is ONE C body with four kinds -- WeaponSystem (base),
_HeldFireWeaponSystem (held), TorpedoSystem (torpedo), TractorBeamSystem
(tractor) -- each class's ``StartFiring`` a C method descriptor.

Every comparison is of a scene's EFFECTS (tests/helpers/fire_diff.py) --
rows, ``__dict__``s, events in delivery order, counters, both RNG streams,
the can_detect latch -- held to the frozen Python bodies' effects, recorded
as cases of tests/fixtures/fire_effect_vectors.json.gz while they still
agreed with the C (C runtime phase 2 hygiene Task 2 slice 2.1;
tests/helpers/fire_vectors.py).

With rows the gates are answered from the mirror (no Python gate is
called); when the rows cannot answer, the prescan falls back to the old
gate-calling body, counted by name (B13): ``nc.counts()["fire_fallbacks"]``.
"""
from tests.helpers import main_thread
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import sys
import threading

import pytest

_h = pytest.importorskip("_dauntless_host")

import App
from engine.appc import native_combat as nc
from engine.appc import sensor_detection
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGPoint3
from tests.helpers import fire_diff, fire_vectors, rowless
from tests.helpers.fire_diff import writes as _writes

#: kind -> (firer and target kinds, the firer's weapon-system getter).
_KINDS = {
    "phaser": (("Galaxy", "Vorcha"), "GetPhaserSystem"),
    "pulse": (("Vorcha", "Galaxy"), "GetPulseWeaponSystem"),
    "torpedo": (("Galaxy", "Vorcha"), "GetTorpedoSystem"),
    "tractor": (("Galaxy", "Vorcha"), "GetTractorBeamSystem"),
}

#: Every fallback counter, always present (zeros included).
_FALLBACK_KEYS = frozenset({
    "prescan_pending", "prescan_system_row",
    "prescan_ship_row", "prescan_target_row",
    "prescan_sets", "prescan_kind", "prescan_gate_row",
    "hidden_target_row", "hidden_frame_row",
    "hidden_view", "hidden_belt_miss", "hidden_source_stale",
    # Task 2's carry (B13): the K1 session's target-list read made in
    # Python for a list the native read cannot stand for.
    "session_target_list",
})

#: The scenario table's scenes that are stock (rows answer every gate);
#: rowless_target is the row-less-target fallback scene.
_STOCK_SCENARIOS = sorted(set(fire_diff.SCENARIOS) - {"rowless_target"})

#: The gate functions the old body calls back by name.
_GATES = frozenset({"_is_offline", "_cloak_blocks_fire",
                    "_dewarp_blocks_fire", "_target_undetectable",
                    "_can_engage", "_target_within_range_gu"})


def _system(w, kind):
    return getattr(w.firer, _KINDS[kind][1])()


def _build(kind, *setup):
    """`build` for fire_diff.run: the world for `kind` (the tractor turned
    on: off by default), then each `setup(w, mp)` in turn."""
    def build(mp):
        w = fire_diff.World(mp, kinds=_KINDS[kind][0])
        if kind == "tractor":
            w.firer.GetTractorBeamSystem().TurnOn()
        for fn in setup:
            fn(w, mp)
        return w
    return build


class _Seen:
    """What the engine run's act saw: the fallback counts after it and the
    names of the Python frames it entered."""

    def __init__(self):
        self.counts = None
        self.frames = []


def _act(kind, call=None, seen=None):
    """`act`: `call(system, target)` (default ``system.StartFiring(target)``)
    with the frames it enters recorded into `seen`, then the counts."""
    call = call or (lambda s, t: s.StartFiring(t))

    def act(w, mp):
        system = _system(w, kind)
        frames = seen.frames if seen is not None else None

        def prof(frame, event, arg):
            if event == "call":
                frames.append((frame.f_globals.get("__name__"),
                               frame.f_code.co_name))
        if frames is not None:
            sys.setprofile(prof)
        try:
            out = call(system, w.target)
        finally:
            if frames is not None:
                sys.setprofile(None)
            if seen is not None:
                seen.counts = dict(nc.counts()["fire_fallbacks"])
        return out
    return act


def _pair(name, build, act_of, seen=None):
    """The engine run of one scene held to its recorded case `name` of
    tests/fixtures/fire_effect_vectors.json.gz; the engine run's effects."""
    return fire_vectors.run_case(fire_vectors.FIRE_EFFECT, name, build,
                                 act_of(seen))


def _gates_called(seen):
    return sorted({n for _m, n in seen.frames if n in _GATES})


# ── Every kind, every gate ──────────────────────────────────────────────────

@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("scenario", sorted(fire_diff.SCENARIOS))
def test_kind_and_gate_hold_their_recorded_effects(kind, scenario):
    seen = _Seen()
    # The scenario table's case (tests/unit/test_stage5b_oracles.py's too).
    _pair("start_firing/%s/%s" % (kind, scenario),
          _build(kind, fire_diff.SCENARIOS[scenario]),
          lambda s: _act(kind, seen=s), seen)
    assert set(seen.counts) == _FALLBACK_KEYS
    if scenario in _STOCK_SCENARIOS:
        # The rows answered: no gate was called back.
        assert _gates_called(seen) == [], (scenario, seen.frames)
        assert not any(seen.counts.values()), seen.counts


def test_the_descriptors_are_c_methods():
    for cls in (ws.WeaponSystem, ws._HeldFireWeaponSystem, ws.TorpedoSystem,
                ws.TractorBeamSystem):
        d = cls.__dict__["StartFiring"]
        assert type(d).__name__ == "method_descriptor", cls
    assert "StartFiring" not in ws.PhaserSystem.__dict__
    assert ws.PhaserSystem.StartFiring is \
        ws._HeldFireWeaponSystem.__dict__["StartFiring"]


def test_kind_of_is_isinstance_tractor_first():
    """fire::update's dispatch (Task 4): the kind is isinstance against the
    installed classes, TractorBeamSystem, TorpedoSystem,
    _HeldFireWeaponSystem, WeaponSystem in that order; none for any other
    class. Memoised per type version: a class whose bases change is
    decided again."""
    kind_of = _h._test_start_firing_kind_of
    assert kind_of(ws.WeaponSystem) == "base"
    assert kind_of(ws.PhaserBank) == "base"
    assert kind_of(ws.PhaserSystem) == "held"
    assert kind_of(ws.PulseWeaponSystem) == "held"
    assert kind_of(ws._HeldFireWeaponSystem) == "held"
    assert kind_of(ws.TorpedoSystem) == "torpedo"
    assert kind_of(ws.TractorBeamSystem) == "tractor"
    assert kind_of(ws.ShipSubsystem) is None
    assert kind_of(int) is None

    class Both(ws.TractorBeamSystem):
        pass
    assert kind_of(Both) == "tractor"

    # A plain NativeBase class (the App classes' layout: C runtime phase 2
    # Task 5), so its __bases__ may be reassigned to an App class.
    import _dauntless_host

    class Plain(_dauntless_host.NativeBase):
        pass

    class Later(Plain):
        pass
    assert kind_of(Later) is None
    Later.__bases__ = (ws.TorpedoSystem,)
    assert kind_of(Later) == "torpedo"


# ── The fallbacks: counted by name, effects equal ───────────────────────────

def _rowless_system(kind):
    return lambda w, mp: rowless.forget_row(_system(w, kind))


def _rowless_ship(w, mp):
    rowless.forget_row(w.firer)


def _rowless_target(w, mp):
    rowless.forget_row(w.target)


def _pending_push(which):
    """A push queued for the system, the firing ship or the target (a write
    made off the main thread, waiting for the drain): its row is behind."""
    def setup(w, mp):
        obj = {"ship": w.firer, "target": w.target}.get(which)
        if obj is None:
            obj = _system(w, which)
        _h.offmain_defer_call(obj, lambda o, arg: None, None, "fire_diff_test")
    return setup


def _rowless_parent(kind):
    def setup(w, mp):
        holder = ws.ShipSubsystem("Holder")
        _sm.put(_system(w, kind), _parent_subsystem=holder)
        w.holder = holder
        rowless.forget_row(holder)
    return setup


_FALLBACK_SCENES = {
    "rowless_system": (_rowless_system, "prescan_system_row"),
    "rowless_ship": (lambda kind: _rowless_ship, "prescan_ship_row"),
    "rowless_target": (lambda kind: _rowless_target, "prescan_target_row"),
    "pending_push_system": (_pending_push, "prescan_pending"),
    "pending_push_ship": (lambda kind: _pending_push("ship"),
                          "prescan_pending"),
    "pending_push_target": (lambda kind: _pending_push("target"),
                            "prescan_pending"),
    # (RETIRED, T20 slice 20k-c: the "probe_walk" scene set the deleted
    # Python probe-walk flag to force prescan_probe_walk. The key is gone:
    # the kernel's own guard covers a nested call. The native path's cover
    # is tests/unit/test_native_start_firing.py; a probe walk itself,
    # tests/unit/test_sensor_probes.py.)
    "rowless_parent": (_rowless_parent, "prescan_gate_row"),
}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("scene", sorted(_FALLBACK_SCENES))
def test_fallback_scenes_match_and_are_counted(kind, scene):
    setup, key = _FALLBACK_SCENES[scene]
    seen = _Seen()
    _pair("kinds/fallback/%s/%s" % (kind, scene), _build(kind, setup(kind)),
          lambda s: _act(kind, seen=s), seen)
    assert seen.counts[key] == 1, seen.counts
    assert {k: n for k, n in seen.counts.items() if k != key} == \
        {k: 0 for k in _FALLBACK_KEYS - {key}}, seen.counts
    # The fallback is the old body: its gates are called by name.
    assert "_is_offline" in _gates_called(seen), seen.frames


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_pending_row_free_takes_no_fallback(kind):
    """R-T3a (amends B2): a row free waiting for the drain -- an unrelated
    object collected mid-tick, as a cyclic GC does at any time -- leaves no
    row the prescan reads behind: the rows answer, nothing is counted, and
    the effects equal the Python body's.

    The scene pends its OWN free: the loose subsystem's id is unregistered
    (the engine's destroy of a TGObject, ids.unregister), so its last
    reference goes and the row's free is recorded, whatever ran before
    (held by the id table, it never died: the free the act once saw was an
    earlier run's world). The act must find that very handle pending."""
    from engine.core import ids
    pending, loose_handles = [], []

    def collected(w, mp):
        loose = ws.ShipSubsystem("FireDiffLoose")
        h = handle_of(loose)
        assert h is not None
        loose_handles.append(h)
        ids.unregister(loose.GetObjID())
        del loose
        gc.collect()

    def act_of(seen):
        inner = _act(kind, seen=seen)

        def act(w, mp):
            pending.append([e[0] for e in _h.combat_pending_frees()])
            return inner(w, mp)
        return act
    seen = _Seen()
    _pair("kinds/pending_free/%s" % kind, _build(kind, collected), act_of,
          seen)
    assert loose_handles[-1] in pending[-1], "no row free was pending"
    assert not any(seen.counts.values()), seen.counts
    assert _gates_called(seen) == [], seen.frames


def test_the_prescan_never_reads_the_mirror_flag():
    """Stage 7a (D1; Task 5): an object has the handle only while its row is
    pushed, so the prescan asks the rows, never `_enabled` (its
    prescan_disabled key is gone; a row-less system is rowless_system's
    prescan_system_row). A flag that is not True with the rows live -- a
    state only a test makes -- changes nothing: the rows answer and
    nothing is counted."""
    seen = _Seen()

    def flag_off(w, mp):
        from tests.helpers.live_flag import LIVE
        mp.setattr(LIVE, "live", False)
    fire_diff.run(_build("phaser", flag_off),
        _act("phaser", seen=seen))
    assert not any(seen.counts.values()), seen.counts
    assert _gates_called(seen) == [], seen.frames


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_stock_scenes_count_no_fallback(kind):
    for scenario in _STOCK_SCENARIOS:
        seen = _Seen()
        fire_diff.run(_build(kind, fire_diff.SCENARIOS[scenario]),
            _act(kind, seen=seen))
        assert not any(seen.counts.values()), (scenario, seen.counts)


@pytest.mark.parametrize("seed", range(4))
def test_the_seeded_fire_scene_counts_no_fallback(seed):
    """FireScript.Update over 40 steps reaches start-firing (fire::update
    calls the body of the system's kind, Task 4): every counter stays 0."""
    counts = []
    steps = fire_diff.fire_scene_steps(40)

    def act(w, mp):
        steps(w, mp)
        counts.append(dict(nc.counts()["fire_fallbacks"]))
    fire_diff.run(fire_diff.fire_scene(seed), act, seed=seed)
    assert set(counts[0]) == _FALLBACK_KEYS
    assert not any(counts[0].values()), counts[0]


# ── The tractor's IsOn: the record's on flag, before its None bail ─────────
# (T3 review f1; C runtime phase 2 Task 9: the flag is the subsystem's native
# record's, read by native code, never an attribute or a patch.)

def test_a_patched_is_on_is_not_seen_by_the_tractor_fallback():
    """The tractor's IsOn is read as `_is_on` (PoweredSubsystem.IsOn's
    field, as the base body reads it) on the fallback too: a class patch of
    IsOn does not stop a row-less target's engage (B3, own surface)."""
    hits = []

    def patched(w, mp):
        _rowless_target(w, mp)
        mp.setattr(ws.TractorBeamSystem, "IsOn",
                   lambda self: hits.append(self) or 0, raising=False)

    seen = _Seen()
    out = {}

    def act(w, mp):
        _act("tractor", seen=seen)(w, mp)
        out["writes"] = _writes(_system(w, "tractor"))
    fire_diff.run(_build("tractor", patched), act)
    assert seen.counts["prescan_target_row"] == 1, seen.counts
    assert hits == []
    assert out["writes"][0] is True, out          # _fire_held: it engaged


# ── The torpedo kind's ammo gate (B10) ──────────────────────────────────────

def _empty_finite_ammo(w, mp):
    ammo = w.firer.GetTorpedoSystem().GetCurrentAmmoType()
    _sm.put(ammo, _unlimited=False)
    _sm.put(ammo, _available=0)


def _cant_fire_events(run):
    return [e for e in run["events"] if "ET_CANT_FIRE" in (e[0] or "")]


@pytest.mark.parametrize("rows", [True, False])
def test_torpedo_empty_finite_ammo_posts_cant_fire_and_writes_nothing(rows):
    """A finite empty ammo type: ET_CANT_FIRE posted at the preamble's
    place (the engine's _post_cant_fire, C), nothing written,
    no session -- with rows and on the fallback (a row-less target)."""
    setup = [_empty_finite_ammo] + ([] if rows else [_rowless_target])
    before = {}

    def act_of(seen):
        inner = _act("torpedo", seen=seen)

        def act(w, mp):
            before["w"] = fire_diff.label(w, _writes(_system(w, "torpedo")))
            out = inner(w, mp)
            assert fire_diff.label(w, _writes(_system(w, "torpedo"))) == \
                before["w"]
            return out
        return act
    seen = _Seen()
    run = _pair("kinds/empty_finite_ammo/%s"
                % ("rows" if rows else "rowless"),
                _build("torpedo", *setup), act_of, seen)
    (event,) = _cant_fire_events(run)
    assert event[1:] == (("sub", "Galaxy", "TorpedoSystem", "Torpedoes"),
                         "Galaxy"), event
    assert run["effects"]["nc"]["k1_logged"].get("walk_start", 0) == 0
    # The engine's _post_cant_fire is C (C runtime phase 2 Task 11): the
    # event above is its post, and no Python body of it is entered.
    assert ("engine.appc.weapon_subsystems", "_post_cant_fire") \
        not in seen.frames
    assert sum(seen.counts.values()) == (0 if rows else 1), seen.counts


def test_a_patched_post_cant_fire_is_not_seen():
    """B10: the function captured at install is called, on both paths."""
    calls = []

    def patched(w, mp):
        mp.setattr(ws.TorpedoSystem, "_post_cant_fire",
                   lambda self: calls.append(self))
    for setup in ([], [_rowless_target]):
        run = fire_diff.run(_build(
  "torpedo", _empty_finite_ammo, *setup, patched), _act("torpedo"))
        assert calls == []
        assert len(_cant_fire_events(run)) == 1, run["events"]


# ── Review Focus 1: the descriptor's call shapes ────────────────────────────

class _NotAPoint:
    x, y, z = 1.0, 2.0, 3.0


_SHAPES = {
    "positional": lambda c, s, t: s.StartFiring(t),
    "keyword_target": lambda c, s, t: s.StartFiring(target=t),
    "keywords_swapped": lambda c, s, t: s.StartFiring(
        offset=TGPoint3(1.0, -2.0, 0.5), target=t),
    "offset_positional": lambda c, s, t: s.StartFiring(t, TGPoint3(0, 1, 2)),
    "offset_tuple": lambda c, s, t: s.StartFiring(t, (1.0, 2.0, 3.0)),
    "offset_not_a_point": lambda c, s, t: s.StartFiring(t, _NotAPoint()),
    "no_arguments": lambda c, s, t: s.StartFiring(),
    "unbound_base": lambda c, s, t: ws.WeaponSystem.StartFiring(s, t),
    "unbound_own": lambda c, s, t: c.StartFiring(s, t),
    "unbound_no_self": lambda c, s, t: ws.WeaponSystem.StartFiring(),
    "too_many": lambda c, s, t: s.StartFiring(t, None, 3),
    "unknown_keyword": lambda c, s, t: s.StartFiring(t, aim=None),
    "duplicate_target": lambda c, s, t: s.StartFiring(t, target=t),
    "bound_by_getattr": lambda c, s, t: getattr(s, "StartFiring")(t, None),
}

_OWNER = {"phaser": "_HeldFireWeaponSystem", "pulse": "_HeldFireWeaponSystem",
          "torpedo": "TorpedoSystem", "tractor": "TractorBeamSystem"}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_descriptor_call_shapes_hold_their_recorded_effects(kind, shape):
    def act_of(seen):
        def act(w, mp):
            cls = getattr(ws, _OWNER[kind])
            try:
                return ("ok", _SHAPES[shape](cls, _system(w, kind),
                                             w.target))
            except TypeError as exc:
                # The message names the function its own way (a method
                # descriptor vs a Python function): the type is compared.
                return ("raise", type(exc).__name__, shape,
                        bool(str(exc)))
        return act
    run = _pair("kinds/call_shape/%s/%s" % (kind, shape), _build(kind),
                act_of)
    raising = {"unbound_no_self", "too_many", "unknown_keyword",
               "duplicate_target"}
    assert (run["outcome"][1][0] == ("str", "raise")) == (shape in raising)


def test_descriptor_type_errors_name_the_function_as_python_does():
    w_args = []

    def act(w, mp):
        ph = w.galaxy.GetPhaserSystem()
        out = []
        for fn in (lambda: ph.StartFiring(None, None, 3),
                   lambda: ph.StartFiring(None, aim=1),
                   lambda: ph.StartFiring(None, target=None)):
            try:
                fn()
            except TypeError as exc:
                out.append(str(exc))
        w_args.append(out)
        return None
    fire_diff.run(_build("phaser"), act)
    assert w_args[0] == [
        "_HeldFireWeaponSystem.StartFiring() takes from 1 to 3 positional "
        "arguments but 4 were given",
        "_HeldFireWeaponSystem.StartFiring() got an unexpected keyword "
        "argument 'aim'",
        "_HeldFireWeaponSystem.StartFiring() got multiple values for "
        "argument 'target'"]


def test_the_descriptor_signature_reads_like_the_python_one():
    import inspect
    sig = inspect.signature(ws.WeaponSystem.StartFiring)
    assert str(sig) == "(self, /, target=None, offset=None)"


# ── Review Focus 4: targets that are not a placed ship in the firer's set ──

def _placement(w, mp):
    from engine.appc.placement import PlacementObject_Create
    p = PlacementObject_Create("FireDiffPlacement", w.tag)
    p.SetTranslateXYZ(0.0, 120.0, 0.0)
    w.target = p


def _damageable(w, mp):
    from engine.appc.objects import DamageableObject
    d = DamageableObject()
    w.set.AddObjectToSet(d, "FireDiffDamageable")
    d.SetTranslateXYZ(0.0, 120.0, 0.0)
    w.target = d


def _removed_from_set(w, mp):
    w.set.RemoveObjectFromSet(w.target.GetName())


def _other_set(w, mp):
    other = App.SetClass_Create()
    tag = w.tag + "_other"
    App.g_kSetManager.AddSet(other, tag)
    w.on_close.append(lambda: App.g_kSetManager.DeleteSet(tag))
    w.set.RemoveObjectFromSet(w.target.GetName())
    other.AddObjectToSet(w.target, w.target.GetName())


_ODD_TARGETS = {"placement": _placement, "damageable": _damageable,
                "removed_from_set": _removed_from_set,
                "other_set": _other_set}

#: The fallback each odd target takes, for every kind: None, the rows
#: answer (a PlacementObject and a DamageableObject have Object rows; a
#: target out of every set, or in another, has a live row and answerable
#: sets).
_ODD_TARGET_FALLBACK = {"placement": None, "damageable": None,
                        "removed_from_set": None, "other_set": None}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("target", sorted(_ODD_TARGETS))
def test_non_ship_and_setless_targets_match(kind, target):
    seen = _Seen()
    _pair("kinds/odd_target/%s/%s" % (kind, target),
          _build(kind, _ODD_TARGETS[target]),
          lambda s: _act(kind, seen=s), seen)
    want = dict.fromkeys(_FALLBACK_KEYS, 0)
    if _ODD_TARGET_FALLBACK[target] is not None:
        want[_ODD_TARGET_FALLBACK[target]] = 1
    assert seen.counts == want, seen.counts
    if _ODD_TARGET_FALLBACK[target] is None:
        assert _gates_called(seen) == [], seen.frames


# ── B5: the owned writes ───────────────────────────────────────────────────
# The C write replica's stock-descriptor check (test_the_stock_descriptor_
# check_follows_the_class) is gone with the descriptors: since C runtime
# phase 2 Task 11 the writes are the weapon family's C functions into the
# record, with no descriptor to replace (test_weapons_native pins that a
# patch reaches Python callers only).


def _rowless_extra(w, mp):
    """A second target with no row: listed in `_target_list` as -2, kept in
    the side list `_target_list_unnamed`."""
    from engine.appc.objects import DamageableObject
    extra = DamageableObject()
    w.set.AddObjectToSet(extra, "FireDiffExtra")
    extra.SetTranslateXYZ(0.0, 100.0, 0.0)
    rowless.forget_row(extra)
    w.extra = extra


_WRITE_ORDERS = {
    # (target sequence, offsets)
    "repeat": lambda w: [(w.target, None), (w.target, TGPoint3(1, 2, 3)),
                         (w.target, None)],
    "two_targets": lambda w: [(w.target, None), (w.extra, (1.0, 2.0, 3.0)),
                              (w.target, TGPoint3(0.5, 0.0, -0.5))],
    "unnamed_first": lambda w: [(w.extra, None), (w.target, None),
                                (w.extra, TGPoint3(3, 2, 1))],
}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("order", sorted(_WRITE_ORDERS))
def test_owned_writes_equal_python_descriptor_writes(kind, order):
    """combat_dump and every __dict__ (the `_keep` and `_unnamed` side
    entries included) after each call of the sequence."""
    def act_of(seen):
        def act(w, mp):
            system = _system(w, kind)
            out = []
            for target, offset in _WRITE_ORDERS[order](w):
                system.StartFiring(target, offset)
                objs = {"system": system, "firer": w.firer}
                st = fire_diff.state(w, objs)
                out.append((st["rows"], st["dicts"], st["owned"]))
            return out
        return act
    _pair("kinds/owned_writes/%s/%s" % (kind, order),
          _build(kind, _rowless_extra), act_of)


def test_owned_writes_off_the_main_thread_are_refused_first():
    """The main thread named another thread: a weapon record is written on the main
    thread only (C runtime phase 2 Task 11; before it the descriptors
    queued the push), so StartFiring's first write (`_add_target`) is
    refused, the thread check first and nothing written, as the frozen
    Python body's record writes were (its recorded case)."""
    def off_main(w, mp):
        main_thread.name_main(mp, threading.get_ident() + 1)
        # The world's teardown deletes its set, which writes the objects'
        # records: refused off the main thread (C runtime phase 2 Task 8 fix
        # round 1), so it runs back on the main thread (on_close runs first).
        w.on_close.append(main_thread.restore)
    before = {}

    def act_of(seen):
        inner = _act("phaser", seen=seen)

        def act(w, mp):
            before["w"] = fire_diff.label(w, _writes(_system(w, "phaser")))
            try:
                return inner(w, mp)     # raises: the refusal
            finally:
                before["after"] = fire_diff.label(
                    w, _writes(_system(w, "phaser")))
        return act
    seen = _Seen()
    run = _pair("kinds/off_main", _build("phaser", off_main), act_of, seen)
    assert before["after"] == before["w"]       # nothing written
    kind, exc, msg = run["outcome"]
    assert (kind, exc) == ("raise", "RuntimeError"), run["outcome"]
    assert "main thread only" in msg and "nothing was written" in msg, msg


# ── No Python frame on a stock ship ─────────────────────────────────────────

def test_start_firing_enters_no_python_frame_on_a_stock_ship(monkeypatch):
    """ph.StartFiring(vorcha, None) on a stock ship: the gates, the writes,
    the K1 session and its deferral run in C. The only Python is the
    session's delivery at its end (exception (c): ET_WEAPON_FIRED into the
    event manager's handlers, and the fire sound), so nothing is entered
    outside a delivery. Since Stage 9+10 Task D4 the drain is C
    (``effect_queue.flush`` is ``_h.effect_drain``) and each delivery runs
    under the "delivery" native context (spec, D4 as-built), which only the
    drain pushes: a frame entered under it, and every Python frame below
    one, is the delivery's. A first call and its StopFiring warm the
    caches."""
    from tests.helpers.attr_view import AttrView
    w = fire_diff.World(monkeypatch)
    try:
        ph = w.galaxy.GetPhaserSystem()
        ph.StartFiring(w.vorcha, None)
        ph.StopFiring()
        # The ship's own handler: ShipClass.ProcessEvent is C since C
        # runtime phase 2 Task 13, so the ship's processing of the event is
        # seen as the instance handler it calls.
        reached = []
        globals()["_ship_saw_fired"] = lambda _o, evt: reached.append(evt)
        w.galaxy.AddPythonFuncHandlerForInstance(
            App.ET_WEAPON_FIRED, __name__ + "._ship_saw_fired")
        entered = []
        delivered = []
        inside = set()                 # the live frames of a delivery

        def prof(frame, event, arg):
            if event == "call":
                name = frame.f_globals.get("__name__", "")
                if frame.f_back in inside:
                    inside.add(frame)
                elif _h.native_context() == "delivery":
                    inside.add(frame)
                    delivered.append((name, frame.f_code.co_name))
                elif name.startswith("engine."):
                    entered.append((name, frame.f_code.co_name))
            elif event == "return":
                inside.discard(frame)
        sys.setprofile(prof)
        try:
            ph.StartFiring(w.vorcha, None)
        finally:
            sys.setprofile(None)
        assert entered == []
        # Not vacuous: the session's end really delivered, from the C drain:
        # the WEAPON_FIRED delivery (C since C runtime phase 2 Task 11, so
        # no `effect_queue._weapon_fired` frame) built the event and the
        # ship's event manager handed it to the ship (its C ProcessEvent ran
        # the ship's instance handler, inside the delivery).
        assert ("engine.appc.actions", "TGObjPtrEvent_Create") in delivered, \
            delivered
        assert (__name__, "<lambda>") in delivered, delivered
        assert len(reached) == 1, reached
        assert ph.IsFiring()
        assert AttrView(ph).get("_held_target") is w.vorcha
        assert not any(nc.counts()["fire_fallbacks"].values())
    finally:
        w.close()
