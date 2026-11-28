"""The contact manager's sweep is C (C runtime phase 2 T19b part B slice S4;
native/src/host/sensor_contacts_native.h): tick, the due commits, the sweep,
the continuity clock, the lost track and the Science label sync.

Two kinds of test:

  * THE DIFFERENTIAL: each scene runs twice on fresh real objects, once
    through the frozen Python manager (tests/helpers/oracle_sensor_contacts.py,
    bound under the engine module's names) and once through the C, and what
    each DID must be equal step for step: every event posted (type, source,
    destination, flag) in order, every contact-list dirty mark, the
    lost-track callout, every swallowed error's context, every ask for
    Science's submenu, every Scan button rename, and after each tick the
    manager's whole state, the known set and the placeholder labels.
    Both arms ask the same native sensor kernel.
  * PINS on the C alone: what the move could have lost (the thread check, the
    by-name callouts read at each call, the C functions called directly).
"""
from tests.helpers import main_thread
import threading
import types

import pytest

import App
import _dauntless_host as _h
from engine.appc import (contact_refresh, native_combat as nc, sensor_contacts as sc,
                         sensor_detection as sd, sensor_dials, sensor_identification as si,
                         sensor_media, sensor_occlusion as occ, target_menu,
                         unknown_labels)
from engine.appc.planet import Planet_Create
from engine.appc.sets import SetClass
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from engine.core import game as game_mod
from engine.core.game import Game, _set_current_game
from engine.rocks import far_tier
from tests.helpers import beam_vectors as bv
from tests.helpers import event_posts, oracle_sensor_contacts as oracle, row_growth
from tests.helpers import sub_members as _sm
from tests.helpers import swallow_observer
from tests.helpers.rocks import make_major_rock, occlusion_enabled  # noqa: F401
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.helpers.sensor_scene import set_local_density

pytestmark = pytest.mark.usefixtures("occlusion_enabled", "no_sensor_refusals")

_C_ENTRIES = ("tick", "_sweep", "_lose_track", "_scan_blocked", "is_concealed")
_GONE = ("_commit_due", "_continuity", "_contacts", "_post", "_in_near_band",
         "_unknown_by_medium", "_has_signature", "_sync_science_label", "_listed",
         "_get", "_put", "_drop")
#: The Python sweep's private door into the C state (slice S3's, deleted
#: with the last of the Python sweep).
_PRIVATE_BINDINGS = ("sensor_contacts_get", "sensor_contacts_put", "sensor_contacts_drop",
                     "sensor_contacts_pending_items", "sensor_contacts_sweep_due",
                     "sensor_contacts_sweep_due_put")


#: The known set's C reader, held from before any test patches the class.
_IS_KNOWN = SensorSubsystem.IsObjectKnown


@pytest.fixture(autouse=True)
def _no_game_left():
    yield
    _set_current_game(None)


# ── The scenes' world ───────────────────────────────────────────────────────

class _Menu:
    """Science's Scan Object submenu: buttons by label."""

    def __init__(self, trace):
        self.labels = set()
        self._trace = trace

    def GetButtonW(self, label):
        return object() if label in self.labels else None

    def RenameButton(self, old, new):
        self._trace.append(("rename", old, new))
        self.labels.discard(old)
        self.labels.add(new)


