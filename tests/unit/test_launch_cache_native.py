"""THE LAUNCH CACHE, natively (native/src/host/launch_cache.h; C runtime
phase 2, T20 slice 20-I2a; Rulings T20-9 I2-1, I2-2, I2-4).

What is the seam's own: the names native_combat keeps bound to the C doors
(CC-1) and the Python that left; tube_launch_params' C port against the
Python it replaced; the TEST-ONLY state read taken before any Python runs
(CPA-66); each door's thread check before anything else; the statement
order of the window close, pinned by by-name spies gated on the C site
counters (CC-5); an uncached launch never stored; and a patched
GetModuleName not honoured (Option A). The launch behaviour itself is
pinned by the K1 dispatch vectors, the weapons mirror and SDK route tests.
"""
import gc
import sys
import types

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "launch_push_ammo"),
    reason="needs the native host module with the launch cache")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import driver_hooks  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402

PHOTON = "Tactical.Projectiles.PhotonTorpedo"
DISRUPTOR = "Tactical.Projectiles.PulseDisruptor"


def test_the_launch_names_are_the_c_doors():
    """CC-1: the bodies are C; the names the engine calls by attribute
    stay bound to the doors, and the Python bodies and caches are gone."""
    assert nc.push_ammo_launch is _h.launch_push_ammo
    assert nc.mark_pulse_stale is _h.launch_mark_stale
    assert nc.refresh_stale_pulse_params is _h.launch_refresh_stale
    for gone in ("push_pulse_params", "_pulse_params", "_pulse_stale",
                 "_ammo_launch", "_ammo_module", "_cache_tube_launch",
                 "_push_slot0_rows_of", "_push_ammo_row",
                 "_is_weapon_system_property", "_slot0_launch",
                 "push_slot0_launch", "_push_slot0_row",
                 "refresh_pulse_params", "_reachable_templates",
                 "_refresh_stale_launches"):
        assert not hasattr(nc, gone), gone
    for gone in ("_tube_launch_cache", "_pulse_params_cache",
                 "_pulse_modules", "tube_launch_params",
                 "pulse_module_params", "pulse_module"):
        assert not hasattr(ws, gone), gone
    # The SDK-forced import and its memo stay Python (I2-1).
    assert callable(ws._resolve_projectile_module)
    assert callable(ws._resolve_pulse_module)
    assert isinstance(ws._projectile_modules, dict)


def test_the_frozen_k1_entry_calls_the_c_refresh():
    """CC-2: the frozen K1 oracle's `_k1_entry` (tests/helpers/
    start_firing_oracle.py) reads `_refresh_stale_launches`, a name the
    port deleted, from its own globals -- the launch cache's C refresh --
    and every other name from native_combat's live globals, at call time."""
    from tests.helpers import start_firing_oracle as sfo
    fn = sfo.build("native_combat._k1_entry")
    g = fn.__globals__
    assert g["_refresh_stale_launches"] is _h.launch_refresh_stale_launches
    assert "_refresh_stale_launches" in dict.keys(g)
    assert g["drain"] is nc.drain
    # (bound in the overlay to THE DRAIN's C: T20 slice 20-F2, CC-2)
    assert g["drain"] is _h.combat_drain
    assert "drain" in dict.keys(g)
    assert g["resolve_stale_part_slots"] is nc.resolve_stale_part_slots
    # (bound in the overlay to the C sweep: T20 slice 20-I3a, CC-2)
    assert g["resolve_stale_part_slots"] is _h.part_resolve_stale
    assert "resolve_stale_part_slots" in dict.keys(g)
    # The overlay reads the live name at the call, a patch included.
    with pytest.MonkeyPatch.context() as mp:
        mark = object()
        mp.setattr(nc, "_require_live", mark)
        assert g["_require_live"] is mark


# ── tube_launch_params: the C port (I2-2) ──────────────────────────────────

def _tube_launch_params_py(mod):
    """weapon_subsystems.tube_launch_params as it stood at 5340a47e1 (the
    reference of the port; a test-local copy, not engine code)."""
    if mod is None:
        return (ws.LAUNCH_UNRESOLVED, 0.0)
    try:
        speed = (float(mod.GetLaunchSpeed()) if hasattr(mod, "GetLaunchSpeed")
                 else 0.0)
    except Exception:       # noqa: BLE001 - uncached: a no-fire
        return (ws.LAUNCH_UNCACHED, 0.0)
    return (ws.LAUNCH_CACHED, speed)


