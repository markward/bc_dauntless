"""dispatch — severity routing + mutual exclusivity + player gate.

Native hit/damage touches route through engine.host_io; these tests patch the
host_io.shield_hit / world_to_body wrappers (the single guard point) rather
than injecting a raw host= module (Task 4 of the host_io façade refactor).
hit_vfx.spawn, audio, camera shake are mocked as before; each is asserted to
fire for the right severity and only for the right severity.
"""
import pytest

from engine import host_io
from engine.appc import hit_feedback, hit_vfx, camera_shake
from engine.appc.hit_feedback import Severity
from engine.appc.math import TGPoint3


# ── fixtures ───────────────────────────────────────────────────────────────


class _HullMarker: pass


class _Sub:
    def __init__(self, name): self.name = name
    def __repr__(self): return f"_Sub({self.name!r})"


class _Ship:
    def __init__(self, hull):
        self._hull = hull
    def GetHull(self): return self._hull


class _ShieldHitSpy:
    """Positional-arg capture matching host_io.shield_hit
    (instance_id, point, rgba, intensity, radius)."""

    def __init__(self):
        self.shield_hit_calls = []

    def __call__(self, instance_id, point, rgba=(0.0, 0.0, 0.0, 0.0),
                 intensity=1.0, radius=0.0):
        self.shield_hit_calls.append({
            "instance_id": instance_id, "point": point,
            "rgba": rgba, "intensity": intensity, "radius": radius,
        })


@pytest.fixture
def host(monkeypatch):
    """Patch host_io.shield_hit with a call-capturing spy; return the spy
    (kept named `host` so the existing assertions read `host.shield_hit_calls`)."""
    spy = _ShieldHitSpy()
    monkeypatch.setattr(host_io, "shield_hit", spy)
    return spy


