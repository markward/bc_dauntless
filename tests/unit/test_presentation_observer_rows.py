"""K2's resting contacts presented natively, and the presentation observer's
rows (native App layer Stage 9+10 Task E1; spec docs/superpowers/specs/
2026-11-19-native-app-stage9-10-design.md §8.2, §7.2 "The golden scenes'
presentation spies are retargeted, not dropped").

The drain presents every rest (native/src/host/k2_present.h). The golden
spy (tests/helpers/k3_fight.spy_presentation) now rebuilds its rows from
the TEST-ONLY presentation observer (native/src/host/presentation_
observer.h); these tests hold those rows to the ones the deleted Python
spies logged on a scripted contact, each value worked out here from the
Python that is left (the deleted host_loop._phaser_damage_for_tick's
answers, recorded from K2's frozen oracle as this file's cases of
tests/fixtures/k2_kernel_vectors.json.gz; combat.
weapon_splash_radius, hit_feedback.spark_params, host_io.world_to_body):
the base helpers' row formulas, kept below as the oracle. They also pin
what the drain does that no vector records: a rest naming an object gone
before the drain is skipped and counted (``k2_present_gone``, the Task 0
carry: R11 never reaches it), ``k2_present_python`` stays 0, a rest whose
shields the kernel could not read is counted unpresentable, the bank's
values are its row's (a patched getter is not seen), and the drain refuses
to run outside the session's applier context.

Real headless hull instances (tests/helpers/headless_models.py) through the
K2 rest scenes (tests/helpers/k2_rest_scenes.py), built from objects, no
mission.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "presentation_set_observer"),
    reason="native presentation observer not built")

from engine import host_io, host_loop  # noqa: E402
from engine.appc import combat, hit_feedback  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import once_log
from engine.appc.math import TGPoint3  # noqa: E402
from engine.systems import frames  # noqa: E402
from tests.helpers import k2_rest_scenes as scenes  # noqa: E402
from tests.helpers import k1_fight  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import contract_vectors as cv  # noqa: E402
from tests.helpers.headless_models import Models  # noqa: E402
from tests.helpers.k3_fight import (  # noqa: E402
    BEAM_CONTACT_KW, HIT_VFX_KW, RestRow, ShieldedContact, hx, split_calls,
    spy_presentation)
from tests.helpers.driver_hooks import current as _driver_current
from tests.helpers.driver_hooks import hook as _driver_hook

DT = scenes.DT


def _point(xyz, tier, emitter, target_pos, bubble):
    """The deleted native_combat._k2_points' impact point (the oracle)."""
    if tier == "fallback":
        return TGPoint3(*target_pos)
    if tier == "origin":
        return TGPoint3(*emitter)
    if tier == "bubble":
        return TGPoint3(*bubble)
    return TGPoint3(*xyz)


class Run:
    """A K2 rest scene (`case` of k2_rest_scenes.CASES, `ticks` ticks) with
    the golden presentation spy installed; `rests` the queued rests each
    tick, read just before the drain (combat_k2_rests, TEST-ONLY), with
    their Python objects; `before_drain(run)` hooks that moment."""

    def __init__(self, mp, case, ticks, before_drain=None, setup=None):
        k1_fight._seed_every_rng(0)
        self.calls = []
        self.rests = []
        self.anchors = []       # host_io.world_to_body, before each drain
        with Models(mp) as models:
            w = self.w = scenes.World(mp, case, models)
            w.end_tick = lambda: None
            try:
                if case.get("shields_off"):
                    w.target.GetShields().TurnOff()
                if setup is not None:
                    setup(w, mp)
                spy_presentation(mp, self.calls, lambda: w.n, w.label)
                # A drain hook armed by `setup` is wrapped, as a patch's
                # wrapper wrapped the attribute it found.
                real = _driver_current("k2.drain") or _h.combat_k2_drain

                def drain():
                    for e in _h.combat_k2_rests():
                        objs = [nc.row_object(h) for h in e[:4]]
                        self.rests.append((w.n, e, objs))
                        self.anchors.append(_anchor(w.instances, e, objs))
                    if before_drain is not None:
                        before_drain(self)
                    return real()
                _driver_hook(mp, "k2.drain", drain)
                for _ in range(ticks):
                    w.tick()
                self.counts = nc.counts()
                self.instances = w.instances
                self.set_label = w.label(w.set)
            finally:
                if _h.combat_k2_open():
                    _h.combat_k2_abandon()
                w.close()
                nc.reset()


