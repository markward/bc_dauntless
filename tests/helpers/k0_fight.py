"""A small scripted fight for the K0 charging kernel's tests (native weapon
state, Task 5; spec docs/superpowers/specs/2026-11-02-native-weapon-state-
design.md §4.3).

Each scenario runs twice on fresh real ships -- the reference arm, with K0's
frozen Python oracle (tests/helpers/oracle_k0.py, installed where the engine
runs K0: native App layer Stage 3b) stepping every weapon, and the native
arm (native_combat.k0_weapons: K0 steps every weapon, or refuses one it
cannot represent, with no Python mid-kernel) -- and compares, after every tick, every weapon's charging and
reload state by float.hex() (types kept: a bool written where Python writes
an int differs) plus the ordered event log (ET_TORPEDO_RELOAD,
ET_CHARGE_TOGGLE, ET_WEAPON_FIRED, ET_TORPEDO_FIRED).

One tick is the host's order: the weapons' own update (`_advance_weapons`,
K0 on the native arm), then the held-weapon pump in a combat step block (K1
on the native arm), so banks fire, drain, deplete and recharge and tubes
fire and reload. Both run inside the combat effect queue's scope, opened in
BOTH arms (as the script before them, in its own): the queued weapon events
and sounds (spec 2026-11-02-combat-fire-events §4.2) are delivered at the
scope's end in both, so their handlers run at the same point and the one
event log compares (ruling F4; host_loop opens it with native combat on).
"""
import contextlib
import importlib
import math
import sys

import App

from engine import host_loop
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc.math import TGMatrix3
from engine.core import step_memo
from tests.helpers import event_posts
from tests.helpers.attr_view import AttrView
from tests.helpers import game_clock
from tests.helpers import ship_members

DT = 1.0 / 60.0
GALAXY_VORCHA = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
                 ("Vorcha", "vorcha", (10.0, 240.0, 5.0), math.pi))


def charge_toggle_type():
    import Conditions.ConditionPulseReady as cpr
    return cpr.ET_CHARGE_TOGGLE


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def groups(ship):
    return [g for g in (ship.GetPhaserSystem(), ship.GetPulseWeaponSystem(),
                        ship.GetTractorBeamSystem(), ship.GetTorpedoSystem())
            if g is not None]


def hx(v):
    """A value with its type; floats by .hex()."""
    if isinstance(v, float):
        return ("float", v.hex())
    return (type(v).__name__, v)