@pytest.fixture(autouse=True)
def _isolate_host_io(monkeypatch):
    """Neutralize the sibling host_io hit/damage wrappers so the spark / decal /
    carve paths never reach the strict real native binding (which rejects the
    small-int / no-op iids these unit tests use). world_to_body → None (flash
    only, no spark anchor unless a test overrides it); the rest → no-op."""
    monkeypatch.setattr(host_io, "world_to_body", lambda *a, **k: None)
    monkeypatch.setattr(host_io, "damage_decal_add", lambda *a, **k: None)
    monkeypatch.setattr(host_io, "hull_damage_add", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    hit_vfx.reset()
    camera_shake.reset()
    hit_feedback.reset_audio_throttle()


@pytest.fixture
def spy(monkeypatch):
    """Capture audio.Play(position=) + camera_shake.apply_kick calls."""

    audio_calls = []
    kick_calls = []

    class _StubSnd:
        def Play(self, position=None):
            audio_calls.append({"position": position})
            return None

    class _StubMgr:
        def __init__(self):
            self.last_lookup = None
        def GetSound(self, name):
            self.last_lookup = name
            return _StubSnd()

    mgr = _StubMgr()
    import App
    monkeypatch.setattr(App, "g_kSoundManager", mgr, raising=False)

    # Patch GetRandomSound on both audio modules so dispatch's name
    # pick is deterministic.
    import LoadTacticalSounds, LoadDamageHitSounds
    monkeypatch.setattr(LoadTacticalSounds, "GetRandomSound",
                          lambda pool: pool[0])
    monkeypatch.setattr(LoadDamageHitSounds, "GetRandomSound",
                          lambda pool: pool[0])

    def _kick(damage):
        kick_calls.append({"damage": damage})
    monkeypatch.setattr(camera_shake, "apply_kick", _kick)

    return {"audio": audio_calls, "kicks": kick_calls,
            "mgr": mgr}


# ── SHIELD ──────────────────────────────────────────────────────────────────

def test_shield_severity_torpedo_plays_weapon_explosion(host, spy):
    """Torpedo-on-shields plays g_lsWeaponExplosions (matching SDK
    Effects.TorpedoShieldHit). host.shield_hit also fires for the
    bubble splash."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}
    point = TGPoint3(1.0, 2.0, 3.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=None,
        damage=30.0, subsystem=hull,
        absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None,
        ship_instances=ship_instances,
        weapon_type="torpedo",
    )

    assert len(host.shield_hit_calls) == 1
    call = host.shield_hit_calls[0]
    assert call["instance_id"] == 42
    assert call["point"] == (1.0, 2.0, 3.0)
    # Weapon-dependent seed — a torpedo is a single push, a phaser fills
    # all 8 ShieldState slots each second and sums them.
    assert call["intensity"] == hit_feedback.shield_impact_intensity("torpedo")
    # No hit_vfx descriptor pushed.
    assert hit_vfx.snapshot() == []
    import LoadTacticalSounds
    assert spy["mgr"].last_lookup == LoadTacticalSounds.g_lsWeaponExplosions[0]
    assert spy["audio"][0]["position"] == (1.0, 2.0, 3.0)


def test_shield_severity_phaser_is_silent(host, spy):
    """Phaser-on-shields plays no audio (stock BC has no
    PhaserShieldHit handler). host.shield_hit still fires for the
    visual bubble splash."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}
    point = TGPoint3(0.0, 0.0, 0.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=None,
        damage=30.0, subsystem=hull,
        absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None,
        ship_instances=ship_instances,
        weapon_type="phaser",
    )

    assert len(host.shield_hit_calls) == 1   # visual still fires
    assert spy["audio"] == []                # no audio
    assert spy["mgr"].last_lookup is None    # GetSound not called


def test_shield_severity_unknown_weapon_is_silent(host, spy):
    """weapon_type=None falls into the safe-default path: no audio."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None,
        ship_instances=ship_instances,
    )

    assert len(host.shield_hit_calls) == 1
    assert spy["audio"] == []


# ── HULL ────────────────────────────────────────────────────────────────────

def test_hull_severity_fires_hit_vfx_not_shield_hit(host, spy):
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}
    point = TGPoint3(0.0, 0.0, 0.0)
    normal = TGPoint3(0.0, 0.0, -1.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=normal,
        damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None,
        ship_instances=ship_instances,
    )

    assert host.shield_hit_calls == []
    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    assert snap[0]["severity"] == int(Severity.HULL)
    assert snap[0]["normal"].z == -1.0
    # Audio: HULL pool — first name (per stubbed GetRandomSound).
    import LoadTacticalSounds
    assert spy["mgr"].last_lookup == LoadTacticalSounds.g_lsWeaponExplosions[0]


# ── CRITICAL ───────────────────────────────────────────────────────────────

def test_critical_severity_fires_hit_vfx_critical(host, spy):
    hull = _HullMarker()
    sensors = _Sub("sensors")
    ship = _Ship(hull)
    ship_instances = {ship: 42}
    point = TGPoint3(0.0, 0.0, 0.0)
    normal = TGPoint3(1.0, 0.0, 0.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=normal,
        damage=80.0, subsystem=sensors,
        absorbed_shields=0.0, absorbed_subsystem=80.0, absorbed_hull=0.0,
        sub_transition="disabled",
        ship_instances=ship_instances,
    )

    assert host.shield_hit_calls == []
    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    assert snap[0]["severity"] == int(Severity.CRITICAL)
    # Audio: CRITICAL pool.
    import LoadDamageHitSounds
    assert spy["mgr"].last_lookup == LoadDamageHitSounds.g_lsSubsystemCriticals[0]


# ── Player gate ────────────────────────────────────────────────────────────

def test_camera_shake_fires_when_ship_is_player(host, spy, monkeypatch):
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    # Make Game_GetCurrentGame().GetPlayer() return our ship.
    import App
    class _Game:
        def GetPlayer(self): return ship
    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: _Game(), raising=False)

    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0,0,0), normal=None,
        damage=50.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=50.0,
        sub_transition=None,
        ship_instances=ship_instances,
    )

    assert len(spy["kicks"]) == 1
    assert spy["kicks"][0]["damage"] == pytest.approx(50.0)


def test_camera_shake_does_not_fire_for_non_player_target(host, spy, monkeypatch):
    hull = _HullMarker()
    ship = _Ship(hull)
    other_player = _Ship(hull)
    ship_instances = {ship: 42}

    import App
    class _Game:
        def GetPlayer(self): return other_player
    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: _Game(), raising=False)

    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0,0,0), normal=None,
        damage=50.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=50.0,
        sub_transition=None,
        ship_instances={ship: 42},
    )

    assert spy["kicks"] == []


def test_shield_severity_does_not_kick_camera_shake_even_for_player(host, spy, monkeypatch):
    """Shields-up is by design a deflection; no camera shake should
    fire even when the player is the recipient. Camera shake is
    reserved for HULL and CRITICAL severities."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    import App
    class _Game:
        def GetPlayer(self): return ship
    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: _Game(), raising=False)

    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
        damage=50.0, subsystem=hull,
        absorbed_shields=50.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None,
        ship_instances=ship_instances,
        weapon_type="torpedo",
    )

    # SHIELD severity → no camera-shake kick, even though the player
    # is the recipient.
    assert spy["kicks"] == []


