"""The perception verdicts are C (C runtime phase 2 T19b part B slice S5;
native/src/host/perception_native.h): perceived_by, _identity_verdict,
target_verdict, _surface_gu, measure_surface_gu_to, contacts_for.

Two kinds of test:

  * THE DIFFERENTIAL: each scene is built on fresh real objects and asked
    through the C; every record (ship, surface distance bit for bit, the
    four flags and their types), every verdict, every distance and the
    sensor queries it made must equal the frozen Python's (the deleted
    reference arm, asking the same native sensor kernel; recorded in
    tests/fixtures/sensor_vectors.json.gz, hygiene slice 2.10).
  * PINS on the C alone: what the move could have lost (the C functions
    called directly, the by-name callouts read at each call, the thread
    check, the refusal of what has no record, no row held across Python).
"""
from tests.helpers import main_thread
import threading

import pytest

import App
import _dauntless_host as _h
from engine.appc import (contact_index, native_combat as nc, perception,
                         sensor_contacts as sc, sensor_detection as sd, sensor_media,
                         set_index, ship_death, subsystems)
from engine.appc.planet import Planet_Create
from engine.appc.sets import SetClass
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import CloakingSubsystem, SensorSubsystem
from engine.core import ids
from engine.rocks import far_tier
from tests.helpers import beam_vectors as bv
from tests.helpers import row_growth
from tests.helpers import sub_members as _sm
from tests.helpers.native_push import setattr_pushed
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.helpers.sensor_scene import set_local_density

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_perception_native.py::test_the_direct_entries_answer_as_recorded":
        "test_perception_native.py::"
        "test_the_direct_entries_answer_as_the_python",
})

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

_C_ENTRIES = ("perceived_by", "_identity_verdict", "target_verdict", "_surface_gu",
              "measure_surface_gu_to", "contacts_for")
#: The Python helpers and the imports only the Python bodies needed.
_GONE = ("_sensors_of", "_knows", "_get_xyz", "implements", "contact_index",
         "sensor_contacts", "sensor_media", "sets", "ship_death")


# ── The scenes' world ───────────────────────────────────────────────────────

class _World:
    """The scene: a set, the player with sensors, named contacts."""

    def __init__(self, base_range=2000.0, with_sensors=True):
        contact_index.reset()
        self.set = SetClass()
        self.player = ShipClass_Create("Galaxy")
        self.player.SetName("player")
        self.player.SetTranslateXYZ(1.0, 2.0, 3.0)
        self.sensors = None
        if with_sensors:
            self.sensors = SensorSubsystem("Sensors")
            _sm.put(self.sensors, _max_condition=100.0)
            _sm.put(self.sensors, _condition=100.0)
            self.sensors.SetBaseSensorRange(base_range)
            self.player.SetSensorSubsystem(self.sensors)
        else:
            self.player.SetSensorSubsystem(None)
        self.set.AddObjectToSet(self.player, "player")
        self.by_name = {"player": self.player}

    def ship(self, name, pos, radius=0.0, known=False, cloaked=False, in_set=True):
        s = ShipClass_Create("Galaxy")
        s.SetName(name)
        s.SetTranslateXYZ(*pos)
        if radius:
            s.SetRadius(radius)
        if cloaked:
            s.SetCloakingSubsystem(CloakingSubsystem("Cloaking Device"))
            s.GetCloakingSubsystem().InstantCloak()
        if in_set:
            self.set.AddObjectToSet(s, name)
        if known:
            self.sensors.AddKnownObject(s)
        self.by_name[name] = s
        return s

    def planet(self, name, pos, radius=90.0, known=False):
        p = Planet_Create(radius, "planet.nif")
        p.SetName(name)
        p.SetTranslateXYZ(*pos)
        self.set.AddObjectToSet(p, name)
        if known:
            self.sensors.AddKnownObject(p)
        self.by_name[name] = p
        return p

    def name(self, obj):
        for n, o in self.by_name.items():
            if o is obj:
                return n
        return repr(obj)


def _flag(v):
    return (type(v).__name__, v)


