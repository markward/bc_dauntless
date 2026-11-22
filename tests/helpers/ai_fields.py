"""TEST ONLY: an AI node's or condition's members, read and written by name.

C runtime phase 2 Task 17 made the engine.appc.ai nodes and conditions
native objects (native/src/host/ai_native_objects.h): a member such as
`_status`, `_next_update_time` or `_ais` lives in the node's record and has
no Python attribute. A test that inspects or sets one goes through the one
test-only native door, `_dauntless_host.ai_node_field` /
`ai_node_set_field` (the deleted descriptors' read and write: the same
values, coercions and refusals). The Python-object slots (`_script_instance`,
`_preprocessing_instance`, `_preprocessing_method`, `_evaluation_function`,
`_instance`) are read as plain attributes and written here (their record
flags follow).

    get(obj, name)            the member's value; AttributeError for an unset
                              root list / done flag / memo; NotAMember when
                              obj's class has no such member (a foreign node
                              type's own attribute: use getattr)
    get(obj, name, default)   the same, `default` for unset or no member
    put(obj, name, value)     the member's write; NotAMember as above
    fields(obj)               {name: value} of every member obj has
"""
from __future__ import annotations

import importlib


class _Host:
    """`_dauntless_host`, imported at first use (this module is imported by
    helpers a pytest plugin may load before the host module's path is
    set)."""

    def __getattr__(self, name):
        return getattr(importlib.import_module("_dauntless_host"), name)


_h = _Host()

_NO_DEFAULT = object()


class NotAMember(AttributeError):
    """`obj`'s class has no such member (the name is a plain attribute)."""


def _no_member(e: AttributeError) -> bool:
    return "has no AI member" in str(e)


def get(obj, name: str, default=_NO_DEFAULT):
    try:
        return _h.ai_node_field(obj, name)
    except AttributeError as e:
        if default is not _NO_DEFAULT:
            return default
        if _no_member(e):
            raise NotAMember(str(e)) from None
        raise


def put(obj, name: str, value) -> None:
    try:
        _h.ai_node_set_field(obj, name, value)
    except AttributeError as e:
        if _no_member(e):
            raise NotAMember(str(e)) from None
        raise


def fields(obj) -> dict:
    return _h.ai_node_fields(obj)


def attr(obj, name: str, *default):
    """``getattr(obj, name[, default])`` as a test read it before the move:
    the member where obj's class has one (an unset one is AttributeError,
    or `default`), else the plain attribute."""
    try:
        return _h.ai_node_field(obj, name)
    except AttributeError as e:
        if not _no_member(e):
            if default:
                return default[0]
            raise
    return getattr(obj, name, *default)


def set(obj, name: str, value) -> None:  # noqa: A001 (the setattr twin)
    """``setattr(obj, name, value)`` as a test made it before the move: the
    member's write where obj's class has one, else the plain attribute."""
    try:
        _h.ai_node_set_field(obj, name, value)
    except AttributeError as e:
        if not _no_member(e):
            raise
        setattr(obj, name, value)


def live_handlers(cond) -> list:
    """A condition's live handlers in registration order (its `_handlers`
    slot: weak references, a handler that cannot be weakly referenced held
    strongly), as ai.py's deleted `_live_handlers()` listed them: the C list
    (`_dauntless_host.condition_live_handlers`)."""
    return _h.condition_live_handlers(cond) or []
