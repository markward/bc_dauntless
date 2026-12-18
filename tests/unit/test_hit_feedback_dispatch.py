"""HIT_PRESENT's delivery -- severity routing, the two independent visuals,
the audio edge and the player gate (native since Stage 9+10 Task D5:
native/src/host/hit_present.h).

The body reads the ship's ROW and calls the host's binding bodies in C, so
each hit is a real ship (stock hardpoint) with a real headless instance,
delivered as combat.apply_hit hands it over (tests/helpers/hit_present_spy
.present), and observed through the TEST-ONLY presentation observer; audio is
the real _play_audio over a stubbed sound manager, and the game clock is the
real one (tests/helpers/game_clock).
"""
import pytest

import _dauntless_host as _h
from engine.appc import hit_feedback, hit_vfx, camera_shake
from engine.appc.hit_feedback import Severity
from engine.appc.math import TGPoint3
from tests.helpers import game_clock
from tests.helpers.hit_present_spy import (  # noqa: F401  (iids: fixture)
    iids, observe, present, set_player, ship as make_ship)


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    hit_vfx.reset()
    camera_shake.reset()
    hit_feedback.reset_audio_throttle()
    game_clock.pin(monkeypatch, 0.0)
    yield
    set_player(None)


@pytest.fixture
def host(monkeypatch):
    """The native body's shield flashes (host.shield_hit_calls, the
    host_io.shield_hit arguments it stands for)."""
    calls = observe(monkeypatch)
    calls.shield_hit_calls = calls.shield_hits
    return calls


@pytest.fixture
def spy(monkeypatch):
    """Capture audio.Play(position=) through a stub sound manager."""

    audio_calls = []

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

    # Patch GetRandomSound on both audio modules so the name pick is
    # deterministic.
    import LoadTacticalSounds, LoadDamageHitSounds
    monkeypatch.setattr(LoadTacticalSounds, "GetRandomSound",
                        lambda pool: pool[0])
    monkeypatch.setattr(LoadDamageHitSounds, "GetRandomSound",
                        lambda pool: pool[0])
    return {"audio": audio_calls, "mgr": mgr}


def _same(a, b):
    """InstanceIds compare by (index, generation) (no Python __eq__)."""
    return (a.index, a.generation) == (b.index, b.generation)


@pytest.fixture
def ship():
    return make_ship("Target")


# ── SHIELD ──────────────────────────────────────────────────────────────────

def test_shield_severity_torpedo_plays_weapon_explosion(host, spy, ship,
                                                        iids):
    """Torpedo-on-shields plays g_lsWeaponExplosions (matching SDK
    Effects.TorpedoShieldHit). The shield flash also fires for the bubble
    splash."""
    iid = iids()
    point = TGPoint3(1.0, 2.0, 3.0)
    present(ship=ship, source=None, point=point, normal=None, damage=30.0,
            subsystem=ship.GetHull(), absorbed_shields=30.0,
            absorbed_subsystem=0.0, absorbed_hull=0.0, sub_transition=None,
            ship_instances={ship: iid}, weapon_type="torpedo")

    assert len(host.shield_hit_calls) == 1
    call = host.shield_hit_calls[0]
    assert _same(call["instance_id"], iid)
    assert call["point"] == (1.0, 2.0, 3.0)
    # Weapon-dependent seed -- a torpedo is a single push, a phaser fills
    # all 8 ShieldState slots each second and sums them.
    assert call["intensity"] == hit_feedback.shield_impact_intensity("torpedo")
    # No hit_vfx descriptor pushed.
    assert hit_vfx.snapshot() == []
    import LoadTacticalSounds
    assert spy["mgr"].last_lookup == LoadTacticalSounds.g_lsWeaponExplosions[0]
    assert spy["audio"][0]["position"] == (1.0, 2.0, 3.0)


def test_shield_severity_phaser_is_silent(host, spy, ship, iids):
    """Phaser-on-shields plays no audio (stock BC has no PhaserShieldHit
    handler). The shield flash still fires for the visual bubble splash."""
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=None, damage=30.0, subsystem=ship.GetHull(),
            absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
            sub_transition=None, ship_instances={ship: iids()},
            weapon_type="phaser")

    assert len(host.shield_hit_calls) == 1   # visual still fires
    assert spy["audio"] == []                # no audio
    assert spy["mgr"].last_lookup is None    # GetSound not called


def test_shield_severity_unknown_weapon_is_silent(host, spy, ship, iids):
    """weapon_type=None falls into the safe-default path: no audio."""
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=None, damage=30.0, subsystem=ship.GetHull(),
            absorbed_shields=30.0, absorbed_subsystem=0.0, absorbed_hull=0.0,
            sub_transition=None, ship_instances={ship: iids()})

    assert len(host.shield_hit_calls) == 1
    assert spy["audio"] == []


# ── HULL ────────────────────────────────────────────────────────────────────

