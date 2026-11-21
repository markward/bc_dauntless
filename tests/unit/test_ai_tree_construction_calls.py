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
from tests.helpers import sdk_ai_world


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

        def call(*args, **kwargs):
            assert not kwargs, name
            result = attr(*args)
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
    fields = {v: k for k, v in nc._field_ids.items()}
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
        if name == "handle_of":
            continue        # a handle read (an instance-dict read before Task 5)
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
        if name.startswith("object_"):
            # C runtime phase 2 Task 8: the ObjectClass family's native
            # record calls (objects_native.h): the object's row, the result.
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
            norm[0] = handle(args[0])
            norm[1] = fields[args[1]]
            if name == "combat_set_ref":
                norm[2] = handle(args[2])
            elif name == "combat_set_i" and \
                    norm[1] == "ain_pre_method_id" and args[2] >= 0:
                # An index into the process-wide, append-only method-name
                # table: which id a name gets depends on what interned
                # names earlier in the process, so the pin names it.
                norm[2] = "method:" + nc._method_names[args[2]]
            elif name == "combat_set_ids" and \
                    not norm[1].endswith("_priority"):
                norm[2] = tuple(handle(x) for x in args[2])
        else:
            raise AssertionError("unclassified host call %s" % name)
        out.append((name,) + tuple(norm) + (value(result),))
    return out


def _read_free(seq):
    """`seq` without its combat_get_* reads, handles renumbered by first
    appearance (a read may have named a handle first)."""
    names = {}

    def renum(x):
        if isinstance(x, str) and re.fullmatch(r"h\d+", x):
            return names.setdefault(x, "h%d" % len(names))
        if isinstance(x, tuple):
            return tuple(renum(y) for y in x)
        return x
    return [tuple(renum(x) for x in c) for c in seq
            if not c[0].startswith("combat_get_")
            and c[0] != "combat_row_object"]


_INITS = ("combat_register", "ai_node_init", "condition_init")


def _row_calls(seq, token):
    """Every call made for row `token`: its registration (or, since Stage
    9+10 Task A3, its row init) and each call naming it as its first or
    second argument."""
    return [c for c in seq
            if (c[0] in _INITS and c[-1] == token)
            or (c[0] not in _INITS and token in c[1:3])]


def _build_fed_attack(monkeypatch):
    sdk_ai_world.retire_previous_side()
    ships, target = sdk_ai_world.world()
    rec = _Recorder(nc._h)
    monkeypatch.setattr(nc, "_h", rec)
    # The row init is engine.appc.ai's call (Stage 9+10 Task A3).
    monkeypatch.setattr(ai, "_h", rec)
    gc.collect()
    gc.disable()        # no finaliser of an older object runs in the window
    try:
        build = sdk_ai_world.compound("AI.Compound.FedAttack", "Target")
        builder = build(ships[0], target)
        ai_driver._activate_builder(builder)
    finally:
        gc.enable()
    assert builder._activated and not builder._activation_failed
    seq = _normalise(rec.calls)
    # The log holds every node, and available() stored the recorder: drop
    # both, so retire_previous_side can collect the tree (review M-1).
    rec.calls.clear()
    monkeypatch.setattr(nc, "_h", rec._real)
    monkeypatch.setattr(ai, "_h", rec._real)
    nc._forget_available()
    return builder, seq


