# tests/unit/test_phaser_overlay.py
"""Phaser strip/arc overlay geometry (Ship Property Viewer).
Spec: docs/superpowers/specs/2026-06-16-spv-phaser-strips-and-arcs-design.md
"""
from tests.helpers import sub_members as _sm
import math

import pytest

from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.properties import PhaserProperty
from engine.appc.weapon_subsystems import PhaserBank
from engine.ui import phaser_overlay as po
from tests.helpers.art_ship import ArtShip


class _StubShip(ArtShip):
    """Identity rotation, origin position; iterable over its subsystems."""
    def __init__(self, subs):
        super().__init__()
        self._loc = TGPoint3(0.0, 0.0, 0.0)
        self._rot = TGMatrix3()  # identity
        self._subs = list(subs)
    def GetWorldLocation(self): return self._loc
    def GetWorldRotation(self): return self._rot
    def GetParentSubsystem(self): return None
    def GetParentShip(self): return self
    def __iter__(self): return iter(self._subs)


def _galaxy_dorsal1_bank(name="DorsalPhaser1"):
    """Galaxy-DorsalPhaser1-like bank (sdk/.../ships/Hardpoints/galaxy.py)."""
    bank = PhaserBank(name)
    prop = PhaserProperty(name)
    prop.SetPosition(0.0, 1.27, 0.5)
    prop.SetOrientation(TGPoint3(-1.0, 0.0, 0.0), TGPoint3(0.0, 0.0, 1.0))
    prop.SetLength(1.69)
    prop.SetWidth(1.35)
    prop.SetArcWidthAngles(-0.872665, 0.872665)        # ±50°
    prop.SetArcHeightAngles(-0.052360, 1.047198)
    bank.SetProperty(prop)
    return bank


def _dist(a, b):
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def test_strip_outer_rim_lies_on_sphere_of_radius_length():
    bank = _galaxy_dorsal1_bank()
    ship = _StubShip([bank])
    _sm.put(bank, _parent_ship=ship)
    beams = po.build_strip_beams([bank], ship)
    assert beams, "expected strip beams"
    pos = (0.0, 1.27, 0.5)  # bank world Position (identity rotation)
    # Width=1.35 < Length=1.69, so an inner rim exists too. The OUTER rim
    # endpoints sit at radius=Length; assert at least those beams do.
    outer = [b for b in beams
             if abs(_dist(b["emitter"], pos) - 1.69) < 1e-5]
    assert outer, "no outer-rim beam endpoints at radius=Length"
    for b in beams:
        assert b["color"] == po.STRIP_COLOR


def test_strip_spans_arc_width_angles():
    bank = _galaxy_dorsal1_bank()
    ship = _StubShip([bank])
    _sm.put(bank, _parent_ship=ship)
    beams = po.build_strip_beams([bank], ship)
    pos = (0.0, 1.27, 0.5)
    # First outer sample at yaw_lo. Identity rotation: world forward =
    # body (-1,0,0); up = (0,0,1). radial(yaw) = forward rotated about +Z by yaw.
    fwd = (-1.0, 0.0, 0.0)
    up = (0.0, 0.0, 1.0)
    expect_lo = po._add(pos, po._scale(po._rodrigues(fwd, up, -0.872665), 1.69))
    assert beams[0]["emitter"] == pytest.approx(expect_lo, abs=1e-6)


def test_strip_is_outer_arc_only_regardless_of_width():
    # The strip is the single radius=Length emit arc; SDK Width must NOT add an
    # inner rim or end-caps (those produced spurious pie-wedges into the saucer
    # centre). The Galaxy bank has a large Width (1.35), so this guards the
    # regression: still exactly STRIP_SAMPLES outer-arc segments, no extras.
    bank = _galaxy_dorsal1_bank()           # Width = 1.35
    ship = _StubShip([bank])
    _sm.put(bank, _parent_ship=ship)
    beams = po.build_strip_beams([bank], ship)
    assert len(beams) == po.STRIP_SAMPLES
    pos = (0.0, 1.27, 0.5)
    # Every endpoint lies on the radius=Length arc — nothing reaches inward.
    for b in beams:
        assert _dist(b["emitter"], pos) == pytest.approx(1.69, abs=1e-5)
        assert _dist(b["target"], pos) == pytest.approx(1.69, abs=1e-5)