class _World:
    """One arm's scene: a set, the player with sensors, and the record of
    everything the manager does."""

    def __init__(self, mp, arm, base_range=2000.0, with_sensors=True):
        self.mp = mp
        self.arm = arm
        self.trace = []
        self.names = {}
        self.contacts = []
        self.on_post = None
        self._state = oracle.state if arm == "py" else _h.sensor_contacts_state
        self.set = SetClass()
        self.player = ShipClass_Create("Galaxy")
        self.names[id(self.player)] = "player"
        self.sensors = None
        if with_sensors:
            self.sensors = self._sensors(self.player, base_range)
        else:
            self.player.SetSensorSubsystem(None)
        self.set.AddObjectToSet(self.player, "player")
        game = Game()
        game.SetPlayer(self.player)
        _set_current_game(game)
        self.menu = _Menu(self.trace)
        self.listed = []
        self.target_menu = types.SimpleNamespace(contact_for=self._contact_for)
        mp.setattr(target_menu, "STTargetMenu_GetTargetMenu", lambda: self.target_menu)
        event_posts.observe(mp, self._post)
        mp.setattr(contact_refresh, "mark_dirty",
                   lambda why: self.trace.append(("dirty", why)))
        swallow_observer.observe(
            mp, lambda context, exc: self.trace.append(
                ("swallow", context, type(exc).__name__)))
        for module in (sc, oracle):
            mp.setattr(module, "_helm_exited_set",
                       lambda obj: self.trace.append(("helm", self.name(obj))))
            mp.setattr(module, "_scan_menu", self._scan_menu)

    def _sensors(self, ship, base_range):
        sensors = SensorSubsystem("Sensors")
        _sm.put(sensors, _max_condition=100.0)
        _sm.put(sensors, _condition=100.0)
        sensors.SetBaseSensorRange(base_range)
        ship.SetSensorSubsystem(sensors)
        self.names[id(sensors)] = "sensors of " + self.name(ship)
        return sensors

    def _scan_menu(self):
        """Science's submenu, and a record that it was asked for (the sync
        asks only when a contact's display answer changed)."""
        self.trace.append(("scan_menu",))
        return self.menu

    def _contact_for(self, obj):
        """The target list's row of `obj`: a targetable one for what the
        scene listed, none for the rest."""
        if any(o is obj for o in self.listed):
            return types.SimpleNamespace(targetable=True)
        return None

    def name(self, obj):
        if obj is None:
            return None
        return self.names.get(id(obj), type(obj).__name__)

    def ship(self, name, x, y=0.0, kind="BirdOfPrey"):
        ship = ShipClass_Create(kind)
        ship.SetTranslateXYZ(float(x), float(y), 0.0)
        self.set.AddObjectToSet(ship, name)
        self.names[id(ship)] = name
        self.contacts.append(ship)
        return ship

    def planet(self, name, x):
        p = Planet_Create(90.0, "data/models/environment/planet.nif")
        p.SetTranslateXYZ(float(x), 0.0, 0.0)
        self.set.AddObjectToSet(p, name)
        self.names[id(p)] = name
        self.contacts.append(p)
        return p

    def rock(self, name, at):
        rock = make_major_rock(self.set, name, at=at, radius_gu=3.0)
        self.names[id(rock)] = name
        return rock

    def field(self, target, strength):
        box = {"v": float(strength)}
        self.mp.setattr(far_tier, "field_strength_at",
                        lambda obj: box["v"] if obj is target else 0.0)
        return box

    def _post(self, evt, _orig):
        flag = evt.GetBool() if type(evt).__name__ == "TGBoolEvent" else None
        self.trace.append(("post", evt.GetEventType(), self.name(evt.GetSource()),
                           self.name(evt.GetDestination()), flag))
        if self.on_post is not None:
            self.on_post(evt)
        return _orig(evt)

    def snap(self, sensors=None):
        sensors = self.sensors if sensors is None else sensors
        st = self._state()
        n = self.name
        self.trace.append(("state", {
            "pending": [(n(o), due, scan) for o, due, scan in st["pending"]],
            "near": sorted(n(o) for o in st["near"]),
            "far": sorted(n(o) for o in st["far"]),
            "scanned_at": sorted((n(o), t) for o, t in st["scanned_at"].items()),
            "shown_real": sorted((n(o), v) for o, v in st["shown_real"].items()),
            "concealed_since": sorted((n(o), t)
                                      for o, t in st["concealed_since"].items()),
            "next_sweep": st["next_sweep"],
            "player_recorded": st["player_recorded"],
            "player": n(st["player"]),
            "known": sorted(n(o) for o in self.contacts
                            if sensors is not None and _IS_KNOWN(sensors, o)),
            "labels": sorted((n(o), unknown_labels.current(o)) for o in self.contacts
                             if unknown_labels.current(o) is not None),
        }))

    def tick(self, *times, player=None):
        for t in times:
            self.trace.append(("tick", t))
            sc.tick(self.player if player is None else player, t)
            self.snap()


def _fresh():
    sc.reset()
    oracle.reset()
    unknown_labels.reset()
    sd.reset_concealment_state()
    occ.reset()
    _set_current_game(None)
    App.g_kTimerManager._time = 0.0


def _arm(arm, scene, **world):
    with pytest.MonkeyPatch.context() as mp:
        _fresh()
        if arm == "py":
            oracle.stand_in(mp)
        w = _World(mp, arm, **world)
        scene(w)
        trace = w.trace
    _fresh()
    return trace


def _both(scene, **world):
    """The scene through the C, its trace held step for step to this
    test's case of tests/fixtures/sensor_vectors.json.gz (the frozen Python
    manager's trace, recorded while the two agreed: the Python runs first,
    at record time only). Returns the C's trace."""
    ref = _arm("py", scene, **world) if bv.recording("sensor") else None
    got = _arm("c", scene, **world)
    if ref is not None:
        for step, (g, r) in enumerate(zip(got, ref)):
            assert g == r, "step %d: the C did %r, the Python %r" % (step, g, r)
        assert len(got) == len(ref)
    bv.answers("sensor", bv.case_name(), _named(got),
               None if ref is None else _named(ref))
    return got


def _named(trace):
    """`trace` as it is recorded: a post's event type by its App name."""
    return [(t[0], bv.event_name(t[1])) + tuple(t[2:]) if t[0] == "post" else t
            for t in trace]


def _posts(trace, source=None):
    """The band posts (FAR / NEAR), of one source or of all."""
    return [(t[1], t[2], t[4]) for t in trace
            if t[0] == "post" and t[1] in (FAR, NEAR)
            and (source is None or t[2] == source)]


def _kinds(trace, kind):
    return [t[1:] for t in trace if t[0] == kind]


def _last_state(trace):
    return [t[1] for t in trace if t[0] == "state"][-1]


FAR = App.ET_SENSORS_SHIP_FAR_PROXIMITY
NEAR = App.ET_SENSORS_SHIP_NEAR_PROXIMITY
IDENTIFIED = App.ET_SENSORS_SHIP_IDENTIFIED


# ── The differential ────────────────────────────────────────────────────────

