"""Run test Python while the write applier stores one field.

A kernel session's logged writes are applied by the binding
(native/src/host/combat_write_apply.h) through the applier context
native_combat._applier_context builds from ``native_combat._quiet_setter``.
Until Stage 3b the Python those writes ran was weapon sleep's wake
(passive_state.wake, a WAKE-kind field's hook), and the delivery tests used
it to raise or re-enter mid-delivery. Weapon sleep is deleted (spec
2026-11-13 §3.4), so a test that needs Python to run there wraps the quiet
setter of `field` instead: its apply kind becomes PYTHON, and the binding
calls ``hook(obj, value)`` right after the store, exactly where the wake ran.

    real = hook_quiet_write(mp, "_charge_level", hook)
    ...
    mp.setattr(native_combat, "_quiet_setter", real)     # unhook

The applier context notices the replaced ``_quiet_setter`` and rebuilds its
kinds mapping (``_ApplyKinds.source``), so the hook takes effect at the next
session and goes with the restore.
"""
from engine.appc import native_combat


def hook_quiet_write(mp, field, hook):
    """Wrap native_combat._quiet_setter so the quiet write of `field` (any
    class) runs `hook(obj, value)` after its store. Returns the real
    _quiet_setter, for the caller's restore."""
    real = native_combat._quiet_setter

    def quiet_setter(cls, name):
        setter, kind = real(cls, name)
        if name != field:
            return setter, kind

        def hooked(obj, value, _store=setter):
            _store(obj, value)
            hook(obj, value)
        return hooked, kind

    mp.setattr(native_combat, "_quiet_setter", quiet_setter)
    return real
