"""The method-name table and the method flag rules: the Python reference
the C ai_mutators.cc twins were written from; test-only (C runtime phase 2
Task 20 slice 20-B1, Ruling T20-1 D9).

FROZEN: the bodies below are engine/appc/native_combat.py's, moved verbatim
when the table and the rules became C (native/src/host/ai_mutators.cc:
`method_id`, `method_flag`, `class_method_flag_py`, `damage_event_flag`).
Change one only with the C twins and condition_edges.cc's
`instance_method_state` (tests/unit/test_stage910_method_flags.py
cross-checks the three). The table here is this module's own, not the
process's (that is C's: `_dauntless_host._test_method_id` /
`_test_method_name`). engine/ never imports this module.
"""


#: `_preprocessing_method` name -> ain_pre_method_id (our design).
#: Append-only for the process: an id is never reused or dropped (reset()
#: and forget_rows() leave the table), so an id a row recorded stays equal
#: to any later push of the same name. Only an exact str is interned; the
#: table grows by one per distinct method name (a handful in the SDK).
_method_ids: dict = {}
#: The same table by id (Stage 5c Task 4: the arity cache's view reads the
#: name back). Appended with `_method_ids`, never otherwise changed.
_method_names: list = []


def _method_id(value) -> int:
    """`value`'s id in the method-name table, or -1 for a value that is
    not an exact str."""
    if type(value) is not str:
        return -1
    i = _method_ids.get(value)
    if i is None:
        i = _method_ids[value] = len(_method_ids)
        _method_names.append(value)
    return i


_NO_CLASS_ATTR = object()
_OBJECT_GETATTRIBUTE = object.__dict__["__getattribute__"]


def _class_attr(cls, name):
    """`name` as the first class in `cls`'s MRO defines it (no descriptor
    is invoked, no Python runs), or _NO_CLASS_ATTR."""
    for klass in cls.__mro__:
        d = klass.__dict__
        if name in d:
            return d[name]
    return _NO_CLASS_ATTR


#: ain_pre_inst_damage_event's three values (Stage 5c Task 4, spec R14).
DAMAGE_EVENT_NONE = 0       # nothing callable: the walk reads nothing
DAMAGE_EVENT_CLASS = 1      # a class-level callable: gate, then latch
DAMAGE_EVENT_ASK = 2        # decided by Python on every visit


def _damage_event_flag(value) -> int:
    """What the SelectTarget gate's first test, `callable(getattr(inst,
    "DamageEvent", None))`, is for `value`, decided from its CLASS at the
    write (Stage 5c Tasks 3-4, spec R14; Task 3 review i1; our design):

    - DAMAGE_EVENT_ASK when the class answers attributes through code: a
      `__getattr__` anywhere in its MRO, or a `__getattribute__` that is
      not object's (the engine's `_AIScriptInstance` answers every public
      name, DamageEvent and pCodeAI included, through its catch-all
      `__getattr__`), or when its DamageEvent is a descriptor other than a
      plain function (a staticmethod, a property: what the read returns is
      the descriptor's to say). The walk then evaluates the gate as Python
      does, every visit.
    - DAMAGE_EVENT_CLASS when the class defines DamageEvent as a plain
      function, or as a callable that is not a descriptor.
    - DAMAGE_EVENT_NONE when it defines no DamageEvent, or a non-callable
      one that is not a descriptor.

    Accepted divergence (R14): an instance-level DamageEvent (in the
    instance's own __dict__) is not seen."""
    return _class_method_flag(type(value), "DamageEvent")


def _class_method_flag(cls, name) -> int:
    """`_damage_event_flag`'s rule for any method `name` of class `cls`
    (R14): ASK (2) when the class answers attributes through code or the
    attribute is a descriptor other than a plain function, CLASS (1) for a
    plain function or a non-descriptor callable, NONE (0) otherwise."""
    if (_class_attr(cls, "__getattribute__") is not _OBJECT_GETATTRIBUTE
            or _class_attr(cls, "__getattr__") is not _NO_CLASS_ATTR):
        return METHOD_ASK
    attr = _class_attr(cls, name)
    if attr is _NO_CLASS_ATTR:
        return METHOD_NONE
    if type(attr) is _FUNCTION_TYPE:
        return METHOD_CLASS
    if _class_attr(type(attr), "__get__") is not _NO_CLASS_ATTR:
        return METHOD_ASK
    return METHOD_CLASS if callable(attr) else METHOD_NONE


#: `_method_flag`'s three values (native App layer Stage 9+10 Task A2, spec
#: 2026-11-19-native-app-stage9-10 §4.2 A2; our design). The same numbers
#: as DAMAGE_EVENT_*.
METHOD_NONE = 0     # nothing callable: native code calls nothing
METHOD_CLASS = 1    # a class-level callable: native code may call it
METHOD_ASK = 2      # decided by Python every time


def _method_flag(value, name) -> int:
    """What `callable(getattr(value, name, None))` is for `value`, decided
    from its CLASS at the write (Stage 9+10 Task A2; spec §4.2 A2; our
    design): `_damage_event_flag`'s rule (`_class_method_flag`) for method
    `name`, PLUS METHOD_ASK when the class defines `__bool__` or `__len__`
    anywhere in its MRO: a caller that tests the instance by truthiness
    first (`ConditionScript.SetActive`'s `if self._instance`, spec §15 item
    12) runs Python there. None is the absent instance: METHOD_NONE.
    Accepted divergence (R14): an instance-level `name` is not seen. The
    flag does not say whether the call raises.

    TWINS (change all three together; A+B review M-3): ai_mutators.cc
    `method_flag` / `class_method_flag_c` (the same rule in C) and
    condition_edges.cc `instance_method_state` (its narrow NONE proof);
    test_stage910_method_flags.py cross-checks them."""
    if value is None:
        return METHOD_NONE
    cls = type(value)
    if (_class_attr(cls, "__bool__") is not _NO_CLASS_ATTR
            or _class_attr(cls, "__len__") is not _NO_CLASS_ATTR):
        return METHOD_ASK
    return _class_method_flag(cls, name)


_FUNCTION_TYPE = type(_damage_event_flag)