def _records(w, got):
    assert type(got) is tuple
    return [(type(c).__name__, w.name(c.ship), c.surface_gu.hex(), _flag(c.perceivable),
             _flag(c.targetable), _flag(c.subsystems_targetable), _flag(c.identified))
            for c in got]


def _verdict(v):
    assert type(v) is tuple and len(v) == 2
    return (_flag(v[0]), _flag(v[1]))


def _everything(w):
    """Every entry asked about every object of the scene."""
    P = perception
    out = [("perceived_by", _records(w, P.perceived_by(w.player))),
           ("contacts_for", [w.name(s) for s in P.contacts_for(w.player)])]
    for name, obj in w.by_name.items():
        if obj is w.player:
            continue
        out.append(("verdict", name, _verdict(P.target_verdict(w.player, obj))))
        out.append(("measure", name, P.measure_surface_gu_to(obj, w.player).hex(),
                    P.measure_surface_gu_to(w.player, obj).hex()))
    return out


def _run(scene, **world):
    """The scene through the C: its answers, and the sensor queries it
    made."""
    w = _World(**world)
    ask = scene(w)
    nc.push_globals()
    queries, counts = _h.sensor_query_counts(), _h.sensor_counts()
    answers = ask(w) if ask is not None else _everything(w)
    q, c = _h.sensor_query_counts(), _h.sensor_counts()
    return (answers, {k: q[k] - queries[k] for k in q}, {k: c[k] - counts[k] for k in c})


def _held(scene, **world):
    """The scene through the C, its answers and query counts held to this
    test's case of tests/fixtures/sensor_vectors.json.gz (the frozen
    Python's). Returns the C's answers."""
    c = _run(scene, **world)
    bv.answers("sensor", bv.case_name(), c)
    return c[0]


def _perceived(answers):
    return {r[1]: r for r in dict((a[0], a[1:]) for a in answers
                                  if a[0] == "perceived_by")["perceived_by"][0]}


# ── THE DIFFERENTIAL ────────────────────────────────────────────────────────

def test_range_distance_and_the_known_set():
    def scene(w):
        w.ship("near", (11.0, 2.0, 3.0), known=True)
        w.ship("big", (1.0, 52.0, 3.0), radius=7.5)
        w.ship("around", (2.0, 3.0, 4.0), radius=40.0)        # the player is inside
        w.ship("far", (1.0, 2.0, 5003.0))                     # out of range
        w.ship("odd", (0.1, 0.7, 1234.5678), radius=0.3, known=True)
        w.ship("elsewhere", (5.0, 5.0, 5.0), in_set=False)
    got = _perceived(_held(scene))
    assert list(got) == ["near", "big", "around", "far", "odd"]
    assert got["near"][2:] == (10.0.hex(), ("bool", True), ("bool", True),
                               ("bool", True), ("bool", True))
    assert got["around"][2] == 0.0.hex()
    assert got["far"][3] == ("bool", False) and got["far"][4] == ("bool", False)
    assert got["big"][6] == ("bool", False) and got["big"][5] == ("bool", False)


def test_dead_sensors_perceive_nothing():
    def scene(w):
        w.ship("near", (11.0, 2.0, 3.0), known=True)
        w.sensors.SetCondition(10.0)
    got = _perceived(_held(scene))
    assert got["near"][3] == ("bool", False) and got["near"][6] == ("bool", True)


def test_a_player_without_sensors():
    def scene(w):
        w.ship("near", (11.0, 2.0, 3.0))
        w.ship("far", (1.0, 2.0, 5003.0))
    got = _perceived(_held(scene, with_sensors=False))
    assert got["near"][6] == ("bool", False)


def test_cloaked_contacts():
    def scene(w):
        w.ship("close", (11.0, 2.0, 3.0), known=True, cloaked=True)
        w.ship("distant", (1901.0, 2.0, 3.0), known=True, cloaked=True)
        w.ship("stranger", (21.0, 2.0, 3.0), cloaked=True)
    got = _perceived(_held(scene))
    assert got["close"][5] == ("bool", False)                 # a fuzzy return


