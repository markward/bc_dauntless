"""Stage 4d stubs, Task 3: the catch-all audit recorder. TEMPORARY: Task 4
deletes this file together with the catch-all __getattr__s it wraps.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md
R6. Run as a pytest plugin, so no temporary code sits in engine/ (our
design):

    DAUNTLESS_CATCHALL_AUDIT=<out.jsonl> uv run pytest \
        -p tests.helpers.catchall_audit <files>

Without the env var the plugin does nothing. It records, per (kind, receiver
class, name, call site), how often a lookup would change answer once Task 4
removes the catch-alls:

- would-raise: a name not in the receiver's mapped BC surface reaches a
  catch-all (TGObject, CharacterClass, SetClass, and App.py's _TGTypedEvent,
  _UtopiaModule, _SystemWrapper). After Task 4 it raises AttributeError. On
  the three App.py classes an underscore name counts too (their catch-all
  answers it today; TGObject's and the bags' already raise).
- would-mask: a lookup resolves to an explicit BC stub the receiver
  inherits although its own mapped BC surface lacks the name (Task 2
  ruling: Task 4 masks those, AttributeError, as BC).
- dunder: an explicit lookup of a missing dunder reaches a catch-all
  (R7: Python's default afterwards).

`access` says how the name was looked up: `direct` (obj.Name in code),
`probe:hasattr` / `probe:getattr` (the builtin, i.e. a guard whose answer
flips), or `call:N` (some other callable, e.g. native code or a helper,
looked it up).

A class with no BC class of its own (an engine-only class, a test double)
answers its nearest mapped base's surface (the assumption Task 4's masking
must share). The three App.py classes are mapped as Task 4 maps them (spec
§2.4): tests/helpers/no_catch_all.py APP_MAP, `mapped_surface`.
"""
from __future__ import annotations

import collections
import dis
import json
import linecache
import os
import sys
from types import FunctionType

from tests.helpers.no_catch_all import mapped_surface

ENV = "DAUNTLESS_CATCHALL_AUDIT"

_ROWS: collections.Counter = collections.Counter()
_FIRST: dict = {}
_CURRENT = ["<session>"]
_SKIP: set = set()
_BAG: dict = {}
_ACCESS: dict = {}
_INSTRS: dict = {}
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STATE = {"installed": False, "ids": None}

_eff = mapped_surface


def _is_bag(cls):
    b = _BAG.get(cls)
    if b is None:
        from engine.core import app_surface
        b = _BAG[cls] = app_surface.has_own_catch_all(cls)
    return b


def _instrs(code):
    got = _INSTRS.get(code)
    if got is None:
        got = _INSTRS[code] = list(dis.get_instructions(code))
    return got


def _access(frame, name):
    key = (frame.f_code, frame.f_lasti)
    got = _ACCESS.get(key)
    if got is not None:
        return got
    ins = _instrs(frame.f_code)
    idx = None
    for j, i in enumerate(ins):
        if i.offset == frame.f_lasti:
            idx = j
            break
    got = "?"
    if idx is not None:
        i = ins[idx]
        if i.opname in ("LOAD_ATTR", "LOAD_METHOD") and i.argval == name:
            got = "direct"
        elif i.opname in ("CALL", "PRECALL"):
            # 3.11: a specialised PRECALL (a builtin) makes the call itself,
            # so the frame stops there, not at the CALL.
            got = "call:%s" % i.argval
            for back in ins[max(0, idx - 30):idx][::-1]:
                if back.opname in ("LOAD_GLOBAL", "LOAD_NAME") and \
                        back.argval in ("hasattr", "getattr"):
                    got = "probe:%s(%s)" % (back.argval, i.argval)
                    break
    _ACCESS[key] = got
    return got


def _rel(path):
    if path.startswith(_ROOT + os.sep):
        return path[len(_ROOT) + 1:]
    return path


