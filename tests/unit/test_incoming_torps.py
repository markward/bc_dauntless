"""AIScriptAssist torpedo-detection surface: the linchpin that lets NPCs
evade torpedoes.

Chain (all six links were dead before this change, see the design report):
  ConditionIncomingTorps / PlainAI.EvadeTorps  ->  App.AIScriptAssist_*
      AIScriptAssist_GetIncomingTorpIDsInSet(pShip, pSet, thresh, srcID, match)
      AIScriptAssist_TorpIsIncoming(pTarget, pTorp, thresh, srcID, match)
      App.Torpedo_Cast(obj)              # real torp -> torp; else None
      App.Torpedo_GetObjectByID(pSet, id)
      Torpedo.GetVelocityTG()            # must return a COPY (SDK mutates it)

Evidence tiers:
  tier1 (RE'd binary, ../STBC-Reverse-Engineering-1) gives the SIGNATURES:
    0x006063d0  TorpIsIncoming(PyObject*, float, long, int)   argfmt 'OOfli'
    0x00473830  GetIncomingTorpIDsInSet(PyObject*, float, int, int)  'OOfii'
    -> five args; param4 = a torp SOURCE id (long), param5 = a bool.
  tier3 (SDK) fixes the PARAMETER MEANINGS:
    - param4 is a firing-object match filter, not an ignore filter: the module
      is "True if a given object has incoming torps FROM the specified firing
      object" (ConditionIncomingTorps.py:3-5), seeded from the named source
      (:148-151), and Defense.py:34 passes the ship's attack target as it.
    - param5 = (self.sFiringObject is not None): "is the source filter armed".
    - the metric is a closing-TIME threshold in seconds (18.0 here, 3600.0 in
      PlainAI/EvadeTorps): SDK EvadeTorps.UpdateTorpInfo:113-120 computes
      distance / closing-speed downstream.
    - armed-but-unresolved source (id == NULL_ID, match == 1) reports NOTHING:
      SetupInitialState:162 declines to count torps in exactly that case.
"""
from tests.helpers import sub_members as _sm
import pytest

import App
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from engine.appc import projectiles
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members


NULL_ID = App.NULL_ID


_space = None


@pytest.fixture(autouse=True)
def _clear_active_torps():
    """Every ship and torpedo here lives in ONE plain set: an object in no set
    has no frame and is never incoming on anything (system-frames spec §1),
    so a setless fixture would make every negative assertion vacuous."""
    global _space
    projectiles._active.clear()
    _space = App.SetClass_Create()
    yield
    projectiles._active.clear()
    _space = None


def _ship(x=0.0, y=0.0, z=0.0):
    s = ShipClass()
    ship_members.put(s, _hull=HullSubsystem("H"))
    s.GetHull().SetMaxCondition(1000.0)
    s.SetWorldLocation(TGPoint3(x, y, z))
    _space.AddObjectToSet(s, f"Ship{id(s)}")
    return s


def _torp(pos, vel, source=None):
    """A registered in-flight torpedo at `pos` travelling `vel`. A torpedo
    joins its source's set at launch; a sourceless one is placed in the
    shared set by hand."""
    t = projectiles.Torpedo()
    t.SetTranslateXYZ(*pos)
    obj_members.put(t, _velocity=TGPoint3(*vel))
    _sm.put(t, _source_ship=source)
    projectiles.register(t)
    if t.GetContainingSet() is None:
        _space.AddObjectToSet(t, f"Torp{t._id}")
    return t


# ── The headline bug: five-arg arity + a real answer ─────────────────────────

def test_torp_is_incoming_accepts_five_args_and_reports_a_closing_torp():
    ship = _ship(0, 0, 0)
    # 100 GU dead ahead on +Y, closing at 50 GU/s -> ETA 2s, well under 18.
    torp = _torp((0, 100, 0), (0, -50, 0))
    # The exact call ConditionIncomingTorps.CheckTorpedo makes (5 args).
    result = App.AIScriptAssist_TorpIsIncoming(ship, torp, 18.0, NULL_ID, 0)
    assert result == 1