def test_a_medium_a_dense_core_and_a_glimpse(monkeypatch):
    monkeypatch.setattr(far_tier, "field_strength_at",
                        lambda obj: 1.0 if obj.GetName() == "rocks" else 0.0)

    def scene(w):
        haze = w.ship("haze", (11.0, 2.0, 3.0), known=True)
        core = w.ship("core", (21.0, 2.0, 3.0), known=True)
        glimpse = w.ship("glimpse", (31.0, 2.0, 3.0), known=True)
        w.ship("rocks", (41.0, 2.0, 3.0), known=True)
        w.ship("clear", (51.0, 2.0, 3.0), known=True)
        stranger = w.ship("stranger", (61.0, 2.0, 3.0))
        set_local_density(haze, 0.2)
        set_local_density(core, 0.95)
        set_local_density(glimpse, 0.2)
        set_local_density(stranger, 0.2)
        _h.sensor_contacts_test_set_scanned(glimpse, App.g_kUtopiaModule.GetGameTime())
    got = _perceived(_held(scene))
    assert got["haze"][6] == ("bool", False) and got["haze"][3] == ("bool", True)
    assert got["core"][3] == ("bool", False)
    assert got["glimpse"][6] == ("bool", True) and got["glimpse"][5] == ("bool", False)
    assert got["rocks"][6] == ("bool", False)
    assert got["clear"][5] == ("bool", True)


@pytest.mark.parametrize("pushed", [False, True])
def test_the_contest_switch_off(monkeypatch, pushed):
    """The attribute alone steers perceived_by's own reads (the sample, the
    `apply_concealment` it hands on); pushed, the kernel's too."""
    if pushed:
        setattr_pushed(monkeypatch, sd, "ENHANCED_SENSOR_CONTEST", False)
    else:
        monkeypatch.setattr(sd, "ENHANCED_SENSOR_CONTEST", False)

    def scene(w):
        core = w.ship("core", (21.0, 2.0, 3.0))
        known = w.ship("known", (31.0, 2.0, 3.0), known=True)
        w.ship("cloaked", (41.0, 2.0, 3.0), cloaked=True)
        set_local_density(core, 0.95)
        set_local_density(known, 0.95)
    got = _perceived(_held(scene))
    assert got["core"][3] == ("bool", True)                   # no nebula gate


def test_the_dying_the_dead_the_wreck_and_the_untargetable():
    def scene(w):
        w.ship("dying", (11.0, 2.0, 3.0), known=True).SetDying(1)
        w.ship("dead", (21.0, 2.0, 3.0), known=True).SetDead()
        ship_death.begin(w.ship("wreck", (31.0, 2.0, 3.0), known=True))
        w.ship("inert", (41.0, 2.0, 3.0), known=True).SetTargetable(0)
        w.ship("fine", (51.0, 2.0, 3.0), known=True)
    answers = _held(scene)
    got = _perceived(answers)
    assert got["dying"][4] == ("bool", False) and got["dying"][3] == ("bool", True)
    assert got["wreck"][4] == ("bool", True)
    assert got["inert"][4] == ("bool", False)
    assert dict((a[0], a[1:]) for a in answers)["contacts_for"] == (["wreck", "fine"],)


def test_a_planet_in_the_set():
    def scene(w):
        w.planet("haven", (1.0, 502.0, 3.0), known=True)
        w.planet("moon", (1.0, 2.0, 903.0), radius=20.0)
        w.ship("near", (11.0, 2.0, 3.0), known=True)
    answers = _held(scene)
    assert list(_perceived(answers)) == ["near"]              # ships only
    assert ("measure", "haven", 410.0.hex(), 500.0.hex()) in [
        a[:2] + (a[2], a[3]) for a in answers if a[0] == "measure"]


