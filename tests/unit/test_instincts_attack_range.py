"""Preferred range per temperament (spec 2026-11-13-species-instincts-design.md
§10.1): while a wing member's AI is built, every Conditions.ConditionInRange
distance is scaled, and a `keep` ship is built with FedAttack in place of
NonFedAttack. Fake App surface and fake attack modules; the real SDK build is
tests/host/test_qb_wings.py."""
import sys
import types

import pytest

import App
from engine.instincts import attack_range, switch, temperaments

_IN_RANGE = "Conditions.ConditionInRange"


class _Prop:
    def __init__(self, d):
        self._d = d

    def GetMaxDamageDistance(self):
        return self._d


class _Bank:
    def __init__(self, d):
        self._p = _Prop(d)

    def GetProperty(self):
        return self._p


class _System:
    def __init__(self, *distances):
        self._banks = [_Bank(d) for d in distances]

    def GetNumChildSubsystems(self):
        return len(self._banks)

    def GetChildSubsystem(self, i):
        return self._banks[i]


class _Ship:
    def __init__(self, name="Ship 1", phasers=(), pulses=()):
        self._name = name
        self._phasers = _System(*phasers) if phasers else None
        self._pulses = _System(*pulses) if pulses else None

    def GetName(self):
        return self._name

    def GetPhaserSystem(self):
        return self._phasers

    def GetPulseWeaponSystem(self):
        return self._pulses


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    temperaments.reload()
    switch.reset()
    attack_range.reset()
    switch.set_battle(True)
    monkeypatch.delenv("DAUNTLESS_INSTINCTS", raising=False)
    yield
    attack_range.reset()
    switch.reset()
    temperaments.reload()


@pytest.fixture
def created(monkeypatch):
    """Every ConditionScript_Create call as (module, args), the real factory
    replaced by a recorder."""
    calls = []

    def fake(module_name, *args, **kw):
        calls.append((module_name, args))
        return (module_name, args)

    monkeypatch.setattr(App, "ConditionScript_Create", fake)
    return calls


@pytest.fixture
def attacks(monkeypatch):
    """Fake AI.Compound.NonFedAttack / FedAttack: each CreateAI records its
    call and creates FedAttack's / NonFedAttack's 100 GU condition."""
    built = []

    def module(name, distance):
        m = types.ModuleType(name)

        def CreateAI(pShip, *targets, **kw):
            built.append((name, pShip, targets, kw))
            return App.ConditionScript_Create(
                _IN_RANGE, "ConditionInRange", distance, targets[0],
                pShip.GetName())
        m.CreateAI = CreateAI
        monkeypatch.setitem(sys.modules, name, m)
        return m

    nonfed = module("AI.Compound.NonFedAttack", 100.0)
    # FedAttack's too-far condition at the stock mean (attack_range.STOCK_TOO_FAR_GU).
    fed = module("AI.Compound.FedAttack", 127.5)
    return types.SimpleNamespace(nonfed=nonfed, fed=fed, built=built)


def _species(monkeypatch, species):
    monkeypatch.setattr(attack_range, "species_of", lambda ship: species)


def _in_range(calls):
    return [args[1] for m, args in calls if m == _IN_RANGE]


def test_close_scales_every_in_range_distance(monkeypatch, created, attacks):
    _species(monkeypatch, "Klingon")
    with attack_range.building(_Ship(phasers=(40.0,))):
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "Ship 1")
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 200.0, "T", "Ship 1")
    assert _in_range(created) == [50.0, 100.0]
    # Outside the build: stock again.
    App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "Ship 1")
    assert _in_range(created)[-1] == 100.0


def test_other_conditions_untouched(monkeypatch, created, attacks):
    _species(monkeypatch, "Klingon")
    with attack_range.building(_Ship(phasers=(40.0,))):
        App.ConditionScript_Create("Conditions.ConditionSystemDisabled",
                                   "ConditionSystemDisabled", "S", 7)
    assert created == [("Conditions.ConditionSystemDisabled",
                        ("ConditionSystemDisabled", "S", 7))]


def test_close_keeps_nonfedattack(monkeypatch, created, attacks):
    _species(monkeypatch, "Cardassian")
    ship = _Ship(phasers=(40.0,))
    with attack_range.building(ship):
        attacks.nonfed.CreateAI(ship, "T", Difficulty=0.5)
    assert [b[0] for b in attacks.built] == ["AI.Compound.NonFedAttack"]
    assert _in_range(created) == [50.0]