class _Reads:
    """A module stand-in whose attribute reads are counted, in order."""

    def __init__(self, value):
        self.reads = 0
        self._value = value

    def __getattr__(self, name):
        if name != "GetLaunchSpeed":
            raise AttributeError(name)
        self.reads += 1
        return lambda: self._value


class _GetattrRaises:
    def __getattr__(self, name):
        raise KeyError(name)


def _raising():
    raise ValueError("no speed")


def _modules():
    return [
        None,
        types.SimpleNamespace(),                                  # no speed
        types.SimpleNamespace(GetLaunchSpeed=lambda: 7),          # an int
        types.SimpleNamespace(GetLaunchSpeed=lambda: 7.25),
        types.SimpleNamespace(GetLaunchSpeed=_raising),
        types.SimpleNamespace(GetLaunchSpeed=lambda: "fast"),     # no float
        types.SimpleNamespace(GetLaunchSpeed=3.0),                # not callable
        _GetattrRaises(),
        sys.modules[ws.__name__],                                 # no attribute
    ]


@pytest.mark.parametrize("i", range(9))
def test_tube_launch_params_is_the_python_it_replaced(i):
    mod = _modules()[i]
    want = _tube_launch_params_py(mod)
    got = _h.test_tube_launch_params(mod)
    assert type(got) is tuple and len(got) == 2
    assert got[0] == want[0] and type(got[0]) is type(want[0])
    assert float(got[1]).hex() == float(want[1]).hex()
    assert type(got[1]) is float


def test_tube_launch_params_reads_the_speed_twice_and_lets_a_base_exception_through():
    """hasattr's read, then the call's own read (the Python's two lookups);
    a BaseException is not the `except Exception`'s."""
    mod = _Reads(4.0)
    assert _h.test_tube_launch_params(mod) == (ws.LAUNCH_CACHED, 4.0)
    assert mod.reads == 2

    def interrupt():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        _h.test_tube_launch_params(types.SimpleNamespace(
            GetLaunchSpeed=interrupt))


# ── The state read (CPA-66) ─────────────────────────────────────────────────

def _state(stale, tag):
    return {"tube": {tag + ".tube": (1, 2.5)},
            "pulse_params": {tag + ".pulse": (1, 3.0, 8.0)},
            "pulse_modules": {tag + ".pulse": sys},
            "stale": stale}


def _part(got):
    return {k: got[k] for k in ("tube", "pulse_params", "pulse_modules",
                                "stale")}


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_launch_cache_read_is_the_record_before_any_python_runs():
    """test_launch_cache copies the window and holds each cache before it
    allocates; a collection's callback that replaces the state meanwhile
    does not reach the answer, which is the state as the read began."""
    was, now = _state(True, "was"), _state(False, "now")
    _h.test_launch_cache(set=was)
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.test_launch_cache(set=now)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_launch_cache()
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert _part(got) == was
    assert _part(_h.test_launch_cache()) == now
    ws._reset_projectile_module_cache()


# ── The doors: the thread before anything (CPA-53) ──────────────────────────

LAUNCH_DOORS = [
    ("launch_push_pulse", lambda: _h.launch_push_pulse(object())),
    ("launch_push_ammo", lambda: _h.launch_push_ammo(object())),
    ("launch_push_slot0", lambda: _h.launch_push_slot0(object())),
    ("launch_mark_stale", lambda: _h.launch_mark_stale()),
    ("launch_refresh_stale", lambda: _h.launch_refresh_stale()),
    ("launch_refresh_stale_launches",
     lambda: _h.launch_refresh_stale_launches()),
    ("launch_close_window", lambda: _h.launch_close_window()),
    ("launch_cache_clear", lambda: _h.launch_cache_clear()),
    ("test_launch_cache", lambda: _h.test_launch_cache()),
]


@pytest.mark.parametrize("door, call", LAUNCH_DOORS,
                         ids=[d for d, _c in LAUNCH_DOORS])
def test_a_launch_door_checks_the_thread_before_configure(door, call):
    """No launch door has a configure check (the Python had none); off the
    main thread and unconfigured, each names the thread, first."""
    import threading
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^%s: off the main thread" % door):
            call()
    finally:
        _h.test_set_main_ident(None)


# ── CC-5: the window is closed first ────────────────────────────────────────

def _spy_resolve(monkeypatch, name, seen):
    """Spy weapon_subsystems.<name> (the C calls it by name): each call
    records (script, the window as it was, the refresh's site count)."""
    real = getattr(ws, name)

    def spy(script):
        st = _h.test_launch_cache()
        seen.append((script, st["stale"], st["sites"]["refresh_all"]))
        return real(script)
    monkeypatch.setattr(ws, name, spy)