def test_fed_attack_construction_makes_the_recorded_host_calls(monkeypatch):
    builder, seq = _build_fed_attack(monkeypatch)
    try:
        counts = dict(collections.Counter(c[0] for c in seq))
        objects = sum(1 for c in seq if c[:2] == ("combat_register", "Object"))
        assert objects > 0
        scripts = sum(1 for c in seq if c[:2] == ("condition_init",
                                                    "ConditionScript"))
        assert scripts > 0
        assert counts == dict(EXPECTED_COUNTS,
                              combat_row_bind=EXPECTED_COUNTS[
                                  "combat_register"],
                              ai_id_init=EXPECTED_COUNTS["ai_node_init"],
                              condition_script_id_bind=scripts,
                              render_roster_rehandle=objects)
        # Stage 9+10 Task B6: each id call right after its row's init (the
        # constructors make no host call in between); no other call moved.
        for i, c in enumerate(seq):
            if c[0] == "ai_id_init":
                assert seq[i - 1][0] == "ai_node_init", seq[i - 1]
                assert seq[i - 1][-1] == c[1]
                assert c[2] is None
            elif c[0] == "condition_script_id_bind":
                assert seq[i - 1][:2] == ("condition_init", "ConditionScript")
                assert seq[i - 1][-1] == c[1]
                assert c[2] is None
        seq = [c for c in seq if c[0] not in _ID_CALLS]
        # C runtime phase 2 Task 8: no family member is pushed generically;
        # each Object row's push ends with its containing-set refresh.
        assert not [c for c in seq if c[0].startswith("combat_set_")
                    and len(c) > 2 and c[2] in FAMILY_FIELDS]
        for i, c in enumerate(seq):
            if c[0] == "object_refresh_containing_set":
                assert seq[i - 1][:2] == ("combat_set_art_detached", c[1]), \
                    seq[i - 1]
                assert c[-1] is None
        # Stage 11+12 Task D1 (render_roster.h ROWS): each Object row's
        # registration tells the render roster its handle, ONE
        # `render_roster_rehandle(obj, h)` right after its
        # set_index_set_handle (same object, same handle, no result); no
        # other call moved: the sequence without them is the one recorded
        # before D1 (its digests below unchanged).
        rehandles = 0
        for i, c in enumerate(seq):
            if c[0] == "render_roster_rehandle":
                rehandles += 1
                assert seq[i - 1] == ("set_index_set_handle",) + c[1:], \
                    seq[i - 1]
                assert c[-1] is None
            elif c[0] == "set_index_set_handle":
                assert seq[i + 1][0] == "render_roster_rehandle", seq[i + 1]
        assert rehandles == objects
        seq = [c for c in seq if c[0] != "render_roster_rehandle"]
        # Task 5: each row bound to its object at once (the handle on its
        # native base and its row object entry); no other call moved.
        assert objects == EXPECTED_COUNTS["combat_register"]
        for i, c in enumerate(seq):
            if c[0] != "combat_register":
                continue
            assert seq[i + 1][:2] == ("combat_row_bind", c[-1])
            assert seq[i + 1][3] is None
        seq = [c for c in seq if c[0] != "combat_row_bind"]
        # Stage 9+10 Task A3: an AI row is made by ONE init call, the
        # first being the root BuilderAI's (after its plan's kind lookup).
        assert seq[0] == ("aitree_kind_of", "type:BuilderAI", 7)
        assert seq[1][:2] == ("ai_node_init", "BuilderAI")
        root = seq[1][-1]
        assert _row_calls(seq, root) == EXPECTED_ROOT_CALLS
        cond = next(c[-1] for c in seq if c[0] == "condition_init")
        assert _row_calls(seq, cond) == EXPECTED_CONDITION_CALLS
        digest = hashlib.sha256(repr(seq).encode()).hexdigest()
        assert digest == EXPECTED_SEQUENCE_SHA256
        # The writes alone (Stage 7b review L4): the C get's reads are not
        # seen by the recorder, so a later change that moved a write while
        # also changing reads must still fail here.
        writes = _read_free(seq)
        assert len(writes) == EXPECTED_READ_FREE_CALLS
        assert hashlib.sha256(repr(writes).encode()).hexdigest() \
            == EXPECTED_READ_FREE_SHA256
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
    """tests/unit/test_native_fast_push.py deletes a binding from the real
    module in place (a stale .so): the same object, judged again."""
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


def test_owned_fields_of_is_computed_once_per_class():
    first = nc._owned_fields_of(PlainAI)
    assert first                    # PlainAI has owned fields
    assert all(isinstance(f, nc.OwnedField) for _n, f in first)
    assert nc._owned_fields_of(PlainAI) is first