def test_keep_builds_fedattack_with_scaled_bands(monkeypatch, created, attacks):
    _species(monkeypatch, "Ferengi")
    ship = _Ship(phasers=(120.0, 180.0), pulses=(150.0,))
    assert attack_range.profile_for(ship) == ("keep", pytest.approx(0.9 * 180 / 127.5))
    with attack_range.building(ship):
        # BasicAttack's `__import__("NonFedAttack").CreateAI(...)`.
        attacks.nonfed.CreateAI(ship, "T", Difficulty=0.5, UseCloaking=0)
    assert attacks.built == [("AI.Compound.FedAttack", ship, ("T",),
                              {"Difficulty": 0.5, "UseCloaking": 0})]
    assert _in_range(created) == [pytest.approx(162.0)]


def test_keep_without_beams_is_stock(monkeypatch, capsys, created, attacks):
    monkeypatch.setenv("DAUNTLESS_INSTINCTS_LOG", "1")
    _species(monkeypatch, "Romulan")
    ship = _Ship()
    real_nonfed = attacks.nonfed.CreateAI
    assert attack_range.profile_for(ship) is None
    with attack_range.building(ship):
        assert attacks.nonfed.CreateAI is real_nonfed
        attacks.nonfed.CreateAI(ship, "T")
    assert [b[0] for b in attacks.built] == ["AI.Compound.NonFedAttack"]
    assert _in_range(created) == [100.0]
    lines = [ln for ln in capsys.readouterr().err.splitlines()
             if "Ship 1" in ln]
    assert len(lines) == 1 and "stock" in lines[0]


@pytest.mark.parametrize("case", ["default", "off"])
def test_default_and_off_patch_nothing(monkeypatch, case, created, attacks):
    if case == "default":
        _species(monkeypatch, "Civilian")
    else:
        _species(monkeypatch, "Klingon")
        switch.reset()
    create, builder = App.ConditionScript_Create, App.BuilderAI_Create
    real_nonfed = attacks.nonfed.CreateAI
    ship = _Ship(phasers=(40.0,))
    assert attack_range.profile_for(ship) is None
    with attack_range.building(ship) as prof:
        assert prof is None
        assert App.ConditionScript_Create is create
        assert App.BuilderAI_Create is builder
        assert attacks.nonfed.CreateAI is real_nonfed


def test_patch_restored_after_exception(monkeypatch, created, attacks):
    _species(monkeypatch, "Ferengi")
    create, builder = App.ConditionScript_Create, App.BuilderAI_Create
    real_nonfed = attacks.nonfed.CreateAI
    with pytest.raises(RuntimeError):
        with attack_range.building(_Ship(phasers=(180.0,))):
            assert App.ConditionScript_Create is not create
            assert attacks.nonfed.CreateAI is not real_nonfed
            raise RuntimeError("mid-build")
    assert App.ConditionScript_Create is create
    assert App.BuilderAI_Create is builder
    assert attacks.nonfed.CreateAI is real_nonfed
    App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "S")
    assert _in_range(created) == [100.0]


def test_nested_build_same_ship_scales_once(monkeypatch, created, attacks):
    """CloakAttackWrapper builds BasicAttack inside BasicAttack for the SAME
    ship: a nested scope for that ship changes nothing."""
    _species(monkeypatch, "Klingon")
    ship = _Ship(phasers=(40.0,))
    with attack_range.building(ship):
        with attack_range.building(ship):
            App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "Ship 1")
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 200.0, "T", "Ship 1")
    assert _in_range(created) == [50.0, 100.0]


def test_nested_build_other_ship_uses_its_own_profile(monkeypatch, created, attacks):
    species = {"K": "Klingon", "C": "Civilian"}
    monkeypatch.setattr(attack_range, "species_of",
                        lambda ship: species[ship.GetName()])
    k, c = _Ship("K", phasers=(40.0,)), _Ship("C", phasers=(40.0,))
    with attack_range.building(k):
        with attack_range.building(c):
            App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "C")
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "K")
    assert _in_range(created) == [100.0, 50.0]


