"""The host calls one stock AI tree's construction makes (native App layer
Stage 6a Task 2; spec
docs/superpowers/specs/2026-11-17-native-app-stage6a-ai-dips-design.md
§3.2).

Stage 6a makes AI row registration cheaper (``available()``'s True reused
per ``_h`` object while its attributes stay as they were,
``_owned_fields_of`` cached per class, AiNode and Condition rows tested
first in ``_flags`` / ``_push_extras``) and must not change a single host
call. This pins them: one stock ``AI.Compound.FedAttack``
tree built through ``sdk_ai_world`` and its BuilderAI activation run, with
``native_combat._h`` wrapped in a recorder that logs every CALL (an attribute
read such as ``hasattr`` is not a call and is not logged). The fixture was
recorded on the code before the change (base db387fb59).

Normalised so the record is a fact of the tree, not of the process: a row
handle is ``h<n>`` by first appearance, a field id its field name, a kind id
its kind name, an object its type name, an int that is an address (an
``id()``) ``<addr>``, a method-name id its name (``method:<name>``), and
``combat_register``'s Object arguments past the
kind (transform slot, object id, address) are dropped. Our design: a test
pin, not BC behaviour.

Stage 9+10 Task A3 records engine.appc.ai's `_h` too: an AI node's or a
condition's row is now ONE ``ai_node_init(obj, ship)`` /
``condition_init(obj)`` call there (normalised as the object's type name,
the ship's type name and the handle), no combat_register.

Stage 9+10 Task B5 records the AI tree mutators' single calls there too
(``ai_add_child``, ``ai_set_contained``, ``ai_add_condition``,
``ai_set_script_instance``, ``ai_set_preprocessing``: the node as its
handle, each object argument as its handle or type name), and the
BuilderAI activation, whose body is C, makes no ``_h`` call of its own.

Stage 9+10 Task B6 records the id calls (native/src/host/ai_ids.h): each
AI node's ``ai_id_init(node)`` (the old ``_allocate_id``, the last
statement of its base constructor) right after its ``ai_node_init``, and
each ConditionScript's ``condition_script_id_bind(cond)`` (the old
``ConditionScript._registry`` store) right after its ``condition_init``
(which now makes the condition's object id too: no call of its own). The
pin checks exactly those, and that the sequence WITHOUT them is the one
recorded before B6 (its digests unchanged).

Stage 7e Task 2 added ONE call per row, its token (which replaced its
``weakref.finalize``): ``combat_row_token(h)`` right after its
``combat_register``, or for an ObjectClass ``combat_row_token(-1, slot)``
right before it (made at construction; registration sets the handle into
it, no call). Its transform-slot arguments are dropped, as
``combat_register``'s are.

Stage 7e Task 3 merged the row -> object entries into ONE native table:
the token call makes the row's entry too (``combat_row_token(h, -1, -1,
obj)``), so an AI row's ``aitree_bind_row`` is gone, and an ObjectClass
row (whose token already exists) makes its entry with ONE
``combat_row_bind(h, obj)`` right after its ``combat_register``. The pin
checks exactly those, and that the sequence WITHOUT the token and bind
calls is the one recorded before Task 3 WITHOUT its ``aitree_bind_row``
calls (that digest was computed from the Task 2 code, 2cf0533de, whose
sequence still matched the original recorded digest f52e00...dbee).

C runtime phase 2 Task 5 deleted the token: the object's native base
carries the handle and frees the row (native/src/host/native_base.h). An
ObjectClass's base takes its transform slot in its own constructor (no
call of native_combat's), and EVERY registered row is bound with ONE
``combat_row_bind(h, obj)`` right after its ``combat_register``. The
handle reads (``handle_of``, formerly instance-dict reads the recorder
never saw) are left out. The sequence WITHOUT the bind calls is the one
recorded before (its digests unchanged).

T20 slice 20-E made registration ONE C call (``native_combat.register`` is
``_dauntless_host.native_register``, native/src/host/row_register.h), so a
row's ``combat_register``, ``combat_row_bind``, ``set_index_set_handle``
and (an Object's) ``render_roster_rehandle`` are no longer calls through
``native_combat._h``: C makes them. The recorder logs each registration
that made a row as ONE ``native_register`` entry (a spy on the name the
constructors call, at the registration's start). No digest was recorded
again: with each entry put back as the calls the deleted Python made
(``_registration_as_python``), the sequence is the one pinned before, call
for call, and every digest below is asserted on that form.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import collections
import gc
import hashlib
import re

import pytest

from engine.appc import ai
from engine.appc import ai_driver
from engine.appc.ai import PlainAI, TGCondition
from engine.appc import native_combat as nc
from tests.helpers import oracle_push_all
import _dauntless_host as _host  # the real one (`nc._h` is recorded)
from tests.helpers import oracle_class_facts
from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields


class _Recorder:
    """`real` with every call logged as (name, args, result)."""

    def __init__(self, real):
        self._real = real
        self.calls = []

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if not callable(attr):
            return attr
        calls = self.calls

        real = self._real

        def call(*args, **kwargs):
            assert not kwargs, name
            result = attr(*args)
            if name == "part_push_art_detached":
                # What C WROTE, read at the call (T20 slice 20-Xb fix round
                # 1; 20-I3b review X m-10 / Y M-5): the Object row's severed
                # names as the push left them, never rebuilt later.
                h = real.handle_of(args[0])
                written = (tuple(real.combat_dump(h)["art_detached"])
                           if isinstance(h, int) and (h >> nc._KIND_SHIFT)
                           == nc._kind("Object") else None)
                calls.append((name, args, (result, written)))
                return result
            if name == "class_facts_write":
                # The row's facts as C WROTE them, read at the call (T20
                # slice 20-Xb fix round 1; 20-G5a review X M-5): the
                # normaliser checks them against the oracle's values.
                calls.append((name, args, (result, real.combat_dump(args[1]))))
                return result
            calls.append((name, args, result))
            return result
        return call


_FIELD_CALLS = ("combat_set_", "combat_push_", "combat_get_")
#: Stage 9+10 Task B5: the AI tree mutators' single calls (engine.appc.ai's
#: `_h`; native/src/host/ai_mutators.h).
_MUTATOR_CALLS = ("ai_add_child", "ai_set_contained", "ai_add_condition",
                  "ai_set_script_instance", "ai_set_preprocessing")
#: Stage 9+10 Task B6: the id calls (engine.appc.ai's `_h`;
#: native/src/host/ai_ids.h), each naming its node's / condition's row.
_ID_CALLS = ("ai_id_init", "condition_script_id_bind")


def _normalise(calls):
    kinds = {v: k for k, v in nc._kind_ids.items()}
    handles = {}

    def handle(v):
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return handles.setdefault(v, "h%d" % len(handles))
        return v

    def value(v):
        if isinstance(v, bool) or v is None or isinstance(v, (float, str)):
            return v
        if isinstance(v, int):
            return "<addr>" if v > 1 << 32 else v
        if isinstance(v, (list, tuple)):
            return tuple(value(x) for x in v)
        if isinstance(v, type):
            return "type:" + v.__name__
        return type(v).__name__

    def obj(v):
        # An object argument: its row's handle, else its type name.
        h = handle_of(v)
        return handle(h) if isinstance(h, int) else value(v)

    out = []
    for name, args, result in calls:
        if name in ("handle_of", "player_current"):
            # A handle read (an instance-dict read before Task 5); the
            # current game's player field (T20 slice 20-I3b: the deleted
            # native_combat._current_player made no host call).
            continue
        if name == "part_push_art_detached":
            # T20 slice 20-I3b: the severed names' push is C (part_slots.h),
            # ONE entry; put back as the deleted Python's call: for an Object
            # row, combat_set_art_detached(h, [str(n) for n in names]).
            # The names are the ones C wrote at the call (the recorder's
            # read), never the object's dict at normalise time.
            result, written = result
            h = handle_of(args[0])
            if isinstance(h, int) and (h >> nc._KIND_SHIFT) == nc._kind(
                    "Object"):
                out.append(("combat_set_art_detached", handle(h),
                            tuple(written), value(result)))
            continue
        if name == "class_facts_write":
            # T20 slice 20-G5a: the class facts are C (class_facts.h), ONE
            # entry in `_push_extras`' first statement; put back as the
            # deleted `_flags` made them: an Object row's arriving read,
            # then one combat_set_i per fact, the frozen oracle's dict in
            # its order (an AI row's dict was empty: no call). No ShipClass
            # row is built here (its posed read would come first). The
            # expansion is the DELETED Python's calls, so it keeps the
            # dict's five facts the row no longer holds (T20 slice 20-G5b:
            # nebula_stock, warp_lookup_stock, def_ship_stock,
            # warp_hold_stock, is_warping_stock): the pin is the sequence
            # the C entry replaced, not the row's fields.
            # The VALUES in the pinned sequence are the frozen oracle's,
            # and the facts C wrote are checked against them here, at the
            # call's own row read (T20 slice 20-Xb fix round 1; 20-G5a
            # review X M-5: before, a C mutant writing a wrong fact passed
            # this file; test_class_facts_native's differential pins them
            # too).
            o, h = args
            result, written = result
            facts = oracle_class_facts._flags(o, h)
            held = [k for k in facts if k in written]
            assert held, sorted(facts)
            for k in held:
                assert written[k] == facts[k], (k, written[k], facts[k])
            if "arriving" in facts:
                assert not facts["is_ship_class"], facts
                out.append(("warp_arriving_flag", obj(o),
                            value(facts["arriving"])))
            for k, v in facts.items():
                out.append(("combat_set_i", handle(h), k, value(v), None))
            continue
        if name == "weapon_kind_of_class":
            # T20 slice 20-G5a: the deleted `_weapon_kind` made no host call.
            continue
        if name in _ID_CALLS:
            out.append((name, obj(args[0]), value(result)))
            continue
        if name in _MUTATOR_CALLS:
            # Stage 9+10 Task B5: (name, node, each argument: an object as
            # obj(), anything else as value(), the result).
            out.append((name, obj(args[0]))
                       + tuple(obj(a) if hasattr(a, "__dict__") else value(a)
                               for a in args[1:]) + (value(result),))
            continue
        if name == "combat_register":
            out.append((name, kinds[args[0]], handle(result)))
            continue
        if name == "native_register":
            # T20 slice 20-E: one registration that made a row (the spy's
            # entry): its kind, the object's type name, its row.
            # (+ the part bookkeeping's leaf read and pending mark, as the
            # spy observed them: T20 slice 20-Xb fix round 1.)
            out.append((name, args[1], value(args[0]), obj(args[0]), result))
            continue
        if name == "ai_node_init":
            # Stage 9+10 Task A3: an AI node's whole row in one call.
            out.append((name, value(args[0]), value(args[1]),
                        handle(result)))
            continue
        if name == "condition_init":
            out.append((name, value(args[0]), handle(result)))
            continue
        if name == "combat_row_bind":
            out.append((name, handle(args[0]), value(args[1]),
                        value(result)))
            continue
        if name.startswith(("object_", "ship_")):
            # C runtime phase 2 Task 8: the ObjectClass family's native
            # record calls (objects_native.h), and Task 13 fix round 1's
            # ship reference refresh (ships_native.h): the object's row,
            # the result.
            out.append((name, obj(args[0]), value(result)))
            continue
        if name in ("warp_arriving_flag", "warp_push_arriving"):
            # T20 slice 20-WE: the ship row's arriving flag is C
            # (travel_native.h): the registration plan's read, and the
            # pending push that replaced `combat_set_i <row> arriving`:
            # the ship's row, the result.
            out.append((name, obj(args[0]), value(result)))
            continue
        if name == "art_leaf":
            # C runtime phase 2 Task 16: the ship's hardpoint leaf is a
            # member of its native record (articulation_native.h); the
            # part-slot bookkeeping reads it (a read: the ship, the leaf).
            out.append((name, obj(args[0]), value(result)))
            continue
        if name == "combat_row_object":
            # Stage 7c Task 3: an owned child list's Python read resolves
            # its members' handles (a read, as combat_get_*).
            out.append((name, handle(args[0]), value(result)))
            continue
        if name == "condition_set_active":
            # Stage 9+10 Task B1: TGCondition / ConditionScript SetActive /
            # SetInactive (cond, on, body): the condition's row by handle.
            out.append((name, handle(handle_of(args[0])))
                       + tuple(value(a) for a in args[1:]) + (value(result),))
            continue
        if name == "aitree_set_children":
            # Stage 7c Task 3: a container node's owned `_ais` in one write
            # (h, ids, prios, rebind, old keep, old side list).
            out.append((name, handle(args[0]),
                        tuple(handle(x) for x in args[1]),
                        value(args[2]), args[3], value(args[4]),
                        value(args[5]), value(result)))
            continue
        norm = [value(a) for a in args]
        if name in ("set_index_set_handle", "render_roster_rehandle"):
            norm[1] = handle(args[1])
        elif name == "aitree_kind_of":
            pass
        elif name in ("combat_set_art_leaf", "combat_set_art_detached"):
            norm[0] = handle(args[0])
        elif name.startswith(_FIELD_CALLS):
            # (A generic field-id call -- combat_set_i (h, field id, v) and
            # its kin -- cannot be made any more: the bindings and the field
            # ids went in T20 slice 20-G5b. The pinned sequence's such calls
            # are the class facts' expansion above.)
            raise AssertionError("a generic field call %s" % name)
        else:
            raise AssertionError("unclassified host call %s" % name)
        out.append((name,) + tuple(norm) + (value(result),))
    return out


def _renumbered(seq):
    """`seq` with its handles renumbered by first appearance (a dropped call
    may have named a handle first)."""
    names = {}

    def renum(x):
        if isinstance(x, str) and re.fullmatch(r"h\d+", x):
            return names.setdefault(x, "h%d" % len(names))
        if isinstance(x, tuple):
            return tuple(renum(y) for y in x)
        return x
    return [tuple(renum(x) for x in c) for c in seq]


def _read_free(seq):
    """`seq` without its combat_get_* reads, handles renumbered by first
    appearance (a read may have named a handle first)."""
    return _renumbered([c for c in seq
                        if not c[0].startswith("combat_get_")
                        and c[0] != "combat_row_object"])


def _without_refresh_refs(seq):
    """`seq` without its `ship_refresh_refs` calls (Task 13 fix round 1's),
    handles renumbered by first appearance."""
    return _renumbered([c for c in seq if c[0] != "ship_refresh_refs"])


def _arriving_as_python(seq):
    """`seq` as the deleted Python arriving push made it (T20 slice 20-WE):
    no `warp_arriving_flag` read (the plan's flag was Python), and each
    `warp_push_arriving` the `combat_set_i <row> arriving 0` it replaced
    (no ship of this world arrives). The 20-WE re-pin's evidence."""
    out = []
    for c in seq:
        if c[0] == "warp_arriving_flag":
            assert c[2] == 0, c
            continue
        if c[0] == "warp_push_arriving":
            out.append(("combat_set_i", c[1], "arriving", 0, None))
            continue
        out.append(c)
    return out


def _registration_as_python(seq):
    """`seq` as the deleted Python registration made it (T20 slice 20-E):
    each `native_register` entry the host calls `_register_row` made at
    that place, in its order -- the row, its bind, the set index's handle
    and, for an Object, the render roster's. The 20-E evidence: nothing but
    WHO makes these four calls changed.

    An Object's entry also gets back the part bookkeeping's leaf read
    (the deleted native_combat._part_registered -> _leaf_known ->
    `art_leaf(obj)`, right after the render roster's handle): T20 slice
    20-I3a made it C (part_slots.h registered_c), so it no longer passes
    through `_h`. Its answer was None for every ship of this world (no
    hardpoint leaf at registration): with it put back the sequence is the
    pinned one, call for call (found in T20 slice 20-I3b, which touched
    this file; the pin had been red since 20-I3a's commit C1)."""
    out = []
    for c in seq:
        if c[0] != "native_register":
            out.append(c)
            continue
        _name, kind, type_name, h, observed = c
        out.append(("combat_register", kind, h))
        out.append(("combat_row_bind", h, type_name, None))
        out.append(("set_index_set_handle", type_name, h, None))
        if kind == "Object":
            out.append(("render_roster_rehandle", type_name, h, None))
            # The leaf C READ at the registration (observed, T20 slice
            # 20-Xb fix round 1: no longer synthesised), and the deleted
            # _part_registered's rule on it: the row pending iff its leaf
            # is known.
            leaf, pending = observed
            assert pending == (leaf is not None), (h, leaf, pending)
            out.append(("art_leaf", h, leaf))
    return out


def _sha(seq) -> str:
    """The sha256 of a normalised sequence's repr."""
    return hashlib.sha256(repr(seq).encode()).hexdigest()


def _build_fed_attack(monkeypatch):
    sdk_ai_world.retire_previous_side()
    ships, target = sdk_ai_world.world()
    rec = _Recorder(nc._h)
    monkeypatch.setattr(nc, "_h", rec)
    # The row init is engine.appc.ai's call (Stage 9+10 Task A3).
    monkeypatch.setattr(ai, "_h", rec)
    # Registration is C (T20 slice 20-E): its host calls never pass through
    # `nc._h`. Each one that makes a row is logged as one entry, where it
    # starts (the constructors call `native_combat.register` by name).
    real_register = nc.register

    def register(obj, kind):
        entry = ["native_register", (obj, kind), None]
        rowless = handle_of(obj) is None
        rec.calls.append(entry)
        try:
            return real_register(obj, kind)
        finally:
            if not (rowless and handle_of(obj) is not None):
                rec.calls.remove(entry)         # it made no row
            else:
                if kind == "Object":
                    # The part bookkeeping's leaf read as C made it,
                    # observed at the call (T20 slice 20-Xb fix round 1;
                    # 20-I3b review Y M-5): the leaf it read, and whether it
                    # marked the row pending (registered_c: pending iff the
                    # leaf is known).
                    h = handle_of(obj)
                    entry[2] = (rec._real.test_part_leaf_known(obj),
                                h in rec._real.test_part_state()["pending"])
                # THE PUSH is C since T20 slice 20-Z (row_register.h): its
                # calls no longer pass through `_h`. The deleted Python's
                # calls are put back where it made them, right after the
                # registration: its frozen copy (tests/helpers/
                # oracle_push_all.py) re-pushed through the recorder (every
                # push is idempotent on a pushed row:
                # test_subsystem_stage_events re-push pin).
                frozen_h = oracle_push_all._h
                oracle_push_all._h = rec
                try:
                    oracle_push_all._push_all(obj, handle_of(obj))
                finally:
                    oracle_push_all._h = frozen_h
    monkeypatch.setattr(nc, "register", register)
    gc.collect()
    gc.disable()        # no finaliser of an older object runs in the window
    try:
        build = sdk_ai_world.compound("AI.Compound.FedAttack", "Target")
        builder = build(ships[0], target)
        ai_driver._activate_builder(builder)
    finally:
        gc.enable()
    assert ai_fields.attr(builder, "_activated") and not ai_fields.attr(builder, "_activation_failed")
    seq = _normalise(rec.calls)
    # The log holds every node, and available() stored the recorder: drop
    # both, so retire_previous_side can collect the tree (review M-1).
    rec.calls.clear()
    monkeypatch.setattr(nc, "_h", rec._real)
    monkeypatch.setattr(ai, "_h", rec._real)
    monkeypatch.setattr(nc, "register", real_register)
    nc._forget_available()
    return builder, seq


#: The host calls an AI node's or condition's construction made before C
#: runtime phase 2 Task 17 (its row init, its ids, the mutators, the child
#: list and condition writes): none of them is made any more.
_AI_CALLS = frozenset(_ID_CALLS) | frozenset(_MUTATOR_CALLS) | {
    "ai_node_init", "condition_init", "aitree_kind_of", "aitree_set_children",
    "condition_set_active"}


def test_fed_attack_construction_makes_no_ai_host_call(monkeypatch):
    """C runtime phase 2 Task 17: an AI node's and a condition's record is
    made by its C __init__ and every App method is C, so a stock FedAttack
    tree's construction and its BuilderAI activation make NO `_h` call for
    the AI (the recorded Stage 9+10 sequence's AI calls are gone; the
    tree's App-level shape is held by tests/helpers/p2_ai_scenes.py's
    build_fedattack case), and the ship side's calls are unchanged in
    number: one registration and bind per Object row."""
    builder, seq = _build_fed_attack(monkeypatch)
    try:
        # T20 slice 20-E: registration's four host calls are C's own now --
        # none passes through `_h` -- and each registration is one entry.
        made = collections.Counter(c[0] for c in seq)
        assert not set(made) & {"combat_register", "combat_row_bind",
                                "set_index_set_handle",
                                "render_roster_rehandle"}, made
        assert [c[1] for c in seq if c[0] == "native_register"] == \
            ["Object"] * EXPECTED_COUNTS["combat_register"]
        # Everything below reads the sequence with those calls put back as
        # the deleted Python made them: the pinned one, call for call.
        seq = _registration_as_python(seq)
        names = collections.Counter(c[0] for c in seq)
        assert not set(names) & _AI_CALLS, sorted(set(names) & _AI_CALLS)
        objects = sum(1 for c in seq if c[:2] == ("combat_register", "Object"))
        # C runtime phase 2 Task 8: no ObjectClass family member is pushed
        # generically; each Object row's push ends with its containing-set
        # refresh.
        assert not [c for c in seq if c[0].startswith("combat_set_")
                    and len(c) > 2 and c[2] in FAMILY_FIELDS]
        refreshes = 0
        for i, c in enumerate(seq):
            if c[0] == "object_refresh_containing_set":
                refreshes += 1
                assert seq[i - 1][:2] == ("combat_set_art_detached", c[1]), \
                    seq[i - 1]
                assert c[-1] is None
        assert refreshes == objects
        assert objects == EXPECTED_COUNTS["combat_register"]
        assert names["combat_row_bind"] == objects
        # The ship side, call for call (review Minor 3: its order too).
        assert dict(names) == EXPECTED_COUNTS
        assert (len(seq), _sha(seq)) == (EXPECTED_SEQUENCE_CALLS,
                                         EXPECTED_SEQUENCE_SHA256)
        free = _read_free(seq)
        assert (len(free), _sha(free)) == (EXPECTED_READ_FREE_CALLS,
                                           EXPECTED_READ_FREE_SHA256)
        # The justification of the digest's history, asserted (audit M2):
        # the sequence with Task 13's five refreshes left out.
        bare = _without_refresh_refs(seq)
        assert (len(bare), _sha(bare)) == (EXPECTED_NO_REFRESH_CALLS,
                                           EXPECTED_NO_REFRESH_SHA256)
        # T20 slice 20-WE's re-pin, asserted: with the arriving calls as
        # the deleted Python made them, the sequence is the one pinned
        # before it, call for call.
        old = _arriving_as_python(seq)
        assert (len(old), _sha(old)) == (PRE_WE_SEQUENCE_CALLS,
                                         PRE_WE_SEQUENCE_SHA256)
    finally:
        del builder
        sdk_ai_world.retire_previous_side()


def test_the_pin_lets_go_of_its_tree(monkeypatch):
    """Review M-1: the recorder's log holds every node, and available()'s
    stored verdict held the recorder: after the pin's teardown the tree is
    garbage, as retire_previous_side expects."""
    import weakref
    builder, _seq = _build_fed_attack(monkeypatch)
    ref = weakref.ref(builder)
    del builder
    sdk_ai_world.retire_previous_side()
    gc.collect()
    assert ref() is None


# ── what the cheaper registration may cache (spec §3.2 items 1-2) ────────────

class _FakeHost:
    """A host module: every required binding but `missing`, each attribute
    read counted."""

    def __init__(self, missing=()):
        self._missing = frozenset(missing)
        self.reads = 0

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        self.reads += 1
        if name in self._missing or name not in nc._REQUIRED_BINDINGS:
            raise AttributeError(name)
        return lambda *args: None


def test_available_is_decided_once_per_host_object(monkeypatch):
    fake = _FakeHost()
    monkeypatch.setattr(nc, "_h", fake)
    assert nc.available() is True
    assert fake.reads == len(nc._REQUIRED_BINDINGS)
    fake.reads = 0
    for _ in range(3):
        assert nc.available() is True
    assert fake.reads == 0          # the verdict, without probing again


def test_available_decides_again_for_another_host_object(monkeypatch):
    monkeypatch.setattr(nc, "_h", _FakeHost())
    assert nc.available() is True
    lacking = _FakeHost(missing=(nc._REQUIRED_BINDINGS[7],))
    monkeypatch.setattr(nc, "_h", lacking)
    assert nc.available() is False
    assert lacking.reads > 0
    monkeypatch.setattr(nc, "_h", None)
    assert nc.available() is False
    monkeypatch.setattr(nc, "_h", lacking)
    assert nc.available() is False
    monkeypatch.setattr(nc, "_h", _FakeHost())
    assert nc.available() is True


def test_available_sees_a_binding_deleted_from_the_same_host(monkeypatch):
    """A binding deleted from the host IN PLACE (a stale .so, as
    tests/unit/test_native_k3_dispatch.py does to the real module with
    monkeypatch.delattr): the same object, judged again (the memo's length
    check)."""
    import types
    host = types.SimpleNamespace(
        **{name: (lambda *args: None) for name in nc._REQUIRED_BINDINGS})
    monkeypatch.setattr(nc, "_h", host)
    assert nc.available() is True
    gone = nc._REQUIRED_BINDINGS[11]
    kept = getattr(host, gone)
    delattr(host, gone)
    assert nc.available() is False
    setattr(host, gone, kept)
    assert nc.available() is True


class _CountingHost:
    """A host whose bindings live in its own __dict__ (deletable in place, as
    monkeypatch.delattr does on the real module), each required-binding read
    counted."""

    def __init__(self):
        for name in nc._REQUIRED_BINDINGS:
            setattr(self, name, lambda *args: None)

    def __getattribute__(self, name):
        if name in nc._REQUIRED_BINDINGS:
            d = object.__getattribute__(self, "__dict__")
            d["_reads"] = d.get("_reads", 0) + 1
        return object.__getattribute__(self, name)


def test_a_false_verdict_is_never_reused(monkeypatch):
    """Review I-1: tests/unit/test_native_k3_dispatch.py deletes one binding
    after another from the same module, restoring each in between, with the
    same dict length each time: every False must be probed afresh."""
    host = _CountingHost()
    monkeypatch.setattr(nc, "_h", host)
    a, b = nc._REQUIRED_BINDINGS[0], nc._REQUIRED_BINDINGS[1]
    assert nc.available() is True
    kept_a = host.__dict__.pop(a)
    assert nc.available() is False
    host.__dict__[a] = kept_a           # restored, not asked
    kept_b = host.__dict__.pop(b)
    host.__dict__["_reads"] = 0
    assert nc.available() is False
    assert host.__dict__["_reads"] > 0  # probed, not the last verdict
    host.__dict__[b] = kept_b
    assert nc.available() is True


def test_a_false_verdict_never_hides_a_complete_host(monkeypatch):
    """Same object, same dict length, every binding present again: True."""
    host = _CountingHost()
    host.extra = 1
    monkeypatch.setattr(nc, "_h", host)
    a = nc._REQUIRED_BINDINGS[3]
    kept = host.__dict__.pop(a)
    assert nc.available() is False
    host.__dict__[a] = kept             # restored, not asked
    del host.extra
    assert nc.available() is True


# ── AI rows skip the other kinds' extras (spec §3.2 item 3) ────────────────

@pytest.mark.parametrize("cls", [PlainAI, TGCondition])
def test_an_ai_record_looks_up_no_kind(monkeypatch, cls):
    """An AI node's or condition's record is made by its C __init__ (C
    runtime phase 2 Task 17): no native_combat kind lookup at all, for the
    record or its class facts."""
    assert nc._h.combat_live()
    cls()
    seen = []
    real = nc._kind

    def spy(name):
        seen.append(name)
        return real(name)
    monkeypatch.setattr(nc, "_kind", spy)
    obj = cls()
    assert handle_of(obj) is not None
    assert seen == []


# THE SHIP SIDE OF THE CONSTRUCTION (C runtime phase 2 Task 17 fix round 1,
# review Minor 3). Since Task 17 a FedAttack tree's construction and its
# BuilderAI activation make no AI host call (the test above), so every call
# left is the world's 5 Object rows' (registration, bind, the set index and
# render roster handles, the pushes, the containing-set refresh, the delete
# flag). The history of the AI calls this pin used to count (Stage 7c Task
# 3 through Task 8 fix round 1: 1188 calls, digest bb5503...a006e, then
# 17402689...38f5) is in git; those counts and digests named AI calls only
# Task 17 removed, and were read by nothing after it. Re-pinned here from
# the current sequence: the ship-side counts are Task 8 fix round 1's
# (combat_register, set_index_set_handle, combat_set_f, combat_get_floats,
# combat_set_floats, the articulation and record calls, 5 or their counts
# there), combat_set_i 403 -> 61 and combat_get_scalar 101 -> 2 being the
# AI writes and reads that left, plus the Task 5 / Stage 11+12 D1 calls
# (combat_row_bind, render_roster_rehandle) that pin used to strip first.
# Stable across runs and after tests/integration/test_ai_driver_
# preprocess_arg.py (the method-name table no longer reaches the sequence).
# Re-pinned at C runtime phase 2 Task 10 fix round 1: a subsystem's watcher
# state is its native record's, made and written by C, so the Python
# watcher pushes and row reads are gone -- combat_set_i 61 -> 50 (each
# generator's and plant's watch_ok, each subsystem's two condition-watcher
# check counts), combat_set_f 2 -> 0 (the condition-watcher values),
# combat_get_scalar 2 -> 0, combat_get_floats 72 -> 0 (watcher_row_value)
# and combat_set_floats 18 -> 0 (the watch values and encoded checks).
# Re-pinned at C runtime phase 2 Task 12 slice 4: the rock flag is the
# record's, written by C (rocks_native.h), so native_combat._flags no longer
# pushes is_rock -- combat_set_i 50 -> 45 (one per Object row).
EXPECTED_COUNTS = {
    'combat_register': 5,
    'combat_row_bind': 5,
    'set_index_set_handle': 5,
    'render_roster_rehandle': 5,
    'combat_set_i': 45,
    'art_leaf': 5,
    'combat_set_art_detached': 5,
    'object_refresh_containing_set': 5,
    'ship_refresh_refs': 5,
    'object_delete_me': 5,
    # T20 slice 20-WE: the registration plan's arriving flag read, C.
    'warp_arriving_flag': 5,
}

#: The family's members (C runtime phase 2 Task 8): no combat_set_* names
#: one in an Object row's push.
FAMILY_FIELDS = {
    "_dead", "_dying", "_hidden", "_life_time", "_containing_set", "_radius",
    "_scale", "_velocity", "_velocity_state", "_splash_damage",
    "_splash_damage_radius", "_mass", "_angular_velocity",
    "_angular_velocity_state", "_angular_space", "_angular_space_set",
    "_static", "obj_deleted"}

#: Re-pinned at the lane-B merge (C runtime phase 2 Task 15): Task 16 made
#: the ship's leaf a record member, so the 5 `combat_set_art_leaf` pushes
#: are 5 `art_leaf` reads at the same places (the counts and both lengths
#: unchanged, 195 and 121 calls: one for one); the digests below are that
#: sequence's.
#: The whole normalised sequence (195 calls) and its read-free form (121
#: calls: no combat_get_*, handles renumbered by first appearance), each as
#: the sha256 of its repr: the order of the ship side's calls.
#: Task 10 fix round 1: 195 -> 90 calls (the watcher pushes and reads
#: above); with no combat_get_* left, the read-free form is the sequence.
#: C runtime phase 2 Task 13 fix round 1: 90 -> 95 calls, one
#: `ship_refresh_refs` after each Object row's containing-set refresh (the
#: ship's references re-derived from their keeps); with those five left out
#: the sequence is the 90-call one, digest db09d168b4ca811e02033bb6c4333d334
#: ef0ce3427bd6300917cd8c9f8f6755a, call for call (checked at the change).
#: C runtime phase 2 Task 12 slice 4: 95 -> 90 calls, the five
#: `combat_set_i <row> is_rock 0` pushes gone (the rock flag is written by C,
#: rocks_native.h); with those five put back the sequence is the 95-call
#: one, digest e3996552...4cc6a3, call for call (checked at the change).
#: T20 slice 20-WE (fix round 1): 90 -> 95 calls. The ship row's arriving
#: flag is C (travel_native.h): the registration plan reads it with one
#: `warp_arriving_flag` per Object row (the deleted Python `_arriving_flag`
#: made no host call); a pending push would be `warp_push_arriving` (none
#: is made in this world). With those calls put back as the deleted Python
#: made them the sequence is the 90-call one pinned before, digest
#: 42b00f00...0e52, call for call (asserted: PRE_WE_*).
PRE_WE_SEQUENCE_CALLS = 90
PRE_WE_SEQUENCE_SHA256 = (
    "42b00f003f3c22f4c2157f113d8cc8606fc395859fa62c70d65298b670ff0e52")
EXPECTED_SEQUENCE_CALLS = 95
EXPECTED_SEQUENCE_SHA256 = (
    "d53fcae0c7e7070f3dffe2586e5c05825e173eda4ca5cc2a72b6ba6fd4847f89")
EXPECTED_READ_FREE_CALLS = 95
EXPECTED_READ_FREE_SHA256 = (
    "d53fcae0c7e7070f3dffe2586e5c05825e173eda4ca5cc2a72b6ba6fd4847f89")
#: Checkpoint A sweep (audit M2): the sequence without the five
#: `ship_refresh_refs` calls, asserted, so the history above is checked by
#: the pin and not only by the comment. db09d168 (the 90-call sequence of
#: Task 13 fix round 1) is THIS sequence plus the five `combat_set_i <row>
#: is_rock 0` pushes Task 12 slice 4 removed; it cannot be rebuilt by a
#: filter of today's sequence, so it is not asserted.
#: (T20 slice 20-WE: 85 -> 90, the five `warp_arriving_flag` reads; was
#: 15a1f86c...a07b.)
EXPECTED_NO_REFRESH_CALLS = 90
EXPECTED_NO_REFRESH_SHA256 = (
    "de0222196bccc657dc3443296be4bf52480ec2695805c37de563c313f23b1847")