def test_reset_lets_go_of_a_class_the_owned_cache_saw():
    import weakref

    class _Node(PlainAI):
        pass

    nc._owned_fields_of(_Node)
    ref = weakref.ref(_Node)
    del _Node
    nc.reset()
    gc.collect()
    assert ref() is None


# ── AI rows skip the other kinds' extras (spec §3.2 item 3) ────────────────

@pytest.mark.parametrize("cls, kind", [(PlainAI, "AiNode"),
                                       (TGCondition, "Condition")])
def test_an_ai_row_looks_up_no_other_kind(monkeypatch, cls, kind):
    """An AiNode or Condition row's flags and extras are decided by its own
    kind first: no lookup of the five Object-side kinds per row. Since
    Stage 9+10 Task A3 a constructed row looks up no kind at all (its
    type's row plan holds everything); register() (unpickling,
    re-registration) still looks up only its own."""
    assert nc._enabled
    cls()                           # every id this needs resolved already
    seen = []
    real = nc._kind

    def spy(name):
        seen.append(name)
        return real(name)
    monkeypatch.setattr(nc, "_kind", spy)
    obj = cls()
    assert handle_of(obj) is not None
    assert seen == []               # the row init: the plan, no lookup
    bare = cls.__new__(cls)
    nc.register(bare, kind)
    assert handle_of(bare) is not None
    assert seen == [kind]           # register's own combat_register