def test_lazy_builder_blocks_are_built_inside_the_scope(monkeypatch, created, attacks):
    """BC's attack AIs create their conditions in BuilderAI blocks, which
    our AI walk runs at the tree's first visit, after CreateAI. Every
    BuilderAI made inside the scope (and any its blocks make) is activated
    before the scope ends, so its conditions are scaled."""
    _species(monkeypatch, "Klingon")
    made, activated = [], []

    class _Builder:
        def __init__(self, ship, name, module):
            self.name = name
            made.append(self)

    def activate(node):
        activated.append(node.name)
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "Ship 1")
        if node.name == "outer":
            App.BuilderAI_Create(_Ship(), "inner", "m")

    monkeypatch.setattr(App, "BuilderAI_Create", _Builder)
    monkeypatch.setattr(attack_range, "_activate", activate)
    with attack_range.building(_Ship(phasers=(40.0,))):
        App.BuilderAI_Create(_Ship(), "outer", "m")
        assert activated == []
    assert activated == ["outer", "inner"]
    assert _in_range(created) == [50.0, 50.0]
    assert App.BuilderAI_Create is _Builder


def test_log_line_once_per_ship(monkeypatch, capsys, created, attacks):
    monkeypatch.setenv("DAUNTLESS_INSTINCTS_LOG", "1")
    _species(monkeypatch, "Ferengi")
    ship = _Ship("Marauder 2", phasers=(180.0,))
    with attack_range.building(ship):
        pass
    with attack_range.building(ship):
        pass
    err = [ln for ln in capsys.readouterr().err.splitlines() if "Marauder 2" in ln]
    assert err == ["[instincts] Marauder 2 range keep x%g (longest 180 GU)" % (0.9 * 180 / 127.5)]


def test_keep_gu():
    assert attack_range.keep_gu(("keep", 0.9 * 180 / 127.5)) == pytest.approx(162.0)
    assert attack_range.keep_gu(("close", 0.5)) is None
    assert attack_range.keep_gu(None) is None


def test_another_ships_conditions_inside_the_scope_are_stock(monkeypatch, created, attacks):
    # An AI built for another ship inside this scope, with no scope of its
    # own (a mod or event handler), keeps stock distances.
    _species(monkeypatch, "Klingon")
    with attack_range.building(_Ship("K", phasers=(40.0,))):
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "Other")
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 100.0, "T", "K")
    assert _in_range(created) == [100.0, 50.0]


def test_only_the_profiled_ships_builders_are_built_early(monkeypatch, created, attacks):
    _species(monkeypatch, "Klingon")
    activated = []
    monkeypatch.setattr(attack_range, "_activate", activated.append)
    monkeypatch.setattr(App, "BuilderAI_Create", lambda pShip, *a: ("builder", pShip.GetName()))
    with attack_range.building(_Ship("K", phasers=(40.0,))):
        App.BuilderAI_Create(_Ship("Other"), "AlertLevel Builder", "M")
        App.BuilderAI_Create(_Ship("K"), "AlertLevel Builder", "M")
    assert activated == [("builder", "K")]


def test_nonfedattack_without_createai_is_left_alone(monkeypatch, created, attacks):
    _species(monkeypatch, "Ferengi")
    del attacks.nonfed.CreateAI
    real_create = App.ConditionScript_Create
    with attack_range.building(_Ship("F", phasers=(100.0,))):
        assert not hasattr(attacks.nonfed, "CreateAI")
    assert App.ConditionScript_Create is real_create


def _builder_recorder(monkeypatch, conditions):
    """Fake BuilderAI_Create + activation: activating a builder makes its
    module's ConditionInRange distances (`conditions[module]`) for its
    ship."""
    class _Builder:
        def __init__(self, ship, name, module):
            self.ship, self.module = ship.GetName(), module

    def activate(node):
        for d in conditions[node.module]:
            App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", d, "T",
                                       node.ship)

    monkeypatch.setattr(App, "BuilderAI_Create", _Builder)
    monkeypatch.setattr(attack_range, "_activate", activate)


def test_keep_cloak_attack_runs_in_to_the_keep_distance(monkeypatch, created, attacks):
    """A cloaking keep ship flies CloakAttack while its cloak works: its
    50 GU nearest point becomes keep_gu (0.7 x 80 = 56 GU for a Warbird),
    every CloakAttack distance x keep_gu / 50; FedAttack's keep its reach
    scale (Mark's 2026-12-02 play test: the reach scale pulled the run in
    to 22 GU)."""
    _species(monkeypatch, "Romulan")
    _builder_recorder(monkeypatch, {
        "AI.Compound.CloakAttack": (200.0, 50, 100),
        "AI.Compound.FedAttack": (127.5,)})
    ship = _Ship("W", pulses=(80.0,))
    with attack_range.building(ship):
        App.BuilderAI_Create(ship, "AlertLevel Builder", "AI.Compound.FedAttack")
        App.BuilderAI_Create(ship, "AlertLevel Builder", "AI.Compound.CloakAttack")
    assert _in_range(created) == [pytest.approx(56.0), pytest.approx(224.0),
                                  pytest.approx(56.0), pytest.approx(112.0)]


