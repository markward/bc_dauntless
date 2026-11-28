"""K2's resting contacts are presented natively at the drain (spec
2026-11-02 §4.4; plan Task 3; every one since native App layer Stage 9+10
Task E1, native/src/host/k2_present.h).

After the K2 step's DONE, combat_k2_drain presents every queued rest. On a
shielded target with an instance id: the shield splash the deleted
beam_contact pushed -- anchor = the bubble entry, else the impact point;
shifted into VIEW coordinates (frames.shifted, doubles); minus the
instance's double translation (host_io._instance_relative); then the
shield_hit binding's own body conversion and push. Otherwise the hull flash
(test_presentation_observer_rows.py and R11's vectors hold it). Nothing
comes back to Python.

Each scenario lights the Galaxy's in-arc banks at the Vor'cha by hand (beams
on, no dwell: every contact rests) and runs ONE combat step twice: the
oracle arm (its rest presentation is cut by Task E1: it reports each rest's
inputs through oracle_k2.rest_contact, the World's beam_contact rows) and
native on (the presentation observer's "shield_hit" records what the drain
pushes, or would push headless; capture_native_shield_hits). Each splash is
checked bit-exact against the formula worked out here from the oracle's
contact inputs. Unit tests have no renderer: the shield pass is absent, so
the drain pushes nothing and only the capture shows it (Review Focus 5).
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_drain"),
    reason="native K2 bindings not built")

from engine import host_io  # noqa: E402
from engine.appc import combat  # noqa: E402
from engine.appc import hit_feedback  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.core.tracked_instances import TrackedInstances  # noqa: E402
from engine.systems import frames  # noqa: E402
from tests.helpers.k3_fight import (  # noqa: E402
    ShieldedContact, capture_native_shield_hits)
from tests.unit.test_native_k2_dispatch import (  # noqa: E402
    GALAXY_VORCHA, World, _banks_in_arc, _light)
from tests.helpers.driver_hooks import hook as _driver_hook
from tests.helpers import beam_vectors as bv  # noqa: E402

# The Vor'cha's render instance, far from the origin (a float32 would round
# it: the relative point must be formed in double).
FAR = (1e6 + 0.3, -3e5 + 0.1, 7.5)
# A view shift for the Vor'cha's set (frames.view_offset): not zero. It
# shifts the kernel's TRACE only; the drain shifts a splash by the INSTANCE's
# own sim_view_offset (INST_SHIFT, a different value: the two differ only in
# the frame after a view / set change before the next sync push). Ruling 13,
# Mark 2026-11-20: unify (it was SHIFT, the set's offset at contact time).
SHIFT = (0.25, -1.5, 3.0)
INST_SHIFT = (-0.75, 2.0, 0.5)
HULL_BOX = ((0.0, 0.5, 0.0), (1.2, 2.5, 0.6))


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def instance():
    i = _h.create_instance(0)
    _h.set_world_transform(i, [1.0, 0.0, 0.0, FAR[0],
                               0.0, 1.0, 0.0, FAR[1],
                               0.0, 0.0, 1.0, FAR[2],
                               0.0, 0.0, 0.0, 1.0])
    yield i
    _h.destroy_instance(i)


def _hex3(p):
    return None if p is None else tuple(float(c).hex() for c in p)


def _id(iid):
    return None if iid is None else (iid.index, iid.generation)


class Arm:
    """One step of the lit volley, oracle or native. `iids` maps ship name
    -> InstanceId; `view` is the Vor'cha set's view offset (None: none) or
    "unknown" (the native arm's kernel is handed no entry for the set; the
    oracle arm cannot tell, and needs none); `setup(world, mp)` runs before
    the step."""

    def __init__(self, mp, native, *, iids, view=None, hull_box=True,
                 setup=None):
        self.native = native
        tag = "present_%d" % native
        self.w = w = World(mp, native, GALAXY_VORCHA, tag,
                           instances=lambda w: TrackedInstances(
                               {w.ships[n]: i for n, i in iids.items()}))
        self.hits = []          # what host_io.shield_hit received (Python)
        self.captured = []      # what the drain pushed natively
        self.drained = []       # the rests queued for the drain
        self.translation = {}   # the instances' translations at the drain
        try:
            v = w.ships["Vorcha"]
            if hull_box:
                ship_members.put(v, _shield_hull_box=HULL_BOX)
            if native and isinstance(view, tuple):
                # The instance's own sim view offset (no transform slot:
                # index -1 leaves its drawn pose alone): what the drain reads.
                for i in iids.values():
                    host_io.set_instance_sim_source(i, -1, 0, 1.0, INST_SHIFT)
            self._spy(mp, view, iids)
            if setup is not None:
                setup(w, mp)
            w.lit = _banks_in_arc(w.ships["Galaxy"], v)
            assert len(w.lit) >= 2, w.lit
            pb = getattr(w, "point_blank", None)
            if pb is not None and pb not in w.lit:
                w.lit.append(pb)
            w.tick(before=self._light)
            self.counts = nc.counts()
            assert not _h.combat_k2_open()
        finally:
            w.close()

    def _light(self, w):
        for bank in w.lit:
            _light(bank, w.ships["Vorcha"], countdown=0.0)
            _sm.put(bank, _dwell=0.0)

    def _spy(self, mp, view, iids):
        w = self.w
        real_hit = host_io.shield_hit

        def hit_spy(iid, point, rgba=(0.0, 0.0, 0.0, 0.0), intensity=1.0,
                    radius=0.0):
            rel = (host_io._instance_relative(iid, point)
                   if host_io._h is not None else None)
            self.hits.append((_id(iid), _hex3(point), _hex3(rel),
                              tuple(rgba), float(intensity).hex(),
                              float(radius).hex()))
            return real_hit(iid, point, rgba, intensity, radius)
        mp.setattr(host_io, "shield_hit", hit_spy)

        if not self.native:
            return
        real_begin = _h.combat_k2_begin

        def begin(handles, dt, t, use_memo, drift, ctx):
            if "view_offsets" in ctx:
                ctx = dict(ctx)
                ctx["view_offsets"] = (
                    {} if view == "unknown"
                    else {h: view for h in ctx["view_offsets"]})
            return real_begin(handles, dt, t, use_memo, drift, ctx)

        capture_native_shield_hits(mp, self.captured.append)
        real_drain = _h.combat_k2_drain

        def drain():
            self.drained.extend(_h.combat_k2_rests())
            for name, iid in iids.items():
                self.translation[name] = _h.instance_translation(iid)
            return real_drain()
        _driver_hook(mp, "k2.begin", begin)
        _driver_hook(mp, "k2.drain", drain)

    def contacts(self):
        return [c for c in self.w.calls if c[0] == "beam_contact"]

    def as_hits(self):
        """The captured items as the shield_hit spy's rows."""
        return [(_id(iid), _hex3(view), _hex3(rel), tuple(rgba),
                 float(intensity).hex(), float(radius).hex())
                for (_b, _t, iid, view, rel, rgba, intensity, radius)
                in self.captured]


