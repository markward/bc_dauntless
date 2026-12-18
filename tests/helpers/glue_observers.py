"""TEST-ONLY seams for the AI glue the native walk calls directly (Ruling
OVR-1 slice 3, Mark's option A: native code never consults a patch of an
``ai_driver`` name; a Python caller still sees one).

A spy or a stand-in that must see the WALK's call of
``_ensure_select_target_initialized`` goes through its C observer
(``_dauntless_host.ai_set_ensure_select_observer``, fire_ai_done's seam),
never ``monkeypatch.setattr(ai_driver, ...)``; so does one of the walk's
``_sync_fire_script_target_subsystem`` (``fire_sync_set_observer``, OVR-1
slice 3e). Inside an AI walk recording
(``tests.helpers.ai_walk_vectors.run_scene``) the recorder holds the
observer slots: a scene there uses ``ai_walk_vectors.select_stand_in`` /
``sync_stand_in``.
"""
import _dauntless_host as _h


def observe_select(fn):
    """Install ``fn(inst, body)`` in place of the C body of every
    ``_ensure_select_target_initialized`` call (the walk's SelectTarget gate
    and Python callers of the binding); ``body(inst)`` runs the body. The
    conftest per-test reset clears it (``None`` clears it now)."""
    _h.ai_set_ensure_select_observer(fn)


def observe_sync(fn):
    """Install ``fn(inst, body)`` in place of the C body of every FireScript
    target-subsystem sync (the walk's preprocess step and Python callers of
    the binding); ``body(inst)`` runs the body. The conftest per-test reset
    clears it (``None`` clears it now)."""
    _h.fire_sync_set_observer(fn)
