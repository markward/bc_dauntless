"""Make objects row-less in a test (native App layer Stage 3e; our design).

`native_combat._drop` is gone (Stage 3e spec §4): in the engine nothing can
take one object's row away. The one way left to a row-less object is a
test's: `forget_rows()` before a `combat_clear()` (the conftest's wipe).
`forget_row(*objs)` does exactly that wipe, then gives every OTHER object
that had a row a fresh one and makes the mirror live again (resync pushes
them all, sets first), so only `objs` are left without a row. Their owned
values were handed back to their `__dict__` (hand_back_owned). Counters
are kept. Every handle changes: read one only after the call.

Tests using it exercise a row-less path; Stage 3e Task 6 turns the Python
fallbacks among those into counted refusals, so they say "row-less via
forget_rows (3e Task 6)" where they call it.
"""
import _dauntless_host as _h

from engine.appc import native_combat as nc


def forget_row(*objs) -> None:
    nc.drain()
    if not nc._kind_ids:
        nc._kind("Object")              # fills the kind table
    names = {v: k for k, v in nc._kind_ids.items()}
    keep = [(names[h >> nc._KIND_SHIFT], o)
            for h, o in list(nc._registry.items())
            if o.__dict__.get("_nslot") == h
            and not any(o is x for x in objs)]
    audit = nc._audit
    nc.forget_rows()
    _h.combat_clear()
    nc._profiles.clear()                # their rows went with the clear
    # Registered with the mirror off, then made live: resync pushes every
    # row once all have handles (a ref pushed before its referent had a
    # row would read -2).
    nc._enabled = False
    nc._audit = False
    for kind, o in keep:
        nc.register(o, kind)
    nc._go_live()
    nc._audit = audit
    # The torpedo table was emptied (forget_rows): rows again for the
    # torpedoes in flight, as K3's next read would make them.
    from engine.appc import projectiles
    nc.torpedo_table_rebuild(projectiles._active)
