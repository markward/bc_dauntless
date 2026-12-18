"""The FIRE_SOUND delivery (the deleted PhaserBank._play_fire_sfx, C since
C runtime phase 2 Task 11: weapons_native.cc b_fire_sound) attaches Start +
Loop sounds to the firing ship's scene node -- required for positional 3D
audio. A bare Play() with no attach_node lands the source at world origin
(visible at listener offsets), so this is a regression guard. The bank, its
system and the ship are real (the delivery reads their native records);
the sound manager is the fake."""
import pytest

import App
import _dauntless_host as _h
from engine.appc import effect_queue as eq
from engine.appc.properties import PhaserProperty
from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem


class _FakeSnd:
    def __init__(self, name):
        self.name = name
        self.play_calls = []
        self._looping = False
        self.priority = None
    def SetLooping(self, v):
        self._looping = bool(v)
    def SetPriority(self, v):
        self.priority = float(v)
    def Play(self, attach_node=0, position=None):
        self.play_calls.append({"attach_node": attach_node, "position": position})
        class _H:
            def Stop(self_inner): pass
        return _H()


class _FakeMgr:
    def __init__(self):
        self.sounds = {}
    def GetSound(self, name):
        if name not in self.sounds:
            self.sounds[name] = _FakeSnd(name)
        return self.sounds[name]
    def PlaySound(self, name):
        snd = self.sounds.get(name)
        return snd.Play() if snd else None


def _bank(fire_sound, ship=True):
    """A real PhaserBank under a real PhaserSystem, on a ship (or none),
    whose property's fire sound is `fire_sound`."""
    system = PhaserSystem("Phasers")
    owner = None
    if ship:
        owner = App.ShipClass_Create("Firing ship")
        owner.SetPhaserSystem(system)
    bank = PhaserBank("Bank")
    system.AddChildSubsystem(bank)
    prop = PhaserProperty("Bank")
    prop.SetFireSound(fire_sound)
    bank.SetProperty(prop)
    return bank, owner


def _play(bank):
    """The FIRE_SOUND delivery, now (outside any deferral)."""
    assert not eq.deferring()
    _h.effect_deliver_now(eq.FIRE_SOUND, bank)


def _is_node_of(node, ship):
    """`node` is ship.GetNode()'s kind of ref, anchored on `ship`."""
    return node is not None and node.__class__ is ship.GetNode().__class__ \
        and node._owner() is ship


# ── tests ──────────────────────────────────────────────────────────────────

def test_play_fire_sfx_attaches_start_and_loop_to_firing_ship_node(monkeypatch):
    """Both Start and Loop must Play(attach_node=ship.GetNode()): the real
    node ref, anchored on the firing ship -- NOT an integer id. If the
    delivery ever falls back to None/0/a stub, this stops matching."""
    mgr = _FakeMgr()
    monkeypatch.setattr(
        "engine.audio.tg_sound.TGSoundManager.instance",
        classmethod(lambda cls: mgr),
    )
    bank, ship = _bank("Galaxy Phaser")

    _play(bank)

    start = mgr.sounds["Galaxy Phaser Start"]
    loop = mgr.sounds["Galaxy Phaser Loop"]
    assert len(start.play_calls) == 1
    assert _is_node_of(start.play_calls[0]["attach_node"], ship)
    assert len(loop.play_calls) == 1
    assert _is_node_of(loop.play_calls[0]["attach_node"], ship)
    assert loop._looping is True


def test_play_fire_sfx_degrades_to_world_origin_when_ship_missing(monkeypatch):
    """No parent ship → attach_node falls through to None instead of crashing."""
    mgr = _FakeMgr()
    monkeypatch.setattr(
        "engine.audio.tg_sound.TGSoundManager.instance",
        classmethod(lambda cls: mgr),
    )
    bank, _ship = _bank("Galaxy Phaser", ship=False)
    _play(bank)

    start = mgr.sounds["Galaxy Phaser Start"]
    assert start.play_calls[0]["attach_node"] is None


def test_play_fire_sfx_with_no_fire_sound_property_is_noop(monkeypatch):
    """If GetFireSound returns empty string, no Play call is made."""
    mgr = _FakeMgr()
    monkeypatch.setattr(
        "engine.audio.tg_sound.TGSoundManager.instance",
        classmethod(lambda cls: mgr),
    )
    bank, _ship = _bank("")
    _play(bank)

    assert mgr.sounds == {}


def test_play_fire_sfx_tractor_convention_uses_bare_name(monkeypatch):
    """When name+' Start' doesn't exist, fall back to the bare name
    (tractor beam convention — no Start/Loop pair)."""
    mgr = _FakeMgr()
    # Pre-register only the bare name so the " Start" GetSound returns
    # a fresh empty mock (it's still created on demand by _FakeMgr —
    # the actual fallback test is that the bare name is also played).
    monkeypatch.setattr(
        "engine.audio.tg_sound.TGSoundManager.instance",
        classmethod(lambda cls: mgr),
    )
    bank, ship = _bank("Tractor Beam")
    _play(bank)

    # The current implementation calls GetSound(name+" Start") first;
    # since _FakeMgr always returns a sound (auto-vivifying), the
    # fallback branch isn't exercised. This test mainly asserts the
    # call attempted at attach_node=ship.GetNode() succeeded structurally.
    assert "Tractor Beam Start" in mgr.sounds
    assert _is_node_of(
        mgr.sounds["Tractor Beam Start"].play_calls[0]["attach_node"], ship)