def test_an_ammo_push_closes_the_window_before_its_own_resolve(monkeypatch):
    """push_ammo_launch: the window is closed (every built type re-read)
    BEFORE the type's own script is cached, so the type's script is
    resolved once, inside that refresh, and no resolve runs while the
    window is open."""
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    # (A type's construction closes the window at its registration push,
    # before its script is set: the push under test is SetTorpedoScript's,
    # the C caller, on a type already built.)
    ammo = TorpedoAmmoType("Pin", max_torpedoes=2)
    ws._reset_projectile_module_cache()         # the window open, empty
    assert _h.test_launch_cache()["stale"] is True
    before = _h.test_launch_cache()["sites"]["refresh_all"]
    seen = []
    _spy_resolve(monkeypatch, "_resolve_projectile_module", seen)
    ammo.SetTorpedoScript(PHOTON)
    assert seen, "nothing resolved"
    assert [s for s in seen if s[1]] == [], seen
    assert [s for s in seen if s[0] == PHOTON] == [(PHOTON, False,
                                                     before + 1)]
    assert _h.test_launch_cache()["stale"] is False


def test_a_cannon_push_closes_the_window_before_its_own_resolve(monkeypatch):
    """push_pulse_params: the window closed first (the refresh re-pushes
    this cannon too), so its script is resolved inside the refresh and its
    own read is a cache hit; no resolve runs while the window is open."""
    from engine.appc.properties import PulseWeaponProperty
    from engine.appc.weapon_subsystems import PulseWeapon
    prop = PulseWeaponProperty("Pin cannon")
    prop.SetModuleName(DISRUPTOR)
    cannon = PulseWeapon("Pin cannon")
    ws._reset_projectile_module_cache()
    before = _h.test_launch_cache()["sites"]["refresh_all"]
    seen = []
    _spy_resolve(monkeypatch, "_resolve_pulse_module", seen)
    cannon.SetProperty(prop)
    assert [s for s in seen if s[1]] == [], seen
    assert [s for s in seen if s[0] == DISRUPTOR] == [(DISRUPTOR, False,
                                                        before + 1)]
    assert _h.combat_dump(_h.handle_of(cannon))["module_ok"] == 1


def test_the_k1_refresh_closes_the_window_before_the_module_comparison(
        monkeypatch):
    """_refresh_stale_launches: the stale window's refresh runs FIRST (each
    cannon re-pushed from the cache, its cached params), THEN the
    sys.modules comparison, which drops the re-imported script and re-pushes
    its cannons, resolving it again. (T20 slice 20-G5a: the cannon test is
    the C class facts' weapon kind, no longer native_combat._weapon_kind by
    name, so the by-name spy there saw nothing. Re-anchored on the by-name
    weapon_subsystems._resolve_pulse_module, gated on the C site counters:
    a second cannon whose script the cache has forgotten resolves in the
    REFRESH, before the comparison has begun; the cache's params for the
    first are armed with a launch speed no module has, so the refresh's
    re-push of it is seen in its ROW when the comparison's re-push resolves
    its script again.)"""
    from engine.appc.properties import PulseWeaponProperty
    from engine.appc.weapon_subsystems import PulseWeapon
    nosuch = "Tactical.Projectiles.NoSuchBolt"
    prop = PulseWeaponProperty("Pin cannon")
    prop.SetModuleName(DISRUPTOR)
    cannon = PulseWeapon("Pin cannon")
    cannon.SetProperty(prop)
    prop2 = PulseWeaponProperty("Pin cannon 2")
    prop2.SetModuleName(nosuch)
    cannon2 = PulseWeapon("Pin cannon 2")
    cannon2.SetProperty(prop2)
    state = _h.test_launch_cache()
    real = state["pulse_modules"][DISRUPTOR]
    ok, speed, life = state["pulse_params"][DISRUPTOR]
    armed = 123.25
    assert ok and speed != armed and nosuch in state["pulse_params"]
    params = {k: v for k, v in state["pulse_params"].items() if k != nosuch}
    params[DISRUPTOR] = (ok, armed, life)
    _h.test_launch_cache(set={
        "tube": state["tube"], "pulse_modules": state["pulse_modules"],
        "stale": state["stale"], "pulse_params": params})
    row = _h.handle_of(cannon)
    assert _h.combat_dump(row)["launch_speed"] == speed     # not yet pushed
    again = types.ModuleType(DISRUPTOR)
    again.__dict__.update({k: v for k, v in vars(real).items()
                           if not k.startswith("__")})
    monkeypatch.setitem(sys.modules, DISRUPTOR, again)
    nc.mark_pulse_stale()
    sites = _h.test_launch_cache()["sites"]
    calls = []
    real_resolve = ws._resolve_pulse_module

    def resolve(script):
        s = _h.test_launch_cache()["sites"]
        calls.append((script, s["refresh_all"] - sites["refresh_all"],
                      s["compare"] - sites["compare"],
                      _h.combat_dump(row)["launch_speed"]))
        return real_resolve(script)
    monkeypatch.setattr(ws, "_resolve_pulse_module", resolve)
    _h.launch_refresh_stale_launches()
    # The refresh first (the forgotten script resolved, the comparison not
    # yet begun, the first cannon already re-pushed from the cache), then
    # the comparison's re-push resolving the re-imported script again.
    assert calls == [(nosuch, 1, 0, armed), (DISRUPTOR, 1, 1, armed)], calls
    assert _h.combat_dump(row)["launch_speed"] == speed     # the real module's
    assert _h.test_launch_cache()["pulse_modules"][DISRUPTOR] is again
    assert _h.test_launch_cache()["stale"] is False