def test_no_observer_and_an_observer_in_no_set():
    def scene(w):
        w.ship("near", (11.0, 2.0, 3.0), known=True)
        loose = ShipClass_Create("Galaxy")
        haven = w.planet("haven", (1.0, 502.0, 3.0))

        def ask(w):
            P = perception
            return [P.perceived_by(None), P.contacts_for(None), P.perceived_by(loose),
                    _records(w, P.perceived_by(haven)),   # an observer with no sensors
                    _verdict(P.target_verdict(None, w.by_name["near"])),
                    _verdict(P.target_verdict(haven, w.by_name["near"])),
                    _verdict(P.target_verdict(loose, w.by_name["near"])),
                    # None measures as the origin, radius 0.
                    P.measure_surface_gu_to(None, w.player).hex(),
                    P.measure_surface_gu_to(w.by_name["near"], None).hex(),
                    P.measure_surface_gu_to(haven, None).hex(),
                    P.measure_surface_gu_to(None, None).hex()]
        return ask
    got = _held(scene)
    assert got[:3] == [(), (), ()]
    assert got[4] == (("bool", False), ("bool", False))
    assert got[7] == (14.0 ** 0.5).hex() and got[10] == 0.0.hex()


def test_the_direct_entries_answer_as_recorded():
    def scene(w):
        near = w.ship("near", (11.0, 2.0, 3.0), radius=2.5, known=True)
        cloaked = w.ship("cloaked", (21.0, 2.0, 3.0), known=True, cloaked=True)
        stranger = w.ship("stranger", (31.0, 2.0, 3.0))
        haven = w.planet("haven", (1.0, 502.0, 3.0), known=True)

        def ask(w):
            P = perception
            out = []
            for ship in (near, cloaked, stranger, haven):
                for known in (True, False, 1, 0, "yes", ""):
                    for conceal in (None, 0.0, 0.2):
                        out.append(_verdict(
                            P._identity_verdict(ship, w.sensors, known, conceal)))
                out.append(_verdict(P._identity_verdict(ship, None, True, None)))
                for d in (0.0, 4.0, 6.25, 1e6, 3, 2.0000000000000004):
                    out.append(_flag(P._surface_gu(d, ship)))
            out.append(_flag(P._surface_gu(9.0, object())))   # no GetRadius: 0.0
            return out
        return ask
    _held(scene)


# ── PINS ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", _C_ENTRIES)
def test_the_entry_is_a_c_function(name):
    assert type(getattr(perception, name)) is type(_h.contacts_refresh)


@pytest.mark.parametrize("name", _GONE)
def test_the_python_bodies_and_their_imports_are_gone(name):
    assert not hasattr(perception, name)


def _scene(w):
    w.ship("near", (11.0, 2.0, 3.0), radius=2.5, known=True)
    w.ship("cloaked", (21.0, 2.0, 3.0), known=True, cloaked=True)
    w.ship("stranger", (31.0, 2.0, 3.0))
    w.ship("dying", (41.0, 2.0, 3.0), known=True).SetDying(1)
    ship_death.begin(w.ship("wreck", (51.0, 2.0, 3.0), known=True))
    w.planet("haven", (1.0, 502.0, 3.0), known=True)


def _boom(*_a, **_k):
    raise AssertionError("native code asked a Python name")


def test_the_c_calls_c_and_never_a_patched_name(monkeypatch):
    """Option A: the sensor queries, the known set, the display answer, the
    death state, the positions, the radius and the App methods are C
    functions called directly."""
    w = _World()
    _scene(w)
    plain = _everything(w)
    w = _World()
    _scene(w)
    for name in ("can_detect", "concealment_at", "effective_sensor_range"):
        monkeypatch.setattr(sd, name, _boom)
    for name in ("shows_identity", "_sensors_of", "player_knows"):
        monkeypatch.setattr(sc, name, _boom)
    monkeypatch.setattr(ship_death, "_out_of_action", _boom)
    monkeypatch.setattr(ship_death, "is_targetable_wreck", _boom)
    monkeypatch.setattr(contact_index, "ship_positions_in", _boom)
    monkeypatch.setattr(set_index, "ship_positions_in", _boom)
    monkeypatch.setattr(subsystems, "_get_xyz", _boom)
    monkeypatch.setattr(ids, "implements", _boom)
    monkeypatch.setattr(SensorSubsystem, "IsObjectKnown", _boom)
    for name in ("GetSensorSubsystem", "GetContainingSet", "IsTargetable", "GetRadius",
                 "GetTranslate", "GetWorldLocation", "IsDying", "IsDead"):
        monkeypatch.setattr(ShipClass, name, _boom)
    assert _everything(w) == plain


