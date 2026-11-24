"""No C++ exception crosses a raw CPython entry (checkpoint A sweep A7b,
Ruling CPA-3 D1).

A raw entry -- a PyMethodDef's function, a type slot, a PyGetSetDef
getter / setter, a method table METHOD row -- has no pybind dispatcher
around it: a C++ exception leaving one reaches std::terminate. Every one in
native/src/host is registered through cxx_errors.h's guard (THE GUARD):
`cxx_errors::meth<&f>()` for a PyMethodDef, `cxx_errors::guarded<&f>` for a
slot or getset position, `cxx_errors::nothrow<&f>` for a tp_traverse (f
declared noexcept), and the METHOD macro wraps every .def row itself.

Two halves:

* THE SOURCE GUARD reads native/src/host (tests/helpers/cpp_rows.py, no
  build) and fails on any registration not spelled that way, naming the
  file, line and the spelling to use. It fails CLOSED: a row, table item
  or def it cannot read is a failure too, never a skip. A function or
  object CPython's headers declare (PyAPI_FUNC / PyAPI_DATA) and `nullptr`
  are accepted by rule; ALLOW names the rest, each with a reason.
* THE PROBES arm each signature's trampoline fault point
  (`_h.cxx_set_fault("entry.<sig>")`) and make exactly one call through a
  real entry: MemoryError proves the call went through that signature's
  trampoline (without the guard the point does not exist and the call
  returns normally), then the entry works once more and nothing was
  written. Not probed: tp_clear ("entry.inquiry"; CPython reaches it only
  from a GC pass, whose own code reports its error) and sq_ass_item
  ("entry.ssize_ass"; Python's item assignment takes the type's
  mp_ass_subscript first). The source guard covers both registrations.
"""
import re
import sys

import pytest

import _dauntless_host as _h
from tests.helpers import cpp_rows

# ── THE SOURCE GUARD ────────────────────────────────────────────────────────

_NS = r"(?:::)?(?:dauntless::host::)?(?:cxx_errors|cxe)::"
_METH = re.compile(_NS + r"meth<.+>\(\)")
_GUARDED = re.compile(_NS + r"guarded<.+>")
_NOTHROW = re.compile(_NS + r"nothrow<.+>")
_NULL = re.compile(r"nullptr|NULL|0")
_CPYTHON = re.compile(r"&?(_?Py\w+)(?:\.(?:tp|mp|sq|nb|am)_\w+)?")
_DEF_FN = re.compile(r"\(?[\w:]+(<.*>)?\)?|SLOT\(\w+\)|GLOBAL_CALL\(\w+, ?\w+\)")

# (file, key) -> why the entry is not spelled through the guard. `key` is
# the row's function expression.
ALLOW = {
    ("native/src/host/method_getters.cc", "fn"):
        "make_def's PyMethodDef{..., fn, ...}: `fn` is a parameter; its sources "
        "(kTrampolines, kCallTrampolines, a table entry's impl.fn) are guarded where "
        "they are made (the pool check below, the METHOD macro check)",
    ("native/src/host/host_bindings.cc", "vc"):
        "make()'s `e->vectorcall = vc`: `vc` is a parameter; both callers pass a "
        "guarded<> (the make() check below)",
}

_GLOBAL_BANS = [
    (re.compile(r"reinterpret_cast\s*<\s*PyCFunction\s*>"), "a hand cast to PyCFunction"),
    (re.compile(r"\(\s*PyCFunction\s*\)"), "a C cast to PyCFunction"),
    (re.compile(r"#\s*define\s+(FASTCALL|FC|FAST|OBJ_FASTCALL)\b"), "a per-file cast macro"),
    (re.compile(r"PyCFunction\s+(fast|fc)\s*\("), "a per-file cast helper"),
    (re.compile(r"(?:\.|->)\s*ml_meth\s*=(?!=)"),
     "an ml_meth written outside a scanned row (a run-time or designated write)"),
]
# Files that may cast to PyCFunction: the guard itself, and the method
# table's Impl (it stores a trampoline of any signature as a PyCFunction).
_BAN_EXEMPT = {"native/src/host/cxx_errors.h", "native/src/host/method_table.h"}


