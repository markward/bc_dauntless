"""Identity-hiding media (spec: 'Unknown by medium')."""
from tests.helpers import sub_members as _sm
from engine.appc import sensor_media, sensor_dials
from engine.appc import sensor_detection as sd
import engine.rocks.far_tier as far_tier
import pytest  # noqa: E402
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: E402,F401

# Every sensor query here is answered by the native kernel
# (tests/helpers/sensor_refusals.py); a test whose subject is a query it
# does not answer is marked expects_sensor_refusal.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")


class _Obj:
    pass


def test_field_at_or_above_threshold_hides_identity(monkeypatch):
    o = _Obj()
    monkeypatch.setattr(sd, "concealment_at", lambda obj: 0.0)
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 0.5)
    assert sensor_media.medium_unknown(o) is True
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 0.49)
    assert sensor_media.medium_unknown(o) is False


def test_moderate_nebula_hides_identity(monkeypatch):
    o = _Obj()
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 0.0)
    monkeypatch.setattr(sd, "concealment_at", lambda obj: 0.14)
    assert sensor_media.medium_unknown(o) is True
    monkeypatch.setattr(sd, "concealment_at", lambda obj: 0.13)
    assert sensor_media.medium_unknown(o) is False


def test_thresholds_are_dials(monkeypatch):
    o = _Obj()
    monkeypatch.setattr(sd, "concealment_at", lambda obj: 0.0)
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 0.3)
    sensor_dials._dials["field_unknown_threshold"] = 0.25
    assert sensor_media.medium_unknown(o) is True


def test_subsystems_hidden_by_medium_or_cloak(monkeypatch):
    o = _Obj()
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 0.0)
    monkeypatch.setattr(sd, "concealment_at", lambda obj: 0.0)
    monkeypatch.setattr(sd, "is_hidden_by_cloak", lambda obj: False)
    assert sensor_media.subsystems_hidden(o) is False
    monkeypatch.setattr(sd, "is_hidden_by_cloak", lambda obj: True)
    assert sensor_media.subsystems_hidden(o) is True
    monkeypatch.setattr(sd, "is_hidden_by_cloak", lambda obj: False)
    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 1.0)
    assert sensor_media.subsystems_hidden(o) is True


def test_none_is_never_medium_unknown():
    assert sensor_media.medium_unknown(None) is False


def test_a_planet_never_raises_and_is_not_medium_unknown():
    """concealment_at/field_strength_at both already guard a Planet (no
    GetContainingSet-shaped surface) down to 0.0 -- medium_unknown must stay
    quiet rather than let a future regression there blow up perception."""
    from engine.appc.planet import Planet
    haven = Planet(90.0, "planet.nif")
    haven.SetName("Haven")
    assert sensor_media.medium_unknown(haven) is False
    assert sensor_media.subsystems_hidden(haven) is False


# ── perception.perceived_by: a known, uncloaked contact in a field ──────────