def test_the_subsystem_medium_rule_is_read_by_name_at_each_call(monkeypatch):
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), known=True)
    assert perception.perceived_by(w.player)[0].subsystems_targetable is True
    asked = []

    def hidden(obj, *, concealment=None):
        asked.append((obj, concealment))
        return True
    monkeypatch.setattr(sensor_media, "subsystems_hidden", hidden)   # after a first call
    assert perception.perceived_by(w.player)[0].subsystems_targetable is False
    assert perception.target_verdict(w.player, near) == (True, False)
    assert asked == [(near, 0.0), (near, 0.0)]


def test_the_record_class_is_read_by_name_at_each_call(monkeypatch):
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), known=True)
    assert type(perception.perceived_by(w.player)[0]) is perception.Contact
    built = []

    def record(**fields):
        built.append(fields)
        return ("record", fields["ship"])
    monkeypatch.setattr(perception, "Contact", record)
    assert perception.perceived_by(w.player) == (("record", near),)
    assert built == [dict(ship=near, surface_gu=10.0, perceivable=True, targetable=True,
                          subsystems_targetable=True, identified=True)]
    assert list(built[0]) == ["ship", "surface_gu", "perceivable", "targetable",
                              "subsystems_targetable", "identified"]


def test_concealment_is_sampled_once_per_contact():
    """One density sample per contact that has a reader (the nebula gate, or
    a known contact's display answer); the same sample is handed to
    can_detect and to the medium rule."""
    w = _World()
    w.ship("known", (11.0, 2.0, 3.0), known=True)
    w.ship("stranger", (21.0, 2.0, 3.0))
    before = _h.sensor_query_counts()
    perception.perceived_by(w.player)
    after = _h.sensor_query_counts()
    assert after["concealment_at"] - before["concealment_at"] == 2
    assert after["can_detect"] - before["can_detect"] == 2


def test_with_the_contest_off_a_known_contact_is_still_sampled_once(monkeypatch):
    """The switch off, only a KNOWN contact's display answer reads the
    sample (the nebula gate is off): one sample for the known contact in
    clear space, handed to both its display answer and its medium rule
    (sampled per reader, it would be two), none for the stranger."""
    monkeypatch.setattr(sd, "ENHANCED_SENSOR_CONTEST", False)
    w = _World()
    w.ship("known", (11.0, 2.0, 3.0), known=True)
    w.ship("stranger", (21.0, 2.0, 3.0))
    before = _h.sensor_query_counts()
    got = perception.perceived_by(w.player)
    after = _h.sensor_query_counts()
    assert [c.identified for c in got] == [True, False]
    assert after["concealment_at"] - before["concealment_at"] == 1


def _off_main(monkeypatch):
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)


def _thread_calls(w, near):
    return {
        "perceived_by": lambda: perception.perceived_by(w.player),
        "contacts_for": lambda: perception.contacts_for(w.player),
        "target_verdict": lambda: perception.target_verdict(w.player, near),
        "measure_surface_gu_to": lambda: perception.measure_surface_gu_to(near, w.player),
        # With no observer nothing below the entry would refuse: these three
        # are refused by the entry's own check alone.
        "perceived_by(None)": lambda: perception.perceived_by(None),
        "contacts_for(None)": lambda: perception.contacts_for(None),
        "target_verdict(None)": lambda: perception.target_verdict(None, near),
    }


@pytest.mark.parametrize("which", sorted(_thread_calls(None, None)))
def test_an_entry_refuses_off_the_main_thread_first(which, monkeypatch):
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), known=True)
    asked = []
    hidden = sensor_media.subsystems_hidden
    monkeypatch.setattr(sensor_media, "subsystems_hidden",
                        lambda *a, **k: asked.append(a) or hidden(*a, **k))
    call = _thread_calls(w, near)[which]
    counts, queries = _h.sensor_counts(), _h.sensor_query_counts()
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="off the main thread"):
        call()
    main_thread.set_ident(None)
    assert asked == []
    assert _h.sensor_counts() == counts and _h.sensor_query_counts() == queries
    call()                                   # the twin: on the main thread it works
    if "None" not in which and which != "measure_surface_gu_to":
        assert asked != [] and _h.sensor_query_counts() != queries


