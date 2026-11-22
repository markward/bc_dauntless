"""THE FROZEN ORACLE of the Stage 4a slot getters (native App layer Stage 4a,
Task 3; spec docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-
design.md §2.4-§2.5 and §4).

Copies, as they stood when Stage 4a deleted them, of the one-line Python
bodies that are now C method descriptors (engine/appc/c_getters.py), and of
``UtopiaModule.GetGameTime``. For the differential
(tests/unit/test_stage4a_getter_differential.py) only: nothing in the engine
reads this file.

``GETTERS`` names each one as ``(module, class, method, attribute)``; the
body is ``return self.<attribute>``, written out below as it was, the read
going through tests/helpers/state_probe (today that same attribute read; C
runtime phase 2 Task 1: the task that moves a field repoints the probe).
"""
from __future__ import annotations

import types

from tests.helpers import state_probe

#: (module, class name, method name, attribute it returns), in the order
#: the Python install table held them (the table is C's since C runtime
#: phase 2 Task 6: native/src/host/methods/<family>.def).
GETTERS = (
    ("engine.core.ids", "TGObject", "GetObjID", "_obj_id"),
    ("engine.appc.events", "TGEvent", "GetEventType", "_event_type"),
    ("engine.appc.events", "TGEvent", "GetDestination", "_destination"),
    ("engine.appc.events", "TGEvent", "GetSource", "_source"),
    ("App", "_TGTypedEvent", "GetEventType", "_event_type"),
    ("App", "_TGTypedEvent", "GetDestination", "_destination"),
    ("App", "_TGTypedEvent", "GetSource", "_source"),
    ("engine.appc.objects", "ObjectClass", "GetContainingSet",
     "_containing_set"),
    ("engine.appc.ships", "ShipClass", "GetAI", "_ai"),
    ("engine.appc.ships", "ShipClass", "GetShields", "_shield_subsystem"),
    ("engine.appc.ships", "ShipClass", "GetHull", "_hull"),
    ("engine.appc.ships", "ShipClass", "GetCloakingSubsystem",
     "_cloaking_subsystem"),
    ("engine.appc.ships", "ShipClass", "GetTarget", "_target"),
    # ArtificialIntelligence.GetShip left this table with C runtime phase 2
    # Task 17: a METHOD of the native AI node now (methods/ai.def), its
    # `_ship` a C member; tests/unit/test_ai_native_objects.py pins it.
    # Torpedo.GetDamage became a slot getter in Stage 7b Task 5 (review M1):
    # its entry is in native/src/host/methods/projectile.def.
    ("engine.appc.projectiles", "Torpedo", "GetDamage", "_damage"),
    # TGTimerManager.get_time left the slot getters in Stage 8a (Task 8a.3):
    # it is a fixed C getter over the manager's native timer table now
    # (native/src/host/methods/timer.def; pinned by the recorded timer
    # vectors since the timer oracle retired at Stage 8.end).
)


# ── The bodies, as they were ────────────────────────────────────────────────

def TGObject_GetObjID(self) -> int:
    return state_probe.read(self, "_obj_id")


def TGEvent_GetEventType(self) -> int:
    return state_probe.read(self, "_event_type")


def TGEvent_GetDestination(self):
    return state_probe.read(self, "_destination")


def TGEvent_GetSource(self):
    return state_probe.read(self, "_source")


# App.py's _TGTypedEvent: the same three bodies.
def _TGTypedEvent_GetEventType(self):
    return state_probe.read(self, "_event_type")
def _TGTypedEvent_GetDestination(self):
    return state_probe.read(self, "_destination")
def _TGTypedEvent_GetSource(self):
    return state_probe.read(self, "_source")


def ObjectClass_GetContainingSet(self):
    return state_probe.read(self, "_containing_set")


def ShipClass_GetAI(self):
    return state_probe.read(self, "_ai")


def ShipClass_GetShields(self):
    return state_probe.read(self, "_shield_subsystem")
def ShipClass_GetHull(self):
    return state_probe.read(self, "_hull")


def ShipClass_GetCloakingSubsystem(self):
    return state_probe.read(self, "_cloaking_subsystem")


def ShipClass_GetTarget(self):
    return state_probe.read(self, "_target")


# Stage 7b Task 5: Torpedo.GetDamage, verbatim (also frozen in
# tests/helpers/oracle_app_getters.TORPEDO_GETTERS).
def Torpedo_GetDamage(self) -> float:
    return state_probe.read(self, "_damage")


def body(class_name: str, method_name: str):
    """The frozen body of `class_name.method_name`."""
    return globals()["%s_%s" % (class_name, method_name)]


# App.py's UtopiaModule.GetGameTime, compiled against App's own globals so
# its `g_kTimerManager` is a LOAD_GLOBAL there, as the deleted method's was
# (a NameError, not an AttributeError, when the global is missing).
_GET_GAME_TIME_SOURCE = """
def GetGameTime(self) -> float:
    return g_kTimerManager.get_time()
"""


def game_time_body(app_module):
    """``UtopiaModule.GetGameTime`` as it was, its globals App's dict."""
    code = compile(_GET_GAME_TIME_SOURCE, app_module.__file__, "exec")
    fn_code = next(c for c in code.co_consts if isinstance(c, types.CodeType))
    return types.FunctionType(fn_code, app_module.__dict__, "GetGameTime")