def _cpython_symbols():
    """Every function and object CPython's headers declare (PyAPI_FUNC /
    PyAPI_DATA): a slot or getset may name one of these, and nothing else
    with a Py prefix (an own `PyFoo_dealloc` is a raw entry)."""
    import sysconfig
    from pathlib import Path
    inc = Path(sysconfig.get_paths()["include"])
    assert (inc / "Python.h").is_file(), "no CPython headers at %s" % inc
    decl = re.compile(r"PyAPI_(?:FUNC|DATA)\(([^()]|\([^()]*\))*\)\s*[\s*]*(\w+)")
    out = set()
    for h in inc.rglob("*.h"):
        out.update(m.group(2) for m in decl.finditer(h.read_text(errors="replace")))
    return out


_CPYTHON_SYMBOLS = _cpython_symbols()


def _is_cpython(x):
    m = _CPYTHON.fullmatch(x)
    return bool(m) and m.group(1) in _CPYTHON_SYMBOLS


# Slots whose C signature is tp_dealloc's, void(PyObject*), but whose
# contract is not: Guard<F, void(*)(PyObject*)> untracks the object and
# reports unraisable, which is right for a dealloc only. A tp_finalize or
# tp_del needs its own trampoline shape in cxx_errors.h first.
_NOT_DEALLOC_SHAPE = {"tp_finalize", "tp_del"}


def _accepted(e):
    x = e.expr
    if e.role in _NOT_DEALLOC_SHAPE:
        return _NULL.fullmatch(x) or _is_cpython(x)
    if e.kind == "methods":
        return _METH.fullmatch(x) or _NULL.fullmatch(x)
    if e.kind == "def":
        return _DEF_FN.fullmatch(x)
    if e.role == "tp_traverse":
        return _NOTHROW.fullmatch(x) or _NULL.fullmatch(x) or _is_cpython(x)
    return _GUARDED.fullmatch(x) or _NULL.fullmatch(x) or _is_cpython(x)


def _advice(e):
    if e.role in _NOT_DEALLOC_SHAPE:
        return ("guarded<> has tp_dealloc's shape only (untrack + unraisable): add a "
                "%s trampoline shape to cxx_errors.h first" % e.role)
    if e.kind == "methods":
        return "write cxx_errors::meth<&f>() (cxx_errors.h THE GUARD)"
    if e.kind == "def":
        return "name the C function itself (no cast, no lambda): the METHOD macro guards it"
    if e.role == "tp_traverse":
        return "write cxx_errors::nothrow<&f> and declare f noexcept"
    return "write cxx_errors::guarded<&f> (cxx_errors.h THE GUARD)"


def _what(e):
    return {"methods": "PyMethodDef", "def": "METHOD", "getset": "PyGetSetDef"}.get(
        e.kind, "slot")


def _scan():
    """Every entry, and every place the parser could not read (fails
    closed: an unreadable row is a guard failure, never a skip)."""
    entries, problems = [], []
    for src in cpp_rows.sources():
        entries += cpp_rows.method_rows(src)
        entries += cpp_rows.getset_rows(src)
        cpp_rows.stray_defs(src)
        slots, probs = cpp_rows.slot_rows(src)
        entries += slots
        problems += probs + src.problems
    for src in cpp_rows.def_sources():
        entries += cpp_rows.def_rows(src)
        problems += src.problems
    return entries, problems


def _structural():
    """The registrations that are not rows: the METHOD macro, the two
    trampoline pools, host_bindings' vectorcall make() callers."""
    out = []
    mt = cpp_rows.Source(cpp_rows.HOST / "method_table.cc")
    bodies = [mt.raw[a:b] for name, a, b in mt.macro_defs
              if name == "METHOD" and "mt::Entry{" in mt.st[a:b]]
    if len(bodies) != 1 or "impl_of(" not in bodies[0]:
        out.append("native/src/host/method_table.cc: the METHOD macro that builds mt::Entry{ "
                   "must register its c_function through impl_of( (cxx_errors::guarded)")
    mg = cpp_rows.Source(cpp_rows.HOST / "method_getters.cc")
    for fn in ("make_trampolines", "make_call_trampolines"):
        m = re.search(r"\b%s\s*\([^)]*\)\s*\{" % fn, mg.st)
        body = mg.raw[m.end():cpp_rows.close_of(mg.st, m.end() - 1)] if m else ""
        if "guarded<" not in body:
            out.append("native/src/host/method_getters.cc: %s must return "
                       "cxx_errors::guarded<&...> trampolines" % fn)
    hb = cpp_rows.Source(cpp_rows.HOST / "host_bindings.cc")
    calls = re.findall(r"\bmake\(&\w+Type,\s*([^,]+),", hb.st)
    if len(calls) != 2 or not all(_GUARDED.fullmatch(c.strip()) for c in calls):
        out.append("native/src/host/host_bindings.cc: both make(&...Type, vc, ...) callers "
                   "must pass cxx_errors::guarded<&...> (found %r)" % (calls,))
    return out