# Stage 7c Task 3 (the AI node fields became row-OWNED; spec
# 2026-11-18-native-app-stage7c §5, §9 trap 4): a container node's `_ais`
# is one `aitree_set_children` write (71; before, a combat_set_ids pair and
# a shape / list-id combat_set_i pair per push), a TGCondition's `_status`
# is an OwnedScalar(int) push (combat_push_scalar; P14's exact flag and its
# combat_set_i are gone), the flags are OwnedScalar(bool) pushes, and an
# owned list's Python read resolves its members (combat_get_ids,
# combat_row_object: reads, dropped by _read_free).
# The merge of the 7b final tip (Tasks 4-6b): 7b Task 6b made the owned
# container reads C (owned_descr.cc aggregate_read), so a ConditionalAI's
# `_conditions` (an OwnedRefList) is read without the recorder seeing it:
# combat_get_ids 147 -> 81 (only ain_ais / ain_ais_priority, the
# OwnedChildList's Python read, are left) and combat_row_object 106 -> 57.
# Reads only: every other count, and the read-free sequence, unchanged.
# Stage 9+10 Task A2 (spec 2026-11-19-native-app-stage9-10 §4.2 A2, §4.4;
# the coordinator's ruling: re-pinned now, A3 re-pins again for its one
# init call per row): PlainAI `_script_instance` and ConditionScript
# `_instance` became OwnedKeptInstances (presence, address and two method
# flags per write: combat_set_i), `_preprocessing_instance` also writes the
# two focus flags, and TGCondition `_active` is an OwnedScalar(bool) push:
# combat_set_i 499 -> 1333, combat_push_scalar 847 -> 915. The kept fields'
# Python reads (`_present`) are combat_get_scalar reads: 4 -> 200.
# Stage 9+10 cleanup 1 (A2 review M3: the kept field read once into a local
# in GetScriptInstance, RegisterExternalFunctions, SetActive, SetInactive):
# combat_get_scalar 200 -> 102, nothing else moved.
# Stage 9+10 Task A3 (spec §4.2 A3, §4.4: a test ruling, not a behaviour
# change): each of the tree's 164 AI / condition rows is ONE init call
# (ai_node_init 97, condition_init 67) copying its type's row plan, in
# place of combat_register + its token + set_index_set_handle + the flags
# + every owned write of the constructor chain; a plan is built once per
# type (aitree_kind_of 97 -> 7, the AiNode types). Before -> after:
#   combat_register 169 -> 5, combat_row_token 169 -> 5,
#   set_index_set_handle 169 -> 5 (the 5 Object rows are unchanged),
#   combat_set_i 1333 -> 598, combat_push_scalar 915 -> 181,
#   combat_set_ref 191 -> 49, combat_set_ids 103 -> 66,
#   aitree_set_children 71 -> 52; every read and every other count
#   unchanged. THE EXACTNESS ARGUMENT is the R3 row-init vectors
#   (tests/unit/test_ai_row_init_vectors.py: every row, attribute and dict
#   key of the fresh classes and of FedAttack / NonFedAttack builds,
#   byte-identical) and tests/unit/test_row_plan.py (each stock class's
#   template equals the old chain's descriptor writes). Proved before the
#   re-pin, on the A2 code's sequence: removing each AI / condition row's
#   registration block (register, token, set_index_set_handle, an AiNode's
#   kind lookup, then exactly as many writes as its template has ops less
#   the new hook) leaves the new sequence without its init and kind
#   lookups, call for call (1416 calls); and each removed block's writes
#   equal its type's template, field for field and value for value (all
#   164 blocks; the probe is in the A3 report).
# Stage 9+10 Task B1 (spec §5.2 B-E1/E3: SetActive / SetInactive native, a
# test ruling, not a behaviour change): the one condition SetActive the
# build makes (ConditionScript's, during the builder's activation) is ONE
# `condition_set_active(cond, True, 1)` call; the row write and the kept
# `_instance` read it replaced are made in C. combat_push_scalar 181 -> 180,
# combat_get_scalar 102 -> 101, condition_set_active 0 -> 1. Proved before
# the re-pin: replacing that call by the old push ('combat_push_scalar', h,
# 'cond_active', 2, True, None) then the old read ('combat_get_scalar', h,
# 'cond_inst_set', 1, 1) reproduces the old sequence's and the old
# read-free sequence's digests exactly.
# Stage 9+10 Task B5 (spec §5.2 B-construction / B-builder: the mutators as
# single calls, the BuilderAI activation in C; a test ruling, not a
# behaviour change): each AddAI is ONE `ai_add_child` (52), each
# SetContainedAI ONE `ai_set_contained` (43), each AddCondition's list write
# ONE `ai_add_condition` (66), each SetScriptModule's instance write ONE
# `ai_set_script_instance` (34), each SetPreprocessingMethod's field writes
# ONE `ai_set_preprocessing` (6); the builder's own `_contained_ai` /
# `_activated` writes are made in C with no `_h` call. Before -> after:
#   combat_set_i 598 -> 408, combat_set_ref 49 -> 5,
#   combat_push_scalar 180 -> 179, combat_set_ids 66 -> 0,
#   combat_get_ids 81 -> 0, combat_row_object 57 -> 0,
#   aitree_set_children 52 -> 0; the five new calls 0 -> 201; every other
#   count unchanged. Proved before the re-pin: on the B4 code
#   (b5a32ad60), with each stock mutator body replaced by a copy of itself
#   that marks the statements B5 turns into one call (the marked bodies'
#   sequence was checked to be exactly this pin's recorded digest a0e37e...
#   8fd9), every marked block replaced by its one new call (and the
#   builder's root write by nothing) gives, normalised by the rule below,
#   the new sequence call for call (1198 calls with the token and bind
#   calls); the probe is in the B5 report.
# Re-pinned by C runtime phase 2 Task 8 (fix round 1): the ObjectClass
# family's members are the native record's (objects_native.h), so an Object
# row's push writes none of them through combat_set_*: combat_set_f 12 -> 2
# (`_radius`, `_scale` for each of the 5 Object rows), combat_set_i 408 ->
# 403 (one family flag each), combat_set_ref 5 -> 0 (the containing set);
# its push re-derives the record's containing
# set (object_refresh_containing_set 0 -> 5, last in its push) and the set
# index reads the deleted flag (object_delete_me 0 -> 5). No other count
# moved. The test pins structurally that no combat_set_* of a family field
# is left; the call-for-call proof against the Task 7 tip is OWED (it needs
# a build of a3be60bfd; Task 8 fix round 1 report).
EXPECTED_COUNTS = {
    'combat_register': 5,
    'set_index_set_handle': 5,
    'aitree_kind_of': 7,
    'ai_node_init': 97,
    'condition_init': 67,
    'combat_set_i': 403,
    'combat_push_scalar': 179,
    'combat_set_f': 2,
    'combat_get_scalar': 101,
    'condition_set_active': 1,
    'ai_add_child': 52,
    'ai_set_contained': 43,
    'ai_add_condition': 66,
    'ai_set_script_instance': 34,
    'ai_set_preprocessing': 6,
    'combat_get_floats': 72,
    'combat_set_floats': 18,
    'combat_set_art_leaf': 5,
    'combat_set_art_detached': 5,
    'object_refresh_containing_set': 5,
    'object_delete_me': 5,
}

