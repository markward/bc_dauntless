"""K3 and K4 decide alone; the step scan leaves out a ship, not the step
(native App layer Stage 3b, Task 4; spec docs/superpowers/specs/2026-11-13-
native-app-stage3b-weapons-design.md §3.2, §4.1-§4.7).

The K3 torpedo kernel no longer stops mid-walk for Python (the old ASK
records: frame, steer_point, guide, shields_block, bubble, resolve_hit) and
no longer hands a whole step back. A session is one `combat_k3_next` call
returning DONE:

- the stock-reachable questions are answered natively (§4.3): a hit is
  resolved with a view offset sent for every scan set (not only the viewing
  set's), and a target outside the step scan is guided from its own row;
- what the mirror cannot represent is a counted refusal,
  `counts()["k3_refusals"][reason]`, logged once, with the stated outcome
  (§4.4): the torpedo flies on its current velocity with no hit test, or is
  not stepped at all, or (a hit the damage chain refuses) the hit is not
  applied and the torpedo is spent;
- the step scan leaves an unrepresentable SHIP out (counted per ship,
  `counts()["scan_excluded"]`), never the whole step (§4.6);
- K4 always decides: a refusal means no ship is eligible (hull only),
  counted in `counts()["k4_refusals"]`;
- the hits' damage writes are applied in one batch after the walk (§3.2).
"""
from tests.helpers import sub_members as _sm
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

from engine.appc import damage_eligibility  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import once_log
from engine.appc.math import TGPoint3  # noqa: E402
from engine.core.tracked_instances import TrackedInstances  # noqa: E402
from engine.systems import frames, region_hooks, resolve  # noqa: E402
from tests.helpers import k3_fight  # noqa: E402
from tests.helpers import driver_hooks  # noqa: E402
from tests.unit.test_native_k3_dispatch import (  # noqa: E402
    DT, GALAXY_VORCHA, World, _Unnamed, _calls, _hx, _replay)
from tests.helpers.rowless import forget_row  # noqa: E402

#: Every K3 refusal reason (k3_projectiles.h K3Refusal), zeros included.
K3_REASONS = {"table", "unrepresentable", "stale_ref", "torpedo_xform",
              "ship_cache", "frame", "steer_point", "guide",
              "shields_block", "bubble", "resolve_hit", "hit_context",
              "hit_unrepresentable", "hit_fallback"}
#: Every step-scan exclusion (step_scan.h ScanWhy).
SCAN_REASONS = {"no_row", "stale", "is_dead", "not_ship", "duplicate",
                "set"}
#: Every K4 refusal (k4_eligibility.h K4Refusal).
K4_REASONS = {"player", "nonfinite", "frame", "set"}

BOP = ("Bop", "birdofprey", (-20.0, 60.0, 5.0), 0.0)


@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _nonzero(d):
    return {k: n for k, n in d.items() if n}


def _refusals(c=None):
    return _nonzero((c or nc.counts())["k3_refusals"])


def _native(monkeypatch, script, ticks, ships=None, setup=None):
    """`script` under native on only: (world, counts)."""
    with monkeypatch.context() as mp:
        w = World(mp, ships or GALAXY_VORCHA, "k3_refusals")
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


# ── The session ──────────────────────────────────────────────────────────────

def test_k3_session_has_no_ask():
    """K3's records are DONE only; nothing answers a question mid-walk."""
    assert dict(_h.combat_k3_kinds()) == {"DONE": 0}
    assert not hasattr(_h, "combat_k3_answer")


def test_counts_name_every_reason():
    c = nc.counts()
    assert set(c["k3_refusals"]) == K3_REASONS, c["k3_refusals"]
    assert set(c["scan_excluded"]) == SCAN_REASONS, c["scan_excluded"]
    assert set(c["k4_refusals"]) == K4_REASONS, c["k4_refusals"]
    for gone in ("k3_asks", "k3_python_reasons", "k3_python_steps",
                 "k3_hit_python", "k3_hit_python_reasons",
                 "k4_python_reasons"):
        assert gone not in c, gone


class _K3Kinds:
    """The real module with combat_k3_kinds answering `kinds`."""

    def __init__(self, real, kinds):
        self._real, self._kinds = real, kinds

    def __getattr__(self, name):
        if name == "combat_k3_kinds":
            return lambda: dict(self._kinds)
        return getattr(self._real, name)


