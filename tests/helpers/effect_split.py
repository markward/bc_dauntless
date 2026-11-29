"""The queued kinds, split out of a differential's event log (combat fire
events, Task 2; spec docs/superpowers/specs/2026-11-02-combat-fire-events-
design.md §4.2, §6).

With native combat on, the tick's scope (host_loop._combat_effect_scope)
delivers weapon events and weapon sounds at the tick boundary, while the
Python reference (switch off) posts them mid-step. So a differential keeps
two logs: every other event stays in its ordered event log, and the queued
kinds go to a per-tick ordered list of their own, compared on its own (both
arms emit them in the same order). A row carries its tick, so equal lists
mean equal per-tick order.

The queued kinds: ET_WEAPON_FIRED, ET_WEAPON_FIRE_FAILED, ET_TORPEDO_FIRED
with a source (a launch; an unload has none and is not queued),
ET_TORPEDO_AMMO_CONSUMED, ET_TORPEDO_RELOAD, ET_TORPEDO_ENTERED_SET (posted
by the spawn, which a K1 launch defers to the boundary: launch deferral,
ruling L2), every event a weapon's charge
watcher fires, and the bank sounds: a FIRE_SOUND delivery ("play") and a
loop actually stopped by a LOOP_STOP delivery ("stop"), both native. Headless, no sound plays
(Play returns no handle), so the play spy gives a bank that got none a
stand-in loop handle, in both arms: its stops are then real stops, and
compared.
"""
import App

from engine.appc import weapon_subsystems as ws


class StandInLoop:
    """A loop handle for a bank whose fire sound played none (headless)."""

    def Stop(self):
        pass
from tests.helpers import state_probe


def _queued_types():
    return {App.ET_WEAPON_FIRED, App.ET_WEAPON_FIRE_FAILED,
            App.ET_TORPEDO_FIRED, App.ET_TORPEDO_AMMO_CONSUMED,
            App.ET_TORPEDO_RELOAD, App.ET_TORPEDO_ENTERED_SET}