def test_torp_is_incoming_receding_torp_reports_zero():
    ship = _ship(0, 0, 0)
    torp = _torp((0, 100, 0), (0, 50, 0))  # moving AWAY on +Y
    assert App.AIScriptAssist_TorpIsIncoming(ship, torp, 18.0, NULL_ID, 0) == 0


def test_torp_is_incoming_closing_but_beyond_time_threshold_reports_zero():
    ship = _ship(0, 0, 0)
    # Closing at 10 GU/s from 1000 GU out -> ETA 100s, over the 18s threshold.
    torp = _torp((0, 1000, 0), (0, -10, 0))
    assert App.AIScriptAssist_TorpIsIncoming(ship, torp, 18.0, NULL_ID, 0) == 0


def test_torp_is_incoming_rejects_non_torpedo():
    ship = _ship(0, 0, 0)
    other = _ship(0, 100, 0)  # a ship, not a torpedo
    assert App.AIScriptAssist_TorpIsIncoming(ship, other, 18.0, NULL_ID, 0) == 0


# ── GetIncomingTorpIDsInSet: the path PlainAI.EvadeTorps actually flies ───────

def test_get_incoming_ids_lists_only_closing_torps_by_objid():
    ship = _ship(0, 0, 0)
    incoming = _torp((0, 100, 0), (0, -50, 0))     # ETA 2s -> incoming
    receding = _torp((0, 100, 0), (0, 50, 0))      # away -> not
    far = _torp((0, 1000, 0), (0, -10, 0))         # ETA 100s -> not

    ids = App.AIScriptAssist_GetIncomingTorpIDsInSet(
        ship, ship.GetContainingSet(), 18.0, NULL_ID, 0)

    assert incoming.GetObjID() in ids
    assert receding.GetObjID() not in ids
    assert far.GetObjID() not in ids


def test_get_incoming_ids_returns_iterable_of_ints():
    # SDK does `for idTorp in lIncomingTorpIDs` and dict-keys them, so the
    # result must be a concrete iterable of ints (a _Stub loops forever).
    ship = _ship(0, 0, 0)
    _torp((0, 100, 0), (0, -50, 0))
    ids = App.AIScriptAssist_GetIncomingTorpIDsInSet(ship, None, 18.0, NULL_ID, 0)
    assert list(ids) == [i for i in ids]
    assert all(isinstance(i, int) for i in ids)


def test_get_incoming_ids_returns_a_mutable_list():
    # ConditionIncomingTorps.py:166 stores the return value as
    # self.liIncoming and then .append()s (:270) / .remove()s (:278) on it
    # from EnteredSet/ExitedSet. A tuple raised AttributeError on every
    # torpedo entering the set (swallowed by the event dispatcher), so the
    # condition never tracked torps that spawned after SetupInitialState.
    ship = _ship(0, 0, 0)
    _torp((0, 100, 0), (0, -50, 0))
    ids = App.AIScriptAssist_GetIncomingTorpIDsInSet(ship, None, 18.0, NULL_ID, 0)
    ids.append(999)
    ids.remove(999)
    assert isinstance(ids, list)


# ── The firing-object match filter (param 4 / param 5) ───────────────────────

def test_source_filter_matches_only_the_named_firing_object():
    ship = _ship(0, 0, 0)
    attacker = _ship(0, 500, 0)
    bystander = _ship(500, 0, 0)
    from_attacker = _torp((0, 100, 0), (0, -50, 0), source=attacker)
    from_bystander = _torp((50, 0, 0), (-50, 0, 0), source=bystander)

    ids = App.AIScriptAssist_GetIncomingTorpIDsInSet(
        ship, None, 18.0, attacker.GetObjID(), 1)

    assert from_attacker.GetObjID() in ids
    assert from_bystander.GetObjID() not in ids