def test_a_k3_build_with_asks_fails_the_self_check(monkeypatch):
    """A K3 kernel with any record kind but DONE is from before Stage 3b:
    configure raises naming it."""
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _K3Kinds(_h, {"DONE": 0, "ASK": 1}))
    with pytest.raises(RuntimeError, match="self-check.*K3"):
        nc.configure({})
    assert not nc._h.combat_live()
    nc.reset()
    monkeypatch.setattr(nc, "_h", _h)
    nc.configure({})
    assert nc._h.combat_live()


# ── Native answers (§4.3) ────────────────────────────────────────────────────

def _two_regions(w, mp):
    """A second set in the SAME frame as the world's own (one system key,
    anchors 1000 GU apart), the Vor'cha moved
    into it (the same place in system coordinates), and the Bird of Prey,
    NOT in ships_list, there too. The player (the Galaxy) stays in the first
    set: the second is not the viewing set. The Vor'cha has a render
    instance (a stale InstanceId: the trace takes the sphere tier), so its
    hit is resolved with the second set's view offset."""
    tag = w.tag + "_r2"
    # The system's map is the resolver's answer for the two set names, and
    # each set reaches its frame through the frame's real door, the region
    # hook's mark_mapped (Stage 11+12 Task A3: the frame lives on the Set
    # row, written at its doors; a frame_of patched after them would reach
    # the Python arm only).
    anchor = {w.tag: (0.0, 0.0, 0.0), tag: (1000.0, 0.0, 0.0)}
    real_anchor, real_system = resolve.anchor_of, resolve.system_of
    mp.setattr(resolve, "anchor_of",
               lambda name: anchor[name] if name in anchor
               else real_anchor(name))
    mp.setattr(resolve, "system_of",
               lambda name: "K3Test" if name in anchor else real_system(name))
    region = App.SetClass_Create()
    App.g_kSetManager.AddSet(region, tag)
    region_hooks.mark_mapped(w.set)
    region_hooks.mark_mapped(region)
    for name in ("Vorcha", "Bop"):
        ship = w.ships[name]
        p = ship.GetWorldLocation()
        w.set.RemoveObjectFromSet(name)
        region.AddObjectToSet(ship, name)
        ship.SetTranslateXYZ(p.x - 1000.0, p.y, p.z)
    w.listed = [w.ships["Galaxy"], w.ships["Vorcha"]]
    w.instances = TrackedInstances({w.ships["Vorcha"]: _h.InstanceId()})
    close = w.close

    def close_regions():
        close()
        App.g_kSetManager.DeleteSet(tag)
        # The world's map ends through the map's door (resolve.reset_cache
        # re-pushes every live set's frame), so a later world's mirror audit
        # meets these sets, still alive in this one, with the frames their
        # real map gives them.
        mp.setattr(resolve, "anchor_of", real_anchor)
        mp.setattr(resolve, "system_of", real_system)
        resolve.reset_cache()
    w.close = close_regions


def test_torpedo_homes_on_a_target_in_another_region_set(monkeypatch):
    """Review Focus 4. Shots from the Galaxy at the Vor'cha in another
    region set of the same system (not the viewing set; it has a render
    instance) home and hit exactly as Python's update_all did (its case
    of tests/fixtures/k3_kernel_vectors.json.gz, recorded from K3's frozen
    oracle: test_native_k3_dispatch._replay): the hit is
    resolved natively with that set's view offset (no resolve_hit refusal).
    A shot at the Bird of Prey, outside ships_list, is guided from its row
    (no guide refusal). No refusal at all."""

    def script(w, t):
        g, v, b = w.ships["Galaxy"], w.ships["Vorcha"], w.ships["Bop"]
        if t == 0:
            w.fire(g, (0.5, 4.0, 0.0), (2.0, 59.0, 3.0), target=v)
            w.fire(g, (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0), target=v)
            w.fire(g, (0.0, 4.0, -0.5), (-25.0, 50.0, 2.0), target=b)

    ships = GALAXY_VORCHA + (BOP,)
    nat, counts = _replay(monkeypatch, script, 120, ships=ships,
                          setup=_two_regions)
    assert any(c[3] == "Vorcha" for c in _calls(nat, "hit")), nat.calls
    assert counts["k3_runs"] > 0, counts
    assert _refusals(counts) == {}, counts["k3_refusals"]
    assert _nonzero(counts["scan_excluded"]) == {}, counts