class Queued:
    """One arm's per-tick ordered list of queued kinds (`rows`).

    `label(obj)` names an object as the arm's event log does; `tick()` is
    the arm's current tick. The sound and watcher spies are installed on
    `mp`; the arm's AddEvent spy asks `takes(evt)` and appends its row to
    `rows` instead of its event log when it does."""

    def __init__(self, mp, label, tick):
        self.rows = []
        self.label = label
        self.tick = tick
        self.types = _queued_types()
        self._watching = [0]
        # The owned watchers' fires the observer saw (20-W review Y M-1; T20
        # slice 20-Xb): an observer lost to a clear (a Queued built before
        # a scene build that runs clear_in_flight) would drop their events
        # from both arms silently; a caller with owned fires asserts > 0.
        self.owned_fires = 0
        from engine.appc import effect_queue as eq
        import _dauntless_host as _h
        FIRE_SOUND, LOOP_STOP = eq.FIRE_SOUND, eq.LOOP_STOP

        # The bank sounds are native deliveries since C runtime phase 2
        # Task 11 (weapons_native.h): the drain's TEST-ONLY delivery stub
        # (it also sees a direct delivery: effect_drain.h deliver_now)
        # spies on FIRE_SOUND and LOOP_STOP, each then delivered for real.
        def sound_spy(kind, ops):
            if kind == FIRE_SOUND:
                bank = ops[0]
                self.rows.append(("sound", "play", self.label(bank),
                                  self.tick()))
                _h.effect_deliver_now(FIRE_SOUND, *ops)
                if state_probe.read(bank, "_loop_handle", None) is None:
                    bank._loop_handle = StandInLoop()   # its dict slot
                return None
            if kind == LOOP_STOP:
                bank = ops[0]
                if state_probe.read(bank, "_loop_handle", None) is not None:
                    self.rows.append(("sound", "stop", self.label(bank),
                                      self.tick()))
            return NotImplemented

        # A charge watcher's crossings (every event an owned watcher
        # fires): the watcher's C walk is handed to the TEST-ONLY fire
        # observer (T20 slice 20-W; watcher_native.h), which wraps it as
        # the deleted `_fire` spy wrapped each fire.
        def fire_spy(watcher, old, new, body):
            owned = state_probe.read(watcher, "_owner") is not None
            self.owned_fires += owned
            self._watching[0] += owned
            try:
                return body()
            finally:
                self._watching[0] -= owned

        from tests.helpers import hit_present_spy
        hit_present_spy.stub_every_delivery(mp, sound_spy)
        _h.watcher_set_fire_observer(fire_spy)
        # Whether the observer stayed attached (E10's lost-observer guard;
        # hygiene slice 2.9 fix round 1): the C seam holds the ONLY strong
        # reference to `fire_spy`, so anything that drops it (a clear_in_
        # flight, another observer set) frees it, and the weak reference's
        # callback marks this Queued `lost` -- unless it is this Queued's
        # own undo, which says so first. The guard relies on CPython's
        # reference counting: the callback runs the moment the seam drops
        # the last strong reference. A tracing collector (PyPy, say) could
        # run it late or never, and the guard would then see nothing.
        import weakref
        self.lost = False
        self._undone = False

        def dropped(_ref):
            if not self._undone:
                self.lost = True
        self._spy = weakref.ref(fire_spy, dropped)
        del fire_spy

        def undo(old):
            self._undone = True
            _h.watcher_set_fire_observer(old)
        state_probe.restore_on_undo(mp, None, undo)

    def assert_observed(self, owned: bool) -> None:
        """The lost-observer guard (20-Xb review X m-12; minors triage E10,
        closed in hygiene slice 2.9 and its fix round 1), for a scene
        recorded as a vector. Either way the fire observer must never have
        been dropped before this Queued's own undo (`lost`: a Queued built
        before a scene build that runs clear_in_flight). Then the count:
        `owned` True, the scene's owned watchers fire, so the observer must
        have seen some; False, the scene fires none (measured), and a
        change that makes it fire one fails here until its user asserts
        True."""
        assert not self.lost, (
            "the fire observer was dropped while this Queued watched (a "
            "clear_in_flight or another observer after it was built)")
        if owned:
            assert self.owned_fires > 0, (
                "no owned watcher fire seen: the fire observer was lost "
                "(a Queued built before a clear_in_flight?)")
        else:
            assert self.owned_fires == 0, (
                "%d owned watcher fires in a scene measured to fire none: "
                "assert_observed(True) there" % self.owned_fires)

    def takes(self, evt) -> bool:
        """Whether `evt` is a queued kind (see the module docstring)."""
        if self._watching[0]:
            return True
        t = evt.GetEventType()
        if t not in self.types:
            return False
        return t != App.ET_TORPEDO_FIRED or evt.GetSource() is not None


def stops(q) -> int:
    """The loop stops an arm recorded."""
    return sum(1 for r in q.rows if r[:2] == ("sound", "stop"))


def compare(ref, nat, what="queued"):
    """The two arms' queued lists, row by row (then their lengths)."""
    for i, (x, y) in enumerate(zip(ref.rows, nat.rows)):
        assert x == y, "%s %d differs:\n python %r\n native %r" % (
            what, i, x, y)
    assert len(ref.rows) == len(nat.rows), (len(ref.rows), len(nat.rows))


class Scopes:
    """Counts the tick's effect scopes an arm opened (`opened`).

    The tick's scope (host_loop._combat_effect_scope) opens in every arm
    since Stage 3b deleted the switch, so this counts the native host
    loop's scopes, not an arm."""

    def __init__(self, mp):
        from engine.appc import effect_queue
        self.opened = 0
        orig = effect_queue.scope

        def scope_spy(*args, _orig=orig, **kwargs):
            self.opened += 1
            return _orig(*args, **kwargs)

        mp.setattr(effect_queue, "scope", scope_spy)