def _anchor(instances, e, objs):
    """host_io.world_to_body of a queued rest's point and normal, as the
    deleted _hull_impact_visual asked it (the VIEW point): None with no
    instance or no normal."""
    point, normal, _b, _d, _r = _rest_values(e, objs)
    iid = instances.get(objs[1])
    if iid is None or normal is None:
        return None
    q = frames.shifted(point, frames.view_offset(
        frames.containing_set(objs[1])))
    return host_io.world_to_body(iid, (q.x, q.y, q.z),
                                 (normal.x, normal.y, normal.z))


#: The deleted host_loop._phaser_damage_for_tick's answers to the inputs a
#: test meets, by input: ((max_damage, max_damage_distance, dist, dt) by
#: hex) -> the answer by hex. Each test's table is its case of
#: tests/fixtures/k2_kernel_vectors.json.gz, recorded from K2's frozen
#: oracle in 92038ae6f at 31ce25623 (tests/helpers/beam_vectors.py; the
#: oracle is deleted: replay only).
_TABLE = {}


@pytest.fixture(autouse=True)
def _damage_table(request):
    _TABLE.clear()
    case = bv.case_name("damage_for_tick")
    target = bv.path("k2_kernel")
    _TABLE["recording"] = cv.recording(target)
    _TABLE["has_case"] = False
    if not _TABLE["recording"]:
        doc = cv.load_cases(target)
        stored = doc["cases"].get(case)
        _TABLE["has_case"] = stored is not None
        _TABLE["stored"] = {_key_of(k): v for k, v in (stored or [])}
    _TABLE["seen"] = {}
    yield
    seen = sorted(_TABLE["seen"].items())
    # A test that failed already said why: one report, not a teardown error
    # (a skipped or xfailed one asked an unknown part of its case).
    if not cv.passed(request):
        return
    if seen:
        # Every answer the test used is in its case (and nothing else).
        bv.answers("k2_kernel", case, seen)
    else:
        # A stored case the test no longer asks is unchecked, so it fails
        # (as contract_vectors.Wants.close does).
        assert not _TABLE["has_case"], (
            "k2_kernel_vectors.json.gz case %s is stored but the test "
            "asked no answer" % case)


def _key_of(k):
    return tuple(tuple(x) if isinstance(x, list) else x for x in k)


def _damage_for_tick(max_damage, max_damage_distance, dist, dt):
    """The phaser falloff's answer (plateau within MaxDamageDistance, then
    R/d), from this test's recorded case: the C drain's tick damage is held
    to it."""
    key = tuple(["f", float(v).hex()] for v in (
        max_damage, max_damage_distance, dist, dt))
    key = _key_of(key)
    if _TABLE["recording"]:
        raise AssertionError("REPLAY ONLY: a re-record needs Mark's consent "
                             "(k2_kernel_vectors.json.gz, the falloff)")
    got = _TABLE["stored"].get(key)
    assert got is not None, ("no recorded falloff answer for %r" % (key,))
    _TABLE["seen"][key] = got
    return float.fromhex(got[1])


def _rest_values(e, objs):
    """(point, normal, bubble, tick_damage, radius) of a queued rest, as the
    deleted Python worked them out (host_loop._phaser_contact)."""
    (_b, _t, _s, _y, emitter, target_pos, dist, _aim, impact, normal, tier,
     bubble, _shields, _flush, level, _iid) = e
    bank = objs[0]
    point = _point(impact, tier, emitter, target_pos, bubble)
    if -3 <= level < 3:
        tick_damage = _damage_for_tick(
            bank.GetMaxDamage(), bank.GetMaxDamageDistance(), dist,
            DT) * host_loop.PHASER_INTENSITY_SCALE[level]
    else:
        tick_damage = None      # Python raised IndexError: unpresentable
    radius = combat.weapon_splash_radius(bank, None)
    return (point, None if normal is None else TGPoint3(*normal),
            None if bubble is None else TGPoint3(*bubble), tick_damage,
            radius)