def test_bands_posts_and_the_passive_dwell():
    def scene(w):
        a = w.ship("a", 1500.0)              # far band only
        b = w.ship("b", 500.0)               # near
        c = w.ship("c", 3000.0)              # out of range
        w.tick(0.0)
        a.SetTranslateXYZ(500.0, 0.0, 0.0)   # a comes near
        c.SetTranslateXYZ(1500.0, 0.0, 0.0)  # c comes into range
        w.tick(0.5, 1.0)                     # 0.5: no sweep
        b.SetTranslateXYZ(5000.0, 0.0, 0.0)  # b leaves both bands at once
        w.tick(2.0, 3.0, 4.0, 5.0, 6.0)

    trace = _both(scene)
    assert _posts(trace, "b") == [(FAR, "b", 1), (NEAR, "b", 1),
                                  (NEAR, "b", 0), (FAR, "b", 0)]
    assert _posts(trace, "a") == [(FAR, "a", 1), (NEAR, "a", 1)]
    assert _posts(trace, "c") == [(FAR, "c", 1)]
    # a was armed by the sweep at 1.0 and commits at 5.0; b fell due at 4.0
    # out of the near band and is not identified.
    identified = [t for t in trace if t[0] == "post" and t[1] == IDENTIFIED]
    assert [t[3] for t in identified] == ["a"]
    assert _last_state(trace)["known"] == ["a"]
    assert _kinds(trace, "dirty").count(("sweep",)) == 7


def test_every_band_post_goes_to_the_sensors_with_the_contact_as_source():
    def scene(w):
        w.ship("a", 500.0)
        w.tick(0.0)

    trace = _both(scene)
    assert [t for t in trace if t[0] == "post" and t[1] in (FAR, NEAR)] == [
        ("post", FAR, "a", "sensors of player", 1),
        ("post", NEAR, "a", "sensors of player", 1)]


def test_dead_sensors_leave_every_band_and_arm_nothing():
    def scene(w):
        w.ship("a", 500.0)
        w.ship("b", 1500.0)
        w.tick(0.0)
        _sm.put(w.sensors, _condition=0.0)
        w.tick(1.0, 2.0, 4.0, 5.0)

    trace = _both(scene)
    assert _posts(trace, "a") == [(FAR, "a", 1), (NEAR, "a", 1),
                                  (NEAR, "a", 0), (FAR, "a", 0)]
    assert _last_state(trace)["known"] == []


def test_a_hidden_known_contact_is_lost_after_the_window():
    def scene(w):
        bird = w.ship("bird", 500.0)
        w.sensors.AddKnownObject(bird)
        w.rock("rock", (250.0, 0.0, 0.0))
        w.tick(0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)

    trace = _both(scene)
    assert _kinds(trace, "helm") == [("bird",)]
    assert ("dirty", "lose_track") in trace
    assert _last_state(trace)["known"] == []


def test_a_contact_seen_again_before_the_window_keeps_its_identity():
    def scene(w):
        bird = w.ship("bird", 500.0)
        w.sensors.AddKnownObject(bird)
        rock = w.rock("rock", (250.0, 0.0, 0.0))
        w.tick(0.0, 1.0, 2.0, 3.0, 4.0)
        rock.SetTranslateXYZ(250.0, 500.0, 0.0)
        w.tick(5.0, 6.0)
        rock.SetTranslateXYZ(250.0, 0.0, 0.0)
        w.tick(7.0, 8.0)

    trace = _both(scene)
    assert _kinds(trace, "helm") == []
    assert _last_state(trace)["concealed_since"] == [("bird", 7.0)]
    assert _last_state(trace)["known"] == ["bird"]


def test_a_shorter_window_is_read_at_each_use():
    def scene(w):
        bird = w.ship("bird", 500.0)
        w.sensors.AddKnownObject(bird)
        w.rock("rock", (250.0, 0.0, 0.0))
        w.tick(0.0, 1.0)
        w.mp.setitem(sensor_dials._dials, "continuity_window_s", 2.0)
        w.tick(2.0, 3.0)

    trace = _both(scene)
    assert _kinds(trace, "helm") == [("bird",)]


def test_scans_commit_when_due_and_a_rock_drops_one():
    def scene(w):
        a = w.ship("a", 1500.0)              # far: only a scan identifies it
        b = w.ship("b", 1500.0, y=600.0)
        w.rock("rock", (750.0, 300.0, 0.0))  # on the line to b
        w.tick(0.0)
        sc.schedule_scan(a, 0.5, 0.0)
        sc.schedule_scan(b, 0.5, 0.0)
        w.snap()
        w.tick(0.25, 0.5, 1.0)

    trace = _both(scene)
    assert _last_state(trace)["known"] == ["a"]
    assert _last_state(trace)["scanned_at"] == [("a", 0.5)]
    assert [p[0] for p in _last_state(trace)["pending"]] == ["rock"]   # b's is gone


def test_a_scan_of_a_hidden_contact_starts_one_window():
    def scene(w):
        bird = w.ship("bird", 500.0)
        set_local_density(bird, 1.0)         # the dense core: hidden
        w.tick(0.0)
        sc.schedule_scan(bird, 0.5, 0.0)
        w.tick(0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 5.5, 6.0)

    trace = _both(scene)
    assert _kinds(trace, "helm") == [("bird",)]
    assert [t[3] for t in trace if t[0] == "post" and t[1] == IDENTIFIED] == ["bird"]
    assert _last_state(trace)["known"] == []