def test_a_raising_view_offset_is_omitted_and_counted(monkeypatch):
    """A scan set whose view offset raises (frames.view_offset): the driver
    omits it from the context (counted, logged once) instead of letting the
    exception escape run_k3; a hit on a ship with an instance there is then
    the resolve_hit refusal -- the torpedo flies on. Native only: the
    Python reference raises."""

    def setup(w, mp):
        _two_regions(w, mp)
        region = w.ships["Vorcha"].GetContainingSet()
        real, run_k3 = frames.view_offset, nc.run_k3
        inside = [False]

        def view_offset(pSet):
            # Only while K3's driver builds its context (K2's phaser
            # context reads view offsets too: not this test's subject).
            if inside[0] and pSet is region:
                raise ZeroDivisionError("probe")
            return real(pSet)

        def run_k3_spy(*a, **k):
            inside[0] = True
            try:
                return run_k3(*a, **k)
            finally:
                inside[0] = False
        mp.setattr(frames, "view_offset", view_offset)
        mp.setattr(nc, "run_k3", run_k3_spy)

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            w.fire(g, (0.5, 4.0, 0.0), (2.0, 59.0, 3.0), target=v)

    nat, counts = _native(monkeypatch, script, 120,
                          ships=GALAXY_VORCHA + (BOP,), setup=setup)
    assert counts["k3_view_offset_skips"] > 0, counts
    assert _refusals(counts) == {
        "resolve_hit": counts["k3_refusals"]["resolve_hit"]}, counts
    assert counts["k3_refusals"]["resolve_hit"] > 0, counts
    assert not _calls(nat, "hit"), nat.calls
    assert ("k3_view_offset", "skipped") in once_log.keys()


# ── Per-ship and per-torpedo refusals (§4.4, §4.6) ───────────────────────────

def _rowless_bop(w, mp):
    """The Bird of Prey is in ships_list but has no mirror row (row-less
    via forget_rows (3e Task 6)):
    the step scan leaves it out."""
    w.listed = [w.ships["Galaxy"], w.ships["Vorcha"], w.ships["Bop"]]
    forget_row(w.ships["Bop"])


def _at_vorcha_and_bop(w, t):
    """T1, GUIDED at the Vor'cha, hits it on the first step; T2 is guided
    at the row-less Bird of Prey, in the same set. T1's can_detect walks
    that set's ships, the row-less one among them: it is skipped (not a
    blocker; sensor_skipped_members), so T1 is guided and hits."""
    if t == 0:
        g, v, b = w.ships["Galaxy"], w.ships["Vorcha"], w.ships["Bop"]
        p = v.GetWorldLocation()
        w.fire(g, (p.x, p.y - 0.5, p.z), (0.0, 60.0, 0.0), target=v)
        w.fire(g, (-20.0, 10.0, 5.0), (0.0, 60.0, 0.0), target=b)


def test_one_unrepresentable_ship_does_not_stop_other_torpedoes(
        monkeypatch):
    """Review Focus 5. One ship in ships_list the scan cannot represent (no
    row): the scan leaves out that ship alone (scan_excluded no_row), and
    the other, GUIDED torpedo in the same set still steps, is guided (its
    can_detect skips the row-less set member) and hits."""
    nat, counts = _native(monkeypatch, _at_vorcha_and_bop, 1,
                          ships=GALAXY_VORCHA + (BOP,), setup=_rowless_bop)
    assert _nonzero(counts["scan_excluded"]) == {"no_row": 1}, counts
    assert counts["sensor_skipped_members"]["rock_members"] > 0, counts
    assert counts["k3_guide_reasons"].get("can_detect", 0) == 0, counts
    t1 = [r for r in nat.log[-1] if r[0] == "T1"][0]
    assert t1[5] is not None                    # T1 was guided (last seen)
    hits = _calls(nat, "hit_present")
    assert [h[3] for h in _calls(nat, "hit")] == ["Vorcha"], nat.calls
    assert hits, nat.calls
    assert counts["k3_runs"] == 1, counts


def test_torpedo_at_an_excluded_ship_flies_on(monkeypatch):
    """The torpedo aimed at the left-out ship (its target ref unnamed:
    stale_ref) flies on its current velocity -- no guidance, no hit test --
    and is still in flight; counted once, logged once."""
    nat, counts = _native(monkeypatch, _at_vorcha_and_bop, 1,
                          ships=GALAXY_VORCHA + (BOP,), setup=_rowless_bop)
    row = [r for r in nat.log[-1] if r[0] == "T2"][0]
    assert row[1] is True                       # still in flight
    assert row[2] == _hx(TGPoint3(-20.0, 10.0 + 60.0 * DT, 5.0))
    assert row[3] == _hx(TGPoint3(0.0, 60.0, 0.0))     # not turned
    assert _refusals(counts) == {"stale_ref": 1}, counts["k3_refusals"]
    assert ("k3_refusal", "stale_ref") in once_log.keys()