#: The family's members (C runtime phase 2 Task 8): no combat_set_* names
#: one in an Object row's push.
FAMILY_FIELDS = {
    "_dead", "_dying", "_hidden", "_life_time", "_containing_set", "_radius",
    "_scale", "_velocity", "_velocity_state", "_splash_damage",
    "_splash_damage_radius", "_mass", "_angular_velocity",
    "_angular_velocity_state", "_angular_space", "_angular_space_set",
    "_static", "obj_deleted"}

# The root BuilderAI's row, in call order: its init (Stage 9+10 Task A3:
# the 25 registration and constructor calls the A2 pin listed are its row
# plan's template). Its activation's two writes (`_contained_ai`, then
# `_activated`: before Task B5 ('combat_set_ref', 'h0', 'ain_contained',
# 'h170', None) and ('combat_push_scalar', 'h0', 'ain_activated', 2, True,
# None)) are made in C since Task B5, with no `_h` call.
EXPECTED_ROOT_CALLS = [
    ('ai_node_init', 'BuilderAI', 'ShipClass', 'h0'),
]

# The first Condition's row, in call order.
EXPECTED_CONDITION_CALLS = [
    # Stage 9+10 Task A3: its init (cond_status 0, cond_active False and
    # `_instance = None`'s presence, address and flags are its template).
    ('condition_init', 'ConditionScript', 'h2'),
    # The script's own __init__ sets its status (SetStatus), then the
    # built instance is stored.
    ('combat_push_scalar', 'h2', 'cond_status', 1, 0, None),
    ('combat_set_i', 'h2', 'cond_inst_set', 1, None),
    ('combat_set_i', 'h2', 'cond_inst_addr', '<addr>', None),
    ('combat_set_i', 'h2', 'cond_inst_activate', 0, None),
    ('combat_set_i', 'h2', 'cond_inst_deactivate', 0, None),
    # Stage 9+10 Task B5: its ConditionalAI's AddCondition list write, one
    # call naming it (before, a combat_set_ids naming it third).
    ('ai_add_condition', 'h7', 'h2', None),
    # One read of the kept `_instance` (its presence) naming the row
    # (RegisterExternalFunctions; two before cleanup 1's M3 fix).
    ('combat_get_scalar', 'h2', 'cond_inst_set', 1, 1),
]

