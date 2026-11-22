"""Frozen oracles for the SelectTarget / AvoidObstacles glue: the engine's
``GetTargetRating`` and ``TestCourseOverride`` wrappers and the
``_native_test_course_override`` body. A TEST ORACLE, not engine code.

C runtime phase 2 Task 18 (spec docs/superpowers/specs/2026-11-21-c-
runtime-phase2-native-objects-design.md; plan Task 18) moved these bodies
into C (native/src/host/host_bindings.cc, namespace ``ppentry``:
``make_target_rating`` and ``make_test_course_override``) and deleted the
Python; this file keeps them, and tests/unit/test_preprocessor_entries.py
proves the C against them.

VERBATIM as of 975819b7a (engine/appc/ai_optimized.py):
  * ``_bindings`` (:425) and ``_BINDINGS`` (:422);
  * ``_native_test_course_override`` (:433-489);
  * the ``TestCourseOverride`` closure of ``_phased_avoidance_class``
    (:527-539), kept inside :func:`course_override` (its ``non_lethal``
    is the factory's argument);
  * the ``GetTargetRating`` closure of ``_native_select_class`` (:904-922),
    kept inside :func:`target_rating` (its ``base`` is the factory's
    argument).
Module globals the bodies read are the LIVE engine's (``App``,
``ai_native``, the surface decisions ``_avoid_surface_is_stock`` /
``_select_surface_app`` and the method tuples of ai_optimized), read at
call time, so a change to the stock rule reaches both sides.

One difference is deliberate and is the rule the C follows (programme spec
§3.2, method_table.h THE RULE): the oracle calls every App method by
attribute, so a Python patch or override of one (GetRadius,
GetShieldPercentage, ...) is seen here and NOT by the C. The differentials
run on unpatched scenes; the rule is pinned by its own tests.
"""
import App

from engine.appc import ai_native
from engine.appc import ai_optimized


def _avoid_surface_is_stock(node):
    return ai_optimized._avoid_surface_is_stock(node)


def _select_surface_app(base):
    return ai_optimized._select_surface_app(base)


_AVOID_METHODS = ai_optimized._AVOID_METHODS
_SELECT_METHODS = ai_optimized._SELECT_METHODS


#: The host's bindings, looked up on the first native call (the host module
#: is not importable when this module is): [avoid scan, target rating].
#: FireScript's Update is the host's own callable (_non_lethal_class).
_BINDINGS = [None]


def _bindings():
    b = _BINDINGS[0]
    if b is None:
        import _dauntless_host as h
        b = _BINDINGS[0] = (h.combat_ai_avoid_scan, h.combat_ai_target_rating)
    return b


def _native_test_course_override(self):
    """AvoidObstacles.TestCourseOverride (AI/Preprocessors.py:1713-1767),
    statement for statement, with the loop native."""
    # Get our ship...
    pShip = self.pCodeAI.GetShip()
    if (pShip == None):                              # noqa: E711 (SDK spelling)
        return (None, None)

    pSet = pShip.GetContainingSet()
    if (pSet == None):                               # noqa: E711
        return (None, None)

    # Predict our location in the near future...
    vPredictedLocation = pShip.GetPredictedPosition(
        pShip.GetWorldLocation(),
        pShip.GetVelocityTG(),
        pShip.GetAccelerationTG(),
        self.fPredictionTime)

    # Figure out how far that is from us...
    vDiff = App.TGPoint3()
    vDiff.Set( vPredictedLocation )
    vDiff.Subtract( pShip.GetWorldLocation() )
    fDistance = vDiff.Length()

    fPersonalSpaceRadius = pShip.GetRadius() * self.fPersonalSpace
    fCheckRadius = fDistance + fPersonalSpaceRadius
    if fCheckRadius < self.fMinimumRadius:
        fCheckRadius = self.fMinimumRadius

    pProxManager = pSet.GetProximityManager()
    lAvoidObjects = []
    if (pProxManager != None):                       # noqa: E711
        pObjectIter = pProxManager.GetNearObjects( vPredictedLocation, fCheckRadius )
        # None, with nothing walked, when the ship or this node's parameters
        # are not native reads. The handle is the engine's _ProximityIteration
        # (GetNearObjects is App code): one that is not raises TypeError here
        # rather than falling back to the SDK loop (the Appc contract; Stage
        # 4b spec 2026-11-15 §2.5, our design).
        scan = (_BINDINGS[0] or _bindings())[0]
        found = scan(self, pShip, fPersonalSpaceRadius, pObjectIter)
        if found is not None:
            ai_native.note("avoid", "native")
            lAvoidObjects = found
            ai_native.count("avoid", "avoided", len(lAvoidObjects))
        else:
            # A ship or parameters the scan cannot read: the SDK loop.
            ai_native.note("avoid", "python", "no_mirror")
            pObject = pProxManager.GetNextObject( pObjectIter )
            while (pObject != None):                 # noqa: E711
                if pObject.GetObjID() != pShip.GetObjID():
                    if self.NeedToAvoid( pShip, fPersonalSpaceRadius, pObject ):
                        lAvoidObjects.append( pObject )
                pObject = pProxManager.GetNextObject( pObjectIter )
        pProxManager.EndObjectIteration( pObjectIter )

    return self.AvoidObjects( pShip, lAvoidObjects )


def course_override(non_lethal):
    """The frozen ``TestCourseOverride`` of the Phased class whose non-lethal
    class is `non_lethal`."""

    def TestCourseOverride(self):
        """The SDK's TestCourseOverride with its obstacle loop native, for a
        stock instance (_native_test_course_override); otherwise the SDK's
        own, resolved at call time so a patch is seen."""
        if not (ai_native.preprocessor_is_stock(self, "AvoidObstacles",
                                                _AVOID_METHODS)
                and _avoid_surface_is_stock(self)):
            ai_native.note("avoid", "python", "not_stock")
            return non_lethal.TestCourseOverride(self)
        # Counts itself: native only where the scan runs (early returns
        # count nothing).
        return _native_test_course_override(self)
    TestCourseOverride._dauntless_native_entry = True
    return TestCourseOverride


def target_rating(base):
    """The frozen ``GetTargetRating`` of the engine SelectTarget class over
    the SDK class `base`."""

    def GetTargetRating(self, pTarget):
        """The SDK's GetTargetRating, native for a stock instance."""
        app = None
        if ai_native.preprocessor_is_stock(self, "SelectTarget",
                                           _SELECT_METHODS):
            app = _select_surface_app(base)
        if app is None:
            ai_native.note("select", "python", "not_stock")
            return base.GetTargetRating(self, pTarget)
        rating = (_BINDINGS[0] or _bindings())[1](self, pTarget, app)
        if type(rating) is float:
            ai_native.note("select", "native")
            return rating
        if type(rating) is int:            # the SDK's -1: no ship (uncounted)
            return rating
        # A call the native path cannot answer exactly: the SDK's, whole.
        ai_native.note("select", "python", rating)
        return base.GetTargetRating(self, pTarget)
    GetTargetRating._dauntless_native_entry = True
    return GetTargetRating