def test_refused_hit_spends_the_torpedo(monkeypatch):
    """A hit the native damage chain cannot apply (the Vor'cha's mount
    order names a subsystem the mirror cannot: dmg_target_representable
    is false) is not applied, and the torpedo is spent: expired, its exit
    event posted, the hull untouched."""

    def setup(w, mp):
        v = w.ships["Vorcha"]
        first = next(s for s in v.GetSubsystems()
                     if s is not None and s is not v.GetHull())
        _sm.put(first, _children=[_Unnamed((31.5, 32.5, 33.5))] + list(
            _sm.get(first, '_children')))
        _h.part_push_mount_order(v)

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            w.hull0 = v.GetHull().GetCondition()
            p = v.GetWorldLocation()
            w.fire(g, (p.x, p.y - 0.5, p.z), (0.0, 60.0, 0.0))

    nat, counts = _native(monkeypatch, script, 2, setup=setup)
    assert _refusals(counts) == {"hit_unrepresentable": 1}, counts
    row = [r for r in nat.log[0] if r[0] == "T1"][0]
    assert row[1] is False                      # spent
    assert any(e[0] == App.ET_TORPEDO_EXITED_SET and e[1] == "T1"
               for e in nat.events), nat.events
    assert not _calls(nat, "hit_present"), nat.calls
    vorcha = [r for r in nat.log[-1] if r[0] == "Vorcha"][0]
    assert vorcha[1] == _hx(float(nat.hull0))


# ── No Python mid-kernel (Ruling 1) ──────────────────────────────────────────

def test_k3_walk_makes_no_python_call(monkeypatch):
    """Ruling 1a: from the session's first combat_k3_next call to its end
    (combat_k3_end), no Python 'call' event, though the walk crosses what
    used to stop it: a target outside ships_list (ASK guide), a region set
    that is not the viewing set with a render instance (ASK resolve_hit),
    a row-less listed ship (the whole step to Python) and a target with a
    mount the mirror cannot name (ASK steer_point). One tick first warms
    the write applier's kind cache."""
    calls = []
    windows = []

    def setup(w, mp):
        _two_regions(w, mp)
        w.listed = [w.ships["Galaxy"], w.ships["Vorcha"], w.ships["Bop"]]
        v = w.ships["Vorcha"]
        first = next(s for s in v.GetSubsystems()
                     if s is not None and s is not v.GetHull())
        _sm.put(first, _children=[_Unnamed((31.5, 32.5, 33.5))] + list(
            _sm.get(first, '_children')))
        _h.part_push_mount_order(v)
        # The driver is C (T20 slice 20-I2b): its "k3.next" / "k3.end" hook
        # points stand where it calls the bindings (on top of the World's
        # hit spy, k3_fight.spy_k3_hits, armed at "k3.next").
        real_next = driver_hooks.current("k3.next") or _h.combat_k3_next
        real_end = driver_hooks.current("k3.end") or _h.combat_k3_end

        def hook(frame, event, arg):
            # The test's own wrappers, and the hit spy the World installs
            # (k3_fight.spy_k3_hits reads the DONE record as it returns),
            # are not the engine's Python.
            if event == "call" and frame.f_code not in skip and \
                    frame.f_code.co_filename != k3_fight.__file__:
                calls.append(frame.f_code.co_name)

        def wrapped_next():
            if w.n >= 2:
                windows.append(w.n)
                sys.setprofile(hook)
            try:
                return real_next()
            except BaseException:
                sys.setprofile(None)
                raise

        def wrapped_end():
            try:
                return real_end()
            finally:
                sys.setprofile(None)
        skip = {wrapped_next.__code__, wrapped_end.__code__}
        driver_hooks.hook(mp, "k3.next", wrapped_next)
        driver_hooks.hook(mp, "k3.end", wrapped_end)

    def script(w, t):
        g, v, b = w.ships["Galaxy"], w.ships["Vorcha"], w.ships["Bop"]
        if t == 0:
            w.fire(g, (0.5, 4.0, 0.0), (2.0, 59.0, 3.0), target=v)
            w.fire(g, (0.0, 4.0, -0.5), (-25.0, 50.0, 2.0), target=b)
            w.fire(g, (-0.5, 4.0, 0.0), (-3.0, 59.5, 1.0), target=v,
                   offset=TGPoint3(0.25, -1.5, 0.75))
        elif t == 1:
            forget_row(w.ships["Bop"])

    try:
        _nat, counts = _native(monkeypatch, script, 4,
                               ships=GALAXY_VORCHA + (BOP,), setup=setup)
    finally:
        sys.setprofile(None)
    assert windows, "the hooked ticks never ran K3"
    assert calls == [], calls
    assert counts["k3_runs"] == 4, counts
    assert _nonzero(counts["scan_excluded"]) == {"no_row": 3}, counts