def _record(kind, cls, name):
    f = sys._getframe(2)
    while f is not None and f.f_code.co_filename in _SKIP:
        f = f.f_back
    if f is None:
        site, access, src, parent = "?", "?", "", "?"
    else:
        site = "%s:%d" % (_rel(f.f_code.co_filename), f.f_lineno)
        access = _access(f, name)
        src = linecache.getline(f.f_code.co_filename, f.f_lineno).strip()
        b = f.f_back
        parent = "%s:%d" % (_rel(b.f_code.co_filename), b.f_lineno) if b else "?"
    key = (kind, "%s:%s" % (cls.__module__, cls.__qualname__), name, site,
           access, parent, src)
    _ROWS[key] += 1
    if key not in _FIRST:
        _FIRST[key] = _CURRENT[0]


def _wrap_catch_all(owner, underscore_counts):
    orig = owner.__dict__["__getattr__"]
    if getattr(orig, "_catchall_audit", False):
        return

    def __getattr__(self, name, _orig=orig):
        if name.startswith("__") and name.endswith("__"):
            _record("dunder", type(self), name)
        elif name.startswith("_"):
            if underscore_counts:
                _record("would-raise", type(self), name)
        elif name not in _eff(type(self)):
            _record("would-raise", type(self), name)
        return _orig(self, name)

    __getattr__._catchall_audit = True
    __getattr__.__qualname__ = orig.__qualname__
    type.__setattr__(owner, "__getattr__", __getattr__)


class _AuditStub:
    """Stands where a marked stub stood; records an inherited stub the
    receiver's own BC surface lacks (would-mask), then answers as before."""
    __slots__ = ("name", "fn")

    def __init__(self, name, fn):
        self.name = name
        self.fn = fn

    def __get__(self, obj, owner=None):
        if obj is None:
            return self.fn
        cls = type(obj)
        if _is_bag(cls):
            # What app_surface's deferral answers on a bag class.
            return cls.__getattr__(obj, self.name)
        if self.name not in _eff(cls):
            _record("would-mask", cls, self.name)
        return self.fn.__get__(obj, owner)


def _convert(cls, orig_is_stub):
    for name, v in list(cls.__dict__.items()):
        if type(v) is FunctionType and orig_is_stub(v):
            type.__setattr__(cls, name, _AuditStub(name, v))


def _install():
    import App  # noqa: F401  (the whole App surface, installed)
    from engine.core import app_surface, ids
    from engine.appc.characters import CharacterClass
    from engine.appc.sets import SetClass

    _SKIP.add(os.path.abspath(__file__))
    _SKIP.add(app_surface.__file__)
    if __file__.endswith("c"):
        _SKIP.add(__file__[:-1])

    orig_is_stub = app_surface.is_stub

    def is_stub(attr):
        return type(attr) is _AuditStub or orig_is_stub(attr)

    app_surface.is_stub = is_stub
    for cls in app_surface._all_classes():
        _convert(cls, orig_is_stub)

    orig_install = app_surface.install

    def install(cls):
        orig_install(cls)
        _convert(cls, orig_is_stub)

    app_surface.install = install

    _wrap_catch_all(ids.TGObject, False)
    _wrap_catch_all(CharacterClass, False)
    _wrap_catch_all(SetClass, False)
    for k in (App._TGTypedEvent, App._UtopiaModule, App._SystemWrapper):
        _wrap_catch_all(k, True)
    ids.clear_implements_cache()
    _STATE["installed"] = True
    _STATE["ids"] = ids


def pytest_sessionstart(session):
    if os.environ.get(ENV):
        _install()


def pytest_runtest_logstart(nodeid, location):
    _CURRENT[0] = nodeid
    if _STATE["installed"]:
        ids = sys.modules.get("engine.core.ids")
        if ids is not _STATE["ids"] or not getattr(
                ids.TGObject.__dict__["__getattr__"], "_catchall_audit", False):
            _ROWS[("reinstall", "", "", "", "", "", "")] += 1
            _install()


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get(ENV)
    if not path or not _STATE["installed"]:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, n in sorted(_ROWS.items(), key=lambda kv: (-kv[1], kv[0])):
            kind, owner, name, site, access, parent, src = key
            fh.write(json.dumps({
                "kind": kind, "owner": owner, "name": name, "site": site,
                "access": access, "parent": parent, "src": src, "count": n,
                "first_test": _FIRST.get(key, "")}) + "\n")