class _DrainOwner:
    pass


def _spy_drain(site, seen, gate):
    """THE DRAIN is C (combat_drain.h; T20 slice 20-F2): a driver's drain
    is seen through a queued record's own writer, which that drain runs,
    gated on the drain's C site counter (TEST-ONLY test_drain_sites()):
    each run records (the window as it was, gate()). Returns the record's
    owner (held weakly by the queue: the caller keeps it)."""
    at = _h.test_drain_sites()[site]
    owner = _DrainOwner()

    def replay(o, a):
        if _h.test_drain_sites()[site] > at:
            st = _h.test_launch_cache()
            seen.append((st["stale"], gate(st)))
    _h.offmain_defer_call(owner, replay, None, "drain_spy")
    return owner


def test_k2_closes_the_window_between_its_drain_and_its_part_resolve(
        monkeypatch):
    """THE K2 STEP's step 5 (kernel_drivers.h): with the window open and no
    K1 entry before it, K2 closes it itself -- after its drain (step 2) and
    BEFORE its own resolve_stale_part_slots (step 6). Both spied by name;
    the resolve gated on the C site counter test_part_resolve_sites()["k2"]
    (K2's own call), the window's close on the refresh's site counter. (The
    drain is C since T20 slice 20-F2: seen through a queued record its own
    drain runs, _spy_drain.)"""
    nc.refresh_stale_pulse_params()
    nc.mark_pulse_stale()
    n = _h.test_launch_cache()["sites"]["refresh_all"]
    k2_before = _h.test_part_resolve_sites()["k2"]
    drains, resolves = [], []
    owner = _spy_drain("k2", drains, lambda st: st["sites"]["refresh_all"])
    real = nc.resolve_stale_part_slots

    def resolve(*args, **kw):
        if _h.test_part_resolve_sites()["k2"] > k2_before:
            st = _h.test_launch_cache()
            resolves.append((st["stale"], st["sites"]["refresh_all"]))
        return real(*args, **kw)
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", resolve)
    assert nc.k2_phasers([], 1.0 / 60.0, None) is True
    assert drains == [(True, n)], drains
    assert resolves == [(False, n + 1)], resolves
    del owner
    assert _h.test_launch_cache()["stale"] is False


def test_the_k1_entry_drains_then_refreshes_the_launches_then_resolves(
        monkeypatch):
    """THE K1 ENTRY (kernel_session.h entry): its drain, then the launch
    cache's refresh, then the part resolve -- each only when it has work,
    all three made to have it here (a pending free, the window open, a
    bumped part generation). The drain seen through a queued record its own
    drain runs (THE DRAIN is C since T20 slice 20-F2: _spy_drain), the
    resolve through its interpose point, both gated on the refresh's
    comparison site counter."""
    nc.refresh_stale_pulse_params()
    nc.mark_pulse_stale()
    nc.defer_free()                         # a free naming nothing
    nc.bump_part_gen()
    n = _h.test_launch_cache()["sites"]["compare"]
    drains, resolves = [], []
    gate = lambda st: st["sites"]["compare"]  # noqa: E731
    owner = _spy_drain("k1_entry", drains, gate)
    real = nc.resolve_stale_part_slots

    def resolve(ships):
        st = _h.test_launch_cache()
        resolves.append((st["stale"], gate(st)))
        return real(ships)
    # The entry's sweep is C (T20 slice 20-I3a): its interpose point.
    driver_hooks.hook(monkeypatch, "parts.resolve_stale", resolve)
    nc._k1_entry([])
    assert drains == [(True, n)], drains
    assert resolves == [(False, n + 1)], resolves
    assert _h.test_launch_cache()["sites"]["compare"] == n + 1
    del owner