def _damage_state(ship):
    """The hull's condition and every shield face: what a torpedo hit
    writes (the shields first, the rest into the hull)."""
    s = ship.GetShields()
    return (ship.GetHull().GetCondition(),
            tuple(s.GetCurShields(f) for f in range(s.NUM_SHIELDS)))


def test_k3_hit_damage_lands_in_the_post_walk_batch(monkeypatch):
    """Ruling 1b: the hit's damage is computed by ONE post-walk call
    (combat_k3_apply_hits), not during the walk: the Vor'cha is untouched
    when combat_k3_next returns DONE, and damaged once the step is over.
    No write is applied: the row owns every value the hit writes (Stage
    3d)."""
    seen = {}

    def setup(w, mp):
        # Shields down: the hit lands on the hull (the row owns its
        # condition, Stage 3d, as it owns the shield faces).
        w.ships["Vorcha"].GetShields().TurnOff()
        real_next = driver_hooks.current("k3.next") or _h.combat_k3_next

        def wrapped_next():
            rec = real_next()
            if rec[3]:          # this DONE carries the hit
                seen["at_done"] = _damage_state(w.ships["Vorcha"])
            return rec
        driver_hooks.hook(mp, "k3.next", wrapped_next)

    def script(w, t):
        if t == 0:
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            seen["before"] = _damage_state(v)
            p = v.GetWorldLocation()
            w.fire(g, (p.x, p.y - 0.5, p.z), (0.0, 60.0, 0.0), damage=400.0)

    nat, counts = _native(monkeypatch, script, 1, setup=setup)
    assert seen["at_done"] == seen["before"], seen
    assert _damage_state(nat.ships["Vorcha"]) != seen["before"], seen
    assert counts["k3_native_hits"] == 1, counts
    assert "k3_damage_batches" not in counts
    assert "k3_damage_batch_writes" not in counts
    assert _refusals(counts) == {}, counts["k3_refusals"]


# ── K4 (§4.4) ────────────────────────────────────────────────────────────────

def test_k4_refusal_means_hull_only(monkeypatch):
    """A player the mirror cannot name (no row: forget_rows): K4 refuses
    (`player`) and decides that no ship is eligible for subsystem damage
    (hull only)."""
    with monkeypatch.context() as mp:
        w = World(mp, GALAXY_VORCHA, "k4_refusal")
        try:
            g = w.ships["Galaxy"]
            damage_eligibility.set_current({id(g), id(w.ships["Vorcha"])})
            forget_row(g)
            nc.step_scan()
            nc.k4_update(g, w.listed)
            assert damage_eligibility.current() == frozenset()
            c = nc.counts()
            assert _nonzero(c["k4_refusals"]) == {"player": 1}, c
            assert ("k4_refusal", "player") in once_log.keys()
        finally:
            nc.clear_step()
            w.close()


def test_k4_reads_an_excluded_ship_as_ineligible(monkeypatch):
    """A ship the scan left out (no row) is never eligible; the others are
    scored as before."""
    with monkeypatch.context() as mp:
        w = World(mp, GALAXY_VORCHA + (BOP,), "k4_excluded")
        try:
            b = w.ships["Bop"]
            forget_row(b)
            ships = [w.ships["Galaxy"], w.ships["Vorcha"], b]
            nc.step_scan()      # the Ships roster: these three
            nc.k4_update(w.ships["Galaxy"], ships)
            got = damage_eligibility.current()
            assert id(b) not in got
            assert id(w.ships["Vorcha"]) in got
            assert id(w.ships["Galaxy"]) in got
            assert _nonzero(nc.counts()["k4_refusals"]) == {}
        finally:
            nc.clear_step()
            w.close()


def test_k4_decides_every_step(monkeypatch):
    """damage_eligibility.update is K4's every step (the Python selection
    is deleted; its frozen copy's verdicts are
    tests/fixtures/k4_eligibility_vectors.json.gz)."""
    with monkeypatch.context() as mp:
        w = World(mp, GALAXY_VORCHA, "k4_always")
        try:
            for _ in range(3):
                w.tick()
            assert nc.counts()["k4_runs"] == 3
        finally:
            w.close()


def test_scan_exclusion_is_logged_once(monkeypatch):
    nat, counts = _native(monkeypatch, _at_vorcha_and_bop, 3,
                          ships=GALAXY_VORCHA + (BOP,), setup=_rowless_bop)
    assert _nonzero(counts["scan_excluded"]) == {"no_row": 3}, counts
    assert ("scan_excluded", "no_row") in once_log.keys()