# ── Headless robustness ───────────────────────────────────────────────────

def test_dispatch_with_no_instances_does_not_call_shield_hit(spy):
    """ship_instances=None means no renderer instance map; dispatch must skip
    the shield flash (host_io.shield_hit is never reached) and not raise."""
    hull = _HullMarker()
    ship = _Ship(hull)
    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0,0,0), normal=None,
        damage=30.0, subsystem=hull,
        absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None,
        ship_instances=None,
    )
    # No exception; SHIELD severity had no instance map so shield_hit was
    # skipped. hit_vfx still empty (SHIELD never spawns hit_vfx).
    assert hit_vfx.snapshot() == []


def test_dispatch_with_no_sound_manager_is_silent(host, spy, monkeypatch):
    """App.g_kSoundManager = None — audio path falls through silently."""
    import App
    monkeypatch.setattr(App, "g_kSoundManager", None, raising=False)

    hull = _HullMarker()
    ship = _Ship(hull)
    hit_feedback.dispatch(
        ship=ship, source=None, point=TGPoint3(0,0,0), normal=None,
        damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None,
        ship_instances={ship: 42},
    )
    # Audio silently dropped — no exception.
    # hit_vfx still pushed.
    assert len(hit_vfx.snapshot()) == 1


# ── Audio throttle ─────────────────────────────────────────────────────────