def test_a_medium_stops_the_passive_dwell_and_a_rescan_restarts_the_glimpse():
    def scene(w):
        bird = w.ship("bird", 500.0)
        box = w.field(bird, 1.0)
        w.tick(0.0, 1.0, 4.0, 5.0)           # in the field: never armed
        sc.schedule_scan(bird, 0.5, 5.0)
        w.tick(5.5, 6.0, 9.0, 10.0, 11.0)    # the glimpse, then Unknown again
        App.g_kTimerManager._time = 11.0     # (the display answer's clock)
        sc.schedule_scan(bird, 0.5, 11.0)    # a KNOWN contact, armed again
        w.snap()
        w.tick(11.5, 12.0)
        box["v"] = 0.0                       # out of the field
        w.tick(13.0, 17.0, 18.0)

    trace = _both(scene)
    assert [t[3] for t in trace if t[0] == "post" and t[1] == IDENTIFIED] == ["bird"]
    assert _last_state(trace)["scanned_at"] == [("bird", 11.5)]
    assert _last_state(trace)["shown_real"] == [("bird", True)]


def test_a_dwell_that_ends_in_a_medium_or_behind_a_rock_identifies_nothing():
    """The passive commit asks the near band, can_detect and the medium
    AGAIN when the dwell ends."""
    def scene(w):
        hazy = w.ship("hazy", 500.0)
        hidden = w.ship("hidden", 500.0, y=400.0)
        w.ship("clear", -500.0)
        w.tick(0.0)                          # all three armed
        w.field(hazy, 1.0)
        w.rock("rock", (250.0, 200.0, 0.0))  # onto the line to `hidden`
        w.tick(3.9, 4.0)

    trace = _both(scene)
    armed = [t[1] for t in trace if t[0] == "state"][0]["pending"]
    assert [p[0] for p in armed] == ["hazy", "hidden", "clear"]
    assert _last_state(trace)["known"] == ["clear"]
    assert "hazy" not in [p[0] for p in _last_state(trace)["pending"]]


def test_the_scan_buttons_follow_the_display_answer():
    def scene(w):
        bird = w.ship("bird", 500.0)
        other = w.ship("other", 600.0)
        w.sensors.AddKnownObject(bird)
        w.sensors.AddKnownObject(other)
        w.menu.labels.update((bird.GetDisplayName(), other.GetDisplayName()))
        w.tick(0.0)
        box = w.field(bird, 1.0)             # bird reads Unknown: placeholder
        w.tick(1.0, 2.0)
        box["v"] = 0.0                       # and its name comes back
        w.tick(3.0, 4.0)

    trace = _both(scene)
    renames = _kinds(trace, "rename")
    assert len(renames) == 2
    assert renames[0][1] == renames[1][0] and renames[0][0] == renames[1][1]
    assert _kinds(trace, "swallow") == []


def test_first_sight_of_an_unknown_contact_never_touches_a_namesakes_button():
    def scene(w):
        bird = w.ship("bird", 1500.0)        # far band: seen, never identified
        w.menu.labels.add(bird.GetDisplayName())     # a known namesake's button
        w.tick(0.0, 1.0)

    trace = _both(scene)
    assert _kinds(trace, "rename") == []
    assert _last_state(trace)["shown_real"] == [("bird", False)]
    assert _last_state(trace)["labels"] == []


def test_a_listed_contact_without_a_button_gets_its_placeholder():
    def scene(w):
        listed = w.ship("listed", 500.0)
        plain = w.ship("plain", 500.0, y=300.0)
        for ship in (listed, plain):
            w.sensors.AddKnownObject(ship)
        w.listed.append(listed)
        w.tick(0.0)
        box = {"v": 1.0}                     # both read Unknown by medium
        w.mp.setattr(far_tier, "field_strength_at", lambda obj: box["v"])
        w.tick(1.0, 2.0)
        w.menu.labels.add(listed.GetDisplayName())
        box["v"] = 0.0
        w.tick(3.0)

    trace = _both(scene)
    labels = [t[1]["labels"] for t in trace if t[0] == "state"]
    assert [name for name, _label in labels[1]] == ["listed"]    # not `plain`
    # No real button to rename while Unknown; the name coming back renames
    # the placeholder's.
    renames = _kinds(trace, "rename")
    assert len(renames) == 1 and renames[0][0] == labels[1][0][1]