def test_every_raw_entry_is_registered_through_the_guard():
    entries, problems = _scan()
    used_allow = set()
    bad = list(problems) + _structural()
    for e in entries:
        if (e.path, e.expr) in ALLOW:
            used_allow.add((e.path, e.expr))
            continue
        if _accepted(e):
            continue
        bad.append('%s:%d %s %s %s: "%s" is a raw entry -- %s, or add (file, key): '
                   "reason to ALLOW" % (e.path, e.line, _what(e), e.key, e.role, e.expr,
                                        _advice(e)))
    for src in cpp_rows.sources():
        if src.rel in _BAN_EXEMPT:
            continue
        for rx, what in _GLOBAL_BANS:
            for m in rx.finditer(src.st):
                bad.append("%s:%d %s (%s): register through cxx_errors::meth<&f>()"
                           % (src.rel, src.raw.count("\n", 0, m.start()) + 1, what,
                              m.group(0)))
    for key, why in ALLOW.items():
        if not why.strip():
            bad.append("ALLOW %s has no reason" % (key,))
        if key not in used_allow:
            bad.append("ALLOW %s matches no entry: stale, delete it" % (key,))
    assert not bad, "\n".join(sorted(set(bad)))


_TRASHCAN = re.compile(r"\bPy_TRASHCAN_(\w+)\s*\(")
_DEALLOC_DEF = re.compile(r"\b(\w+)\s*\(\s*PyObject\s*\*\s*\w*\s*\)\s*(?:noexcept\s*)?\{")


def _trashcan_problems():
    """Every Py_TRASHCAN_BEGIN(op, dealloc) in native/src/host names, as its
    `dealloc`, exactly what its type's tp_dealloc slot registers: CPython's
    _PyTrash_cond compares the two by identity, so naming the raw f under a
    guarded<&f> slot silently turns the trashcan off. Fails closed: a
    trashcan outside a `void f(PyObject*)` body, one whose f no tp_dealloc
    slot in the file registers, and the other trashcan spellings are
    problems."""
    out = []
    count = 0
    for src in cpp_rows.sources():
        deallocs = [e for e in cpp_rows.slot_rows(src)[0] if e.role == "tp_dealloc"]
        for m in _TRASHCAN.finditer(src.st):
            where = "%s:%d" % (src.rel, src.raw.count("\n", 0, m.start()) + 1)
            if m.group(1) != "BEGIN":
                out.append("%s Py_TRASHCAN_%s: write Py_TRASHCAN_BEGIN(op, "
                           "cxx_errors::guarded<&f>) (the guard reads no other spelling)"
                           % (where, m.group(1)))
                continue
            count += 1
            i = m.end() - 1
            args = cpp_rows.split_top(src.st, i + 1, cpp_rows.close_of(src.st, i))
            fns = [f for f in _DEALLOC_DEF.finditer(src.st, 0, m.start())
                   if f.group(1) not in ("if", "for", "while", "switch")]
            if len(args) != 2 or not fns:
                out.append("%s Py_TRASHCAN_BEGIN: not two arguments inside a "
                           "`void f(PyObject*)` body: the guard cannot read it" % where)
                continue
            name = fns[-1].group(1)
            named = src.text(*args[1])
            want = [e.expr for e in deallocs
                    if re.fullmatch(_NS + r"guarded<&(?:\w+::)*%s>" % re.escape(name), e.expr)]
            if not want:
                out.append("%s Py_TRASHCAN_BEGIN in %s: no tp_dealloc slot in this file "
                           "registers cxx_errors::guarded<&%s>" % (where, name, name))
            elif named not in want:
                out.append('%s Py_TRASHCAN_BEGIN in %s names "%s": write "%s" (the '
                           "function its tp_dealloc slot registers; _PyTrash_cond compares "
                           "them by identity)" % (where, name, named, want[0]))
    return out, count