class _Double:
    """What has no native record: every method the Python asked, answering."""

    def GetContainingSet(self):
        return SetClass()

    def GetSensorSubsystem(self):
        return None

    def GetTranslate(self):
        return App.TGPoint3(0.0, 0.0, 0.0)

    def GetRadius(self):
        return 1.0


def test_what_has_no_native_record_is_refused():
    """Ruling CPA-49 NB-2: an observer (or a measured object) that is no
    ObjectClass is refused by name, never asked by attribute."""
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), known=True)
    for call in (lambda: perception.perceived_by(_Double()),
                 lambda: perception.contacts_for(_Double()),
                 lambda: perception.target_verdict(_Double(), near),
                 lambda: perception.measure_surface_gu_to(near, _Double()),
                 lambda: perception.measure_surface_gu_to(_Double(), w.player)):
        with pytest.raises(RuntimeError, match=r"no native record \(_Double\)"):
            call()


def test_the_entries_take_their_python_signatures():
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), radius=2.5, known=True)
    assert len(perception.perceived_by(observer=w.player)) == 1
    assert perception.contacts_for(observer=w.player) == (near,)
    assert perception.target_verdict(target=near, observer=w.player) == (True, True)
    assert perception.measure_surface_gu_to(observer=w.player, ship=near) == 7.5
    assert perception._surface_gu(ship=near, dist_sq=100.0) == 7.5
    assert perception._identity_verdict(near, w.sensors, conceal=None,
                                        known=True) == (True, True)
    with pytest.raises(TypeError):
        perception.perceived_by()
    with pytest.raises(TypeError):
        perception.perceived_by(w.player, near)
    with pytest.raises(TypeError):
        perception.target_verdict(w.player)
    with pytest.raises(TypeError):
        perception.measure_surface_gu_to(near, w.player, None)


def test_an_error_of_a_callout_leaves(monkeypatch):
    """perceived_by had no `try`: the medium rule's error, the record
    class's and a KeyboardInterrupt all propagate."""
    w = _World()
    near = w.ship("near", (11.0, 2.0, 3.0), known=True)

    def raising(exc):
        def f(*_a, **_k):
            raise exc
        return f
    for exc in (ValueError("medium"), KeyboardInterrupt()):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sensor_media, "subsystems_hidden", raising(exc))
            with pytest.raises(type(exc)):
                perception.perceived_by(w.player)
            with pytest.raises(type(exc)):
                perception.target_verdict(w.player, near)
    monkeypatch.setattr(perception, "Contact", raising(ValueError("record")))
    with pytest.raises(ValueError, match="record"):
        perception.perceived_by(w.player)


def test_a_callout_that_moves_every_row_mid_walk_is_safe(monkeypatch):
    """The medium rule, asked for the first contact, makes ships until the
    player's mirror row has MOVED (tests/helpers/row_growth.py): the walk
    holds no row across it, so every contact is still answered from the live
    rows -- and the walk is over the ships the set held when it began."""
    def answers(grow):
        w = _World()
        for k in range(4):
            w.ship("s%d" % k, (11.0 + 10.0 * k, 2.0, 3.0), radius=1.0 + k, known=True)
        moved, keep = [], []
        hidden = sensor_media.subsystems_hidden
        handle = _h.handle_of(w.player)
        if grow:
            # The object table's free slots are filled by a plain object,
            # never by the callout's ships (each brings its subsystem rows).
            row_growth.prepare(handle, DamageableObject, keep)

        def growing(obj, *, concealment=None):
            if grow and not moved:
                def make():
                    s = ShipClass_Create("BirdOfPrey")
                    s.SetTranslateXYZ(5.0, 5.0, 5.0)
                    w.set.AddObjectToSet(s, "late%d" % len(keep))
                    return s
                moved.append(row_growth.grow_until_moved(handle, make, keep))
            return hidden(obj, concealment=concealment)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sensor_media, "subsystems_hidden", growing)
            got = perception.perceived_by(w.player)
        assert moved == ([True] if grow else [])
        return _records(w, got)
    assert answers(True) == answers(False)
    assert len(answers(True)) == 4