# The whole normalised sequence, in call order (2584 calls), without the
# Stage 7e row-token and row-bind calls (checked above): the sequence
# recorded before Stage 7e (2748 calls, f52e00...dbee) without its 164
# aitree_bind_row calls, which Task 3 folded into the token call.
#
# Stage 7b Task 1 (the Q5 ruling: owned scalars, points and refs read
# through the C base _dauntless_host.OwnedDescr) moved 72 of the 74
# combat_get_scalar READS off `_h` (the recorder no longer sees them; the
# C get makes the same mirror read). Proved before the re-pin: the old
# Python reads restored (each kind's `__get__` set back to `_get_slow`)
# reproduce 4a5e7e...6c50 exactly, and with every combat_get_* call
# dropped and handles renumbered both sequences are the same 2438 calls
# (ca9796fa9de72f12f4f8b57a2df7e4857f88e295c212e52275995ecbb9076b32):
# no write, registration or push moved.
#
# Stage 7b Task 5 (Task 4 review L1): `ain_pre_method_id` is an index into
# native_combat's process-wide, append-only method-name table, so its value
# depended on what interned names earlier in the process (after
# tests/integration/test_ai_driver_preprocess_arg.py, "Update" was 2, not
# 1). The pin now names it ("method:<name>"). Proved before the re-pin: the
# 13 named writes mapped back to the ids of a lone run ("" -> 0,
# "Update" -> 1) reproduce cd56b3...ddd7b and ca9796...6b32 exactly, and
# the lone run and the run after test_ai_driver_preprocess_arg give the
# same digests.
#
# Stage 7c Task 3 re-pinned it (before, cd56b3...dd7b): the AI node fields
# became owned (the counts above say how the calls changed). The root
# BuilderAI's and the first condition's own calls are pinned in full above.
#
# Re-pinned again by the merge of the 7b final tip (Tasks 4-6b) into 7c
# (2400 calls; 7c alone 639070...65ae, 7b alone 224ff0...66f7): only the
# reads 7b Task 6b moved into C left it (the counts above); the read-free
# sequence below is 7c's, call for call. The lone run and the run after
# tests/integration/test_ai_driver_preprocess_arg.py give the same digests.
#
# Re-pinned by Stage 9+10 Task A2 (3498 calls; before, 39a381...4e15): the
# owned writes and reads above. Proved before the re-pin: with every call
# on an A2 row field dropped, the read-free sequence is the old one call
# for call (2186 calls, 46fe0c...8f85): no other write moved.
#
# Re-pinned by Stage 9+10 Task A3 (1577 calls; before, 3498, 7a9483...8cf1):
# one init call per AI / condition row (the counts above, and the proof).
# Re-pinned by Stage 9+10 cleanup 1 (A2 review M3): the same 1577-call
# sequence minus 98 duplicate kept-field combat_get_scalar reads (no other
# call kind's count moved); before 011dbd9e...0ef2.
# Re-pinned by Stage 9+10 Task B1 (1478 calls; before, 1479,
# 7eac52...4bee): one condition_set_active for a push and a read (the
# counts above, and the proof).
# Re-pinned by Stage 9+10 Task B5 (1188 calls; before, 1478, a0e37e...
# 8fd9): the single-call mutators (the counts above, and the proof).
# Re-pinned by C runtime phase 2 Task 8 fix round 1 (before, bb5503...a006e):
# the family's pushes left, the two record calls came (the counts above).
EXPECTED_SEQUENCE_SHA256 = (
    "17402689e6914a07b52b73bd47660884d5ca51774359c8acbe2dcc50a5fe38f5")

# The same sequence with every combat_get_* read dropped and handles
# renumbered (_read_free): the writes, registrations and pushes alone,
# identical before and after Stage 7b moved the reads into C.
# Re-pinned by Stage 7c Task 3 (2186 calls; before, 2438, ca9796...6b32):
# combat_row_object is a read too since then. Unchanged by the merge of
# the 7b final tip (7b alone, 777c9d...f19c).
# Re-pinned by Stage 9+10 Task A2 (3088 calls; before, 2186, 46fe0c...8f85,
# which the A2-field-free subsequence still reproduces).
# Re-pinned by Stage 9+10 Task A3 (1167 calls; before, 3088, c2377b...0d55):
# the init calls, as above.
# Re-pinned by Stage 9+10 Task B1 (1167 calls; before, e3e0ec...2fac): the
# push became the condition_set_active call, in its place.
# Re-pinned by Stage 9+10 Task B5 (1015 calls; before, 1167, 53af91...
# c0c6): the mutators' writes became their single calls, in place.
# Re-pinned by C runtime phase 2 Task 8 fix round 1 (1005 calls; before,
# 1015, 2b5b0a...4b6e): 20 family writes left (combat_set_f 10, _i 5,
# _ref 5), the 10 record calls came.
EXPECTED_READ_FREE_CALLS = 1005
EXPECTED_READ_FREE_SHA256 = (
    "513cc9f5a7d802c03bd5c4575f980751ce53b2c664b69b023de621ad485b259f")