def _contact_row(run, tick, e, objs, acted):
    """The base beam_contact spy's row (k3_fight.spy_presentation)."""
    point, normal, bubble, tick_damage, radius = _rest_values(e, objs)
    w = run.w
    return ("beam_contact", tick, w.label(objs[1]), w.label(objs[2]),
            hx(point), hx(normal), hx(bubble), hx(tick_damage), hx("phaser"),
            hx(radius), hx(bool(acted)), list(BEAM_CONTACT_KW))


def test_unshielded_rests_rows_are_the_base_rows(monkeypatch):
    """Shields down on an instanced Vor'cha, with a bank damage high enough
    to spark: every rest logs the base beam_contact row (plain: compared)
    and the base hit_vfx.spawn row (a RestRow: kept by the golden rows,
    left out by compare_calls), each value the deleted Python's: the
    rebuilt point, the tick's damage slice, the splash radius, the spark
    count and kind, the body anchor host_io.world_to_body gives."""
    run = Run(monkeypatch, scenes.CASES["sparks"], 3)
    assert run.rests, "no rest queued"
    contacts = [c for c in run.calls if c[0] == "beam_contact"]
    vfx = [c for c in run.calls if c[0] == "vfx"]
    assert len(contacts) == len(vfx) == len(run.rests), run.calls
    assert all(type(c) is tuple for c in contacts), contacts
    assert all(type(c) is RestRow for c in vfx), vfx
    for (tick, e, objs), conv, contact, row in zip(
            run.rests, run.anchors, contacts, vfx):
        assert contact == _contact_row(run, tick, e, objs, False)
        point, normal, _bubble, tick_damage, _radius = _rest_values(e, objs)
        count, kind = hit_feedback.spark_params(
            weapon_type="phaser", severity=hit_feedback.Severity.HULL,
            absorbed_hull=tick_damage)
        assert count > 0, tick_damage
        assert conv is not None
        assert row == ("vfx", tick, hx(point), hx(normal),
                       repr(hit_feedback.Severity.HULL), True,
                       hx(tuple(map(float, conv[0]))), kind, count,
                       run.set_label, list(HIT_VFX_KW))
    c = run.counts
    assert (c["k2_present_native"], c["k2_present_python"],
            c["k2_present_gone"], c["k2_present_unpresentable"]) == (
        len(run.rests), 0, 0, 0), c


def test_shielded_rests_rows_are_the_base_rows(monkeypatch):
    """Shields up on an instanced Vor'cha: each rest's beam_contact row is
    a ShieldedContact (its shield hit stands for it, as before: the golden
    rows and compare_calls leave it out) and its shield hit the row the
    drain's capture logged: the bubble entry (else the point) in VIEW
    coordinates, rgba 0, the phaser intensity, the splash radius."""
    run = Run(monkeypatch, scenes.CASES["shielded"], 3)
    assert run.rests
    contacts = [c for c in run.calls if c[0] == "beam_contact"]
    shields = [c for c in run.calls if c[0] == "shield_hit"]
    assert all(type(c) is ShieldedContact for c in contacts), contacts
    assert all(type(c) is RestRow for c in shields), shields
    assert len(contacts) == len(shields) == len(run.rests)
    for (tick, e, objs), contact, row in zip(run.rests, contacts, shields):
        assert tuple(contact) == _contact_row(run, tick, e, objs, True)
        point, _n, bubble, _d, radius = _rest_values(e, objs)
        anchor = bubble if bubble is not None else point
        view = frames.shifted(anchor, frames.view_offset(
            frames.containing_set(objs[1])))
        assert row == ("shield_hit", tick, True,
                       hx((view.x, view.y, view.z)),
                       (repr((0.0, 0.0, 0.0, 0.0)),
                        hx(hit_feedback.shield_impact_intensity("phaser")),
                        hx(radius)), [])
    ordered, shown = split_calls(run.calls)
    assert [c for t in shown.values() for c in t
            if c[0] == "beam_contact"] == []


def _per_tick(run):
    out = {}
    for tick, _e, _o in run.rests:
        out[tick] = out.get(tick, 0) + 1
    return out