def test_arc_wireframe_has_four_edges_at_radius_length():
    bank = _galaxy_dorsal1_bank()
    ship = _StubShip([bank])
    _sm.put(bank, _parent_ship=ship)
    beams = po.build_arc_beams(bank, ship)
    # 4 edges × ARC_SAMPLES segments each.
    assert len(beams) == 4 * po.ARC_SAMPLES
    pos = (0.0, 1.27, 0.5)
    radius = 1.69 * po.ARC_RADIUS_SCALE
    for b in beams:
        assert _dist(b["emitter"], pos) == pytest.approx(radius, abs=1e-5)
        assert _dist(b["target"], pos) == pytest.approx(radius, abs=1e-5)
        assert b["color"] == po.ARC_COLOR

    # Directional sanity: top edge (pitch_hi) is higher along world-up (+Z)
    # than the bottom edge (pitch_lo). Compare midpoint beam emitters.
    mid = po.ARC_SAMPLES // 2
    top_z = beams[mid]["emitter"][2]                      # top edge
    bot_z = beams[po.ARC_SAMPLES + mid]["emitter"][2]     # bottom edge
    assert top_z > bot_z


def test_arc_empty_when_length_zero():
    bank = _galaxy_dorsal1_bank()
    prop = bank.GetProperty()
    prop.SetLength(0.0)
    bank.SetProperty(prop)   # re-mirror: bank._length now 0.0
    assert bank.GetLength() == 0.0
    ship = _StubShip([bank])
    _sm.put(bank, _parent_ship=ship)
    assert po.build_arc_beams(bank, ship) == []


def test_phaser_banks_filters_non_phaser_subsystems():
    """phaser_banks() returns only PhaserBank instances.

    _iter_damage_subsystems (called by _iter_subsystems) enumerates subsystems
    via specific getter methods on the ship (GetPhaserSystem, GetHull, etc.),
    NOT via __iter__.  So we give the stub ship those getters:
      - GetPhaserSystem() → a PhaserSystem that holds `a` as a child bank
      - GetHull() → a _NotAPhaser object
    This mirrors the real ship wiring and lets _iter_damage_subsystems yield
    both; phaser_banks() should then filter out the hull stub.
    """
    from engine.appc.weapon_subsystems import PhaserSystem
    from engine.appc.subsystems import HullSubsystem

    a = _galaxy_dorsal1_bank("DorsalPhaser1")

    phaser_sys = PhaserSystem("PhaserSystem")
    phaser_sys.AddChildSubsystem(a)

    hull = HullSubsystem("Hull")

    class _StubShipWithGetters(_StubShip):
        def GetPhaserSystem(self): return phaser_sys
        def GetHull(self): return hull

    ship = _StubShipWithGetters([a])
    _sm.put(a, _parent_ship=ship)

    banks = po.phaser_banks(ship)
    assert banks == [a]


def _colors(beams):
    return {b["color"] for b in beams}


def test_overlay_selected_bank_only():
    a = _galaxy_dorsal1_bank("DorsalPhaser1")
    b = _galaxy_dorsal1_bank("DorsalPhaser2")
    ship = _StubShip([a, b])
    _sm.put(a, _parent_ship=ship)
    _sm.put(b, _parent_ship=ship)
    banks = [a, b]
    # No selection → nothing at all (no strips for unselected banks).
    assert po.build_phaser_overlay(ship, selected_name=None, banks=banks) == []
    # Select bank b, Weapon Arcs toggle OFF → only b's strip (yellow), no arc.
    sel = po.build_phaser_overlay(ship, selected_name="DorsalPhaser2", banks=banks)
    assert po.STRIP_COLOR in _colors(sel)
    assert po.ARC_COLOR not in _colors(sel)
    # Exactly ONE bank's strip (STRIP_SAMPLES beams), not both banks'.
    assert sum(1 for x in sel if x["color"] == po.STRIP_COLOR) == po.STRIP_SAMPLES
    # Select bank b, Weapon Arcs toggle ON → b's strip + b's arc.
    sel_arc = po.build_phaser_overlay(ship, selected_name="DorsalPhaser2",
                                      banks=banks, show_all_arcs=True)
    assert po.STRIP_COLOR in _colors(sel_arc)
    assert sum(1 for x in sel_arc if x["color"] == po.ARC_COLOR) \
        == 4 * po.ARC_SAMPLES