def test_a_failing_menu_is_logged_and_the_sweep_goes_on():
    def scene(w):
        bird = w.ship("bird", 500.0)
        other = w.ship("other", 500.0, y=300.0)
        for ship in (bird, other):
            w.sensors.AddKnownObject(ship)
        w.menu.labels.update((bird.GetDisplayName(), other.GetDisplayName()))
        w.tick(0.0)
        box = {"v": 1.0}
        w.mp.setattr(far_tier, "field_strength_at", lambda obj: box["v"])

        def rename(old, new):
            raise KeyError(old)
        w.menu.RenameButton = rename
        w.tick(1.0)

        def no_target_menu():
            raise LookupError("no target menu")
        w.mp.setattr(target_menu, "STTargetMenu_GetTargetMenu", no_target_menu)
        late = w.ship("late", 500.0, y=-300.0)   # no button: the list is asked
        w.sensors.AddKnownObject(late)
        w.tick(2.0)

    trace = _both(scene)
    swallows = _kinds(trace, "swallow")
    assert swallows.count(("sensor_contacts science label sync", "KeyError")) == 2
    assert [s for s in swallows if s[1] == "LookupError"] == []   # _listed: not logged
    assert [name for name, _label in _last_state(trace)["labels"]] == ["bird", "other"]
    assert _kinds(trace, "dirty").count(("sweep",)) == 3


def test_a_planet_is_identified_and_never_concealed():
    def scene(w):
        haven = w.planet("haven", 500.0)     # known, in a field, behind a rock
        moon = w.planet("moon", -500.0)      # unknown, in the clear
        w.sensors.AddKnownObject(haven)
        w.field(haven, 1.0)
        w.rock("rock", (250.0, 0.0, 0.0))
        del moon
        w.tick(0.0, 1.0, 4.0, 5.0, 6.0, 12.0)

    trace = _both(scene)
    assert _last_state(trace)["known"] == ["haven", "moon"]
    assert _last_state(trace)["concealed_since"] == []
    assert _kinds(trace, "helm") == []


def test_a_player_without_sensors_marks_the_list_every_tick():
    def scene(w):
        w.ship("a", 500.0)
        w.tick(0.0, 0.1, 0.2)

    trace = _both(scene, with_sensors=False)
    assert [d for d in _kinds(trace, "dirty") if d != ("set",)] == [("no_sensors",)] * 3
    assert _posts(trace) == []


def test_a_new_player_starts_a_clean_manager():
    def scene(w):
        w.ship("a", 500.0)
        w.tick(0.0, 1.0)
        other = w.ship("other", 100.0, kind="Galaxy")
        sensors = w._sensors(other, 2000.0)
        for t in (1.5, 2.5):
            w.trace.append(("tick", t))
            sc.tick(other, t)
            w.snap(sensors)

    trace = _both(scene)
    assert ("post", FAR, "a", "sensors of other", 1) in trace
    assert ("post", FAR, "player", "sensors of other", 1) in trace


def test_several_contacts_are_identified_in_the_order_they_were_armed():
    def scene(w):
        ships = [w.ship(n, 500.0, y=40.0 * i) for i, n in enumerate("abcde")]
        w.tick(0.0)
        sc.schedule_scan(ships[3], 0.5, 0.0)   # earlier, a scan: its place kept
        w.snap()
        w.tick(4.0, 5.0)

    trace = _both(scene)
    assert [t[3] for t in trace if t[0] == "post" and t[1] == IDENTIFIED] == list("abcde")


def test_a_post_that_comes_back_into_the_manager_is_read_afresh():
    """A handler of a band post arms a scan of the contact, removes a later
    contact from the set, and makes many new ships (every mirror table
    grows, the set's list changes): the walk goes on over its own snapshot
    and reads the manager's tables again."""
    def scene(w):
        a = w.ship("a", 500.0)
        w.ship("z", 600.0)
        made = []

        def on_post(evt):
            if evt.GetEventType() == NEAR and evt.GetSource() is a and not made:
                sc.schedule_scan(a, 0.25, 0.0)
                w.set.RemoveObjectFromSet("z")
                made.extend(w.ship("m%d" % i, 700.0, y=10.0 * i) for i in range(70))
        w.on_post = on_post
        w.tick(0.0, 0.25, 1.0)

    trace = _both(scene)
    assert _posts(trace, "z") == []          # gone from the set before its turn
    first = [t[1] for t in trace if t[0] == "state"][0]
    assert first["pending"] == [("a", 0.25, True)]   # the handler's scan, not re-armed
    assert _last_state(trace)["known"] == ["a"]
    assert len(_last_state(trace)["near"]) == 71


def test_a_failing_medium_reads_clear_and_is_logged():
    def scene(w):
        w.ship("a", 500.0)

        def medium(obj, **kw):
            if not kw:                       # the passive gate's call
                raise ValueError("no medium")
            return False                     # the display answer's
        w.mp.setattr(sensor_media, "medium_unknown", medium)
        w.tick(0.0, 4.0)

    trace = _both(scene)
    assert ("swallow", "sensor_contacts._unknown_by_medium", "ValueError") in trace
    assert _last_state(trace)["known"] == ["a"]


def test_a_failing_helm_callout_is_logged_and_the_track_is_still_lost():
    def scene(w):
        bird = w.ship("bird", 500.0)
        w.sensors.AddKnownObject(bird)
        w.rock("rock", (250.0, 0.0, 0.0))

        def helm(obj):
            raise KeyError("no menu")
        for module in (sc, oracle):
            w.mp.setattr(module, "_helm_exited_set", helm)
        w.tick(0.0, 5.0)

    trace = _both(scene)
    assert ("swallow", "sensor_contacts lost-track Helm ExitedSet", "KeyError") in trace
    assert ("dirty", "lose_track") in trace
    assert _last_state(trace)["concealed_since"] == []
    assert _last_state(trace)["known"] == []


