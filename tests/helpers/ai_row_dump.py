"""The AI row-init vectors' dumper (native App layer Stage 9+10, Task 0,
R3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§4.2 A3 and §9 R3).

Track A replaces each AI node's and condition's construction (register,
push, then every owned field written again by the ``__init__`` chain) with
ONE init call copying a per-class template. What a construction leaves must
not move, so this records, from today's Python:

* for each stock AI / condition class, a FRESH object's row and object
  (:func:`dump`);
* every row a stock FedAttack and NonFedAttack build makes (``CreateAI``
  and the BuilderAI's activation, ``ai_driver._activate_builder``, which
  calls the BuilderCreateN functions), right after it, in creation order, with the ``GetID`` / ``GetObjID`` sequences as
  offsets from the build's bases (:func:`build_rows`).

A row and object dump (:func:`dump`):

* ``row``: ``combat_dump`` of the row, every field of the row's kind, with
  handles (references, child and condition lists, root lists) as labels of
  the objects they name, ``id()`` addresses as the attribute they are the
  address of (or ``"<other>"``; 0 stays 0), the interned method id as
  set or not (its value is a process-wide intern order), and the child
  list version by first-seen order (a process-wide counter);
* ``attrs``: every mirrored attribute of the class read through the
  attribute: ``"<absent>"`` when it raises AttributeError (unset: absent
  and default are different contracts, spec §4.3);
* ``dict``: the object's ``__dict__`` keys with their value's type name
  (the row token and its handle number masked; since C runtime phase 2
  Task 5 both live in the native base and are shown as recorded).

Labels: AI nodes ``n<k>`` by ``GetID`` offset, conditions ``c<k>`` by
``GetObjID`` offset, ships by name, anything else by type name. Floats by
hex. Our design (test plumbing).
"""
from __future__ import annotations

from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)

from tests.helpers import contract_vectors as cv

ABSENT = "<absent>"

#: Row fields holding an AiNode / Object / Condition handle, or a list of
#: them.
_REF_FIELDS = ("ain_ship", "ain_contained", "ain_current_child")
_REF_LISTS = ("ain_ais", "ain_conditions", "ain_focused", "ain_active")
#: Row fields holding an ``id()``, and the attribute whose id each is.
_ADDR_FIELDS = {
    "ain_pre_inst_addr": "_preprocessing_instance",
    "ain_eval_fn_addr": "_evaluation_function",
    "ain_memo_fn_addr": "_evalfn_cache_keep",
    "ain_arity_inst_addr": "_preprocess_arity_cache_keep",
    # Stage 9+10 Task A2 (dropped again by _pre_a2_shape; mapped so a dump
    # that keeps them never carries a raw address).
    "ain_script_inst_addr": "_script_instance",
    "cond_inst_addr": "_instance",
}
_MASKED_IDS = ("ain_pre_method_id", "ain_arity_method_id")


class Ctx:
    """The labelling context of one dump: the AI / object id bases."""

    def __init__(self, base_ai, base_obj):
        self.base_ai = base_ai
        self.base_obj = base_obj
        self.versions = {}

    def version(self, v):
        """A child-list version (a process-wide counter: a fresh one per
        list identity) by its first-seen order in this context."""
        return "v%d" % self.versions.setdefault(v, len(self.versions))

    def label(self, obj):
        from engine.appc.ai import ArtificialIntelligence, TGCondition
        if obj is None:
            return None
        if isinstance(obj, ArtificialIntelligence):
            return "n%d" % (obj.GetID() - self.base_ai)
        if isinstance(obj, TGCondition):
            return "c%d" % (obj.GetObjID() - self.base_obj)
        name = getattr(type(obj), "GetName", None)
        if name is not None:
            try:
                return "obj:%s:%s" % (type(obj).__name__, obj.GetName())
            except Exception:                               # noqa: BLE001
                pass
        return "<%s>" % type(obj).__name__

    def handle(self, h):
        import _dauntless_host as _h
        if h < 0:
            return h
        return self.label(_h.combat_row_object(h)) or "<row %s>" % (
            "dead" if h else "0")

    def value(self, v, depth=0):
        """An attribute value as a canonical JSON value."""
        from engine.appc.ai import ArtificialIntelligence, TGCondition
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, int):
            return ["int", type(v).__name__, int(v)]
        if isinstance(v, float):
            return ["f", v.hex()]
        if depth > 4:
            return "<deep>"
        if isinstance(v, (list, tuple)):
            return [type(v).__name__] + [self.value(x, depth + 1) for x in v]
        if isinstance(v, dict):
            return ["dict"] + sorted(
                [repr(k), self.value(x, depth + 1)] for k, x in v.items())
        if isinstance(v, (ArtificialIntelligence, TGCondition)):
            return self.label(v)
        return self.label(v)