def test_every_trashcan_names_the_guarded_dealloc():
    bad, count = _trashcan_problems()
    assert not bad, "\n".join(sorted(bad))
    assert count >= 3, "the guard found %d Py_TRASHCAN_BEGIN: the parser broke" % count


def test_the_parser_still_finds_the_rows():
    """Floors, not pins: a regex that stops matching fails here instead of
    passing the guard vacuously."""
    entries, _ = _scan()
    count = {}
    for e in entries:
        if _NULL.fullmatch(e.expr):
            continue  # an absent setter / slot: no function to check
        count[e.kind] = count.get(e.kind, 0) + 1
    # The plan's floors (a7b-plan.md §3.1.8), each below the count at
    # checkpoint A sweep A7b fix round 1 (def 1029, methods 598, slots 80,
    # getset 122), counted on FUNCTION positions only (a sentinel, an
    # absent setter or slot is not one) and with a row macro counted once
    # per use. A drop under one means a reader stopped matching.
    floors = {"def": 1000, "methods": 590, "slots": 70, "getset": 115}
    for kind, floor in floors.items():
        assert count.get(kind, 0) >= floor, (
            "the parser found %d %s entries (floor %d): the parser broke, not the code"
            % (count.get(kind, 0), kind, floor))


# ── THE PROBES: one per C signature, through a real entry ───────────────────


@pytest.fixture
def fault():
    def arm(name):
        _h.cxx_set_fault(name)
    yield arm
    _h.cxx_set_fault(None)


def _ship(name="Probe"):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


def test_a_def_noargs_row_runs_in_its_trampoline(fault):
    """entry.cfunction through a .def METH_NOARGS row (ShipClass.GetAI)."""
    ship = _ship()
    get_ai = ship.GetAI
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        get_ai()
    assert get_ai() is None


def test_a_def_meth_o_row_runs_in_its_trampoline(fault):
    """entry.cfunction through a .def METH_O row (ObjectClass.SetName): the
    name is not written."""
    ship = _ship("Before")
    set_name = ship.SetName
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        set_name("After")
    assert ship.GetName() == "Before"
    set_name("After")
    assert ship.GetName() == "After"


def test_a_slot_row_runs_in_its_pool_trampoline(fault):
    """entry.cfunction through the SLOT pool (TGObject.GetObjID,
    method_getters.cc kTrampolines)."""
    ship = _ship()
    get_id = ship.GetObjID
    want = get_id()
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        get_id()
    assert get_id() == want


class _Target:
    """A GLOBAL_CALL target that reaches no native entry of its own."""
    def go(self):
        return 7


_TARGET = _Target()


class _GlobalCallOwner:
    """The probe's class: module level, because the pool (kCallPool, 16
    trampolines, no release) keys a slot by (class, method name) and holds
    the class. A local class took a fresh slot on every run; this one takes
    one for the whole process and a rerun reuses it."""


def test_a_global_call_row_runs_in_its_pool_trampoline(fault):
    """entry.cfunction through the GLOBAL_CALL pool (method_getters.cc
    kCallTrampolines; a .def GLOBAL_CALL row is installed the same way),
    with a pure Python target so the pool's trampoline is the only entry."""
    _h.install_global_call(_GlobalCallOwner, "Go", globals(), "_TARGET", "go", "probe")
    go = _GlobalCallOwner().Go
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        go()
    assert go() == 7


def test_a_def_fastcall_row_runs_in_its_trampoline(fault):
    """entry.fastcall through a .def METH_FASTCALL row (TGCondition.SetActive):
    the condition stays inactive."""
    from engine.appc.ai import TGCondition
    cond = TGCondition()
    set_active = cond.SetActive
    fault("entry.fastcall")
    with pytest.raises(MemoryError):
        set_active()
    assert not cond.IsActive()
    set_active()
    assert cond.IsActive()


def test_a_module_fastcall_function_runs_in_its_trampoline(fault):
    """entry.fastcall through a module PyMethodDef (method_table.cc kDefs)."""
    families = _h.method_table_families
    want = families()
    fault("entry.fastcall")
    with pytest.raises(MemoryError):
        families()
    assert families() == want