class World:
    """Real ships in one set, a pinned weapon clock, the event log."""

    def __init__(self, mp, native, tag, ships=GALAXY_VORCHA):
        nc.reset()
        if native:
            nc.configure({})
            assert nc._h.combat_live()
        self.native = native
        self.mp = mp
        # The game clock itself (plan P2): the K1 session reads it in C.
        self.clock = game_clock.pin(mp, 100.0)
        self.set = App.SetClass_Create()
        self.tag = tag
        App.g_kSetManager.AddSet(self.set, tag)
        self.ships = {}
        for name, hardpoint, at, yaw in ships:
            ship = App.ShipClass_Create(name)
            _load_hardpoint(ship, hardpoint)
            ship.SetTranslateXYZ(*at)
            m = TGMatrix3()
            m.MakeZRotation(yaw)
            ship.SetMatrixRotation(m)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
        self.order = list(self.ships.values())
        self.systems = [g for s in self.order for g in groups(s)]
        self.leaves = [g.GetWeapon(i) for g in self.systems
                       for i in range(g.GetNumWeapons())]
        self.labels = {id(s): s.GetName() for s in self.order}
        for g in self.systems:
            self.labels[id(g)] = "%s/%s" % (g.GetParentShip().GetName(),
                                            g.GetName())
        for w in self.leaves:
            self.labels[id(w)] = "%s/%s" % (
                w.GetParentSubsystem().GetParentShip().GetName(), w.GetName())
        self.n = 0
        self.log = []
        self.events = []
        self.hooks = []
        names = {App.ET_TORPEDO_RELOAD: "reload",
                 App.ET_WEAPON_FIRED: "fired",
                 App.ET_TORPEDO_FIRED: "torpedo_fired",
                 charge_toggle_type(): "charge_toggle"}
        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            kind = names.get(evt.GetEventType())
            if kind is not None:
                self.events.append((kind, self.label(evt.GetSource()),
                                    self.label(evt.GetDestination()), self.n))
            result = _orig(evt)
            for hook in list(self.hooks):
                hook(evt)
            return result

        event_posts.observe(mp, add_event)

    def label(self, obj):
        if obj is None:
            return None
        return self.labels.get(id(obj), type(obj).__name__)

    def weapons(self, ship_name, group_index):
        """The weapons of one group (0 phaser, 1 pulse, 2 tractor, 3
        torpedo), read from the ship's record slots."""
        # The slots are the ship's native record's (Stage 7b Task 3, C
        # runtime phase 2 Task 13): the test-only raw read by name.
        g = ship_members.get(self.ships[ship_name],
                    ("_phaser_system", "_pulse_weapon_system",
                     "_tractor_beam_system", "_torpedo_system")[group_index])
        return [g.GetWeapon(i) for i in range(g.GetNumWeapons())]

    def close(self):
        App.g_kSetManager.DeleteSet(self.tag)

    def state(self, w):
        """One weapon's charging / reload state, every bit. Read as
        attributes: the row owns these fields since Stage 3b."""
        d = AttrView(w)
        watcher = d.get("_charge_watcher")
        return (
            self.label(w),
            hx(d.get("_charge_level")), hx(d.get("_firing")),
            hx(d.get("_depleted")), hx(d.get("_beam_on_countdown")),
            hx(d.get("_cooldown_remaining")), hx(d.get("_num_ready")),
            tuple(hx(v) for v in d.get("_reload_timers", ())),
            tuple(hx(v) for v in d.get("_reload_advanced_at", ())),
            None if watcher is None else hx(watcher.GetWatchedVariable()),
        )

    def record(self):
        self.log.append([self.state(w) for w in self.leaves])

    def tick(self, before=None):
        self.n += 1
        self.clock[0] += DT
        if before is not None:
            with effect_queue.scope():
                before(self)
        with effect_queue.scope():
            host_loop._advance_weapons(list(self.order), DT)
            with step_memo.combat_step():
                host_loop._pump_held_weapons(list(self.order), DT)
        self.record()


def _arm(mp_factory, script, ticks, ships, setup, build, native):
    """One run of a scene: `script(world, tick)` before each of `ticks`
    ticks. Returns (world, counts); counts (nc.counts()) of the C arm only.
    `native` False is the reference arm: K0's frozen oracle
    (oracle_k0.install: every weapon stepped every tick, the per-tick model
    K0 reproduces call for call), with the mirror live."""
    counts = None
    with mp_factory() as mp:
        # `build()`: a context the world is built inside (T20 slice 20-Xb
        # X-6: an object of a subclass constructed as it,
        # tests/helpers/built_as.py).
        with (build() if build is not None else contextlib.nullcontext()):
            w = World(mp, True, "k0_%d" % native, ships)
        w.native = native       # the arm: False is the oracle's
        if not native:
            from tests.helpers import oracle_k0
            oracle_k0.install(mp)
        try:
            if setup is not None:
                setup(w)
            for t in range(ticks):
                w.tick(before=lambda w, t=t: script(w, t))
            if native:
                counts = nc.counts()
                assert not nc._h.combat_k0_open()
        finally:
            w.close()
    assert len(w.log) == ticks
    return w, counts


def run(mp_factory, case, script, ticks, ships=GALAXY_VORCHA, setup=None,
        build=None, also=None):
    """`script(world, tick)` before each of `ticks` ticks, through the C K0
    step; every tick's state and the event log are held to case `case` of
    tests/fixtures/k0_kernel_vectors.json.gz (tests/helpers/k0_vectors.py),
    with ``also(world)`` (a value the scene's own handlers logged, compared
    across arms before) when given. Returns (world, counts). A recording
    run (DAUNTLESS_CONTRACT_RECORD naming the file) runs the reference arm
    first and records it only if the C run equals it."""
    from tests.helpers import k0_vectors
    box = {}

    def traced(w):
        tr = k0_vectors.trace(w.log, w.events)
        if also is not None:
            tr.at_end("also", also(w))
        return tr

    def live():
        box["w"], box["counts"] = _arm(mp_factory, script, ticks, ships,
                                       setup, build, True)
        return traced(box["w"])

    def reference():
        box["ref"], _ = _arm(mp_factory, script, ticks, ships, setup, build,
                             False)
        return traced(box["ref"])

    k0_vectors.hold(case, live, reference)
    return box["w"], box["counts"]