def test_the_direct_entries_answer_as_the_python():
    def scene(w):
        bird = w.ship("bird", 500.0)
        clear = w.ship("clear", 500.0, y=400.0)
        haven = w.planet("haven", 600.0)
        w.sensors.AddKnownObject(bird)
        w.rock("rock", (250.0, 0.0, 0.0))
        App.g_kTimerManager._time = 1.0
        w.trace.append(("answers", [
            sc.is_concealed(w.player, bird), sc.is_concealed(w.player, clear),
            sc.is_concealed(w.player, haven), sc.is_concealed(None, bird),
            sc.is_concealed(w.player, None), sc.is_concealed(bird, w.player),
            sc._scan_blocked(w.player, bird), sc._scan_blocked(w.player, clear)]))
        sc._sweep(w.player, w.sensors, 3.0)
        w.snap()
        sc._lose_track(w.player, w.sensors, bird)
        w.snap()

    trace = _both(scene)
    assert _kinds(trace, "answers") == [
        ([True, False, False, False, False, True, True, False],)]
    assert _kinds(trace, "helm") == [("bird",)]


# ── Pins on the C ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", _C_ENTRIES)
def test_the_entry_is_a_c_function(name):
    assert type(getattr(sc, name)) is types.BuiltinFunctionType


@pytest.mark.parametrize("name", _GONE)
def test_the_python_sweep_is_gone(name):
    assert not hasattr(sc, name)


@pytest.mark.parametrize("name", _PRIVATE_BINDINGS)
def test_the_python_sweeps_private_door_into_the_state_is_gone(name):
    assert not hasattr(_h, name)


def test_the_two_sdk_callouts_stay_python():
    assert type(sc._helm_exited_set) is types.FunctionType
    assert type(sc._scan_menu) is types.FunctionType


def _c_world(mp, **kw):
    _fresh()
    return _World(mp, "c", **kw)


def _lost_track_scene(w, built=lambda: None):
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)
    w.rock("rock", (250.0, 0.0, 0.0))
    near = w.ship("near", 400.0, y=300.0)
    far = w.ship("far", 1500.0, y=300.0)
    built()
    w.tick(0.0)
    sc.schedule_scan(far, 0.5, 0.0)
    w.tick(0.5, 1.0, 4.0, 5.0, 6.0)
    return bird, near, far


#: The manager's own names the C sweep must never look up.
_NEVER_ASKED = ("is_pending", "_sync_player", "_sensors_of", "is_concealed",
                "_scan_blocked", "_lose_track", "_sweep", "current_player",
                "concealed_since", "on_exited_set", "reset", "shows_identity",
                "player_knows")


def _boom(*_a, **_k):
    raise AssertionError("native code asked a Python name")


def test_the_c_sweep_calls_c_and_never_a_patched_name(monkeypatch):
    """Option A: the sweep's sensor queries, band methods, known set, commit
    and its own small entries are C functions called directly."""
    with pytest.MonkeyPatch.context() as mp:
        w = _c_world(mp)
        _lost_track_scene(w)
        plain = w.trace
    with pytest.MonkeyPatch.context() as mp:
        w = _c_world(mp)
        schedule_scan, tick = sc.schedule_scan, sc.tick

        def patch_everything():
            for name in ("IsObjectFar", "IsObjectNear", "IsObjectKnown",
                         "RemoveKnownObject", "AddKnownObject", "GetSensorRange"):
                mp.setattr(SensorSubsystem, name, _boom)
            for name in ("can_detect", "in_reach", "effective_sensor_range",
                         "is_hidden_by_cloak"):
                mp.setattr(sd, name, _boom)
            mp.setattr(occ, "blocked", _boom)
            mp.setattr(occ, "begin_tick", _boom)
            mp.setattr(si, "_identify_one", _boom)
            mp.setattr(ShipClass, "GetSensorSubsystem", _boom)
            # Ruling CPA-59: the set's members come from the C set index
            # and the current player from the game's fields.
            for name in ("GetObjectList", "GetFirstObject", "GetNextObject"):
                mp.setattr(SetClass, name, _boom)
            mp.setattr(game_mod, "Game_GetCurrentGame", _boom)
            mp.setattr(game_mod, "Game_GetCurrentPlayer", _boom)
            mp.setattr(Game, "GetPlayer", _boom)
            for name in _NEVER_ASKED:
                mp.setattr(sc, name, _boom)
            # (The scene itself calls these two by name.)
            mp.setattr(sc, "schedule_scan", schedule_scan)
            mp.setattr(sc, "tick", tick)
        _lost_track_scene(w, patch_everything)
        patched = w.trace
    assert patched == plain
    assert ("helm", "bird") in plain and ("dirty", "lose_track") in plain
    assert _last_state(plain)["known"] == ["far", "near"]


def _off_main(monkeypatch):
    main_thread.name_main(monkeypatch, threading.get_ident() + 1)


class _Counting:
    def __init__(self):
        self.asked = 0

    def __float__(self):
        self.asked += 1
        return 0.0