def test_a_def_fastcall_keywords_row_runs_in_its_trampoline(fault):
    """entry.fastcall_kw through a .def METH_FASTCALL | METH_KEYWORDS row
    (ObjectClass.SetTranslateXYZ): the translation is not written."""
    ship = _ship()
    move = ship.SetTranslateXYZ
    move(1.0, 2.0, 3.0)
    fault("entry.fastcall_kw")
    with pytest.raises(MemoryError):
        move(4.0, 5.0, 6.0)
    p = ship.GetTranslate()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    move(4.0, 5.0, 6.0)
    p = ship.GetTranslate()
    assert (p.x, p.y, p.z) == (4.0, 5.0, 6.0)




def test_in_system_warps_pybind_errors_keep_their_own_type(fault):
    """OD-3 (Ruling CPA-7), checkpoint A sweep A7b C3: travel_native.cc's
    lambda guard is absorbed by THE GUARD, so InSystemWarp's py::type_error
    for a wrong arity is TypeError (the lambda made every std::exception a
    RuntimeError), and its trampoline point is entry.fastcall_kw."""
    ship = _ship()
    target = _ship("Target")
    warp = ship.InSystemWarp
    with pytest.raises(TypeError, match=r"^InSystemWarp\(target, distance\)$"):
        warp(target)
    fault("entry.fastcall_kw")
    with pytest.raises(MemoryError):
        warp(None, 1.0)
    assert warp(None, 1.0) == 0
    assert not ship.IsDoingInSystemWarp()


class _Base:
    pass


def test_a_vectorcall_slot_runs_in_its_trampoline(fault):
    """entry.vectorcall through a FireUpdate's per-object vectorcall
    (host_bindings.cc fireupd): its wrong-arity error is not reached."""
    fu = _h.make_fire_update(_Base)
    with pytest.raises(TypeError):
        fu()
    fault("entry.vectorcall")
    with pytest.raises(MemoryError):
        fu()
    with pytest.raises(TypeError):
        fu()


def test_a_descr_get_slot_runs_in_its_trampoline(fault):
    """entry.ternary through a FireUpdate's tp_descr_get (bound like a
    function): no method is made."""
    fu = _h.make_fire_update(_Base)
    get = type(fu).__get__
    obj = _Base()
    fault("entry.ternary")
    with pytest.raises(MemoryError):
        get(fu, obj, _Base)
    assert get(fu, obj, _Base).__self__ is obj


def test_a_dealloc_that_throws_is_unraisable_and_keeps_the_pending_error(
        fault, monkeypatch):
    """entry.dealloc through a FireUpdate's tp_dealloc, run while a KeyError
    is propagating: the trampoline reports MemoryError as unraisable with
    the TYPE as its object, the KeyError still propagates (not replaced, not
    cleared into a SystemError), and the leaked object was untracked first
    (a gc pass after does not crash). The object's last reference is an
    operand on drop()'s value stack, so it dies DURING the unwind, with the
    KeyError set (A7b fix round 1, I2: a frame local died only after the
    error was caught, with nothing pending)."""
    import gc
    seen = []
    monkeypatch.setattr(sys, "unraisablehook",
                        lambda u: seen.append((u.exc_type, u.object)))
    held = [_h.make_fire_update(_Base)]
    kind = type(held[0])

    def drop():
        return (held.pop(), {}["pending"])
    fault("entry.dealloc")
    in_unwind = None
    with pytest.raises(KeyError, match="pending"):
        try:
            drop()
        except KeyError:
            in_unwind = list(seen)  # the dealloc already ran: in the unwind
            raise
    assert in_unwind == [(MemoryError, kind)]
    assert seen == [(MemoryError, kind)]
    gc.collect()
    del seen[:]
    held.append(_h.make_fire_update(_Base))
    held.pop()
    gc.collect()
    assert seen == []


# ── The trashcan names the guarded dealloc (A7b fix round 1, I1) ────────────
#
# CPython's Py_TRASHCAN_BEGIN(op, dealloc) engages only while
# `Py_TYPE(op)->tp_dealloc == dealloc` (_PyTrash_cond), so a dealloc whose
# slot is cxx_errors::guarded<&f> must name guarded<&f>, not f, or a long
# chain of deallocs recurses on the C stack instead of being deferred. Each
# probe below drops a chain of 200 records, each the only holder of the
# next, with a marker freed AFTER its next link: the markers die innermost
# first, in one unbroken run, unless the trashcan deferred the deep part.
# 200 is far below a stack overflow, so a regression fails here instead of
# crashing the process. 3.11 / 3.12 defer at a nesting level of 50
# (_PyTrash_UNWIND_LEVEL); 3.13 counts the C recursion budget instead, which
# a chain this short never reaches.

