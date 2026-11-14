"""The damage-write applier (native/src/host/combat_write_apply.h).

Since native App layer Stage 3b (spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md §3.2)
the kernels K0, K1 and K2 deliver no write to Python: the mirror rows own
every weapon field they write. Since Stage 3d the row owns `_condition` and
`_threshold_state` too, so the native damage chain logs only a condition
watcher's `_value`; the applier's plain, ref and Python kinds are still
there until Stage 3d Task 3 removes its write half. These tests drive it
through combat_apply_log (a Python-encoded damage log, the same C path the
damage calls take) on test-only Subsystem-kind objects whose plain fields
(`_plain`, `_state`) are keyed onto the condition rows, and check that the
kernels' records carry no write.
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_apply_log"),
    reason="native combat bindings not built")

import App  # noqa: E402

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


class Sub:
    """A test-only Subsystem-kind object with two plain (dict-held) fields,
    an owned one and a ref."""
    _plain = nc.NativeField(float, key="_condition")
    _state = nc.NativeField(int, key="_threshold_state")
    _owned = nc.OwnedField(float, key="_charge_level")
    _parent_subsystem = nc.NativeRefField("Subsystem")

    def __init__(self):
        self._combined_watcher = FloatRangeWatcher()
        nc.register(self, "Subsystem")


def _h_of(obj):
    return obj.__dict__["_nslot"]


def _apply(log, walk=None):
    """combat_apply_log under an applier context, as a damage call runs."""
    prev = _h.combat_set_applier(nc._applier_context(walk or nc._K1Walk()))
    try:
        _h.combat_apply_log(log)
    finally:
        _h.combat_set_applier(prev)


def test_plain_damage_writes_store_in_the_dict():
    s = Sub()
    h = _h_of(s)
    _apply([(h, "_plain", 0.5), (h, "_state", 2)])
    assert s.__dict__["_plain"] == 0.5
    assert type(s.__dict__["_state"]) is int
    _apply([(h, "_state", True)])
    assert s.__dict__["_state"] is True     # a bool stays a bool


def test_watcher_write_sets_the_watchers_value():
    s = Sub()
    _apply([(_h_of(s), "_combined_watcher", ("watcher", 0.25))])
    assert s._combined_watcher.__dict__["_value"] == 0.25


def test_ref_kind_resolves_the_handle():
    a, b = Sub(), Sub()
    _apply([(_h_of(a), "_parent_subsystem", _h_of(b))])
    assert a.__dict__["_parent_subsystem"] is b
    _apply([(_h_of(a), "_parent_subsystem", -1)])
    assert a.__dict__["_parent_subsystem"] is None


def test_an_owned_field_has_no_quiet_write():
    """3a §3.2's hazard, deleted: an owned name is never stored into
    __dict__, where no read would see it (our design)."""
    with pytest.raises(TypeError):
        nc._quiet_setter(Sub, "_owned")
    for cls, name in ((ws.PhaserBank, "_charge_level"),
                      (ws.PhaserSystem, "_target_list"),
                      (ws.TorpedoTube, "_reload_timers"),
                      (ws.TractorBeamSystem, "_engage_state")):
        with pytest.raises(TypeError):
            nc._quiet_setter(cls, name)
    s = Sub()
    s._owned = 1.0
    with pytest.raises(TypeError):
        _apply([(_h_of(s), "_owned", 2.0)])
    assert "_owned" not in s.__dict__
    assert s._owned == 1.0


def test_a_raise_applies_the_rest_then_reraises():
    s = Sub()
    h = _h_of(s)
    with pytest.raises(TypeError):
        _apply([(h, "_owned", 2.0), (h, "_plain", 0.75)])
    assert s.__dict__["_plain"] == 0.75


def test_python_kind_setter_called_in_order(monkeypatch):
    """A test's replaced _quiet_setter (tests/helpers/apply_hook.py) gives
    the PYTHON kind: its setter runs for each write, in log order."""
    seen = []
    real = nc._quiet_setter

    def quiet_setter(cls, name):
        setter, kind = real(cls, name)

        def traced(obj, value, _store=setter, _name=name):
            seen.append((_name, value))
            _store(obj, value)
        return traced, kind

    monkeypatch.setattr(nc, "_quiet_setter", quiet_setter)
    s = Sub()
    h = _h_of(s)
    _apply([(h, "_plain", 0.5), (h, "_state", 1),
            (h, "_plain", 0.25)])
    assert seen == [("_plain", 0.5), ("_state", 1),
                    ("_plain", 0.25)]
    assert s.__dict__["_plain"] == 0.25


def test_kernel_log_values_are_not_damage_writes():
    """The kernels' trace values (a handle list, a slot element, a walk
    offset) never reach the applier: the parser refuses them."""
    s = Sub()
    h = _h_of(s)
    for value in ([1, 2], ("slot", 0, 1.0), ("walk_offset", 1, h)):
        with pytest.raises(TypeError):
            _apply([(h, "_plain", value)])


def test_unknown_handle_raises():
    with pytest.raises(RuntimeError):
        _apply([((3 << 60) + 999, "_plain", 0.5)])


def test_c_applied_counter():
    s = Sub()
    h = _h_of(s)
    assert nc.counts()["c_applied_writes"] == 0
    _apply([(h, "_plain", 1.0), (h, "_state", 2)])
    assert nc.counts()["c_applied_writes"] == 2
    nc.reset()
    assert nc.counts()["c_applied_writes"] == 0


def test_apply_kinds_are_the_damage_kinds():
    assert _h.combat_apply_kinds() == {
        "PLAIN": nc.APPLY_PLAIN, "REF": nc.APPLY_REF,
        "PYTHON": nc.APPLY_PYTHON, "WATCHER": nc.APPLY_WATCHER}


def test_kernel_records_carry_no_writes(monkeypatch):
    """K0, K1 and K2 return (DONE, newly counted reasons): no write log."""
    from tests.helpers import bc_assets, k1_fight
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    shapes = {}

    def spy(name):
        real = getattr(_h, name)

        def call():
            rec = real()
            shapes.setdefault(name, set()).add(len(rec))
            return rec
        monkeypatch.setattr(_h, name, call)

    for name in ("combat_k0_next", "combat_k1_next", "combat_k2_next"):
        spy(name)
    scene = k1_fight._Scene(monkeypatch, k1_fight.ON, ships="2")
    scene.run(1, ("fire",) * 4, ticks=30)
    assert shapes == {"combat_k0_next": {2}, "combat_k1_next": {2},
                      "combat_k2_next": {2}}, shapes


# ── reset() ──────────────────────────────────────────────────────────────────

def _world(mp, tag):
    from tests.unit.test_native_k2_dispatch import GALAXY_VORCHA, World
    return World(mp, True, GALAXY_VORCHA, tag)


def test_reset_clears_a_leaked_applier_context():
    """native_combat.reset() removes an applier context a driver left
    installed (its walk's pins and registry must not outlive the reset)."""
    _h.combat_set_applier(nc._applier_context(nc._K2Walk()))
    nc.reset()
    assert _h.combat_set_applier(None) is None


def test_reset_releases_the_classes_the_native_kind_cache_holds():
    """The binding caches each (type, field) apply kind, and the kinds
    mapping, with strong references until it is handed another mapping.
    native_combat.reset() drops that cache, so a class a test defined and
    wrote through the C path does not outlive the test (a later
    __subclasses__() walk would see it: test_subsystem_obj_type)."""
    import gc
    import weakref

    class LocalSub:
        _plain = nc.NativeField(float, key="_condition")

    obj = LocalSub()            # unregistered: pinned under a made-up handle
    h = (3 << 60) + 7
    walk = nc._K1Walk()
    walk.pins[h] = obj
    _apply([(h, "_plain", 1.5)], walk)
    assert obj.__dict__["_plain"] == 1.5
    dead = weakref.ref(LocalSub)
    del obj, LocalSub, walk
    nc.reset()
    gc.collect()
    assert dead() is None, "the native kind cache kept the class alive"


def test_reset_abandons_a_leaked_k2_session_and_its_queue(monkeypatch):
    """A K2 session left open with resting contacts queued for its drain
    (here its abandon swallowed once, after a raise at a DONE): reset()
    abandons it and drops the queue unpresented, so the next session
    begins and runs to DONE."""
    class _Leak(Exception):
        pass

    leaked = []
    with monkeypatch.context() as mp:
        w = _world(mp, "wa_reset_k2")
        try:
            real_next, real_abandon = _h.combat_k2_next, _h.combat_k2_abandon
            kinds = _h.combat_k2_kinds()

            def next_():
                rec = real_next()
                if rec[0] == kinds["DONE"] and not leaked \
                        and _h.combat_k2_counts()["k2_batched_contacts"]:
                    leaked.append(w.n)
                    raise _Leak()
                return rec

            def abandon():
                if len(leaked) == 1:
                    leaked.append("swallowed")
                    return None
                return real_abandon()
            mp.setattr(_h, "combat_k2_next", next_)
            mp.setattr(_h, "combat_k2_abandon", abandon)
            g, v = w.ships["Galaxy"], w.ships["Vorcha"]
            g.GetPhaserSystem().SetSingleFire(0)
            g.GetPhaserSystem().StartFiring(v)
            with pytest.raises(_Leak):
                for _ in range(60):
                    w.tick()
            assert leaked[1] == "swallowed", leaked
            assert _h.combat_k2_open()
            contacts = sum(1 for c in w.calls if c[0] == "beam_contact")
            nc.reset()
            assert not _h.combat_k2_open()
            assert _h.combat_k2_drain() == []
            nc.configure({})
            before = nc.counts()["k2_records"]
            w.tick()                        # begins, and next() may run
            assert nc.counts()["k2_records"] > before
            assert not _h.combat_k2_open()
            # Only the new step's own contacts were presented.
            assert sum(1 for c in w.calls if c[0] == "beam_contact") \
                - contacts == nc.counts()["k2_batched_contacts"] > 0
            nc.audit_mirror()
            assert nc.audit_failures() == [], nc.audit_failures()
        finally:
            w.close()