def test_perception_hides_subsystems_for_known_contact_in_a_field(monkeypatch):
    from engine.appc import contact_index
    from engine.appc.perception import perceived_by
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem

    monkeypatch.setattr(far_tier, "field_strength_at", lambda obj: 1.0)

    contact_index.reset()
    pSet = SetClass()
    player = ShipClass_Create("Galaxy")
    player.SetName("player")
    player.SetTranslateXYZ(0.0, 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    player.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(player, "player")

    enemy = ShipClass_Create("Galaxy")
    enemy.SetName("Enemy")
    enemy.SetTranslateXYZ(10.0, 0.0, 0.0)
    pSet.AddObjectToSet(enemy, "Enemy")
    sensors.AddKnownObject(enemy)   # identified -- cloak/medium is the only gate
    # A known contact in a field reads Unknown (shows_identity) unless it was
    # scanned within the continuity window -- so give it a fresh scan glimpse:
    # its NAME is shown, and its subsystems must STILL be hidden by the medium.
    import App
    import _dauntless_host as _h
    _h.sensor_contacts_test_set_scanned(enemy, App.g_kUtopiaModule.GetGameTime())

    got = perceived_by(player)

    assert len(got) == 1
    assert got[0].identified is True
    assert got[0].subsystems_targetable is False


def test_perceived_by_samples_concealment_once_per_contact(monkeypatch):
    """Review round 1: `concealment_at` is a density-field sample, not a
    cheap read, and before this fix `perceived_by` took it twice per
    identified contact every frame -- once inside can_detect's nebula gate,
    once again via subsystems_hidden -> medium_unknown. perceived_by is C and
    asks the C query directly (a wrapper on ``sd.concealment_at`` would see
    nothing), so count the kernel's own answers
    (``_h.sensor_query_counts``): exactly one sample for the one contact.
    The twin: asked WITHOUT the hand-off, the medium rule samples for
    itself, so the count can tell one from two."""
    import _dauntless_host as _h
    from engine.appc import contact_index
    from engine.appc.perception import perceived_by
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem

    contact_index.reset()
    pSet = SetClass()
    player = ShipClass_Create("Galaxy")
    player.SetName("player")
    player.SetTranslateXYZ(0.0, 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    player.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(player, "player")

    enemy = ShipClass_Create("Galaxy")
    enemy.SetName("Enemy")
    enemy.SetTranslateXYZ(10.0, 0.0, 0.0)
    pSet.AddObjectToSet(enemy, "Enemy")
    sensors.AddKnownObject(enemy)   # identified -> subsystems_hidden IS reached

    def _samples(fn):
        before = _h.sensor_query_counts()["concealment_at"]
        out = fn()
        return out, _h.sensor_query_counts()["concealment_at"] - before

    got, samples = _samples(lambda: perceived_by(player))

    assert len(got) == 1
    assert got[0].identified is True   # known: the medium rule IS reached
    assert samples == 1   # exactly one sample for the one contact

    # The twin: the medium rule with no sample handed in takes its own.
    assert _samples(lambda: sensor_media.subsystems_hidden(enemy))[1] == 1
    assert _samples(lambda: sensor_media.subsystems_hidden(
        enemy, concealment=0.0))[1] == 0


# ── AI driver: subsystem aim falls back to hull-centre in a field ───────────

def test_ai_subsystem_aim_falls_back_to_hull_in_a_field(monkeypatch):
    """The target sits inside a real tile field of the viewed set, pushed
    through far_tier's own writer (_push_sources): the sync (C since Stage
    5b Task 7, reading the native subsystems_hidden) clears the lock to
    hull-centre aim. No engine function is patched (B3)."""
    import App
    from engine.appc.ai import PreprocessingAI, PreprocessingAI_Create
    from engine.appc.ai_driver import _sync_fire_script_target_subsystem
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import ShieldSubsystem
    from engine.rocks import density

    class _FireScriptLike:
        def __init__(self, chosen_id):
            self.lWeapons = []
            self.idTargetedSubsystem = None
            self.pCodeAI = None
            self._chosen_id = chosen_id

        def Update(self, dEndTime):
            self.idTargetedSubsystem = self._chosen_id
            return PreprocessingAI.PS_NORMAL

    class _Renderer:
        def __getattr__(self, name):
            return lambda *a, **k: None

    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "MediumField")
    try:
        monkeypatch.setattr(App.g_kSetManager, "_rendered_set_name",
                            "MediumField")
        ours = ShipClass()
        target = ShipClass()
        pset.AddObjectToSet(ours, "Ours")
        pset.AddObjectToSet(target, "Target")
        target.SetTranslateXYZ(0.0, 200.0, 0.0)
        shield = ShieldSubsystem("Shield")
        shield.SetMaxCondition(500.0)
        target.SetShieldSubsystem(shield)
        ours.SetTarget(target)

        inst = _FireScriptLike(shield.GetObjID())
        pp = PreprocessingAI_Create(ours, "FirePP")
        pp.SetPreprocessingMethod(inst, "Update")
        inst.idTargetedSubsystem = shield.GetObjID()

        # Outside the field the lock holds ...
        _sync_fire_script_target_subsystem(inst)
        assert ours.GetTargetSubsystem() is shield
        # ... inside it (a = 1.0 at the centre), it clears.
        far_tier._push_sources(_Renderer(), None, [density.DiscSource(
            id=1, frame="t", centre_gu=(0.0, 200.0, 0.0),
            normal=(0.0, 0.0, 1.0), table=[], outer_fade_gu=0.0,
            scale_height_frac=0.0, scale_height_min_gu=0.0,
            families={"silicate": 1.0}, seed=1, shape="sphere",
            procedural=False, view_space=True, sphere_radius_gu=50.0,
            sphere_edge_frac=0.2)])
        assert far_tier.field_strength_at(target) == 1.0
        _sync_fire_script_target_subsystem(inst)
        assert ours.GetTargetSubsystem() is None
    finally:
        far_tier.reset()
        App.g_kSetManager.DeleteSet("MediumField")