def test_hull_severity_fires_hit_vfx_not_shield_hit(host, spy, ship, iids):
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=TGPoint3(0.0, 0.0, -1.0), damage=30.0,
            subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=30.0, sub_transition=None,
            ship_instances={ship: iids()})

    assert host.shield_hit_calls == []
    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    assert snap[0]["severity"] == int(Severity.HULL)
    assert snap[0]["normal"].z == -1.0
    # Audio: HULL pool -- first name (per stubbed GetRandomSound).
    import LoadTacticalSounds
    assert spy["mgr"].last_lookup == LoadTacticalSounds.g_lsWeaponExplosions[0]


# ── CRITICAL ───────────────────────────────────────────────────────────────

def test_critical_severity_fires_hit_vfx_critical(host, spy, ship, iids):
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=TGPoint3(1.0, 0.0, 0.0), damage=80.0,
            subsystem=ship.GetSensorSubsystem(), absorbed_shields=0.0,
            absorbed_subsystem=80.0, absorbed_hull=0.0,
            sub_transition="disabled", ship_instances={ship: iids()})

    assert host.shield_hit_calls == []
    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    assert snap[0]["severity"] == int(Severity.CRITICAL)
    # Audio: CRITICAL pool.
    import LoadDamageHitSounds
    assert spy["mgr"].last_lookup == LoadDamageHitSounds.g_lsSubsystemCriticals[0]


def test_a_transition_on_the_hull_itself_is_not_critical(host, spy, ship,
                                                         iids):
    """classify: the primary subsystem IS the ship row's hull -> HULL."""
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=TGPoint3(1.0, 0.0, 0.0), damage=80.0,
            subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=80.0,
            sub_transition="destroyed", ship_instances={ship: iids()})
    assert hit_vfx.snapshot()[0]["severity"] == int(Severity.HULL)


# ── Player gate ────────────────────────────────────────────────────────────

def test_camera_shake_fires_when_ship_is_player(host, spy, ship, iids):
    set_player(ship)
    present(ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
            damage=50.0, subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=50.0, sub_transition=None,
            ship_instances={ship: iids()})
    assert _h.camera_shake_energy() == pytest.approx(
        min(50.0 / camera_shake.DAMAGE_PER_UNIT_ENERGY,
            camera_shake.MAX_KICK_ENERGY))


def test_camera_shake_does_not_fire_for_non_player_target(host, spy, ship,
                                                          iids):
    set_player(make_ship("Player"))
    present(ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
            damage=50.0, subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=50.0, sub_transition=None,
            ship_instances={ship: iids()})
    assert _h.camera_shake_energy() == 0.0


def test_shield_severity_does_not_kick_camera_shake_even_for_player(
        host, spy, ship, iids):
    """Shields-up is by design a deflection; no camera shake should fire
    even when the player is the recipient. Camera shake is reserved for
    HULL and CRITICAL severities."""
    set_player(ship)
    present(ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
            damage=50.0, subsystem=ship.GetHull(), absorbed_shields=50.0,
            absorbed_subsystem=0.0, absorbed_hull=0.0, sub_transition=None,
            ship_instances={ship: iids()}, weapon_type="torpedo")
    assert _h.camera_shake_energy() == 0.0


# ── Headless robustness ───────────────────────────────────────────────────

def test_dispatch_with_no_instances_does_not_call_shield_hit(host, spy, ship):
    """No instances map: the shield flash is skipped and nothing raises.
    hit_vfx stays empty (SHIELD never spawns hit_vfx)."""
    present(ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
            damage=30.0, subsystem=ship.GetHull(), absorbed_shields=30.0,
            absorbed_subsystem=0.0, absorbed_hull=0.0, sub_transition=None,
            ship_instances=None)
    assert host.shield_hit_calls == []
    assert hit_vfx.snapshot() == []


def test_dispatch_with_no_sound_manager_is_silent(host, spy, ship, iids,
                                                  monkeypatch):
    """App.g_kSoundManager = None -- audio path falls through silently."""
    import App
    monkeypatch.setattr(App, "g_kSoundManager", None, raising=False)
    present(ship=ship, source=None, point=TGPoint3(0, 0, 0), normal=None,
            damage=30.0, subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=30.0, sub_transition=None,
            ship_instances={ship: iids()})
    # Audio silently dropped -- no exception; hit_vfx still pushed.
    assert len(hit_vfx.snapshot()) == 1


# ── Audio edge ─────────────────────────────────────────────────────────────

def _hull_hit(ship, iid, **kw):
    base = dict(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
                normal=None, damage=30.0, subsystem=ship.GetHull(),
                absorbed_shields=0.0, absorbed_subsystem=0.0,
                absorbed_hull=30.0, sub_transition=None,
                ship_instances={ship: iid})
    base.update(kw)
    present(**base)


def test_audio_throttle_drops_rapid_repeats_on_same_ship(host, spy, ship,
                                                         iids):
    """Two HULL hits on the same ship within the contact-gap window produce
    only one audio play (the second is part of the same contact burst). The
    visual path still fires on both."""
    iid = iids()
    _hull_hit(ship, iid)
    _hull_hit(ship, iid)
    assert len(hit_vfx.snapshot()) == 2
    assert len(spy["audio"]) == 1