# ── Behaviour pins ──────────────────────────────────────────────────────────

def test_an_uncached_launch_is_not_stored_and_is_resolved_again(monkeypatch):
    """_cache_tube_launch stores a launch only when it is not uncached (a
    GetLaunchSpeed that raises): the next type of the script resolves it
    again, and its row reads uncached."""
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    name = "k1fx_launch_cache_raising_torpedo"
    mod = types.ModuleType(name)

    def speed():
        raise RuntimeError("no launch speed")
    mod.GetLaunchSpeed = speed
    monkeypatch.setitem(sys.modules, name, mod)
    nc.refresh_stale_pulse_params()             # the window closed first
    before = _h.test_launch_cache()["resolves"]
    a = TorpedoAmmoType("Raising A", max_torpedoes=1, script=name)
    b = TorpedoAmmoType("Raising B", max_torpedoes=1, script=name)
    assert _h.test_launch_cache()["resolves"] - before == 2
    assert name not in _h.test_launch_cache()["tube"]
    for ammo in (a, b):
        row = _h.combat_dump(_h.handle_of(ammo))
        assert row["ammo_launch_state"] == ws.LAUNCH_UNCACHED


def test_a_patched_get_module_name_is_not_honoured(monkeypatch):
    """Ruling T20-9 I2-4 (Option A): the cannon's script is its property's
    C GetModuleName as native code calls it; a patch of the class attribute
    changes Python callers only."""
    from engine.appc.properties import PulseWeaponProperty
    from engine.appc.weapon_subsystems import PulseWeapon
    nc.refresh_stale_pulse_params()
    prop = PulseWeaponProperty("Patched cannon")
    prop.SetModuleName(DISRUPTOR)
    monkeypatch.setattr(PulseWeaponProperty, "GetModuleName",
                        lambda self: "Tactical.Projectiles.NoSuchBolt")
    assert prop.GetModuleName() == "Tactical.Projectiles.NoSuchBolt"
    cannon = PulseWeapon("Patched cannon")
    cannon.SetProperty(prop)
    assert _h.combat_dump(_h.handle_of(cannon))["module_ok"] == 1
    params = _h.test_launch_cache()["pulse_params"]
    assert DISRUPTOR in params
    assert "Tactical.Projectiles.NoSuchBolt" not in params


def test_a_test_double_property_is_asked_by_attribute():
    """A property no App class declares GetModuleName for (a test double)
    is asked by attribute, as the deleted Python pulse_module_script did."""
    from engine.appc.weapon_subsystems import PulseWeapon

    class Prop:
        def GetModuleName(self):
            return DISRUPTOR

    nc.refresh_stale_pulse_params()
    cannon = PulseWeapon("Double cannon")
    cannon.SetProperty(Prop())
    assert _h.combat_dump(_h.handle_of(cannon))["module_ok"] == 1
    assert DISRUPTOR in _h.test_launch_cache()["pulse_modules"]


def test_the_registration_push_pushes_a_pulse_cannons_launch():
    """THE PUSH (row_register.h; C since T20 slice 20-Z): a pulse cannon's
    launch parameters are pushed with its row, read through its
    `_property` (the deleted native_combat._push_all's last statement). A
    cannon given its property before configure() has no row until the
    go-live's push, which reads the module (module_ok 1)."""
    from engine.appc.properties import PulseWeaponProperty
    from engine.appc.weapon_subsystems import PulseWeapon
    prop = PulseWeaponProperty("Registered cannon")
    prop.SetModuleName(DISRUPTOR)
    nc._unconfigure()
    cannon = PulseWeapon("Registered cannon")
    cannon.SetProperty(prop)            # no row yet: nothing pushed
    assert _h.handle_of(cannon) is None
    nc.configure({})
    assert _h.combat_dump(_h.handle_of(cannon))["module_ok"] == 1


def test_the_registration_push_pushes_an_ammo_types_launch():
    """THE PUSH (row_register.h; C since T20 slice 20-Z): an ammo type built
    before configure() has no row until the go-live's push, whose Ammo
    branch pushes its launch (launch_cache::push_ammo_c: the deleted
    _push_all's Ammo statement); review Y P8."""
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    nc._unconfigure()
    ammo = TorpedoAmmoType("Deferred ammo", max_torpedoes=2, script=PHOTON)
    assert _h.handle_of(ammo) is None
    nc.configure({})
    row = _h.combat_dump(_h.handle_of(ammo))
    assert row["ammo_launch_state"] == ws.LAUNCH_CACHED