def _attr(obj, name):
    try:
        v = getattr(obj, name)
    except AttributeError:
        return ABSENT
    if v is getattr(type(obj), name, None) and hasattr(type(v), "__set__"):
        return ABSENT
    return v


def dump(obj, ctx: Ctx) -> dict:
    """`obj`'s row and object (module docstring)."""
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    d = obj.__dict__
    h = handle_of(obj)
    out = {"type": type(obj).__name__, "label": ctx.label(obj)}
    if h is None:
        out["row"] = None
    else:
        raw = _h.combat_dump(h)
        row = {}
        for k in sorted(raw):
            v = raw[k]
            if k in _REF_FIELDS:
                row[k] = ctx.handle(v)
            elif k in _REF_LISTS:
                row[k] = [ctx.handle(x) for x in v]
            elif k in _ADDR_FIELDS:
                if v == 0:
                    row[k] = 0
                else:
                    held = d.get(_ADDR_FIELDS[k], _attr(obj, _ADDR_FIELDS[k]))
                    if isinstance(held, (tuple, list)) and held and \
                            k != "ain_eval_fn_addr":
                        held = held[0]
                    row[k] = ("=" + _ADDR_FIELDS[k] if held is not ABSENT
                              and id(held) == v else "<other>")
            elif k in _MASKED_IDS:
                row[k] = "set" if v >= 0 else v
            elif k == "ain_ais_version":
                row[k] = ctx.version(v)
            elif isinstance(v, float):
                row[k] = ["f", v.hex()]
            else:
                row[k] = cv.canon(v)
        out["row"] = row
    attrs = {}
    for name, _field in sorted(nc._fields_of(type(obj))):
        attrs[name] = ctx.value(_attr(obj, name)) if _attr(
            obj, name) is not ABSENT else ABSENT
    out["attrs"] = attrs
    dd = {k: type(v).__name__ for k, v in d.items()}
    if h is not None:
        # The row bookkeeping the instance dict held until C runtime phase 2
        # Task 5 -- the row token and the handle, now the native base's
        # (native/src/host/native_base.h) -- shown as this representation
        # vector recorded it (it retires at Task 17, replaced by
        # p2_ai_node_behaviour). A row-less object showed neither.
        dd["_nrow"] = "RowToken"
        dd["_nslot"] = "int"
    out["dict"] = {k: dd[k] for k in sorted(dd)}
    return _pre_a2_shape(obj, out)


#: Row keys Stage 9+10 Task A2 added (spec 2026-11-19-native-app-stage9-10
#: §4.2 A2): pure row plumbing, the moved attributes' presence / address /
#: method flags and fields no Task 0 attribute had.
_A2_ROW_KEYS = frozenset({
    "ain_hook", "ain_script_inst_set", "ain_script_inst_addr",
    "ain_focus_got", "ain_focus_lost", "ain_done_fired",
    "ain_done_fired_set", "ain_memo_verdict_fn_addr", "ain_memo_verdict",
    "cond_hook", "cond_active", "cond_inst_set", "cond_inst_addr",
    "cond_inst_activate", "cond_inst_deactivate"})
#: The attributes Task A2 moved from ``__dict__`` into the row; and the one
#: Task B4 did (``_done_event_fired``, the root end's flag: an owned
#: descriptor over A2's ``ain_done_fired`` / ``_set``), projected the same
#: way.
_A2_MOVED = ("_script_instance", "_active", "_instance", "_done_event_fired")


def _pre_a2_shape(obj, out: dict) -> dict:
    """`out` (a :func:`dump`) in the shape the R3 vector was recorded in
    (Task 0, before Task A2). R3 pins the ATTRIBUTE-level contract -- which
    names a fresh or built row has, absent vs set, and their values -- not
    where they are stored (the coordinator's ruling on A2's R3 block). So:
    each name A2 moved into the row (``_A2_MOVED``) is reported as it reads
    through the attribute, in its pre-A2 place: a ``dict`` key with its
    value's type name when it reads set (absent stays absent), not an
    ``attrs`` entry, and its ``<name>_keep`` key is dropped; the row keys
    A2 added (``_A2_ROW_KEYS``) are dropped. Every other key is compared as
    recorded. Task A3 extends this same projection for its row plan."""
    row = out["row"]
    if row is not None:
        out["row"] = {k: v for k, v in row.items() if k not in _A2_ROW_KEYS}
    attrs, d = out["attrs"], dict(out["dict"])
    for name in _A2_MOVED:
        if name not in attrs:
            continue                    # not a descriptor of this class
        del attrs[name]
        d.pop(name + "_keep", None)
        v = _attr(obj, name)
        if v is not ABSENT:
            d[name] = type(v).__name__
    out["dict"] = {k: d[k] for k in sorted(d)}
    return out