_CHAIN = 200
_trashcan_by_level = pytest.mark.skipif(
    sys.version_info >= (3, 13),
    reason="3.13's trashcan defers on the C recursion budget, not a nesting level of 50")


def _descending_runs(log):
    """The lengths of log's maximal runs i, i-1, i-2, ..."""
    out, cur = [], 1
    for a, b in zip(log, log[1:]):
        if b == a - 1:
            cur += 1
        else:
            out.append(cur)
            cur = 1
    return out + [cur]


def _marker(i, log, refs):
    """A function (its dealloc has no trashcan of its own, so it dies
    inline) whose death logs i."""
    import weakref

    def m():
        pass
    refs.append(weakref.ref(m, lambda _r, i=i: log.append(i)))
    return m


def _assert_deferred(log):
    assert sorted(log) == list(range(_CHAIN))
    assert log[0] != _CHAIN - 1 and max(_descending_runs(log)) <= 50, (
        "the chain was freed by plain recursion (innermost marker first, a run of %d): "
        "the dealloc's Py_TRASHCAN_BEGIN does not name the function its tp_dealloc "
        "slot registers (cxx_errors::guarded<&f>)" % max(_descending_runs(log)))


@_trashcan_by_level
def test_a_shuttle_record_chain_is_freed_through_the_trashcan():
    """ShuttleRecord (shuttle_native.cc record_dealloc): record_clear drops
    `ship` (the next record) before `killer` (the marker)."""
    log, refs = [], []
    head = None
    for i in reversed(range(_CHAIN)):
        r = _h.ShuttleRecord(i + 1, "Probe")
        r.ship = head
        r.killer = _marker(i, log, refs)
        head = r
    del r
    head = None
    _assert_deferred(log)


@_trashcan_by_level
def test_a_timer_table_chain_is_freed_through_the_trashcan():
    """TimerTable (timer_bindings.cc table_dealloc). Each table's one value
    is a function standing in for a TGTimer (a TimerRecord as _trec, a
    GetObjID): a function's dealloc has no trashcan, and func_clear drops
    __module__ (the next table) before __doc__ (the marker)."""
    log, refs = [], []
    mgr = _timer_manager()
    head = None
    for i in reversed(range(_CHAIN)):
        def timer():
            pass
        timer._trec = _h.timer_record()
        timer.GetObjID = lambda i=i: i
        timer.__module__ = head
        timer.__doc__ = _marker(i, log, refs)
        mgr._timer_table = _h.timer_table()
        mgr.AddTimer(timer)
        head = mgr._timer_table
    del timer
    mgr._timer_table = _h.timer_table()
    head = None
    _assert_deferred(log)


def test_a_varargs_function_runs_in_its_trampoline(fault):
    """entry.cfunction through a module METH_VARARGS def (set_members.cc
    _set_members_copy): no copy is made."""
    copy = _h._set_members_copy
    cls = _h.SetMembers
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        copy({"a": 1}, cls)
    assert dict(copy({"a": 1}, cls)) == {"a": 1}


def test_a_varargs_keywords_method_runs_in_its_trampoline(fault):
    """entry.ternary through a METH_VARARGS | METH_KEYWORDS method (the
    DAUNTLESS_REFUSE rows, set_members.cc): the refusal's TypeError is not
    reached, and the members are untouched."""
    members = _h._set_members_copy({"a": 1}, _h.SetMembers)
    pop = members.pop
    with pytest.raises(TypeError):
        pop("a")
    fault("entry.ternary")
    with pytest.raises(MemoryError):
        pop("a")
    with pytest.raises(TypeError):
        pop("a")
    assert dict(members) == {"a": 1}


# ── Slot and getset probes (C6) ─────────────────────────────────────────────


def _timer_manager():
    from engine.appc.events import TGEventManager
    from engine.appc.timers import TGTimerManager
    return TGTimerManager(TGEventManager())


def test_a_getter_runs_in_its_trampoline(fault):
    """entry.getter through a PyGetSetDef getter (a TimerRecord's start)."""
    rec = _h.timer_record()
    want = rec.start
    fault("entry.getter")
    with pytest.raises(MemoryError):
        rec.start
    assert rec.start == want