def _thread_calls(w, bird, counting):
    return {
        "tick": lambda: sc.tick(w.player, counting),
        "_sweep": lambda: sc._sweep(w.player, w.sensors, counting),
        "_lose_track": lambda: sc._lose_track(w.player, w.sensors, bird),
        "is_concealed": lambda: sc.is_concealed(w.player, bird),
        "_scan_blocked": lambda: sc._scan_blocked(w.player, bird),
    }


@pytest.mark.parametrize("which", sorted(_thread_calls(None, None, None)))
def test_an_entry_refuses_off_the_main_thread_first(which, monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)
    w.rock("rock", (250.0, 0.0, 0.0))
    counting = _Counting()
    call = _thread_calls(w, bird, counting)[which]
    before = _h.sensor_contacts_state()
    queries = _h.sensor_query_counts()
    del w.trace[:]
    _off_main(monkeypatch)
    with pytest.raises(RuntimeError, match="off the main thread"):
        call()
    main_thread.set_ident(None)
    assert w.trace == [] and counting.asked == 0
    assert _h.sensor_contacts_state() == before
    assert _h.sensor_query_counts() == queries
    assert w.sensors.IsObjectKnown(bird) == 1
    call()                                   # the twin: on the main thread it works
    assert (_h.sensor_query_counts() != queries or w.trace != []
            or _h.sensor_contacts_state() != before)


def test_tick_takes_its_python_signature(monkeypatch):
    w = _c_world(monkeypatch)
    w.ship("a", 500.0)
    sc.tick(player=w.player, now_gt=0)       # keywords, and an int time
    assert _h.sensor_contacts_state()["next_sweep"] == 1.0
    with pytest.raises(TypeError):
        sc.tick(w.player)
    with pytest.raises(TypeError):
        sc.tick(w.player, 1.0, 2.0)
    before = _h.sensor_contacts_state()
    with pytest.raises(TypeError):
        sc.tick(w.player, "soon")            # begin_tick's float(now_gt), first
    assert _h.sensor_contacts_state() == before


def test_tick_begins_the_occlusion_tick_before_anything_else(monkeypatch):
    """The manager's time is folded into the occlusion caches: a block
    cached at one tick time is computed again at the next."""
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    rock = w.rock("rock", (250.0, 0.0, 0.0))
    sc.tick(w.player, 1.0)
    assert occ.blocked(w.player, bird) is True
    rock.SetTranslateXYZ(250.0, 500.0, 0.0)
    assert occ.blocked(w.player, bird) is True      # the same tick: cached
    sc.tick(w.player, 1.5)                          # no sweep; a new tick time
    assert occ.blocked(w.player, bird) is False


