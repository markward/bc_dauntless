"""The queue entries' handle -> object resolver
(native/src/host/combat_write_apply.h).

It was the damage-write applier. Since native App layer Stage 3b the kernels
K0, K1 and K2 deliver no write to Python, and since Stage 3d (spec
docs/superpowers/specs/2026-11-14-native-app-stage3d-conditions-design.md
§4.1) neither does the native damage chain: the rows own every value it
writes, so the write half is deleted. What stays resolves the handles a
damage call's (or a kernel's) queue entries name into the objects the
entries hold: the context's pins first, then native_combat's registry,
checked by the handle the object carries, pinning what it finds. These tests drive
it through a native damage write (combat_damage_system: 90 of the sensor's
100, its condition 10; T20 slice 20-G5b deleted the test-only
combat_set_condition they wrote it with) under a context of their own, and check the context install, its reset, and that the
kernels' records carry no write.
"""
from _dauntless_host import NativeBase, handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import weakref

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_applier_install"),
    reason="native combat bindings not built")

import App  # noqa: E402

from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers.driver_hooks import hook as _driver_hook


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    eq.reset()
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    eq.reset()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _sensor():
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem
    ship = ShipClass_Create("Resolve")
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    ship.SetSensorSubsystem(sensor)
    _h.combat_effect_take()                 # anything setup queued
    return ship, sensor


def _disable(sensor, ctx):
    """A native condition write that disables `sensor` (SUBSYS_EVENT and
    REPAIR_ADD, each naming it by handle), under `ctx`; the entries it
    queued, as (kind name, operands)."""
    prev = _h.combat_applier_install(ctx)
    try:
        assert _h.combat_damage_system(handle_of(sensor.GetParentShip()),
                                       handle_of(sensor), 90.0, -1,
                                       None) is True
    finally:
        _h.combat_applier_install(prev)
    return [(eq.KIND_NAMES[k], ops) for k, _native, ops
            in _h.combat_effect_take()]


def _subject(entries, kind):
    (ops,) = [ops for k, ops in entries if k == kind]
    return ops[0]


def test_set_context_takes_pins_and_registry_only():
    for bad in ((), ({}, None, None), ([], None), 5):
        with pytest.raises(TypeError):
            _h.combat_applier_install(bad)
    ctx = ({}, None)
    assert _h.combat_applier_install(ctx) is None
    assert _h.combat_applier_install(None) is ctx


def test_native_combat_s_context_names_the_row_object_table():
    """Stage 7e Task 3: the context's registry is None, THE ROW OBJECT
    TABLE (no Python registry is left to name)."""
    assert nc._applier_context(nc._K1Walk())[1] is None


def test_an_entry_resolves_through_the_registry_and_pins_it():
    _ship, sensor = _sensor()
    pins = {}
    entries = _disable(sensor, (pins, None))
    assert _subject(entries, "SUBSYS_EVENT") is sensor
    assert _subject(entries, "REPAIR_ADD") is sensor
    assert pins == {handle_of(sensor): sensor}


def test_the_pins_win_over_the_registry():
    _ship, sensor = _sensor()
    stand_in = object()
    pins = {handle_of(sensor): stand_in}
    entries = _disable(sensor, (pins, None))
    assert _subject(entries, "SUBSYS_EVENT") is stand_in


def test_a_handle_naming_no_live_object_stays_a_handle():
    """A registry entry whose handle is not the handle (a row freed and
    its handle reused, as the stale check reads it) names nothing: the
    entry keeps the handle (skipped at delivery if gone), nothing pinned."""
    _ship, sensor = _sensor()
    h = handle_of(sensor)

    class Other(NativeBase):
        pass
    other = Other()
    native_set_handle(other, h + 1)
    pins = {}
    entries = _disable(sensor, (pins, {h: other}))
    assert _subject(entries, "SUBSYS_EVENT") == h
    assert pins == {}


def test_a_registry_that_is_not_the_table_is_asked_through_get():
    """The row object table (None) is read in C; any other registry is
    asked through its `.get`, as the reference asks it."""
    _ship, sensor = _sensor()
    asked = []

    class Asked(weakref.WeakValueDictionary):
        def get(self, key, default=None):
            asked.append(key)
            return super().get(key, default)

    registry = Asked(dict(nc.row_objects()))
    entries = _disable(sensor, ({}, registry))
    assert _subject(entries, "SUBSYS_EVENT") is sensor
    assert asked == [handle_of(sensor)]


