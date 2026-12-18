# tests/unit/test_ai_teardown_on_death.py
"""A dead ship's AI tree must get LostFocus and be detached (spec #15).
Nothing outside ships.py touched the AI slot, so a destroyed ship's Warp
leaf never ran LostFocus (which re-enables collisions) and its tree stayed
installed on a hulk."""
import _dauntless_host as _h
import App
from engine.appc import ship_death
from engine.appc.ai import PlainAI_Create
from engine.appc.ai_driver import tick_ai
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from tests.helpers import ship_members


class _Leaf:
    def __init__(self): self.lost = 0
    def Update(self): return 0
    def GotFocus(self): pass
    def LostFocus(self): self.lost += 1


def test_marking_a_ship_dead_dispatches_lost_focus_and_detaches_the_tree():
    App.g_kSetManager._sets.clear(); ship_death.reset()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass(); ship_members.put(ship, _hull=HullSubsystem("H")); ship.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ship, "Doomed")
    leaf = _Leaf()
    plain = PlainAI_Create(ship, "Leaf"); plain.SetScriptInstance(leaf)
    ship.SetAI(plain)
    tick_ai(plain, 0.0)                      # gains focus
    done_events = []
    w = App.TGPythonInstanceWrapper()
    class _Rec:
        def Done(self, evt): done_events.append(evt)
    w.SetPyWrapper(_Rec())
    App.g_kEventManager.AddBroadcastPythonMethodHandler(App.ET_AI_DONE, w, "Done", ship)

    _h.death_mark_dead(ship)

    assert leaf.lost == 1, "LostFocus never reached the leaf"
    assert ship.GetAI() is None
    assert done_events == [], "ET_AI_DONE must not be announced for a ship that died"


def test_a_dying_ships_condition_timers_stop_at_death_not_at_gc():
    """_mark_dead detaches the tree, so the delete a wreck-linger later finds
    no AI to tear down. Left to the cyclic GC (an SDK ConditionTimer and its
    condition hold each other), the dead tree's timers kept firing
    ET_AI_TIMER until a collection that allocation noise can move. The
    tree is released at death: the ConditionTimer's own __del__ deletes its
    timer, with the GC off."""
    import gc
    from engine.appc.ai import ConditionalAI_Create, ConditionScript_Create
    App.g_kSetManager._sets.clear(); ship_death.reset()
    pSet = App.SetClass_Create(); pSet.SetName("S"); App.g_kSetManager._sets["S"] = pSet
    ship = ShipClass(); ship_members.put(ship, _hull=HullSubsystem("H")); ship.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(ship, "Doomed")
    cond = ConditionScript_Create("Conditions.ConditionTimer", "ConditionTimer", 15.0)
    timer_id = cond._instance.pTimer.GetObjID()
    node = ConditionalAI_Create(ship, "Timed")
    node.AddCondition(cond)
    ship.SetAI(node)
    assert timer_id in App.g_kTimerManager._timers
    gc.disable()
    try:
        _h.death_mark_dead(ship)
        assert timer_id not in App.g_kTimerManager._timers
    finally:
        gc.enable()