def test_source_filter_armed_but_unresolved_id_matches_nothing():
    # Named source that has not spawned yet: iFiringObjectID stays NULL_ID
    # while the filter is armed. SetupInitialState:162 declines to count in
    # exactly this case, so we report nothing.
    ship = _ship(0, 0, 0)
    attacker = _ship(0, 500, 0)
    _torp((0, 100, 0), (0, -50, 0), source=attacker)  # a real, closing torp
    ids = App.AIScriptAssist_GetIncomingTorpIDsInSet(ship, None, 18.0, NULL_ID, 1)
    assert list(ids) == []


# ── Torpedo_Cast: real torps in, ships/None out ──────────────────────────────

def test_torpedo_cast_recognizes_real_torpedo():
    torp = _torp((0, 0, 0), (0, 0, 0))
    assert App.Torpedo_Cast(torp) is torp


def test_torpedo_cast_rejects_ship_and_none():
    ship = _ship(0, 0, 0)
    assert App.Torpedo_Cast(ship) is None
    assert App.Torpedo_Cast(None) is None


# ── Torpedo_GetObjectByID ────────────────────────────────────────────────────

def test_torpedo_get_object_by_id_finds_registered_torp():
    torp = _torp((0, 0, 0), (0, 0, 0))
    assert App.Torpedo_GetObjectByID(None, torp.GetObjID()) is torp


def test_torpedo_get_object_by_id_unknown_and_none_return_none():
    assert App.Torpedo_GetObjectByID(None, 9999999) is None
    assert App.Torpedo_GetObjectByID(None, None) is None


# ── GetVelocityTG must hand back a COPY (SDK mutates it in place) ─────────────

def test_torpedo_get_velocity_tg_returns_a_copy():
    # SDK EvadeTorps.UpdateTorpInfo:114-115 does
    #   vVelocity = pTorp.GetVelocityTG(); vVelocity.Subtract(pShip...)
    # If GetVelocityTG returned the live vector, that Subtract would corrupt
    # the torpedo's real velocity.
    torp = _torp((0, 0, 0), (1.0, 2.0, 3.0))
    v = torp.GetVelocityTG()
    v.Subtract(TGPoint3(1.0, 2.0, 3.0))
    assert (_sm.get(torp, '_velocity').x, _sm.get(torp, '_velocity').y, _sm.get(torp, '_velocity').z) == (1.0, 2.0, 3.0)


# ── Frames: a torpedo in another frame is never incoming ─────────────────────

def test_a_torpedo_in_another_frame_is_never_incoming():
    from tests.helpers.mapped_regions import load_region
    App.g_kSetManager._sets.clear()
    try:
        ona1 = load_region("Ona", "Ona1")
        qb = App.SetClass_Create()
        App.g_kSetManager.AddSet(qb, "QuickBattle")
        observer = _ship(0, 0, 0)
        ona1.AddObjectToSet(observer, "Observer")
        shooter = _ship(0, 100, 0)
        qb.AddObjectToSet(shooter, "Shooter")
        # At the observer's numeric position+100 on +Y, closing at 50 GU/s:
        # ETA 2 s by raw numbers -- but QuickBattle is its own frame.
        torp = _torp((0, 100, 0), (0, -50, 0), source=shooter)
        assert torp.GetContainingSet() is qb
        # The one-torpedo test (the C torpedo_is_incoming, SDK
        # ConditionIncomingTorps' entry point): not incoming.
        assert App.AIScriptAssist_TorpIsIncoming(
            observer, torp, 100.0, App.NULL_ID, 0) == 0
        # The incoming table's answer (also C) agrees.
        assert torp.GetObjID() not in projectiles.incoming_ids(
            observer, 100.0, App.NULL_ID, False)
    finally:
        App.g_kSetManager._sets.clear()