def test_a_setter_runs_in_its_trampoline(fault):
    """entry.setter through a PyGetSetDef setter in a macro row (PR_D, a
    ParticleRecord's emit_life): the value is not written."""
    from engine.appc import particles as P
    rec = P.AnimTSParticleController().__dict__["_prec"]
    before = rec.emit_life
    fault("entry.setter")
    with pytest.raises(MemoryError):
        rec.emit_life = before + 1.0
    assert rec.emit_life == before
    rec.emit_life = before + 1.0
    assert rec.emit_life == before + 1.0


def test_a_repr_slot_runs_in_its_trampoline(fault):
    """entry.unary through tp_repr (a TimerRecord)."""
    rec = _h.timer_record()
    want = repr(rec)
    fault("entry.unary")
    with pytest.raises(MemoryError):
        repr(rec)
    assert repr(rec) == want


def test_an_iternext_slot_runs_in_its_trampoline(fault):
    """entry.unary through a PyType_Slot tp_iternext (the subsystem match
    iterator, subsystem_match.cc): NULL with an error is the error, not
    StopIteration; the faulted step consumed no item."""
    import App
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("Probe")
    first = next(ship.StartGetSubsystemMatch(App.CT_WEAPON_SYSTEM))
    assert first is not None
    it = ship.StartGetSubsystemMatch(App.CT_WEAPON_SYSTEM)
    fault("entry.unary")
    with pytest.raises(MemoryError):
        next(it)
    assert next(it) is first


def test_a_new_slot_runs_in_its_trampoline(fault):
    """entry.new through tp_new (PropertyMask, properties_native.cc)."""
    mask = _h.PropertyMask
    fault("entry.new")
    with pytest.raises(MemoryError):
        mask("probe")
    assert type(mask("probe")) is mask


def test_an_init_slot_runs_in_its_trampoline(fault):
    """entry.int_ternary through tp_init (SetMembers, set_members.cc): its
    no-arguments TypeError is not reached."""
    cls = _h.SetMembers
    with pytest.raises(TypeError):
        cls(1)
    fault("entry.int_ternary")
    with pytest.raises(MemoryError):
        cls(1)
    assert dict(cls()) == {}


def test_a_mapping_assign_slot_runs_in_its_trampoline(fault):
    """entry.int_ternary through a positional PyMappingMethods'
    mp_ass_subscript (SetMembers' refusal): nothing is written."""
    members = _h._set_members_copy({"a": 1}, _h.SetMembers)
    with pytest.raises(TypeError):
        members["b"] = 2
    fault("entry.int_ternary")
    with pytest.raises(MemoryError):
        members["b"] = 2
    assert dict(members) == {"a": 1}


def test_a_number_slot_runs_in_its_trampoline(fault):
    """entry.cfunction through nb_inplace_or (SetMembers' refusal)."""
    members = _h._set_members_copy({"a": 1}, _h.SetMembers)
    with pytest.raises(TypeError):
        members |= {"b": 2}
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        members |= {"b": 2}
    assert dict(members) == {"a": 1}


def test_the_timer_views_slots_run_in_their_trampolines(fault):
    """A TimerTable view (timer_bindings.cc): mp_length (entry.ssize),
    sq_contains (entry.objobj), mp_subscript (entry.cfunction)."""
    view = _timer_manager()._timers
    assert len(view) == 0 and 7 not in view
    fault("entry.ssize")
    with pytest.raises(MemoryError):
        len(view)
    fault("entry.objobj")
    with pytest.raises(MemoryError):
        7 in view
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        view[7]
    with pytest.raises(KeyError):
        view[7]
    assert len(view) == 0 and 7 not in view


def test_the_instance_ids_hash_and_compare_run_in_their_trampolines(fault):
    """entry.ssize through tp_hash and entry.richcompare through
    tp_richcompare (InstanceId, instance_id_type.cc)."""
    a, b = _h.InstanceId(), _h.InstanceId()
    want = hash(a)
    fault("entry.ssize")
    with pytest.raises(MemoryError):
        hash(a)
    fault("entry.richcompare")
    with pytest.raises(MemoryError):
        a == b
    assert hash(a) == want and a == b


