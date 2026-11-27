"""The tractor beam render feed (native_combat.beam_feed; no Python copy).

A firing tractor emitter yields the outer-shell + inner-core descriptor pair
(built as the phasers' are) with the emitter's own blue colour / TractorBeam
texture geometry read off the Galaxy-style hardpoint. A non-firing tractor —
and a ship with no tractor system — yields nothing.
"""
from tests.helpers import sub_members as _sm

import pytest

from unittest.mock import patch

import App  # noqa: F401
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import TractorBeam, TractorBeamSystem
from engine.appc.properties import TractorBeamProperty, WeaponSystemProperty
from tests.helpers import native_render_feeds
from tests.helpers.viewed_set import viewed  # noqa: F401  (fixture)

from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)
from tests.helpers import ship_members

# Tractors are native only (fire control native only, M4), as is the feed.
pytestmark = pytest.mark.usefixtures("native_combat_on")


@pytest.fixture(autouse=True)
def _clear_feeds():
    yield
    native_render_feeds.clear()


def _tractor_beams(ships):
    return native_render_feeds.beams(ships)[1]


def _make_emitter(name):
    emitter = TractorBeam(name)
    prop = TractorBeamProperty(name)
    prop.SetMaxCharge(5.0)
    prop.SetMinFiringCharge(3.0)
    # Blue tractor visuals straight off the galaxy.py hardpoint.
    prop.SetNumSides(12)
    prop.SetMainRadius(0.075)
    prop.SetTextureName("data/Textures/Tactical/TractorBeam.tga")
    prop.SetTextureSpeed(0.2)
    blue = App.TGColorA(); blue.SetRGBA(0.4, 0.4, 1.0, 1.0)
    prop.SetOuterShellColor(blue)
    prop.SetInnerCoreColor(blue)
    emitter.SetProperty(prop)
    _sm.put(emitter, _max_charge=5.0)
    _sm.put(emitter, _min_firing_charge=3.0)
    _sm.put(emitter, _normal_discharge_rate=1.0)
    _sm.put(emitter, _recharge_rate=0.5)
    _sm.put(emitter, _charge_level=5.0)
    return emitter


def _ship_with_tractor():
    ship = ShipClass_Create("Source")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    parent = TractorBeamSystem("Tractors")
    parent.TurnOn()
    parent.SetProperty(WeaponSystemProperty("Tractors"))
    parent.SetSingleFire(1)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _tractor_beam_system=parent)
    parent.AddChildSubsystem(_make_emitter("Aft Tractor"))
    return ship, parent


def _target():
    t = ShipClass_Create("Target")
    t.SetWorldLocation(TGPoint3(0, 50, 0))
    return t


def test_firing_tractor_yields_beam_pair(viewed):
    ship, parent = _ship_with_tractor()
    target = _target()
    # The beam feed carries only the viewed frame.
    viewed.AddObjectToSet(ship, "Source")
    viewed.AddObjectToSet(target, "Target")
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, None)
    out = _tractor_beams([ship, target])
    # Outer-shell + inner-core layers.
    assert len(out) == 2
    outer = out[0]
    # Blue tint from the hardpoint, and the tractor geometry came through.
    assert outer["color"][2] > outer["color"][0]   # blue dominates red
    assert outer["num_sides"] == 12
    # Beam runs from the emitter mount toward the target (50 GU up +Y).
    assert outer["target"][1] > outer["emitter"][1]
    # Funnel: the target end flares to >1× the body radius (the shader widens the
    # target-end taper instead of pinching it).
    assert outer["end_width_scale"] > 1.0


def test_non_firing_tractor_yields_nothing(viewed):
    ship, parent = _ship_with_tractor()
    viewed.AddObjectToSet(ship, "Source")
    assert _tractor_beams([ship]) == []


def test_ship_without_tractor_yields_nothing(viewed):
    plain = ShipClass_Create("Plain")
    plain.SetWorldLocation(TGPoint3(0, 0, 0))
    viewed.AddObjectToSet(plain, "Plain")
    assert _tractor_beams([plain]) == []