def _expected_hits(nat, iid, view):
    """The splash the deleted beam_contact pushed for each of the
    contacts (its inputs: the World's beam_contact rows, the oracle arm's
    held by the case), worked out
    here: the bubble entry, else the point, shifted by the INSTANCE's view
    offset at the drain (`view`: its sim_view_offset, as HIT_PRESENT does;
    ruling 13), minus the native arm's instance translation at
    its drain (host_io._instance_relative), the phaser intensity, the
    bank's splash radius (combat.weapon_splash_radius)."""
    t = nat.translation.get("Vorcha")
    out = []
    for c in nat.contacts():
        anchor = c[6] if c[6] is not None else c[4]
        p = tuple(float.fromhex(x) for x in anchor)
        if view is not None:
            p = (p[0] + view[0], p[1] + view[1], p[2] + view[2])
        rel = None if t is None else (p[0] - t[0], p[1] - t[1], p[2] - t[2])
        out.append((_id(iid), _hex3(p), _hex3(rel), (0.0, 0.0, 0.0, 0.0),
                    float(hit_feedback.shield_impact_intensity(
                        "phaser")).hex(),
                    float.fromhex(c[10]).hex()))
    return out


def _held(arm):
    """What a case holds of one arm: its contacts (the beam_contact rows,
    in order, ShieldedContact or not), its lit banks' count and its Python
    shield_hit calls."""
    return {"contacts": [[isinstance(c, ShieldedContact), tuple(c)]
                         for c in arm.contacts()],
            "lit": len(arm.w.lit), "hits": arm.hits}