def test_the_helm_callout_is_read_by_name_at_each_call(monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    first, second = [], []
    monkeypatch.setattr(sc, "_helm_exited_set", first.append)
    sc._lose_track(w.player, w.sensors, bird)
    monkeypatch.setattr(sc, "_helm_exited_set", second.append)   # after a first call
    sc._lose_track(w.player, w.sensors, bird)
    assert first == [bird] and second == [bird]


def test_the_dials_are_read_by_name_at_each_use(monkeypatch):
    w = _c_world(monkeypatch)
    w.ship("a", 500.0)
    real = sensor_dials.get
    asked = []

    def get(name):
        asked.append(name)
        return {"sweep_period_s": 0.25, "identification_time_s": 2.0}.get(name, real(name))
    sc.tick(w.player, 0.0)
    assert _h.sensor_contacts_state()["next_sweep"] == 1.0
    monkeypatch.setattr(sensor_dials, "get", get)                # after a first call
    sc.tick(w.player, 1.0)
    st = _h.sensor_contacts_state()
    assert st["next_sweep"] == 1.25
    assert asked[:2] == ["sweep_period_s", "identification_time_s"]
    sc.tick(w.player, 1.1)                                       # no sweep: no read
    assert asked.count("sweep_period_s") == 1


def test_the_contest_switch_is_read_at_each_scan_check(monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.rock("rock", (250.0, 0.0, 0.0))
    assert sc._scan_blocked(w.player, bird) is True
    asked = _h.sensor_query_counts()["blocked"]
    monkeypatch.setattr(sd, "ENHANCED_SENSOR_CONTEST", False)    # the attribute alone
    assert sc._scan_blocked(w.player, bird) is False
    assert _h.sensor_query_counts()["blocked"] == asked          # not even asked
    monkeypatch.setattr(sd, "ENHANCED_SENSOR_CONTEST", True)
    assert sc._scan_blocked(w.player, bird) is True


def test_only_an_exception_is_swallowed(monkeypatch):
    w = _c_world(monkeypatch)
    w.ship("a", 500.0)

    def medium(obj, concealment=None):
        raise KeyboardInterrupt()
    monkeypatch.setattr(sensor_media, "medium_unknown", medium)
    with pytest.raises(KeyboardInterrupt):
        sc.tick(w.player, 0.0)

    def helm(obj):
        raise KeyboardInterrupt()
    monkeypatch.setattr(sc, "_helm_exited_set", helm)
    with pytest.raises(KeyboardInterrupt):
        sc._lose_track(w.player, w.sensors, w.contacts[0])


def test_an_error_of_the_dirty_mark_or_of_a_post_leaves(monkeypatch):
    w = _c_world(monkeypatch)
    w.ship("a", 500.0)

    def dirty(why):
        raise ValueError(why)
    monkeypatch.setattr(contact_refresh, "mark_dirty", dirty)
    with pytest.raises(ValueError, match="sweep"):
        sc.tick(w.player, 0.0)
    with pytest.raises(ValueError, match="lose_track"):
        sc._lose_track(w.player, w.sensors, w.contacts[0])
    monkeypatch.setattr(contact_refresh, "mark_dirty", lambda why: None)

    def on_post(evt):
        if evt.GetEventType() == FAR:
            raise LookupError("a handler's")
    w.ship("b", 500.0, y=100.0)
    w.on_post = on_post
    with pytest.raises(LookupError):
        sc.tick(w.player, 5.0)
    # b's first post raised after its membership was written, as the Python.
    assert w.contacts[1] in _h.sensor_contacts_state()["far"]


@pytest.mark.expects_sensor_refusal
def test_what_is_no_sensor_array_is_a_counted_refusal(monkeypatch):
    """Ruling CPA-54: a `sensors` that is no SensorSubsystem has no record.
    The sweep reads every band as empty and the known set as empty; the
    lost track's forget is a counted refusal, not logged (lose_track's
    no-record arm)."""
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    before = _h.sensor_counts()["python_rowless"]
    del w.trace[:]
    sc._sweep(w.player, object(), 0.0)
    assert _h.sensor_counts()["python_rowless"] > before
    assert _posts(w.trace) == [] and ("dirty", "sweep") in w.trace
    del w.trace[:]
    sc._lose_track(w.player, object(), bird)
    assert w.trace == [("helm", "bird"), ("dirty", "lose_track")]


def test_a_post_that_moves_every_row_mid_sweep_is_safe(monkeypatch):
    """A band post's handler makes ships until the player's mirror row has
    MOVED (tests/helpers/row_growth.py): the sweep holds no row across the
    post, so the contacts after it are still swept from the live rows."""
    w = _c_world(monkeypatch)
    a = w.ship("a", 500.0)
    b = w.ship("b", 600.0)
    handle = _h.handle_of(w.player)
    moved = []
    w.kept = []
    row_growth.prepare(handle, DamageableObject, w.kept)

    def on_post(evt):
        if evt.GetEventType() == NEAR and evt.GetSource() is a and not moved:
            moved.append(row_growth.grow_until_moved(
                handle, lambda: ShipClass_Create("BirdOfPrey"), w.kept))
    w.on_post = on_post
    sc.tick(w.player, 0.0)
    assert moved == [True]
    assert _posts(w.trace, "b") == [(FAR, "b", 1), (NEAR, "b", 1)]
    st = _h.sensor_contacts_state()
    assert st["near"] == [a, b] and [p[0] for p in st["pending"]] == [a, b]
    sc.tick(w.player, 4.0)
    assert w.sensors.IsObjectKnown(a) == 1 and w.sensors.IsObjectKnown(b) == 1



def test_the_scan_menu_callout_is_read_by_name_at_each_call(monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)
    box = w.field(bird, 0.0)
    first, second = _Menu([]), _Menu([])
    for menu in (first, second):
        menu.labels.add(bird.GetDisplayName())
    monkeypatch.setattr(sc, "_scan_menu", lambda: first)
    sc.tick(w.player, 0.0)                   # shows its name: nothing to rename
    box["v"] = 1.0
    sc.tick(w.player, 1.0)                   # Unknown: the placeholder
    placeholder = unknown_labels.current(bird)
    assert first.labels == {placeholder} and second.labels == {bird.GetDisplayName()}
    monkeypatch.setattr(sc, "_scan_menu", lambda: second)        # after a first call
    second.labels = {placeholder}
    box["v"] = 0.0
    sc.tick(w.player, 2.0)
    assert second.labels == {bird.GetDisplayName()} and first.labels == {placeholder}


def test_no_scan_menu_is_no_rename_and_no_error(monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)
    w.listed.append(bird)
    box = w.field(bird, 0.0)
    monkeypatch.setattr(sc, "_scan_menu", lambda: None)
    sc.tick(w.player, 0.0)
    box["v"] = 1.0
    sc.tick(w.player, 1.0)
    assert _kinds(w.trace, "swallow") == []
    assert unknown_labels.current(bird) is not None      # listed: a placeholder is made
    assert _h.sensor_contacts_state()["shown_real"] == {bird: False}


def test_the_label_sync_swallows_only_an_exception(monkeypatch):
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)

    def menu():
        raise KeyboardInterrupt()
    monkeypatch.setattr(sc, "_scan_menu", menu)
    with pytest.raises(KeyboardInterrupt):
        sc.tick(w.player, 0.0)


def test_the_display_answers_error_leaves_the_sweep(monkeypatch):
    """shows_identity is asked outside the sync's `try`, as the Python."""
    w = _c_world(monkeypatch)
    bird = w.ship("bird", 500.0)
    w.sensors.AddKnownObject(bird)

    def medium(obj, concealment=None):
        raise ValueError("no medium")
    monkeypatch.setattr(sensor_media, "medium_unknown", medium)
    with pytest.raises(ValueError, match="no medium"):
        sc.tick(w.player, 0.0)
    assert _kinds(w.trace, "swallow") == []