def test_a_list_subtypes_slots_run_in_their_trampolines(fault):
    """TorpedoActiveList (torpedoes_native.cc): mp_ass_subscript
    (entry.int_ternary) and sq_inplace_concat (entry.cfunction). Its
    sq_ass_item is not reachable from Python (PyObject_SetItem prefers
    mp_ass_subscript), so it is not probed."""
    al = _h.TorpedoActiveList()
    fault("entry.int_ternary")
    with pytest.raises(MemoryError):
        del al[0:0]
    fault("entry.cfunction")
    with pytest.raises(MemoryError):
        al += []
    del al[0:0]
    al += []
    assert list(al) == []


def test_an_owned_descr_read_runs_in_its_trampoline(fault):
    """entry.ternary through OwnedDescr's tp_descr_get (owned_descr.cc), the
    C get that _descr_get_is_c recognises (is_c_get compares against the
    trampoline)."""
    from engine.appc import native_combat as nc
    from engine.appc.subsystems import ShipSubsystem

    class Holder(ShipSubsystem):
        y = nc.OwnedScalar(float, key="_length")

        def __init__(self) -> None:
            pass
    assert _h._descr_get_is_c(type(vars(Holder)["y"]))
    h = Holder()
    nc.register(h, "Subsystem")
    h.y = 3.0
    get = type(vars(Holder)["y"]).__get__
    d = vars(Holder)["y"]
    fault("entry.ternary")
    with pytest.raises(MemoryError):
        get(d, h, Holder)
    assert get(d, h, Holder) == 3.0

# ── THE PATTERN's translation: pybind's own (C1b, Ruling CPA-7 OD-1) ───────

# std::bad_alloc's what(): "std::bad_alloc" (libc++, libstdc++), "bad
# allocation" (MSVC). The type is pinned exactly; the text to the platform's.
_BAD_ALLOC_WHAT = frozenset({"std::bad_alloc", "bad allocation"})

_KINDS = [
    ("bad_alloc", MemoryError, _BAD_ALLOC_WHAT),
    ("runtime_error", RuntimeError, "a probe"),
    ("invalid_argument", ValueError, "a probe"),
    ("domain_error", ValueError, "a probe"),
    ("length_error", ValueError, "a probe"),
    ("range_error", ValueError, "a probe"),
    ("out_of_range", IndexError, "a probe"),
    ("overflow_error", OverflowError, "a probe"),
    ("cast_error", RuntimeError, "a probe"),
    ("type_error", TypeError, "a probe"),
    ("error_already_set", KeyError, "'a probe'"),
    ("unknown", RuntimeError, "Caught an unknown exception!"),
]


@pytest.mark.parametrize("kind, exc, text", _KINDS, ids=[k for k, _e, _t in _KINDS])
def test_a_raw_entry_raises_what_a_pybind_binding_raises(fault, kind, exc, text):
    """Each C++ exception out of a raw entry is the Python error pybind's
    dispatcher sets for it (set_from_current is
    pybind11::detail::try_translate_exceptions): std::invalid_argument is
    ValueError, out_of_range IndexError, overflow_error OverflowError,
    where the old table made every std::exception a RuntimeError."""
    families = _h.method_table_families
    want = families()
    _h.cxx_set_fault("entry.fastcall", "a probe", kind)
    with pytest.raises(exc) as info:
        families()
    assert type(info.value) is exc
    if isinstance(text, frozenset):
        assert str(info.value) in text
    else:
        assert str(info.value) == text
    assert families() == want


def test_an_inner_guard_translates_as_pybind_does(fault):
    """A body-internal guard (call_native's, fault point
    "method_table.call_native") reaches the same translation: a
    std::invalid_argument (the mirror's kind mismatch) is ValueError, not
    RuntimeError."""
    import App
    from engine.appc.subsystems import RepairSubsystem
    bay = RepairSubsystem("Repair")
    evt = App.TGEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    _h.cxx_set_fault("method_table.call_native", "kind mismatch", "invalid_argument")
    with pytest.raises(ValueError, match="^kind mismatch$"):
        bay.ProcessEvent(evt)
    bay.ProcessEvent(evt)


def test_the_fault_seam_refuses_an_unknown_kind():
    with pytest.raises(TypeError):
        _h.cxx_set_fault("entry.fastcall", "a probe", "no_such_kind")
    with pytest.raises(TypeError):
        _h.cxx_set_fault("entry.fastcall", "a probe", 1)
    assert _h.cxx_set_fault(None) is None