def test_a_gone_rest_is_skipped_and_counted(monkeypatch):
    """Task 0 carry (R11 never reaches it): a rest whose target is gone
    between the walk and the drain is skipped -- nothing reported, nothing
    presented -- and counted k2_present_gone; the ticks before it were
    presented. k2_present_python stays 0. The target's row is really freed
    from the row object table (E1 review N2: `_take_back_rows`, so
    walk.live's lookup answers None), not faked through its handle; the
    last tick, since the target is row-less after."""
    gone_at = 3
    events = []

    def before_drain(run):
        if run.w.n == gone_at:
            h = nc._h.handle_of(run.w.target)
            nc._take_back_rows([h])
            assert _h.combat_row_object(h) is None

    def setup(w, mp):
        from tests.helpers import presentation_observer
        presentation_observer.add(mp, lambda k, *a: events.append((w.n, k)))

    run = Run(monkeypatch, scenes.CASES["unshielded"], gone_at,
              before_drain=before_drain, setup=setup)
    per_tick = _per_tick(run)
    assert per_tick.get(gone_at) and per_tick.get(gone_at - 1), per_tick
    assert [t for t, k in events if t == gone_at] == []
    assert [k for t, k in events if t == gone_at - 1].count("k2_rest") == \
        per_tick[gone_at - 1]
    c = run.counts
    assert c["k2_present_gone"] == per_tick[gone_at], c
    assert c["k2_present_native"] == len(run.rests) - per_tick[gone_at], c
    assert c["k2_present_python"] == 0, c


def test_a_pinned_rest_object_whose_row_is_gone_is_skipped_and_counted(
        monkeypatch):
    """E1 review M3: a rest whose target walk.live still answers (pinned in
    the session's walk) but whose mirror row is gone is skipped and counted
    k2_present_gone, like any gone rest -- not a logic_error out of the
    combat step. Unreachable in play (nothing frees a row inside a
    session); forced here by pinning the target, then unregistering its
    row before the drain."""
    gone_at = 2

    def before_drain(run):
        if run.w.n == gone_at:
            target = run.w.target
            h = nc._h.handle_of(target)
            # Pinned in the open K2 run's pin set (the C driver's; T20
            # slice 20-I1a): the applier context's resolver answers it.
            _h.test_k2_session_pin(target)
            ctx = _h.combat_applier_install(None)     # read it back, unchanged
            _h.combat_applier_install(ctx)
            assert ctx[0].get(h) is target, ctx   # walk.live answers it
            nc._take_back_rows([h])
            _h.combat_unregister(h)               # the mirror row is gone

    run = Run(monkeypatch, scenes.CASES["unshielded"], gone_at,
              before_drain=before_drain)
    per_tick = _per_tick(run)
    assert per_tick.get(gone_at), per_tick
    c = run.counts
    assert c["k2_present_gone"] == per_tick[gone_at], c
    assert c["k2_present_native"] == len(run.rests) - per_tick[gone_at], c


def test_an_unpresentable_rest_is_logged_once(monkeypatch, capsys):
    """E1 review M2: a rest the drain cannot present (here a power level
    that indexes no intensity, written past the setter's clamp) is counted
    k2_present_unpresentable and named by ONE stderr line, the first time
    since the counts' reset, through the K2 refusals' log."""
    once_log.forget()

    def before_drain(run):
        if run.w.n == 1:        # ticks 2 and 3 rest at level 5
            system = run.w.ships["Galaxy"].GetPhaserSystem()
            _sm.put(system, _power_level=5)

    capsys.readouterr()
    run = Run(monkeypatch, scenes.CASES["unshielded"], 3,
              before_drain=before_drain)
    err = capsys.readouterr().err
    c = run.counts
    late = sum(n for t, n in _per_tick(run).items() if t > 1)
    assert late and c["k2_present_unpresentable"] == late, c
    lines = [ln for ln in err.splitlines()
             if "k2_present_unpresentable" in ln]
    assert len(lines) == 1, err
    assert "cannot present" in lines[0], lines