def test_audio_throttle_separate_ships_not_throttled(host, spy, iids):
    """Two different ships taking HULL hits at the same instant BOTH play."""
    a, b = make_ship("A"), make_ship("B", 50.0)
    ia, ib = iids(), iids()
    _hull_hit(a, ia, ship_instances={a: ia, b: ib})
    _hull_hit(b, ib, ship_instances={a: ia, b: ib})
    assert len(spy["audio"]) == 2


def test_audio_throttle_separate_severities_not_throttled(host, spy, ship,
                                                          iids):
    """Same ship, SHIELD (torpedo) then HULL in quick succession: different
    keys, both play. weapon_type="torpedo" is needed for SHIELD audio; HULL
    fires regardless of weapon_type."""
    iid = iids()
    _hull_hit(ship, iid, absorbed_shields=30.0, absorbed_hull=0.0,
              weapon_type="torpedo")
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 2


def test_audio_edge_trigger_fires_again_after_contact_gap(host, spy, ship,
                                                          iids):
    """After a gap exceeding _AUDIO_CONTACT_GAP_S, a fresh hit on the same
    (ship, severity) plays audio again -- this is what distinguishes
    edge-trigger from rate-limit semantics."""
    iid = iids()
    for t, plays in ((0.0, 1), (0.017, 1), (0.050, 1), (0.250, 2)):
        game_clock.set_time(t)
        _hull_hit(ship, iid)
        assert len(spy["audio"]) == plays, t


def test_audio_continuous_dispatch_at_60hz_plays_once(host, spy, ship, iids):
    """60 hits at 60Hz (1 second of continuous fire) produce exactly one
    audio play -- the first."""
    iid = iids()
    dt = 1.0 / 60.0
    for tick in range(60):
        game_clock.set_time(tick * dt)
        _hull_hit(ship, iid)
    assert len(spy["audio"]) == 1, \
        f"continuous fire should play once, got {len(spy['audio'])}"


def test_audio_contact_gap_runs_on_game_time_not_the_wall_clock(
        host, spy, ship, iids, monkeypatch):
    """RM §7.5 test 5: several sim ticks run in one frame, microseconds
    apart on the wall clock, so a wall-clock gap made a slow frame play
    fewer hit sounds. The gap is game time: a wall-clock jump with game
    time held never re-arms the sound, and a game-time gap re-arms it
    however little wall time passed."""
    import time as _time
    wall = [1000.0]
    monkeypatch.setattr(_time, "monotonic", lambda: wall[0])
    iid = iids()
    game_clock.set_time(10.0)
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 1
    wall[0] += 5.0                      # a long frame; the same game tick
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 1
    game_clock.set_time(11.0)           # a second of game time, no wall time
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 2


def test_audio_rearms_when_game_time_goes_backwards(host, spy, ship, iids):
    """A stamp from a later game time than now means the clock was rewound
    (a reset, a load): the contact is fresh, so the sound plays."""
    iid = iids()
    game_clock.set_time(100.0)
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 1
    game_clock.set_time(0.0)            # the clock rewound, no reset ran
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 2
    game_clock.set_time(0.017)          # the same contact, one tick on
    _hull_hit(ship, iid)
    assert len(spy["audio"]) == 2


# ── Spark burst wiring ─────────────────────────────────────────────────────

def test_heavy_hull_hit_spawns_sparks_with_body_anchor(host, ship, iids):
    """A torpedo hit exceeding SPARK_HULL_THRESHOLD populates instance_id,
    body_point and weapon_kind in the hit_vfx descriptor: the anchor is the
    instance's world_to_body of the hit point (an identity instance at the
    origin: the body point is the point itself)."""
    from engine.appc.hit_feedback import SPARK_HULL_THRESHOLD
    iid = iids()
    present(ship=ship, source=None, point=TGPoint3(10.0, 0.0, 0.0),
            normal=TGPoint3(0.0, 0.0, 1.0), damage=200.0,
            subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=SPARK_HULL_THRESHOLD + 50.0,
            sub_transition=None, ship_instances={ship: iid},
            weapon_type="torpedo", radius=5.0)

    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    e = snap[0]
    assert e["spark_count"] > 0
    assert _same(e["instance_id"], iid)
    [(w_iid, w_point, w_normal, out)] = host.world_to_body
    assert _same(w_iid, iid) and w_point == (10.0, 0.0, 0.0)
    assert out is not None and e["body_point"] == out[0]
    assert e["weapon_kind"] == hit_feedback.SPARK_KIND_TORPEDO


def test_light_hull_hit_spawns_no_sparks(ship):
    """A hit below SPARK_HULL_THRESHOLD should produce spark_count == 0."""
    from engine.appc.hit_feedback import SPARK_HULL_THRESHOLD
    present(ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
            normal=TGPoint3(0.0, 0.0, 1.0), damage=5.0,
            subsystem=ship.GetHull(), absorbed_shields=0.0,
            absorbed_subsystem=0.0, absorbed_hull=SPARK_HULL_THRESHOLD - 1.0,
            sub_transition=None, ship_instances=None, weapon_type="phaser",
            radius=2.0)

    snap = hit_vfx.snapshot()
    assert len(snap) == 1
    assert snap[0]["spark_count"] == 0