def fresh_rows(base_ai=7000, base_obj=900000) -> dict:
    """A fresh object of every stock AI / condition class (module
    docstring), each built on fresh id counters."""
    from engine.appc import ai
    from engine.appc.ships import ShipClass
    from engine.core import ids

    def builders():
        ship = ShipClass()
        ship.SetName("Fresh")
        yield "ArtificialIntelligence", lambda: ai.ArtificialIntelligence(
            ship, "Base")
        yield "ArtificialIntelligence(no ship)", \
            lambda: ai.ArtificialIntelligence()
        yield "PlainAI", lambda: ai.PlainAI_Create(ship, "Plain")
        yield "PriorityListAI", lambda: ai.PriorityListAI_Create(ship, "PL")
        yield "SequenceAI", lambda: ai.SequenceAI_Create(ship, "Seq")
        yield "RandomAI", lambda: ai.RandomAI_Create(ship, "Rnd")
        yield "PreprocessingAI", lambda: ai.PreprocessingAI_Create(ship, "Pre")
        yield "ConditionalAI", lambda: ai.ConditionalAI_Create(ship, "Cnd")
        yield "BuilderAI", lambda: ai.BuilderAI_Create(ship, "Bld", "Mod")
        yield "TGCondition", ai.TGCondition
        yield "ConditionScript", ai.ConditionScript
        yield "ConditionScript(unimportable)", lambda: ai.ConditionScript(
            "No.Such.Module", "Nothing", 1, 2.5)
    out = {}
    saved_ai = ai.ArtificialIntelligence._next_id
    saved_ctr = obj_ids.COUNTER.next
    try:
        for name, make in builders():
            ai.ArtificialIntelligence._next_id = base_ai
            obj_ids.COUNTER.next = base_obj
            obj = make()
            out[name] = dump(obj, Ctx(base_ai, base_obj))
            del obj
    finally:
        ai.ArtificialIntelligence._next_id = saved_ai
        obj_ids.COUNTER.next = saved_ctr
    return out


def build_rows(module, args, base_ai=8000, base_obj=950000) -> dict:
    """Every AI node and condition a stock ``<module>.CreateAI(ship, *args)``
    build makes (``sdk_ai_world``), in creation order, dumped right after
    the build; with the ``GetID`` / ``GetObjID`` sequences as offsets from
    the build's bases."""
    import importlib
    import pytest
    from engine.appc import ai
    from engine.core import ids
    from tests.helpers import sdk_ai_world
    sdk_ai_world.retire_previous_side()
    (ours,), _target = sdk_ai_world.world()
    mod = importlib.import_module(module)
    made = []
    saved_ai = ai.ArtificialIntelligence._next_id
    saved_ctr = obj_ids.COUNTER.next
    with pytest.MonkeyPatch.context() as mp:
        for cls in (ai.ArtificialIntelligence, ai.TGCondition):
            orig = cls.__dict__["__init__"]

            def wrapped(self, *a, _orig=orig, _cls=cls, **k):
                if not any(o is self for o in made):
                    made.append(self)
                return _orig(self, *a, **k)
            mp.setattr(cls, "__init__", wrapped)
        ai.ArtificialIntelligence._next_id = base_ai
        obj_ids.COUNTER.next = base_obj
        try:
            tree = mod.CreateAI(ours, *args)
            # A stock compound's CreateAI returns a BuilderAI whose blocks
            # are built at its first walk: the build is CreateAI plus that
            # activation (BuilderCreateN), done here directly, no walk.
            from engine.appc import ai_driver
            if isinstance(tree, ai.BuilderAI):
                ai_driver._activate_builder(tree)
        finally:
            top_ai = ai.ArtificialIntelligence._next_id
            ai.ArtificialIntelligence._next_id = saved_ai
            obj_ids.COUNTER.next = saved_ctr
    ctx = Ctx(base_ai, base_obj)
    rows = [dump(o, ctx) for o in made]
    out = {
        "root": ctx.label(tree),
        "rows": rows,
        "ai_ids": [o.GetID() - base_ai for o in made
                   if isinstance(o, ai.ArtificialIntelligence)],
        "obj_ids": [o.GetObjID() - base_obj for o in made
                    if isinstance(o, ai.TGCondition)],
        "ai_next": top_ai - base_ai,
    }
    del tree, made, rows
    return out
