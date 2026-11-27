"""The deleted native_combat._push_all / _push_extras / _ai_kinds, frozen
VERBATIM from f42cdebd1 (CC-2): THE PUSH is C since T20 slice 20-Z
(native/src/host/row_register.h, statement for statement with these). The
frozen articulation oracle (tests/helpers/oracle_articulation.py) re-pushes
a subsystem's row after a raise through it, as the deleted native_
subsystems._resync did, and tests/unit/test_subsystem_stage_events.py pins
that a re-push changes nothing. The bindings it calls are the C bodies the
C push calls. A TEST helper: nothing in the engine imports it.
"""
import _dauntless_host as _h

from engine.appc.native_combat import push_ammo_launch, push_player
from engine.appc.native_combat import push_set_frame

_KIND_SHIFT = _h.COMBAT_KIND_SHIFT


#: The kind ids, read once at import (the deleted `_kind_ids` cache: the
#: deleted `_kind` called combat_kinds only on its first miss).
_KIND_IDS = dict(_h.combat_kinds())


def _kind(name):
    return _KIND_IDS[name]


_ai_row_kinds: list = []


def _ai_kinds() -> list:
    """[AiNode kind id, Condition kind id]."""
    kinds = _ai_row_kinds
    if not kinds:
        kinds[:] = (_kind("AiNode"), _kind("Condition"))
    return kinds


def _push_extras(obj, h) -> None:
    # The row's class facts, then a ship's pose table (C: class_facts.h;
    # the deleted `_flags` loop and its pose table push, T20 slice 20-G5a).
    _h.class_facts_write(obj, h)
    k = h >> _KIND_SHIFT
    ai_node, condition = _ai_kinds()
    if k == ai_node or k == condition:
        return      # an AI row has no extras past its flags
    if k == _kind("Object"):
        # Articulation's inputs (Stage 3c Task 11): the severed parts, and
        # the player handle when this row is the player's. The leaf and the
        # pose state are the record's members (C runtime phase 2 Task 16):
        # a parked record moved into the row with them (objects_native.cc
        # unpark).
        _h.part_push_art_detached(obj)
        if obj is _h.player_current() and _h.handle_of(obj) is not None:
            push_player()
    elif k == _kind("Subsystem"):
        # A pulse cannon's module params are pushed by _push_all AFTER the
        # fields (Stage 7b Task 2): the module is named by `_property`,
        # row-owned, which reads its row's None until its own push.
        # (A subsystem's watchers and a pulse cannon's charge watcher are
        # their records' state: C runtime phase 2 Task 10 fix round 1 and
        # Task 11, ruling T10-2. Nothing to push here.)
        pass
    elif k == _kind("Set"):
        # The set's contact ids (si::write_contacts: the deleted
        # push_set_members' one call), then its frames.
        _h.set_index_write_contacts(obj)
        push_set_frame(obj)
    elif k == _kind("Ammo"):
        push_ammo_launch(obj)


def _push_all(obj, h) -> None:
    """What row `h` of `obj` holds that is no record member: its class
    flags (_push_extras), the handles its record's references re-derive
    from their kept referents, and a pulse cannon's launch parameters. (No
    field is pushed from a descriptor: none is left, T20 slice 20-G1.)"""
    _push_extras(obj, h)
    if _h.handle_of(obj) is not None:
        k = h >> _KIND_SHIFT
        # The AI kinds first (resolved once): an AI row looks up no other
        # kind (spec 2026-11-05 §3.2 item 3, as _push_extras).
        if k not in _ai_kinds() and k == _kind("Object"):
            # The native record's containing set (C runtime phase 2 Task 8,
            # objects_native.h): its handle re-derived from the kept set now
            # that every pending row exists (Sets first), as the deleted
            # OwnedRef's push resolved it.
            _h.object_refresh_containing_set(obj)
            # The ship's row-backed references likewise (C runtime phase 2
            # Task 13 fix round 1, ships_native.h): from their keeps.
            _h.ship_refresh_refs(obj)
        elif (h >> _KIND_SHIFT) == _kind("Subsystem"):
            # A subsystem's references (C runtime phase 2 Task 9,
            # subsystems_native.h): their handles re-derived from the kept
            # referents, as the deleted OwnedRef / OwnedRefList pushes did.
            _h.subsystem_refresh_refs(obj)
    # A pulse cannon's projectile module, read through its `_property`
    # (row-owned since Stage 7b Task 2: the row holds it only from its own
    # push above, so this runs after the fields, never in _push_extras).
    # An AI row is decided by its own kind first: it looks up no other kind
    # (Stage 5c, spec §3.2 item 3; test_ai_tree_construction_calls).
    if (_h.handle_of(obj) is not None and (h >> _KIND_SHIFT) not in _ai_kinds()
            and (h >> _KIND_SHIFT) == _kind("Subsystem")
            and _h.weapon_kind_of_class(type(obj)) == 6):
        _h.launch_push_pulse(obj)