def _replay(monkeypatch, **kw):
    """The native step, its contacts held to this test's case of
    tests/fixtures/k2_kernel_vectors.json.gz (tests/helpers/
    beam_vectors.py); a recording run steps the oracle arm first."""
    got = {}

    def live():
        with monkeypatch.context() as mp:
            got["nat"] = Arm(mp, True, **kw)
        return _held(got["nat"])

    def reference():
        with monkeypatch.context() as mp:
            return _held(Arm(mp, False, **kw))

    case = bv.case_name()
    want = ([reference()] if bv.cv.recording(bv.path("k2_kernel"))
            else None)
    bv.answers("k2_kernel", case, [live()], want)
    return got["nat"]


def _native_ran(counts):
    assert counts.get("k2_records", 0) > 0, counts
    assert not any(counts["k2_refusals"].values()), counts


@pytest.mark.parametrize("hull_box", (True, False), ids=("bubble", "impact"))
@pytest.mark.parametrize("view", (None, SHIFT), ids=("no_shift", "shift"))
def test_shielded_rest_presents_natively_bit_exact(monkeypatch, instance,
                                                   hull_box, view):
    """Every rest on the shielded Vor'cha is presented by the drain: the
    captured splash is exactly the one beam_contact pushed (instance, view
    point, rgba, intensity, radius, by .hex()), its relative point exactly
    host_io._instance_relative's; the contacts are the oracle's."""
    nat = _replay(monkeypatch, iids={"Vorcha": instance}, view=view,
                  hull_box=hull_box)
    _native_ran(nat.counts)
    n = len(nat.contacts())
    assert n == len(nat.w.lit), nat.w.calls
    assert all(isinstance(c, ShieldedContact) for c in nat.contacts())
    bubbles = [c[6] is not None for c in nat.contacts()]
    assert all(bubbles) if hull_box else not any(bubbles), bubbles
    assert nat.as_hits() == _expected_hits(
        nat, instance, None if view is None else INST_SHIFT)
    assert all(h[2] is not None for h in nat.as_hits())  # a live instance
    assert [(b, t) for b, t, *_ in nat.captured] == [
        (handle_of(bank), nc._h.handle_of(nat.w.ships["Vorcha"]))
        for bank in nat.w.lit]
    assert nat.hits == []           # no Python shield_hit
    c = nat.counts
    assert (c["k2_present_native"], c["k2_present_python"]) == (n, 0), c
    assert c["k2_batched_contacts"] == n, c


def test_unshielded_and_unknown_go_to_python(monkeypatch, instance):
    """Shields down: every rest is presented by the drain too (the hull
    flash), none comes back to Python (Stage 9+10 Task E1); its contacts
    are the oracle's, and nothing touches the shields.
    (Its name is kept: the generated deep tier list names it,
    tests/gate_tiers/deep_pytest.txt.)"""

    def shields_off(w, mp):
        w.ships["Vorcha"].GetShields().TurnOff()

    nat = _replay(monkeypatch, iids={"Vorcha": instance},
                  setup=shields_off)
    _native_ran(nat.counts)
    assert nat.contacts()
    assert all(c[11] == ("bool", False) for c in nat.contacts())
    assert [e[12] for e in nat.drained] == [False] * len(nat.contacts())
    assert nat.captured == [] and nat.hits == []
    c = nat.counts
    assert (c["k2_present_native"], c["k2_present_python"]) == (
        len(nat.contacts()), 0), c