def test_overlay_empty_for_none_ship():
    assert po.build_phaser_overlay(None, selected_name="DorsalPhaser1") == []


# ── Weapon Arcs toggle: shows the SELECTED weapon's arc only ───────────────

def _pulse_cannon(name="PulseCannon", length=0.0):
    from engine.appc.properties import PulseWeaponProperty
    from engine.appc.weapon_subsystems import PulseWeapon
    w = PulseWeapon(name)
    prop = PulseWeaponProperty(name)
    prop.SetPosition(0.0, 2.0, 0.0)
    prop.SetOrientation(TGPoint3(0.0, 1.0, 0.0), TGPoint3(0.0, 0.0, 1.0))
    prop.SetLength(length)
    prop.SetArcWidthAngles(-0.5, 0.5)
    prop.SetArcHeightAngles(-0.3, 0.3)
    w.SetProperty(prop)
    return w


class _ShipWithWeapons(_StubShip):
    def __init__(self, banks=(), pulses=(), radius=10.0):
        from engine.appc.weapon_subsystems import PhaserSystem, PulseWeaponSystem
        super().__init__(list(banks) + list(pulses))
        _sm.put(self, _radius=radius)
        self._phaser_sys = PhaserSystem("PhaserSystem")
        for b in banks:
            self._phaser_sys.AddChildSubsystem(b)
        self._pulse_sys = PulseWeaponSystem("PulseWeaponSystem")
        for p in pulses:
            self._pulse_sys.AddChildSubsystem(p)
    def GetRadius(self): return _sm.get(self, '_radius')
    def GetBaseRadius(self): return _sm.get(self, '_radius')
    def GetPhaserSystem(self): return self._phaser_sys
    def GetPulseWeaponSystem(self): return self._pulse_sys


def test_arc_toggle_shows_only_selected_weapon():
    bank = _galaxy_dorsal1_bank("DorsalPhaser1")
    pulse = _pulse_cannon("PulseCannon", length=0.0)
    ship = _ShipWithWeapons(banks=[bank], pulses=[pulse])
    _sm.put(bank, _parent_ship=ship)
    _sm.put(pulse, _parent_ship=ship)
    # Toggle ON but nothing selected → no arcs (and no strips).
    assert po.build_phaser_overlay(ship, show_all_arcs=True) == []
    # Toggle ON + select the pulse → only the pulse's arc (Length 0 → fallback),
    # NOT the phaser bank's — one weapon's worth of arc beams.
    beams = po.build_phaser_overlay(ship, selected_name="PulseCannon",
                                    show_all_arcs=True)
    assert sum(1 for x in beams if x["color"] == po.ARC_COLOR) \
        == 4 * po.ARC_SAMPLES


def test_selected_length_zero_weapon_uses_ship_radius_fallback():
    pulse = _pulse_cannon("PulseCannon", length=0.0)
    ship = _ShipWithWeapons(pulses=[pulse], radius=10.0)
    _sm.put(pulse, _parent_ship=ship)
    beams = po.build_phaser_overlay(ship, selected_name="PulseCannon",
                                    show_all_arcs=True)
    arcs = [x for x in beams if x["color"] == po.ARC_COLOR]
    assert arcs, "Length=0 weapon must still draw via the fallback radius"
    pos = (0.0, 2.0, 0.0)
    expected = po.ARC_FALLBACK_FRAC * 10.0
    for b in arcs:
        assert _dist(b["emitter"], pos) == pytest.approx(expected, abs=1e-5)


def test_show_all_arcs_fallback_floors_at_minimum():
    assert po._arc_fallback_radius(_StubShip([])) == po.ARC_FALLBACK_MIN


def test_selected_toggle_off_is_strip_only():
    # Weapon Arcs toggle OFF + a bank selected → exactly that bank's strip,
    # with NO firing arc (the arc now requires the toggle).
    bank = _galaxy_dorsal1_bank("DorsalPhaser1")
    ship = _ShipWithWeapons(banks=[bank])
    _sm.put(bank, _parent_ship=ship)
    off = po.build_phaser_overlay(ship, selected_name="DorsalPhaser1",
                                  banks=[bank])
    assert off == po.build_strip_beams([bank], ship)