def test_close_cloak_attack_takes_the_close_scale(monkeypatch, created, attacks):
    _species(monkeypatch, "Klingon")
    _builder_recorder(monkeypatch, {"AI.Compound.CloakAttack": (200.0, 50, 100)})
    ship = _Ship("B", pulses=(100.0,))
    with attack_range.building(ship):
        App.BuilderAI_Create(ship, "AlertLevel Builder", "AI.Compound.CloakAttack")
    assert _in_range(created) == [100.0, 25.0, 50.0]


def test_cloak_scale_ends_with_its_builder(monkeypatch, created, attacks):
    """A builder activated after CloakAttack's (here one its blocks made)
    takes the ship's reach scale again."""
    _species(monkeypatch, "Romulan")
    ship = _Ship("W", pulses=(80.0,))

    class _Builder:
        def __init__(self, ship, name, module):
            self.module = module

    def activate(node):
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 50.0, "T", "W")
        if node.module == "AI.Compound.CloakAttack":
            App.BuilderAI_Create(ship, "inner", "AI.Compound.Parts.EvadeTorps")

    monkeypatch.setattr(App, "BuilderAI_Create", _Builder)
    monkeypatch.setattr(attack_range, "_activate", activate)
    with attack_range.building(ship):
        App.BuilderAI_Create(ship, "AlertLevel Builder", "AI.Compound.CloakAttack")
    reach = 0.7 * 80 / 127.5
    assert _in_range(created) == [pytest.approx(56.0), pytest.approx(50.0 * reach)]


def test_cloak_attack_log_line(monkeypatch, capsys, created, attacks):
    monkeypatch.setenv("DAUNTLESS_INSTINCTS_LOG", "1")
    _species(monkeypatch, "Romulan")
    _builder_recorder(monkeypatch, {"AI.Compound.CloakAttack": (50,)})
    ship = _Ship("Warbird 3", pulses=(80.0,))
    for _ in range(2):
        with attack_range.building(ship):
            App.BuilderAI_Create(ship, "AlertLevel Builder", "AI.Compound.CloakAttack")
    err = [ln for ln in capsys.readouterr().err.splitlines() if "Warbird 3" in ln]
    assert err[1:] == ["[instincts] Warbird 3 cloak attack x1.12 (nearest 56 GU)"]


def test_cloak_scale_never_reaches_another_ships_scope(monkeypatch, created, attacks):
    """Review 2026-12-02: a scope for another ship opened while a keep
    ship's CloakAttack builder activates keeps its own scale."""
    species = {"W": "Romulan", "K": "Klingon"}
    monkeypatch.setattr(attack_range, "species_of",
                        lambda ship: species[ship.GetName()])
    w, k = _Ship("W", pulses=(80.0,)), _Ship("K", pulses=(100.0,))

    class _Builder:
        def __init__(self, ship, name, module):
            self.module = module

    def activate(node):
        App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 50.0, "T", "W")
        with attack_range.building(k):
            App.ConditionScript_Create(_IN_RANGE, "ConditionInRange", 50.0, "T", "K")

    monkeypatch.setattr(App, "BuilderAI_Create", _Builder)
    monkeypatch.setattr(attack_range, "_activate", activate)
    with attack_range.building(w):
        App.BuilderAI_Create(w, "AlertLevel Builder", "AI.Compound.CloakAttack")
    assert _in_range(created) == [pytest.approx(56.0), 25.0]


def test_activate_builds_a_real_builders_blocks(monkeypatch):
    """`_activate` runs the real BuilderAI activation, not a stand-in: the
    other tests replace it, which hid a call to a deleted ai_driver helper
    (every Klingon/Romulan/Cardassian/Ferengi Quick Battle build raised)."""
    from engine.appc.ai import BuilderAI, PlainAI
    from engine.appc.ships import ShipClass
    made = []

    def create(ship):
        made.append(ship.GetName())
        return PlainAI(ship, "Leaf")
    mod = types.ModuleType("_instincts_activate_probe")
    mod.BuilderCreate1 = create
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    ship = ShipClass()
    ship.SetName("Probe")
    builder = BuilderAI(ship, "Root", mod.__name__)
    builder.AddAIBlock("A", "BuilderCreate1")
    attack_range._activate(builder)
    assert made == ["Probe"]