def test_unknown_shields_rest_goes_to_python(monkeypatch, instance):
    """A point-blank bank (its emit point IS the target point: no aim
    direction) on a target whose shield subsystem the mirror cannot read:
    the kernel cannot answer shields_block for the entry, so the drain
    cannot present it (Stage 9+10 Task E1, our design: the deleted
    beam_contact evaluated combat.shields_block in Python): it is counted
    k2_present_unpresentable, nothing drawn. Every other lit bank aims with
    a direction, where the loop itself asks shields_block: each is refused
    (Stage 3b §4.4, shields_block: it does not fire this tick).
    (Its name is kept: the generated deep tier list names it,
    tests/gate_tiers/deep_pytest.txt.)"""

    class Shields:
        """A shield generator that is not an engine subsystem (no row)."""

        def HasShields(self):
            return 1

        def IsOn(self):
            return 1

        def IsDisabled(self):
            return 0

        def IsDestroyed(self):
            return 0

    def setup(w, mp):
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        bank = g.GetPhaserSystem().GetWeapon(0)
        _sm.put(bank, _length=0.0)
        mount = bank.GetWorldLocation()
        v.SetTranslateXYZ(mount.x, mount.y, mount.z)
        ship_members.put(v, _shield_subsystem=Shields())
        w.point_blank = bank

    with monkeypatch.context() as mp:
        nat = Arm(mp, True, iids={"Vorcha": instance}, setup=setup,
                  hull_box=False)
    assert nat.counts["k2_records"] > 0, nat.counts
    refused = {k: n for k, n in nat.counts["k2_refusals"].items() if n}
    assert refused == {"shields_block": len(nat.w.lit) - 1}, refused
    bank = handle_of(nat.w.point_blank)
    assert [e[0] for e in nat.drained] == [bank], nat.drained
    assert [e[12] for e in nat.drained] == [None]
    assert nat.hits == [] and nat.captured == [] and nat.contacts() == []
    c = nat.counts
    assert (c["k2_present_unpresentable"], c["k2_present_native"]) == (
        1, 0), c


@pytest.mark.parametrize("missing", ("iid", "view_offset"))
def test_missing_iid_or_view_offset_goes_to_python(monkeypatch, instance,
                                                   missing):
    """Review Focus 4. A shielded rest whose target had no instance id at
    contact time is presented by the drain as beam_contact did: nothing
    pushed. A target with an instance whose set has no view-offset entry
    cannot be traced: since Stage 3b that is the refusal resolve_hit, the
    contact lost (the driver sends an entry for every set of the step, so
    only a test meets it).
    (Its name is kept: the generated deep tier list names it,
    tests/gate_tiers/deep_pytest.txt.)"""
    if missing == "iid":
        # The Galaxy has an instance (so the kernel is handed the view
        # offsets); the Vor'cha has none.
        kw = {"iids": {"Galaxy": instance}}
    else:
        kw = {"iids": {"Vorcha": instance}, "view": "unknown"}
    if missing == "view_offset":
        # No case: the oracle arm could trace without the entry (its rests
        # were the n lit banks'); natively the contact is refused.
        with monkeypatch.context() as mp:
            nat = Arm(mp, True, **kw)
        n = len(nat.w.lit)
    else:
        nat = _replay(monkeypatch, **kw)
        n = len(nat.contacts())
        assert n == len(nat.w.lit), nat.w.calls
    assert nat.captured == []
    if missing == "view_offset":
        assert nat.counts["k2_records"] > 0, nat.counts
        refused = {k: c for k, c in nat.counts["k2_refusals"].items() if c}
        assert refused == {"resolve_hit": n}, refused
        assert nat.drained == [] and nat.contacts() == [] and nat.hits == []
        return
    _native_ran(nat.counts)
    assert len(nat.drained) == n and all(e[12] is True for e in nat.drained)
    assert all(e[15] is None for e in nat.drained)
    assert nat.hits == []
    c = nat.counts
    assert (c["k2_present_native"], c["k2_present_python"]) == (n, 0), c