def test_bank_values_are_read_from_the_row(monkeypatch):
    """The tick's damage slice and the splash radius read the bank's ROW
    (state reads, the one patch rule): getters patched on the bank
    instances are not seen -- a patched GetMaxDamage of 1e9 would spark
    every rest, a patched GetDamageRadiusFactor would set the radius."""
    def setup(w, mp):
        for b in w.lit:
            mp.setattr(b, "GetMaxDamage", lambda: 1e9)
            mp.setattr(b, "GetDamageRadiusFactor", lambda: 99.0)

    run = Run(monkeypatch, scenes.CASES["unshielded"], 2, setup=setup)
    contacts = [c for c in run.calls if c[0] == "beam_contact"]
    vfx = [c for c in run.calls if c[0] == "vfx"]
    assert contacts and len(contacts) == len(vfx) == len(run.rests)
    for (_t, e, objs), contact, row in zip(run.rests, contacts, vfx):
        bank = objs[0]
        dist, level = e[6], e[14]
        md, mdd = _sm.get(bank, '_max_damage'), _sm.get(bank, '_max_damage_distance')
        want = _damage_for_tick(md, mdd, dist,
                                DT) * host_loop.PHASER_INTENSITY_SCALE[level]
        drf = _sm.get(bank, '_damage_radius_factor')
        radius = drf if drf > 0.0 else combat.PHASER_DEFAULT_DAMAGE_RADIUS
        assert contact[7] == hx(want) and contact[9] == hx(float(radius))
        assert want < hit_feedback.SPARK_HULL_THRESHOLD
        assert row[8] == 0, row                     # no sparks


def test_the_drain_needs_the_applier_context(monkeypatch):
    """The drain presents through the session's applier context (its gone
    rule is walk.live): with a rest queued and none installed it raises,
    presenting nothing."""
    events = []
    from tests.helpers import presentation_observer
    presentation_observer.add(monkeypatch, lambda k, *a: events.append(k))
    with Models(monkeypatch) as models:
        w = scenes.World(monkeypatch, scenes.CASES["unshielded"], models)
        try:
            w.target.GetShields().TurnOff()
            w.light()
            ctx = {"view_offsets": {_h.combat_dump(nc._h.handle_of(w.target))[
                "_containing_set"]: None}, "trace": False}
            _h.combat_k2_present_constants(*_h.test_k2_present_constants())
            _h.combat_k2_begin([nc._h.handle_of(w.ships["Galaxy"])], DT, 100.0,
                               True, 0.0, ctx)
            _h.combat_k2_next()
            assert _h.combat_k2_rests(), "no rest queued"
            prev = _h.combat_applier_install(None)
            try:
                with pytest.raises(RuntimeError, match="applier context"):
                    _h.combat_k2_drain()
            finally:
                _h.combat_applier_install(prev)
            assert events == []
        finally:
            if _h.combat_k2_open():
                _h.combat_k2_abandon()
            w.close()
            nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.mark.parametrize("case", ("shielded", "sparks", "rock"))
def test_the_drain_enters_no_python(monkeypatch, case):
    """With no observer set, the drain presents its rests -- shield
    splashes, hull flashes with their body anchors and sparks, a rock's --
    entering no Python frame (sys.setprofile sees every one; a C call is a
    'c_call'). Positive control: the same drain with an observer set
    enters it."""
    entered = {}

    def setup(w, mp):
        real = _h.combat_k2_drain

        def drain():
            frames_in = []

            def prof(frame, event, _arg):
                if event == "call":
                    frames_in.append(frame.f_code.co_qualname)
            sys.setprofile(prof)
            try:
                return real()
            finally:
                sys.setprofile(None)
                entered.setdefault(w.n, []).extend(frames_in)
        _driver_hook(mp, "k2.drain", drain)

    def quiet(run):
        # spy_presentation installed an observer: off for ticks 1-2.
        if run.w.n <= 2:
            _h.presentation_set_observer(None)
        else:
            from tests.helpers import presentation_observer
            _h.presentation_set_observer(presentation_observer._dispatch)

    run = Run(monkeypatch, scenes.CASES[case], 3, setup=setup,
              before_drain=quiet)
    assert [t for t, _e, _o in run.rests if t <= 2], "no rest queued"
    assert entered.get(1) == [] and entered.get(2) == [], entered
    assert entered.get(3), "positive control: the observer was entered"
    assert run.counts["k2_present_native"] == len(run.rests)