def test_the_damage_chain_writes_no_python_object():
    """Every value the condition write made is in the row: no binding
    applies a write (Stage 3d), so none is left to call."""
    for name in ("combat_apply_log", "combat_apply_kinds",
                 "combat_apply_counts", "combat_apply_reset_counts",
                 "combat_apply_reset_kinds"):
        assert not hasattr(_h, name), name
    _ship, sensor = _sensor()
    _disable(sensor, ({}, None))
    assert "_condition" not in sensor.__dict__  # owned-guard: no copy
    assert sensor.GetCondition() == 10.0


def test_kernel_records_carry_no_writes(monkeypatch):
    """K0, K1 and K2 return (DONE, newly counted reasons): no write log.

    K0 and K2 are seen through their Python bindings' records. K1 is not:
    since native App layer Stage 5b (Task 2) every K1 session -- the pump's,
    StartFiring's, the SDK routes' -- runs in C through the one shared step
    (host_bindings.cc k1_step(), whose K1Step holds only the kind and the
    newly counted no-fire bits), so production never calls
    combat_k1_next. K1 is observed where production now records it: the
    kernel's session count (counts()["k1_records"]) moves with the fight,
    its record kinds are DONE alone, and the Python binding stays unused."""
    from engine.appc import native_combat as nc
    from tests.helpers import bc_assets, k1_fight
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    shapes = {}

    def spy(name):
        real = getattr(_h, name)

        def call():
            rec = real()
            shapes.setdefault(name, set()).add(len(rec))
            return rec
        if name in ("combat_k0_next", "combat_k2_next"):
            # The K0 and K2 drivers are C (T20 slice 20-I1a): their records
            # are seen through their TEST-ONLY "k0.next" / "k2.next" hook
            # points.
            _driver_hook(monkeypatch, "k%s.next" % name[8], call)
        else:
            monkeypatch.setattr(_h, name, call)

    scene = k1_fight._Scene(monkeypatch, k1_fight.ON, ships="2")
    # Armed once the scene is built (its setup clears the in-flight seams,
    # the driver hooks included).
    for name in ("combat_k0_next", "combat_k1_next", "combat_k2_next"):
        spy(name)
    records = nc.counts()["k1_records"]
    scene.run(1, ("fire",) * 4, ticks=30)
    assert shapes == {"combat_k0_next": {2}, "combat_k2_next": {2}}, shapes
    assert nc.counts()["k1_records"] > records
    assert dict(_h.combat_k1_kinds()) == {"DONE": 0}


# ── reset() ──────────────────────────────────────────────────────────────────

def _world(mp, tag):
    from tests.unit.test_native_k2_dispatch import GALAXY_VORCHA, World
    return World(mp, True, GALAXY_VORCHA, tag)


def test_reset_clears_a_leaked_applier_context():
    """native_combat.reset() removes an applier context a driver left
    installed (its walk's pins and registry must not outlive the reset)."""
    _h.combat_applier_install(nc._applier_context(nc._K1Walk()))
    nc.reset()
    assert _h.combat_applier_install(None) is None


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
            _driver_hook(mp, "k2.next", next_)
            _driver_hook(mp, "k2.abandon", abandon)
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
            assert _h.combat_k2_rests() == []
            nc.configure({})
            before = nc.counts()["k2_records"]
            w.tick()                        # begins, and next() may run
            assert nc.counts()["k2_records"] > before
            assert not _h.combat_k2_open()
            # Only the new step's own contacts were presented.
            assert sum(1 for c in w.calls if c[0] == "beam_contact") \
                - contacts == nc.counts()["k2_batched_contacts"] > 0
        finally:
            w.close()


def test_the_applier_binding_is_named_off_the_generic_prefix():
    """Decision G5-2 (T20 slice 20-G5a): exit clause 2 is a plain prefix rule
    (no combat_get_* / combat_set_* binding), so the applier context's
    install, which the engine still calls, is combat_applier_install; the
    old name is gone."""
    assert callable(_h.combat_applier_install)
    assert not hasattr(_h, "combat_set_" + "applier")
    assert not hasattr(nc, "combat_set_" + "applier")