def test_headless_drops_but_captures(monkeypatch):
    """Review Focus 5. No shield pass (unit tests run headless) and a stale
    instance id: the drain pushes nothing and raises nothing, exactly as the
    shield_hit binding; the capture still records each splash, its relative
    point None (the instance is stale), and nothing goes to Python."""
    stale = _h.create_instance(0)
    _h.destroy_instance(stale)
    assert _h.instance_translation(stale) is None
    nat = _replay(monkeypatch, iids={"Vorcha": stale})
    _native_ran(nat.counts)
    n = len(nat.contacts())
    assert n == len(nat.w.lit)
    assert nat.as_hits() == _expected_hits(nat, stale, None)
    assert all(item[4] is None for item in nat.captured)
    assert nat.hits == []
    assert nat.counts["k2_present_native"] == n


def test_patched_radius_factor_is_not_seen(monkeypatch, instance):
    """The splash radius is the bank's _damage_radius_factor when > 0, else
    the phaser default, read from the bank's ROW at the drain (Stage 9+10
    Task E1: a state read, the one patch rule; the deleted drain called
    GetDamageRadiusFactor in Python): a factor patched on the bank
    instances is not seen."""

    def setup(w, mp):
        g = w.ships["Galaxy"].GetPhaserSystem()
        for i in range(g.GetNumWeapons()):
            b = g.GetWeapon(i)
            mp.setattr(b, "GetDamageRadiusFactor", lambda: 0.375)

    with monkeypatch.context() as mp:
        nat = Arm(mp, True, iids={"Vorcha": instance}, setup=setup)
    _native_ran(nat.counts)
    radii = [item[7] for item in nat.captured]
    want = []
    for bank in nat.w.lit:
        drf = _sm.get(bank, '_damage_radius_factor')
        want.append(drf if drf > 0.0
                    else combat.PHASER_DEFAULT_DAMAGE_RADIUS)
    assert radii and [r.hex() for r in radii] == [
        float(r).hex() for r in want]
    assert 0.375 not in radii
    assert {item[6] for item in nat.captured} == {
        hit_feedback.shield_impact_intensity("phaser")}


@pytest.mark.parametrize("exc", (ValueError, KeyboardInterrupt))
def test_raising_radius_factor(monkeypatch, instance, exc):
    """A GetDamageRadiusFactor that raises is never called (Stage 9+10 Task
    E1: the drain reads the bank's row; the deleted drain called it in
    Python and handed a raising one to the Python batch): every rest is
    presented, nothing raises.
    (Its name is kept: the generated deep tier list names it,
    tests/gate_tiers/deep_pytest.txt.)"""
    calls = []

    def setup(w, mp):
        g = w.ships["Galaxy"].GetPhaserSystem()
        for i in range(g.GetNumWeapons()):
            b = g.GetWeapon(i)

            def factor(b=b):
                calls.append(b.GetName())
                raise exc("factor")
            mp.setattr(b, "GetDamageRadiusFactor", factor)

    with monkeypatch.context() as mp:
        nat = Arm(mp, True, iids={"Vorcha": instance}, setup=setup)
    _native_ran(nat.counts)
    assert calls == []
    assert len(nat.captured) == len(nat.w.lit)
    assert nat.counts["k2_present_native"] == len(nat.w.lit)