def test_audio_throttle_drops_rapid_repeats_on_same_ship(host, spy):
    """Two HULL hits on the same ship within the contact-gap window
    produce only one audio play (the second is part of the same contact
    burst). The visual + camera-shake paths still fire on both."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    kwargs = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances=ship_instances,
    )
    hit_feedback.dispatch(**kwargs)
    hit_feedback.dispatch(**kwargs)

    # Two impacts → two hit_vfx descriptors (visual fires both times).
    assert len(hit_vfx.snapshot()) == 2
    # But only one audio play.
    assert len(spy["audio"]) == 1


def test_audio_throttle_separate_ships_not_throttled(host, spy):
    """Two different ships taking HULL hits within 100ms BOTH play."""
    hull = _HullMarker()
    ship_a = _Ship(hull)
    ship_b = _Ship(hull)
    ship_instances = {ship_a: 1, ship_b: 2}

    base = dict(
        source=None, point=TGPoint3(0.0, 0.0, 0.0), normal=None,
        damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances=ship_instances,
    )
    hit_feedback.dispatch(ship=ship_a, **base)
    hit_feedback.dispatch(ship=ship_b, **base)

    assert len(spy["audio"]) == 2


def test_audio_throttle_separate_severities_not_throttled(host, spy):
    """Same ship, SHIELD (torpedo) then HULL in quick succession — different
    keys, both play. weapon_type="torpedo" is needed for SHIELD audio; HULL
    fires regardless of weapon_type."""
    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    base = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        ship_instances=ship_instances,
    )
    # SHIELD hit — torpedo so audio fires.
    hit_feedback.dispatch(
        absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
        sub_transition=None, weapon_type="torpedo", **base,
    )
    # HULL hit.
    hit_feedback.dispatch(
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, **base,
    )

    assert len(spy["audio"]) == 2


def test_audio_edge_trigger_fires_again_after_contact_gap(host, spy, monkeypatch):
    """After a gap exceeding _AUDIO_CONTACT_GAP_S, a fresh hit on the
    same (ship, severity) plays audio again — this is what
    distinguishes edge-trigger from rate-limit semantics."""
    from engine.appc import damage_decals

    # The contact gap runs on GAME time: control "now" deterministically.
    fake_now = [0.0]
    monkeypatch.setattr(damage_decals, "_game_time_source", lambda: fake_now[0])

    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    kwargs = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances=ship_instances,
    )

    # First contact — plays.
    fake_now[0] = 0.0
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1

    # Same contact, one tick later (16.7ms) — silent.
    fake_now[0] = 0.017
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1

    # Still the same contact (50ms in) — silent.
    fake_now[0] = 0.050
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1

    # Gap exceeds the threshold — fresh contact, plays again.
    fake_now[0] = 0.050 + 0.20  # 200ms gap from the last dispatch
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 2


def test_audio_continuous_dispatch_at_60hz_plays_once(host, spy, monkeypatch):
    """60 dispatches at 60Hz (1 second of continuous fire) produce
    exactly one audio play — the first."""
    from engine.appc import damage_decals

    fake_now = [0.0]
    monkeypatch.setattr(damage_decals, "_game_time_source", lambda: fake_now[0])

    hull = _HullMarker()
    ship = _Ship(hull)
    ship_instances = {ship: 42}

    kwargs = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances=ship_instances,
    )

    dt = 1.0 / 60.0
    for tick in range(60):
        fake_now[0] = tick * dt
        hit_feedback.dispatch(**kwargs)

    assert len(spy["audio"]) == 1, \
        f"continuous fire should play once, got {len(spy['audio'])}"


def test_audio_contact_gap_runs_on_game_time_not_the_wall_clock(host, spy,
                                                               monkeypatch):
    """RM §7.5 test 5: several sim ticks run in one frame, microseconds apart
    on the wall clock, so a wall-clock gap made a slow frame play fewer hit
    sounds. The gap is game time: a wall-clock jump with game time held
    never re-arms the sound, and a game-time gap re-arms it however little
    wall time passed."""
    import time as _time
    from engine.appc import damage_decals
    game = [10.0]
    wall = [1000.0]
    monkeypatch.setattr(damage_decals, "_game_time_source", lambda: game[0])
    monkeypatch.setattr(_time, "monotonic", lambda: wall[0])

    hull = _HullMarker()
    ship = _Ship(hull)
    kwargs = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances={ship: 42},
    )
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1
    wall[0] += 5.0                      # a long frame; the same game tick
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1
    game[0] += 1.0                      # a second of game time, no wall time
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 2


def test_audio_rearms_when_game_time_goes_backwards(host, spy, monkeypatch):
    """A stamp from a later game time than now means the clock was rewound
    (a reset, a load): the contact is fresh, so the sound plays. Without
    this a reused id(ship) stays silent until game time passes the old
    stamp (presentation RNG final review M3)."""
    from engine.appc import damage_decals
    game = [100.0]
    monkeypatch.setattr(damage_decals, "_game_time_source", lambda: game[0])

    hull = _HullMarker()
    ship = _Ship(hull)
    kwargs = dict(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=None, damage=30.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=30.0,
        sub_transition=None, ship_instances={ship: 42},
    )
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 1
    game[0] = 0.0                       # the clock rewound, no reset ran
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 2
    game[0] = 0.017                     # the same contact, one tick on
    hit_feedback.dispatch(**kwargs)
    assert len(spy["audio"]) == 2


# ── Spark burst wiring ─────────────────────────────────────────────────────

def test_heavy_hull_hit_spawns_sparks_with_body_anchor(monkeypatch):
    """A torpedo hit exceeding SPARK_HULL_THRESHOLD should populate
    instance_id, body_point, and weapon_kind in the hit_vfx descriptor.

    The world→body conversion routes through host_io.world_to_body; override
    the autouse no-op with a fake that returns a body anchor so sparks fire."""
    from engine.appc.hit_feedback import SPARK_HULL_THRESHOLD

    def _fake_world_to_body(instance_id, world_point, world_normal):
        return ((1.0, 2.0, 3.0), (0.0, 0.0, 1.0))

    monkeypatch.setattr(host_io, "world_to_body", _fake_world_to_body)

    import _dauntless_host as _h
    hull = _HullMarker()
    ship = _Ship(hull)
    iid = _h.create_instance(0)    # a real instance id: the table holds one
    ship_instances = {ship: iid}
    point = TGPoint3(10.0, 0.0, 0.0)
    normal = TGPoint3(0.0, 0.0, 1.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=normal,
        damage=200.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=SPARK_HULL_THRESHOLD + 50.0, sub_transition=None,
        ship_instances=ship_instances,
        weapon_type="torpedo", radius=5.0)

    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    e = snap[0]
    assert e["spark_count"] > 0
    assert (e["instance_id"].index, e["instance_id"].generation) == (
        iid.index, iid.generation)
    _h.destroy_instance(iid)
    assert e["body_point"] == (1.0, 2.0, 3.0)
    assert e["weapon_kind"] == hit_feedback.SPARK_KIND_TORPEDO


def test_light_hull_hit_spawns_no_sparks():
    """A hit below SPARK_HULL_THRESHOLD should produce spark_count == 0."""
    from engine.appc.hit_feedback import SPARK_HULL_THRESHOLD

    hull = _HullMarker()
    ship = _Ship(hull)
    point = TGPoint3(0.0, 0.0, 0.0)
    normal = TGPoint3(0.0, 0.0, 1.0)

    hit_feedback.dispatch(
        ship=ship, source=None, point=point, normal=normal,
        damage=5.0, subsystem=hull,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=SPARK_HULL_THRESHOLD - 1.0, sub_transition=None,
        ship_instances=None, weapon_type="phaser", radius=2.0)

    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    e = snap[0]
    assert e["spark_count"] == 0
