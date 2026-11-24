"""Native code calls C directly; it never looks C up by its Python name
(checkpoint A sweep A8c-2, Ruling OVR-1 option A, Ruling CPA-17).

THE RULE (method_table.h): a patch or subclass override changes Python
callers only; native code calls the C function, never the class attribute.
So code in native/src/host must not

* fetch a C function off `_dauntless_host` by its Python name (R1), or off
  an engine / App module where the attribute IS a `_dauntless_host`
  builtin (R3), or through a Python function that only forwards to one
  (R4, the thin wrappers);
* call a C-implemented App method (a METHOD row of methods/*.def) by
  attribute on an object (R2),

except where an entry below says why (ALLOW), or where the retirement is
still owed (TRANSITIONAL, each naming the commit that retires it).

THE SOURCE GUARD reads native/src/host (tests/helpers/cpp_lookups.py, no
build): every lookup primitive (GetAttr / CallMethod / .attr / import...)
and every call of a lookup HELPER (a function that passes one of its own
parameters to a primitive as the name: HELPERS below, re-derived from the
source on every run, so the class cannot regrow behind a new wrapper). A
name is a string literal or an identifier traced in its file to one; any
other name is UNRESOLVED and fails unless UNRESOLVED_ALLOW says why.

It fails CLOSED: an unclassified site fails; a helper the source has that
HELPERS lacks, or the other way round, fails; an ALLOW / TRANSITIONAL /
UNRESOLVED_ALLOW name that matches no site is stale and fails; and floors
keep a parser that stopped matching from passing vacuously.

Tables are keyed (file, function): `function` is the namespace-qualified
enclosing function at file depth (a lambda counts as the function it is
written in). A value is (names, reason) -- every resolved name the entry
covers, each of which must still match a site -- or a list of such pairs
when one function's sites need different reasons. An ALLOW reason for an
App method (R2) says which class it is: `fallback:` (name the gate),
`python callee:`, `honour:` (on method_table.h's honour list), `SDK caller
semantics:` (Ruling CPA-17 OD-C8). A TRANSITIONAL reason starts with the
commit that retires it: `A8c-3:` (C fetched by name, plan §1.2 (i)) or
`A8c-4:` (an App method by attribute, §1.2 (ii)).
"""
import ast
import importlib
import importlib.util
import re

import pytest

import _dauntless_host as _h
from tests.helpers import cpp_lookups as cl
from tests.helpers.cpp_lookups import H

# ── The rule engine (data-free: the tables are passed in) ───────────────────

# R2's reason classes (plan §1.3 R6, Ruling CPA-17 OD-C8: the native SDK-script
# stand-ins are "SDK caller semantics", a python callee).
_R2_REASONS = ("fallback:", "python callee:", "honour:", "SDK caller semantics:")


def _rows(table):
    """(path, function, names, reason) for every row: a key's value is one
    (names, reason) pair, or a list of them when one function's sites need
    different reasons."""
    for (path, fn), v in table.items():
        for names, reason in (v if isinstance(v, list) else [v]):
            yield path, fn, names, reason


def _allowed_names(table):
    out = {}
    for path, fn, names, reason in _rows(table):
        for n in names:
            out[(path, fn, n)] = reason
    return out


def _site_rules(site, ctx):
    """The rules `site` breaks (R1..R4), as short tags."""
    out = []
    if site.module == "_dauntless_host" or (site.name in ctx["host_exports"]
                                           and site.kind != "import"):
        out.append("R1")
    if (site.kind == "attr" and site.module is None and site.name in ctx["method_names"]
            and not ctx["gated"](site)):
        out.append("R2")
    if site.kind == "attr" and site.module is not None and site.name is not None:
        if ctx["c_builtin"](site.module, site.name):
            out.append("R3")
        if ctx["thin_wrapper"](site.module, site.name) and site.module not in ctx["facades"]:
            out.append("R4")
    return out


_FIX = {
    "R1": "call the C body directly (export it in a header), not `_dauntless_host.<name>`",
    "R2": "call the C function (method_table::call_native, or the family's C entry), "
          "not the attribute",
    "R3": "the attribute is a _dauntless_host builtin: call its C body directly",
    "R4": "the Python function only forwards to a _dauntless_host builtin: call the "
          "builtin's C body directly",
}


def _gated_body(scan, helpers, key):
    """A GATED helper's body reaches a gate before its own lookup, or its
    only lookups are calls of GATED helpers (call_native's shape)."""
    if scan.gate_ok.get(key):
        return True
    inner = scan.helper_inner.get(key, set())
    return bool(inner) and None not in inner and all(
        helpers.get(k, H()).gated for k in inner)


def _check(scan, *, helpers, allow, transitional, unresolved_allow, host_exports,
           method_names, c_builtin=lambda m, a: False, thin_wrapper=lambda m, a: False,
           facades=(), honour=None, honour_outside=None):
    """Every failure the tables leave, one string each (file:line, the
    function, the name and the fix)."""
    bad = list(scan.problems)
    honour_outside = honour_outside or {}
    ctx = dict(host_exports=host_exports, method_names=method_names,
               c_builtin=c_builtin, thin_wrapper=thin_wrapper, facades=facades,
               gated=lambda s: s.helper is not None and helpers.get(s.helper, H()).gated)
    allow_n = _allowed_names(allow)
    trans_n = _allowed_names(transitional)
    unres_n = _allowed_names(unresolved_allow)
    used = set()

    # The helper table against the helpers the source has.
    for key, got in scan.helpers.items():
        want = helpers.get(key)
        if want is None:
            bad.append("%s %s(): a new lookup helper (it passes its parameter as the name: "
                       "%s) -- register it in HELPERS" % (key[0], key[1], got))
        elif (want.obj, want.mod, want.name) != (got.obj, got.mod, got.name):
            bad.append("%s %s(): HELPERS says %s, the source says %s" % (
                key[0], key[1], want, got))
    for key, want in helpers.items():
        if key not in scan.helpers:
            bad.append("HELPERS %s matches no helper in the source: stale, delete it" % (key,))
        elif want.gated and not _gated_body(scan, helpers, key):
            bad.append("%s %s(): GATED, but its body reaches no gate (resolve_fixed / "
                       "call_native / is_object_class / a record check) before its lookup"
                       % key)

    for s in scan.sites:
        if s.param:
            continue  # a helper's own lookup: its callers are checked
        where = "%s:%d %s()" % (s.path, s.line, s.function)
        if s.name is None:
            k = (s.path, s.function, s.expr)
            if k in unres_n:
                used.add(("U",) + k)
                continue
            bad.append('%s %s: UNRESOLVED name "%s" -- name it with a literal or an '
                       "interned literal of this file, or add UNRESOLVED_ALLOW[(file, "
                       "function)] with the expression and a reason" % (where, s.via, s.expr))
            continue
        rules = _site_rules(s, ctx)
        k = (s.path, s.function, s.name)
        if k in trans_n:
            # A TRANSITIONAL row names a site the plan retires, flagged by a
            # rule or not (transform_store.get_store is no thin wrapper); it
            # is stale only when the site is gone.
            used.add(("T",) + k)
            continue
        if not rules:
            continue
        if k in allow_n:
            used.add(("A",) + k)
            if "R2" in rules and not allow_n[k].startswith(_R2_REASONS):
                bad.append("%s ALLOW %r: an App method by attribute needs a reason "
                           "starting with one of %s" % (where, s.name, _R2_REASONS))
            continue
        bad.append('%s %s "%s" (%s): %s -- or classify it in ALLOW / TRANSITIONAL'
                   % (where, s.via, s.name, "+".join(rules),
                      "; ".join(_FIX[r] for r in rules)))

    for tag, table in (("A", allow), ("T", transitional), ("U", unresolved_allow)):
        label = {"A": "ALLOW", "T": "TRANSITIONAL", "U": "UNRESOLVED_ALLOW"}[tag]
        for path, fn, names, reason in _rows(table):
            if not reason.strip():
                bad.append("%s %s has no reason" % (label, (path, fn)))
            if tag == "T" and not re.match(r"A8c-[34]: ", reason):
                bad.append("TRANSITIONAL %s: the reason must start with the commit "
                           "that retires it (\"A8c-3: \" or \"A8c-4: \")" % ((path, fn),))
            for n in names:
                if (tag, path, fn, n) not in used:
                    bad.append("%s %s %r matches no site: stale, delete it"
                               % (label, (path, fn), n))

    if honour is not None:
        for path, fn, names, reason in _rows(allow):
            if not reason.startswith("honour:"):
                continue
            listed = honour.get(path.rsplit("/", 1)[-1], set())
            for n in names:
                if n not in listed:
                    bad.append("ALLOW %s %r is honour:, but method_table.h's honour list "
                               "does not name it for %s" % ((path, fn), n, path))
        honoured = {p.rsplit("/", 1)[-1] for p, _fn, _n, r in _rows(allow)
                    if r.startswith("honour:")}
        for f in honour:
            if f in honour_outside:
                if f in honoured:
                    bad.append("HONOUR_OUTSIDE %s: an honour: ALLOW entry names it now -- "
                               "delete the exemption" % f)
                continue
            if f not in honoured:
                bad.append("method_table.h's honour list names %s, but no honour: ALLOW "
                           "entry does" % f)
        for f, why in honour_outside.items():
            if f not in honour:
                bad.append("HONOUR_OUTSIDE %s is not on method_table.h's honour list: stale"
                           % f)
            if not why.strip():
                bad.append("HONOUR_OUTSIDE %s has no reason" % f)
    return bad


# ── Self-tests: synthetic sources the guard must and must not flag ──────────

_P = "native/src/host/probe.cc"
_EXPORTS = {"rng_gauss", "object_init", "keys"}
_METHODS = {"GetName", "GetContainingSet", "SetTranslateXYZ"}


def _run(text, *, helpers=None, allow=None, transitional=None, unresolved=None, **kw):
    src = cl.Source(_P, text)
    found = cl.scan([src])
    return found, _check(found, helpers=helpers or {}, allow=allow or {},
                         transitional=transitional or {}, unresolved_allow=unresolved or {},
                         host_exports=_EXPORTS, method_names=_METHODS, **kw)


def test_self_an_app_method_by_attribute_is_flagged():
    _s, bad = _run('PyObject* f(PyObject* o) {\n'
                   '    return PyObject_CallMethod(o, "GetName", nullptr);\n}\n')
    assert len(bad) == 1 and "probe.cc:2 f()" in bad[0] and '"GetName" (R2)' in bad[0]


def test_self_a_multi_line_call_is_flagged_at_its_line():
    _s, bad = _run('PyObject* f(PyObject* o) {\n'
                   '    return PyObject_CallMethodOneArg(\n'
                   '        o,\n'
                   '        kName,\n'
                   '        nullptr);\n}\n'
                   'static PyObject* const kName =\n'
                   '    PyUnicode_InternFromString("GetContainingSet");\n')
    assert len(bad) == 1 and "probe.cc:2 f()" in bad[0], bad
    assert '"GetContainingSet" (R2)' in bad[0]


def test_self_an_interned_name_table_resolves():
    found, bad = _run('struct Names { PyObject* gn; } n;\n'
                      'const Slot kSlots[] = {{&n.gn, "GetName"}};\n'
                      'void g(PyObject* o) { PyObject_GetAttr(o, n.gn); }\n')
    assert [s.name for s in found.sites] == ["GetName"]
    assert len(bad) == 1 and "R2" in bad[0]


def test_self_a_host_fetch_is_flagged_through_a_helper_and_the_helper_is_required():
    text = ('PyObject* builtin(const char* name) {\n'
            '    return PyObject_GetAttrString(g_module, name);\n}\n'
            'double r() { return call(builtin("rng_gauss")); }\n')
    _s, bad = _run(text)
    assert any("a new lookup helper" in b and "builtin()" in b for b in bad), bad
    assert any('probe.cc:4 r() builtin "rng_gauss" (R1)' in b for b in bad), bad
    _s, bad = _run(text, helpers={(_P, "builtin"): H(name=0)})
    assert len(bad) == 1 and '"rng_gauss" (R1)' in bad[0]


def test_self_a_chained_helper_is_required_too():
    text = ('PyObject* base(const char* m, const char* a) {\n'
            '    Ref mod(PyImport_ImportModule(m));\n'
            '    return PyObject_GetAttrString(mod.get(), a);\n}\n'
            'PyObject* mattr(const char* m, const char* a) { return base(m, a); }\n'
            'void f() { mattr("engine.appc.objects", "object_init"); }\n')
    base = {(_P, "base"): H(mod=0, name=1)}
    _s, bad = _run(text, helpers=base)
    assert any("mattr()" in b and "new lookup helper" in b for b in bad), bad
    _s, bad = _run(text, helpers={**base, (_P, "mattr"): H(mod=0, name=1)})
    assert len(bad) == 1 and 'probe.cc:6 f() mattr "object_init" (R1)' in bad[0], bad


def test_self_a_wrong_helper_signature_fails():
    text = 'PyObject* ga(PyObject* o, const char* n) { return PyObject_GetAttrString(o, n); }\n'
    _s, bad = _run(text, helpers={(_P, "ga"): H(obj=0, name=1)})
    assert bad == []
    _s, bad = _run(text, helpers={(_P, "ga"): H(name=1)})
    assert len(bad) == 1 and "HELPERS says" in bad[0]


def test_self_a_gated_helper_must_gate_and_exempts_its_callers():
    gated = ('PyObject* nc(PyObject* o, const char* n) {\n'
             '    if (auto* e = method_table::resolve_fixed(o, n)) return e->impl.fn(o, nullptr);\n'
             '    return PyObject_CallMethod(o, n, nullptr);\n}\n'
             'void f(PyObject* o) { nc(o, "GetName"); }\n')
    _s, bad = _run(gated, helpers={(_P, "nc"): H(obj=0, name=1, gated=True)})
    assert bad == [], bad
    ungated = gated.replace("method_table::resolve_fixed(o, n)", "nullptr")
    _s, bad = _run(ungated, helpers={(_P, "nc"): H(obj=0, name=1, gated=True)})
    assert len(bad) == 1 and "GATED" in bad[0]
    _s, bad = _run(ungated, helpers={(_P, "nc"): H(obj=0, name=1)})
    assert len(bad) == 1 and '"GetName" (R2)' in bad[0]


def test_self_unflagged_shapes():
    """A data attribute, a module function that is no builtin, a comment, a
    string, and a pybind attr on a module literal: nothing to flag."""
    _s, bad = _run('void f(PyObject* o) {\n'
                   '    PyObject_GetAttrString(o, "_xform");\n'
                   '    // PyObject_CallMethod(o, "GetName", nullptr);\n'
                   '    const char* doc = "PyObject_CallMethod(o, \\"GetName\\")";\n'
                   '    py::module_::import("engine.appc.combat").attr("apply_hit")();\n'
                   '}\n')
    assert bad == [], bad


def test_self_a_module_attribute_that_is_a_builtin_or_a_thin_wrapper_is_flagged():
    text = ('void f() {\n'
            '    py::module_::import("App").attr("ObjectGroupWithInfo_Cast")(x);\n'
            '    Ref m(PyImport_ImportModule("engine.host_io"));\n'
            '    PyObject_GetAttrString(m.get(), "hull_split_parts");\n}\n')
    builtin = lambda m, a: (m, a) == ("App", "ObjectGroupWithInfo_Cast")
    thin = lambda m, a: (m, a) == ("engine.host_io", "hull_split_parts")
    _s, bad = _run(text, c_builtin=builtin, thin_wrapper=thin)
    assert len(bad) == 2 and "(R3)" in bad[0] + bad[1] and "(R4)" in bad[0] + bad[1], bad
    _s, bad = _run(text, c_builtin=builtin, thin_wrapper=thin, facades=("engine.host_io",),
                   allow={(_P, "f"): (("ObjectGroupWithInfo_Cast",), "SDK caller semantics: x")})
    assert bad == [], bad


def test_self_unresolved_names_fail_unless_allowed():
    text = 'void f(PyObject* o, PyObject** names) { PyObject_GetAttr(o, names[2]); }\n'
    _s, bad = _run(text)
    assert len(bad) == 1 and 'UNRESOLVED name "names[2]"' in bad[0]
    _s, bad = _run(text, unresolved={(_P, "f"): (("names[2]",), "a probe")})
    assert bad == []


def test_self_stale_and_reasonless_rows_fail():
    text = 'void f(PyObject* o) { PyObject_CallMethod(o, "GetName", nullptr); }\n'
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "A8c-4: M2")})
    assert bad == []
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "later")})
    assert len(bad) == 1 and "must start with the commit" in bad[0]
    _s, bad = _run(text, allow={(_P, "f"): (("GetName",), "a probe")})
    assert len(bad) == 1 and "needs a reason starting" in bad[0]
    _s, bad = _run(text, allow={(_P, "f"): (("GetName", "GetGone"), "fallback: probe")})
    assert len(bad) == 1 and "'GetGone' matches no site: stale" in bad[0]
    _s, bad = _run(text, allow={(_P, "f"): (("GetName",), " ")})
    assert any("has no reason" in b for b in bad)


def test_self_a_lambda_counts_as_its_function_and_a_lambda_helper_is_found():
    text = ('void install(PyObject* m) {\n'
            '    auto get = [](PyObject* o, const char* n) { return PyObject_GetAttrString(o, n); };\n'
            '    reg([](PyObject* o) { return PyObject_CallMethod(o, "GetName", nullptr); });\n'
            '    get(m, "SetTranslateXYZ");\n}\n')
    found, bad = _run(text, helpers={(_P, "install::get"): H(obj=0, name=1)})
    assert sorted(b.split(" ")[2] for b in bad) == ["PyObject_CallMethod", "get"], bad
    assert all("probe.cc" in b and "install()" in b for b in bad), bad


def test_self_one_function_may_carry_two_reasons():
    text = ('void f(PyObject* o, PyObject* m) {\n'
            '    PyObject_CallMethod(o, "GetName", nullptr);\n'
            '    PyObject_CallMethod(m, "SetTranslateXYZ", nullptr);\n}\n')
    rows = [(("GetName",), "honour: T20"), (("SetTranslateXYZ",), "fallback: a double")]
    _s, bad = _run(text, allow={(_P, "f"): rows}, honour={"probe.cc": {"GetName"}})
    assert bad == [], bad
    _s, bad = _run(text, allow={(_P, "f"): rows[:1]}, honour={"probe.cc": {"GetName"}})
    assert len(bad) == 1 and '"SetTranslateXYZ" (R2)' in bad[0]


def test_self_honour_rows_must_be_on_method_table_hs_list():
    text = 'void f(PyObject* o) { PyObject_CallMethod(o, "GetName", nullptr); }\n'
    allow = {(_P, "f"): (("GetName",), "honour: T20")}
    _s, bad = _run(text, allow=allow, honour={"probe.cc": {"GetName"}})
    assert bad == []
    _s, bad = _run(text, allow=allow, honour={"probe.cc": {"GetTranslate"}})
    assert len(bad) == 1 and "honour list does not name it" in bad[0]
    _s, bad = _run(text, allow=allow, honour={"probe.cc": {"GetName"}, "x.cc": {"Y"}})
    assert len(bad) == 1 and "names x.cc" in bad[0]


def test_self_a_transitional_row_may_name_an_unflagged_site():
    text = ('#include "callout.h"\n'
            'void f() { callout::call_mod("engine.appc.transform_store", "get_store", {}); }\n')
    src = cl.Source(_P, text)
    found = cl.scan([src, cl.Source.from_path(cl.HOST / "callout.h")])
    bad = _check(found, helpers={("native/src/host/callout.h", "callout::call_mod"): H(mod=0, name=1),
                                 ("native/src/host/callout.h", "callout::mod_attr"): H(mod=0, name=1),
                                 ("native/src/host/callout.h", "callout::module"): H(mod=0)},
                 allow={}, transitional={(_P, "f"): (("get_store",), "A8c-4: M21")},
                 unresolved_allow={}, host_exports=set(), method_names=set())
    assert bad == [], bad


# ── The tree: tables ────────────────────────────────────────────────────────

_HB = "native/src/host/"

# Every lookup helper (re-derived from the source on each run: a helper
# missing here, or listed here and gone, fails).
HELPERS = {
    # ai_mutators.cc
    (_HB + "ai_mutators.cc", "ai_mutators::member_or_attr"): H(obj=0, name=1),
    # ai_native_objects.cc
    (_HB + "ai_native_objects.cc", "ai_objects::call_method"): H(obj=0, name=1),
    (_HB + "ai_native_objects.cc", "ai_objects::callable_attr"): H(obj=0, name=1),
    (_HB + "ai_native_objects.cc", "ai_objects::ensure_select_body::broadcast"): H(name=0),
    (_HB + "ai_native_objects.cc", "ai_objects::fire_ai_done_body::body::set"): H(name=1, gated=True),
    (_HB + "ai_native_objects.cc", "ai_objects::getattr_or"): H(obj=0, name=1),
    (_HB + "ai_native_objects.cc", "ai_objects::has_attr"): H(obj=0, name=1),
    (_HB + "ai_native_objects.cc", "ai_objects::import"): H(mod=0),
    (_HB + "ai_native_objects.cc", "ai_objects::member_or_attr"): H(obj=0, name=1),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cond_set_status::set"): H(name=1, gated=True),
    (_HB + "ai_native_objects.cc", "ai_objects::truth_attr"): H(obj=0, name=1),
    # ai_teardown_native.cc
    (_HB + "ai_teardown_native.cc", "ai_teardown::getattr_or_empty"): H(obj=0, name=1),
    (_HB + "ai_teardown_native.cc", "ai_teardown::getattr_or_none"): H(obj=0, name=1),
    (_HB + "ai_teardown_native.cc", "ai_teardown::ncall"): H(name=1, gated=True),
    # aitree.cc
    (_HB + "aitree.cc", "aitree::getattr_or"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::held_module"): H(mod=1),
    (_HB + "aitree.cc", "aitree::kept_value"): H(obj=0, name=3),
    (_HB + "aitree.cc", "aitree::lookup_attr"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::opt_ps"): H(name=1),
    (_HB + "aitree.cc", "aitree::owned_get"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::owned_get_or"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::owned_lookup"): H(obj=0, name=1),
    # articulation_native.cc
    (_HB + "articulation_native.cc", "articulation::attr_or_none"): H(obj=0, name=1),
    (_HB + "articulation_native.cc", "articulation::bridge"): H(name=0),
    (_HB + "articulation_native.cc", "articulation::call_module"): H(mod=0, name=1),
    # audio_attach.cc
    (_HB + "audio_attach.cc", "audio_attach::getattr_or_none"): H(obj=0, name=1),
    # breakup_native.cc
    (_HB + "breakup_native.cc", "breakup::getattr_or_none"): H(obj=0, name=1),
    (_HB + "breakup_native.cc", "breakup::has_attr"): H(obj=0, name=1),
    (_HB + "breakup_native.cc", "breakup::ncall"): H(name=1, gated=True),
    # callout.h
    (_HB + "callout.h", "callout::call_mod"): H(mod=0, name=1),
    (_HB + "callout.h", "callout::mod_attr"): H(mod=0, name=1),
    (_HB + "callout.h", "callout::module"): H(mod=0),
    # collision_stops.cc
    (_HB + "collision_stops.cc", "collision_stops::module"): H(mod=0),
    # condition_edges.cc
    (_HB + "condition_edges.cc", "condition_edges::instance_method_state"): H(obj=0, name=1),
    (_HB + "condition_edges.cc", "condition_edges::own_attr_has"): H(obj=0, name=1),
    # damage_queues.cc
    (_HB + "damage_queues.cc", "damage_queues::attr_of"): H(mod=0, name=1),
    # death_native.cc
    (_HB + "death_native.cc", "death::call_attr"): H(obj=0, name=1),
    (_HB + "death_native.cc", "death::call_mod"): H(mod=0, name=1),
    (_HB + "death_native.cc", "death::coord"): H(obj=0, name=1),
    (_HB + "death_native.cc", "death::float_call"): H(name=1, gated=True),
    (_HB + "death_native.cc", "death::getattr_or_none"): H(obj=0, name=1),
    (_HB + "death_native.cc", "death::has_attr"): H(obj=0, name=1),
    (_HB + "death_native.cc", "death::ncall"): H(name=1, gated=True),
    (_HB + "death_native.cc", "death::present"): H(name=0),
    (_HB + "death_native.cc", "death::splash_value"): H(obj=0, name=1),
    (_HB + "death_native.cc", "death::truthy_call"): H(name=1, gated=True),
    # death_walk.cc
    (_HB + "death_walk.cc", "death_walk::ai_present"): H(obj=0, name=1),
    (_HB + "death_walk.cc", "death_walk::call_c"): H(name=2, gated=True),
    # effect_drain.cc
    (_HB + "effect_drain.cc", "effect_drain::getattr_or_none"): H(obj=0, name=1),
    # evalfunc_verdict.cc
    (_HB + "evalfunc_verdict.cc", "evalfunc_verdict::getattr_or_none"): H(obj=0, name=1),
    # event_bus.cc
    (_HB + "event_bus.cc", "event_bus::lookup_attr"): H(obj=0, name=1),
    # getters_owned.cc
    (_HB + "getters_owned.cc", "method_getters::detail::attr_of"): H(obj=0, name=1),
    # getters_relpos.cc
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_attr_op"): H(obj=0, name=2),
    # host_bindings.cc
    (_HB + "host_bindings.cc", "avoid::float_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fieldstr::host::h::cls"): H(mod=0, name=1),
    (_HB + "host_bindings.cc", "fieldstr::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "fieldstr::host::h::module"): H(mod=0),
    (_HB + "host_bindings.cc", "fire::app_call"): H(name=1),
    (_HB + "host_bindings.cc", "fire::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::call0"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::call1"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::exact_float_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::global"): H(name=1),
    (_HB + "host_bindings.cc", "fire::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "fire::method_of"): H(name=1),
    (_HB + "host_bindings.cc", "fire::ncall"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::ps"): H(name=1),
    (_HB + "host_bindings.cc", "fire::read_attr_point"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::call0"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::host::h::cls"): H(mod=0, name=1),
    (_HB + "host_bindings.cc", "firesync::lookup"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fireupd::attr_of"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fireupd::getattr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fireupd::mod_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "k1session::call_global"): H(name=1),
    (_HB + "host_bindings.cc", "k1session::deque_nonempty"): H(name=1),
    (_HB + "host_bindings.cc", "k1session::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "owned::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "owned::plain_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "ppentry::call_on_class"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "ppentry::ncall"): H(name=2, gated=True),
    (_HB + "host_bindings.cc", "ppentry::sdk_call"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "proxnear::call_planet"): H(name=0),
    (_HB + "host_bindings.cc", "proxnear::list_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "pyhelp::lookup_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "rating::app_call"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "rating::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "rating::call1"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "rating::ncall0"): H(name=2, gated=True),
    (_HB + "host_bindings.cc", "rating::ncall1"): H(name=2, gated=True),
    (_HB + "host_bindings.cc", "rating::number_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "startfire::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "startfire::gate"): H(name=0),
    (_HB + "host_bindings.cc", "startfire::has"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "startfire::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "startfire::method"): H(name=1),
    # method_getters.cc
    (_HB + "method_getters.cc", "method_getters::get"): H(obj=1, name=0),
    (_HB + "method_getters.cc", "method_getters::global_call"): H(name=0),
    # method_table.cc
    (_HB + "method_table.cc", "method_table::call_native"): H(name=2, gated=True),
    (_HB + "method_table.cc", "method_table::call_native_body"): H(name=2, gated=True),
    (_HB + "method_table.cc", "method_table::py_call_body"): H(name=0, gated=True),
    # object_ids.cc
    (_HB + "object_ids.cc", "object_ids::module_call"): H(name=0),
    # objects_native.cc
    (_HB + "objects_native.cc", "objects::attr_float"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::attr_if_any"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::builtin"): H(name=0),
    (_HB + "objects_native.cc", "objects::call_meth"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::call_meth_void"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::call_mod_none"): H(mod=0, name=1),
    (_HB + "objects_native.cc", "objects::is_mod_instance"): H(mod=1, name=2),
    (_HB + "objects_native.cc", "objects::new_event"): H(name=(0, 1)),
    # owned_descr.cc
    (_HB + "owned_descr.cc", "owned_descr::bench_getattr"): H(obj=0, name=1),
    # particle_records.cc
    (_HB + "particle_records.cc", "particles::class_from"): H(mod=0, name=1),
    (_HB + "particle_records.cc", "particles::has_attr"): H(obj=0, name=1),
    (_HB + "particle_records.cc", "particles::lookup_attr"): H(obj=0, name=1),
    # promotion_native.cc
    (_HB + "promotion_native.cc", "promotion_native::call"): H(name=1, gated=True),
    (_HB + "promotion_native.cc", "promotion_native::call_attr"): H(obj=0, name=1),
    # properties_native.cc
    (_HB + "properties_native.cc", "properties::callout"): H(name=0),
    (_HB + "properties_native.cc", "properties::float_attr"): H(obj=0, name=1),
    (_HB + "properties_native.cc", "properties::has_attr"): H(obj=0, name=1),
    (_HB + "properties_native.cc", "properties::lazy_attr"): H(mod=1, name=2),
    # proximity_pass.cc
    (_HB + "proximity_pass.cc", "proxpass::lookup_attr"): H(obj=0, name=1),
    # radiation_chunk.cc
    (_HB + "radiation_chunk.cc", "radiation_chunk::call"): H(name=1, gated=True),
    (_HB + "radiation_chunk.cc", "radiation_chunk::call_attr"): H(obj=0, name=1),
    # rock_ghosts.cc
    (_HB + "rock_ghosts.cc", "rock_ghosts::isinstance_of"): H(mod=1, name=2),
    (_HB + "rock_ghosts.cc", "rock_ghosts::module_attr"): H(mod=0, name=1),
    # rocks_native.cc
    (_HB + "rocks_native.cc", "rocks::call_mod_void"): H(mod=0, name=1),
    (_HB + "rocks_native.cc", "rocks::call_own"): H(name=0),
    (_HB + "rocks_native.cc", "rocks::ncall"): H(name=1, gated=True),
    # ships_native.cc
    (_HB + "ships_native.cc", "ships::call_attr"): H(obj=0, name=1),
    (_HB + "ships_native.cc", "ships::call_mod_void"): H(mod=0, name=1),
    (_HB + "ships_native.cc", "ships::cattr"): H(obj=0, name=1),
    (_HB + "ships_native.cc", "ships::ccall"): H(obj=0, name=1, gated=True),
    (_HB + "ships_native.cc", "ships::ccall_void"): H(obj=0, name=1, gated=True),
    (_HB + "ships_native.cc", "ships::copy_pair"): H(obj=0, name=(1, 3), gated=True),
    (_HB + "ships_native.cc", "ships::copy_weapon_field"): H(obj=0, name=1, gated=True),
    (_HB + "ships_native.cc", "ships::has_attr"): H(obj=0, name=1),
    # shuttle_native.cc
    (_HB + "shuttle_native.cc", "shuttle_native::call"): H(name=1, gated=True),
    (_HB + "shuttle_native.cc", "shuttle_native::call_app"): H(name=0),
    (_HB + "shuttle_native.cc", "shuttle_native::call_attr"): H(obj=0, name=1),
    (_HB + "shuttle_native.cc", "shuttle_native::call_attr_void"): H(obj=0, name=1),
    (_HB + "shuttle_native.cc", "shuttle_native::call_void"): H(name=1, gated=True),
    (_HB + "shuttle_native.cc", "shuttle_native::real_isinstance"): H(mod=1, name=2),
    (_HB + "shuttle_native.cc", "shuttle_native::truth_of_call"): H(name=1, gated=True),
    # subsystem_deliveries.cc
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::call_mod"): H(mod=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::call_mod_r"): H(mod=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::fire"): H(name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::has_attr"): H(obj=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::ncall0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::ncall1"): H(obj=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::post"): H(name=(0, 1)),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::repair_event"): H(name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::threshold_event"): H(name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::tractor"): H(name=1),
    # subsystems_native.cc
    (_HB + "subsystems_native.cc", "subsystems::c_call0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::c_truth0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::call_attr"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::call_attr_void"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::cloak_const"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::cloak_eq"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::cloak_in"): H(obj=0, name=(1, 2)),
    (_HB + "subsystems_native.cc", "subsystems::cloak_is"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::cloak_to"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::copy_arc"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_color_row"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_color_slot"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_icon_f"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_icon_i"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_number"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::copy_point"): H(obj=1, name=2, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::fire"): H(name=1),
    (_HB + "subsystems_native.cc", "subsystems::has_attr_str"): H(obj=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::native_call0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::ncall0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::prop_call"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::prop_call_str"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::prop_f"): H(name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::repair_prop"): H(name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::shared::c_call0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::shared::call_mod"): H(mod=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::shared::mod_attr"): H(mod=0, name=1),
    (_HB + "subsystems_native.cc", "subsystems::shared::prop_call"): H(obj=0, name=1, gated=True),
    # sys_module.h
    (_HB + "sys_module.h", "sys_module"): H(mod=0),
    # timer_bindings.cc
    (_HB + "timer_bindings.cc", "timers::lookup_attr"): H(obj=0, name=1),
    # torpedoes_native.cc
    (_HB + "torpedoes_native.cc", "torpedoes::mcall"): H(mod=0, name=1),
    (_HB + "torpedoes_native.cc", "torpedoes::mod_attr"): H(mod=0, name=1),
    (_HB + "torpedoes_native.cc", "torpedoes::post_set_transition"): H(name=1),
    # walk_support.h
    (_HB + "walk_support.h", "walk_support::getattr_or_null"): H(obj=0, name=1),
    (_HB + "walk_support.h", "walk_support::present"): H(obj=0, name=1),
    # weapons_native.cc
    (_HB + "weapons_native.cc", "weapons::geom::has_attr"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::getattr_none"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::has"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::mattr"): H(mod=0, name=1),
    (_HB + "weapons_native.cc", "weapons::mcall"): H(mod=0, name=1),
    (_HB + "weapons_native.cc", "weapons::ncall"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::ncall0"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::opt_attr"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::post"): H(name=(0, 1)),
}

# ── Reasons used more than once ──

_PROBE = ("fallback: a hasattr probe (duck typing: an object without the method -- a "
          "double, a non-App object -- is skipped); the call that follows is gated "
          "(ncall / ccall / call_native: method_table, C first)")
_SDK = ("SDK caller semantics: a native stand-in for SDK Python (FireScript, AvoidObstacles, "
        "K1 StartFiring) makes the SDK's calls in the SDK's shape (Ruling CPA-17 OD-C8; "
        "test_native_fire_script.py's A/B)")
_CLOCK = ("python callee: GetGameTime is timer.def's GLOBAL_CALL -- the manager looked up at "
          "call time by design (Ruling CPA-17 OD-C7)")
_FACADE = ("python callee: the M-2 renderer facade (engine.host_io / engine.renderer), the "
           "headless GPU stand-in tests patch (Ruling CPA-17 OD-C6); the name is also a "
           "_dauntless_host export")
_SETNAME = "python callee: SetClass.GetName is engine Python (not in set.def)"
_EVENT = ("python callee: event setters are engine Python (events.py; not in event.def); the "
          "names collide with other classes' METHOD rows")
_OBSERVER = ("python callee: a TEST-ONLY observer's body -- the host's own function object is "
             "handed to the observer, never called by name on the production path")
_DEV = "python callee: `developer_mode` is a VALUE the host sets (plan L2)"
_SCRIPT = "python callee: the SDK script instance's own method (a Python class), not an App object"
_TORP_MOD = "python callee: a torpedo script MODULE's function (SDK Python, plan P)"
_ROWLESS_ART = ("fallback: no articulation record (a non-App part / property; A6-4 OD-A1 re-gates "
                "the record-less arms by type)")
_IS_OBJECT = ("fallback: `is_object` (record_of) is false -- a non-ObjectClass target; A6-4 OD-A1 "
              "re-gates it by type")

ALLOW = {
    # ai_mutators.cc
    (_HB + "ai_mutators.cc", "ai_mutators::builder_body"): (
        ("keys",), "python callee: dict.keys of the blocks dict (the name is also a host export)"),
    # ai_native_objects.cc
    (_HB + "ai_native_objects.cc", "ai_objects::fire_ai_done_body"): (
        ("GetID",), "fallback: `fixed == nullptr` (resolve_fixed found no App GetID): a double"),
    (_HB + "ai_native_objects.cc", "ai_objects::ensure_select_body"): (
        ("GetShip",), "fallback: resolve_fixed(code_ai, \"GetShip\") is null: a non-App AI"),
    (_HB + "ai_native_objects.cc", "ai_objects::child_tree"): (
        ("GetAllAIsInTree",), "fallback: no AiNode row (row_of / ain_kind): a non-engine node"),
    (_HB + "ai_native_objects.cc", "ai_objects::cond_activate"): (
        ("SetActive", "SetInactive"), "fallback: condition_handle(cond) < 0: no Condition row"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cond_set_status"): (
        ("ConditionChanged",), "python callee: the handler dispatch -- SDK handler classes "
                               "override ConditionChanged (Ruling CPA-17 OD-C9, ProcessEvent's "
                               "shape)"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cs_register_external_functions"): (
        ("RegisterExternalFunctions",), _SCRIPT),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::ai_get_focus_ais"): (
        ("HasFocus",), "fallback: no AiNode row (r == nullptr): a non-engine node"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::ai_reset"): (("Reset",), _SCRIPT),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cnd_add_condition"): (
        ("AddHandler",), "fallback: condition_handle(cond) < 0: no Condition row"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cec_add_condition"): (
        ("AddHandler",), "fallback: condition_handle(cond) < 0: no Condition row"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cec_remove_condition"): (
        ("RemoveHandler",), "fallback: condition_handle(cond) < 0: no Condition row"),
    (_HB + "ai_native_objects.cc", "ai_objects::node_reduce_ex"): (
        ("_dauntless_host", "ai_rebuild"),
        "python callee: pickle's __reduce__ must name a module-level callable (plan L1)"),
    # ai_teardown_native.cc
    (_HB + "ai_teardown_native.cc", "ai_teardown::remove_handler"): (
        ("RemoveHandler",), "fallback: resolve_fixed(cond, \"RemoveHandler\") is null"),
    # aitree.cc
    (_HB + "aitree.cc", "aitree::plain_step_impl"): (("Update",), _SCRIPT),
    (_HB + "aitree.cc", "aitree::phase_key"): (
        ("GetShip",), "fallback: resolve_fixed(ai, \"GetShip\") is null (Ruling OVR-2)"),
    (_HB + "aitree.cc", "aitree::phased_update_body"): (
        ("Update",), "python callee: the SDK preprocessor base class's Update "
                     "(PhasedAvoidObstacles), read at call time"),
    (_HB + "aitree.cc", "aitree::bad_ref"): (
        ("GetStatus",), "fallback: the receiver is None -- the lookup raises None's "
                        "AttributeError as the Python did (P7)"),
    (_HB + "aitree.cc", "aitree::get_ai"): (
        ("GetAI",), "fallback: the ship has no AI slot record (plan F, aitree.cc GetAI)"),
    (_HB + "aitree.cc", "aitree::root_done"): (
        ("ClearAI",), "fallback: resolve_fixed(ship, \"ClearAI\") is null (slice 4g)"),
    (_HB + "aitree.cc", "aitree::tree_nodes"): (
        ("GetAllAIsInTree",), "fallback: resolve_fixed(ai, \"GetAllAIsInTree\") is null"),
    (_HB + "aitree.cc", "aitree::detach_by_attributes"): (
        ("GetAllAIsInTree", "SetInactive"),
        "fallback: a root with no AiNode row (a non-engine object in the AI slot)"),
    # articulation_native.cc
    (_HB + "articulation_native.cc", "articulation::part_name"): (("GetName",), _ROWLESS_ART),
    (_HB + "articulation_native.cc", "articulation::explicit_parent"): (
        ("GetName", "GetPhysicalParent"), _ROWLESS_ART),
    (_HB + "articulation_native.cc", "articulation::part_for_property"): (
        ("GetName",), _ROWLESS_ART),
    # audio_attach.cc
    (_HB + "audio_attach.cc", "audio_attach::node_position"): (
        ("GetWorldLocation",), "python callee: the attach node is engine Python "
                               "(objects._ObjectNodeRef), not an App object"),
    # breakup_native.cc
    (_HB + "breakup_native.cc", "breakup::lookup_part"): (("structure_part_at",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::destroy_subsystems_inside"): (
        ("GetPosition", "IsDestroyed"), _PROBE),
    (_HB + "breakup_native.cc", "breakup::destroy_orphan"): (("destroy_instance",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::burst"): (("breach_burst",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::split"): [
        (("hull_split_parts",), _FACADE),
        (("GetMass",), _PROBE)],
    (_HB + "breakup_native.cc", "breakup::severed_mask"): (("instance_severed_parts",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::max_hull"): (("GetHull",), _PROBE),
    (_HB + "breakup_native.cc", "breakup::install"): (
        ("breakup_after_wear", "severance_record_hit"),
        "python callee: A2's TEST-ONLY seam bodies -- the observer is handed the host's own "
        "function (plan L4, a2-a8-plan OD-2)"),
    # collision_stops.cc
    (_HB + "collision_stops.cc", "collision_stops::forget"): (
        ("clear",), "python callee: the collisions table is a non-dict Python mapping (the "
                    "name collides with TimeSliceProcessManager.clear)"),
    (_HB + "collision_stops.cc", "collision_stops::developer_mode"): (
        ("_dauntless_host", "developer_mode"), _DEV),
    # contacts_refresh.cc
    (_HB + "contacts_refresh.cc", "contacts_refresh::refresh"): (
        ("GetContainingSet",), "fallback: an observer that is no ObjectClass (is_object_class "
                               "false; A8c-1)"),
    # damage_queues.cc
    (_HB + "damage_queues.cc", "damage_queues::power_subsystem"): (
        ("GetPowerSubsystem",), "fallback: resolve_fixed(ship, \"GetPowerSubsystem\") is null "
                                "(after the hasattr probe): a double"),
    (_HB + "damage_queues.cc", "damage_queues::install"): (
        ("dq_breach_detonate", "hit_vfx_spawn"), _OBSERVER),
    # death_native.cc
    (_HB + "death_native.cc", "death::is_critical"): (("IsCritical",), _PROBE),
    (_HB + "death_native.cc", "death::is_targetable"): (("IsTargetable",), _PROBE),
    (_HB + "death_native.cc", "death::queue_blast"): (
        ("_climb_to_ship", "GetHull", "IsDying"), _PROBE),
    (_HB + "death_native.cc", "death::destroy_system"): (("SetDestroyed",), _PROBE),
    (_HB + "death_native.cc", "death::remove"): (
        ("GetContainingSet", "GetName", "GetObject"), _PROBE),
    (_HB + "death_native.cc", "death::drawn_radius"): (("GetRadius",), _PROBE),
    (_HB + "death_native.cc", "death::splash_apply"): (
        ("GetSplashDamage", "GetSplashDamageRadius"), _PROBE),
    (_HB + "death_native.cc", "death::ship_begin"): (("SetDying",), _PROBE),
    (_HB + "death_native.cc", "death::expire_body"): (("IsDead",), _PROBE),
    # death_walk.cc
    (_HB + "death_walk.cc", "death_walk::mark_dead"): (
        ("SetDead",), "fallback: resolve_fixed(ship, \"SetDead\") is null (slice 4g)"),
    # dev_log.cc
    (_HB + "dev_log.cc", "dev_log::developer_mode"): (("developer_mode",), _DEV),
    # event_bus.cc
    (_HB + "event_bus.cc", "event_bus::table_lookup"): (
        ("GetEventType",), "honour: method_table.h's honour list, owner T20"),
    (_HB + "event_bus.cc", "event_bus::get_destination"): (
        ("GetDestination",), "honour: method_table.h's honour list (after the slot getter), "
                             "owner T20"),
    (_HB + "event_bus.cc", "event_bus::drop_dead_for"): (
        ("GetEventType",), "honour: method_table.h's honour list, owner T20"),
    (_HB + "event_bus.cc", "event_bus::dispatch_body"): (
        ("ProcessEvent",), "honour: method_table.h's honour list, owner T20 (the handler "
                           "dispatch, T20-4 L-3)"),
    # frames_rows.cc
    (_HB + "frames_rows.cc", "frames_rows::sim_world_location"): (
        ("GetWorldLocation",), "fallback: not an ObjectClass with a store row (the "
                               "python_locations count)"),
    # getters_rosters.cc
    (_HB + "getters_rosters.cc", "method_getters::detail::radius_value"): (
        ("GetRadius",), "fallback: a planet that is no ObjectClass (is_object_class false)"),
    (_HB + "getters_rosters.cc", "method_getters::detail::planet_contained"): (
        ("GetContainingSet",), "fallback: a planet that is no ObjectClass (is_object_class "
                               "false)"),
    (_HB + "getters_rosters.cc", "method_getters::detail::planet_location"): (
        ("GetWorldLocation",), "fallback: a planet that is no ObjectClass (is_object_class "
                               "false)"),
    (_HB + "getters_rosters.cc", "method_getters::detail::planet_hidden"): (
        ("IsHidden",), "fallback: a planet that is no ObjectClass (is_object_class false)"),
    # getters_rows.cc
    (_HB + "getters_rows.cc", "method_getters::detail::ship_is_cloaked"): (
        ("IsCloaked",), "fallback: not a cloaking subsystem (is_cloaking_subsystem false)"),
    # hit_present.cc
    (_HB + "hit_present.cc", "hit_present::game_time"): (("GetGameTime",), _CLOCK),
    # host_bindings.cc: the native SDK-script stand-ins (OD-C8) and their clocks (OD-C7)
    (_HB + "host_bindings.cc", "avoid::filtered_live"): (("IsTypeOf",), _SDK),
    (_HB + "host_bindings.cc", "k1session::weapons_now"): (("GetGameTime",), _CLOCK),
    (_HB + "host_bindings.cc", "k1session::drift_now"): (("GetGameTime",), _CLOCK),
    (_HB + "host_bindings.cc", "k1session::system_ships"): (("GetParentShip",), _SDK),
    (_HB + "host_bindings.cc", "startfire::occ_now"): (("GetGameTime",), _CLOCK),
    (_HB + "host_bindings.cc", "startfire::detectable"): (("GetParentShip",), _SDK),
    (_HB + "host_bindings.cc", "startfire::base_python"): (
        ("GetParentShip", "_can_engage"), _SDK),
    (_HB + "host_bindings.cc", "startfire::fallback"): (
        ("GetCurrentAmmoType", "GetAvailable"), _SDK),
    (_HB + "host_bindings.cc", "fire::get_target"): (("ObjectClass_GetObject",), _SDK),
    (_HB + "host_bindings.cc", "fire::predict_after_cast"): (("Add",), _SDK),
    (_HB + "host_bindings.cc", "fire::predict_after_ship"): (("PhysicsObjectClass_Cast",), _SDK),
    (_HB + "host_bindings.cc", "fire::predict_target_location"): (
        ("PhysicsObjectClass_Cast",), _SDK),
    (_HB + "host_bindings.cc", "fire::child_targets"): (("GetNumChildSubsystems",), _SDK),
    (_HB + "host_bindings.cc", "fire::rate_subsystem"): (("IsHittableFromLocation",), _SDK),
    (_HB + "host_bindings.cc", "fire::choose_by_rating"): (
        ("keys",), "python callee: dict.keys of dTargetSubsystemRating (the name is also a "
                   "host export)"),
    (_HB + "host_bindings.cc", "fireupd::call_base"): (("Update",), _SDK),
    (_HB + "host_bindings.cc", "ppentry::names"): (
        ("count",), "python callee: a Python module's `count` function (the name collides "
                    "with TimeSliceProcessManager.count)"),
    (_HB + "host_bindings.cc", "firesync::in_subsystems"): (("GetSubsystems",), _SDK),
    (_HB + "host_bindings.cc", "firesync::belongs_to"): (("_climb_to_ship",), _SDK),
    (_HB + "host_bindings.cc", "firesync::get_target"): (("GetTarget",), _SDK),
    (_HB + "host_bindings.cc", "firesync::sync"): (
        ("GetShip", "SetTargetSubsystem", "GetTargetSubsystem"), _SDK),
    # object_ids.cc
    (_HB + "object_ids.cc", "object_ids::obj_id"): (
        ("GetObjID",), "fallback: not a native base (native_base::check false)"),
    # objects_native.cc
    (_HB + "objects_native.cc", "objects::get_random_point_on_model"): (
        ("instance_surface_points",), _FACADE),
    (_HB + "objects_native.cc", "objects::get_containing_set_name"): (("GetName",), _SETNAME),
    (_HB + "objects_native.cc", "objects::group_remove_all_names"): (
        ("clear",), "python callee: list.clear of the names list"),
    # particle_records.cc
    (_HB + "particle_records.cc", "particles::set_emit_from_object"): (
        ("GetWorldLocation",), "fallback: duck typing of the emit-from object (an object, a "
                               "point, or a 3-sequence)"),
    # promotion_native.cc
    (_HB + "promotion_native.cc", "promotion_native::far_enabled"): (("far_enabled",), _FACADE),
    (_HB + "promotion_native.cc", "promotion_native::candidates"): (
        ("rockfield_query_large",), _FACADE),
    (_HB + "promotion_native.cc", "promotion_native::push"): (
        ("rockfield_set_promoted",), _FACADE),
    # ships_native.cc
    (_HB + "ships_native.cc", "ships::resolve_torpedo_ammo"): [
        (("GetTorpedoScript", "GetMaxTorpedoes"), _PROBE),
        (("GetName", "GetLaunchSpeed", "GetPowerCost"), _TORP_MOD)],
    (_HB + "ships_native.cc", "ships::target_from_menu"): [
        (("GetName",), "honour: method_table.h's honour list -- the target menu fallback's UI "
                       "walk, owner T20"),
        (("GetShip",), "python callee: the target menu's children are Python UI objects")],
    (_HB + "ships_native.cc", "ships::get_target_offset_tg"): (("GetPositionTG",), _PROBE),
    (_HB + "ships_native.cc", "ships::attach_subsystem"): (("SetParentShip",), _PROBE),
    (_HB + "ships_native.cc", "ships::set_tractor"): (("TurnOn",), _PROBE),
    (_HB + "ships_native.cc", "ships::stop_firing_weapons"): (("StopFiring",), _PROBE),
    (_HB + "ships_native.cc", "ships::pass1"): (("SetSingleFire",), _PROBE),
    (_HB + "ships_native.cc", "ships::pass6"): (
        ("GetName", "SetParentShip"),
        "python callee: ObjectEmitter is engine Python (object_emitter.py, plan P)"),
    # shuttle_native.cc
    (_HB + "shuttle_native.cc", "shuttle_native::anchor_pose"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::placement"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::check_warp"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::player_owns_bay"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::on_region_built"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::lose"): (("GetName",), _SETNAME),
    (_HB + "shuttle_native.cc", "shuttle_native::player_presence"): (("GetName",), _SETNAME),
    # subsystem_deliveries.cc
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::stop_weapons"): (
        ("GetPhaserSystem", "GetPulseWeaponSystem", "GetTorpedoSystem", "StopFiring"),
        "fallback: resolve_fixed(ship, getter) is null (a double); StopFiring a hasattr "
        "probe before the gated ncall0"),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::play_sfx"): (
        ("GetWorldLocation",), _PROBE),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::cloak_line"): (("GetName",), _PROBE),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::b_breach"): (
        ("IsTargetable",), _PROBE),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::b_weapon_hit"): (
        ("SetTarget", "SetDamage", "SetRadius"), _EVENT),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::cascade_fire"): (
        ("GetHull", "GetPowerSubsystem", "DestroySystem"), _PROBE),
    # subsystems_native.cc
    (_HB + "subsystems_native.cc", "subsystems::climb_to_ship"): (
        ("GetParentSubsystem",), "fallback: not a subsystem (is_subsystem false): a "
                                 "non-App node"),
    (_HB + "subsystems_native.cc", "subsystems::rp_add_to_repair_list"): (
        ("GetCondition",), _PROBE),
    # time_slice_bindings.cc
    (_HB + "time_slice_bindings.cc", "timeslice::update"): (
        ("Update",), "python callee: the process's Update -- SDK TimeSliceProcess subclasses "
                     "override it (the dispatch, ProcessEvent's shape)"),
    # torpedoes_native.cc
    (_HB + "torpedoes_native.cc", "torpedoes::reg::install_list_type"): (
        ("clear",), "python callee: list.clear read off the list type"),
    # travel_native.cc
    (_HB + "travel_native.cc", "travel::world_location"): (("GetWorldLocation",), _IS_OBJECT),
    (_HB + "travel_native.cc", "travel::abort_if_target_gone"): (
        ("GetWorldLocation",), "fallback: a hasattr probe (a target without a location is "
                               "gone)"),
    (_HB + "travel_native.cc", "travel::in_system_warp"): (("GetRadius",), _IS_OBJECT),
    # weapons_native.cc
    (_HB + "weapons_native.cc", "weapons::geom::within_range_gu"): (
        ("GetWorldLocation",), _PROBE),
    (_HB + "weapons_native.cc", "weapons::ws_should_be_aimed"): (
        ("IsAimedWeapon",), "fallback: resolve_fixed(prop, \"IsAimedWeapon\") is null"),
    (_HB + "weapons_native.cc", "weapons::pu_get_launch_speed"): (
        ("GetLaunchSpeed",), _TORP_MOD),
    (_HB + "weapons_native.cc", "weapons::b_fire_sound"): (
        ("SetPriority",), "python callee: the sound object (engine Python, plan P)"),
    (_HB + "weapons_native.cc", "weapons::py_set_register_observer"): (
        ("torpedo_register",), _OBSERVER),
}

# Owed retirements (plan prepass-slices-plan.md §1.2, Ruling CPA-17): each names
# the commit that retires it. A row may name a site no rule flags (M21's
# get_store is no thin wrapper); it is stale when the site is gone.
TRANSITIONAL = {
    # (i) C fetched by Python name: A8c-3.
    (_HB + "object_ids.cc", "object_ids::py_clear_weak"): (
        ("condition_obj_ids_clear",), "A8c-3: H1 ai_ids::clear_obj_ids()"),
    (_HB + "object_ids.cc", "object_ids::unregister"): (
        ("condition_obj_id_forget",), "A8c-3: H1 ai_ids::forget_obj_id()"),
    (_HB + "objects_native.cc", "objects::mark_changed"): (
        ("tickq_post_group",), "A8c-3: H2 tick_queues.h post_group()"),
    (_HB + "objects_native.cc", "objects::is_type_of"): (
        ("is_type_of",), "A8c-3: H3 istype::is_type_of (is_type_of.h)"),
    (_HB + "objects_native.cc", "objects::get_random_point_on_model"): (
        ("presrng_scope_depth", "presrng_randrange", "rng_randrange", "presrng_gauss",
         "rng_gauss"), "A8c-3: H4 presrng:: / rng::game_stream() directly"),
    (_HB + "objects_native.cc", "objects::random_orientation"): (
        ("rng_get_random_number",), "A8c-3: H5 rng::get_random_number"),
    (_HB + "objects_native.cc", "objects::set_delete_me"): (
        ("set_index_set_delete_me",), "A8c-3: H6 set_index::set_delete_me"),
    (_HB + "subsystems_native.cc", "subsystems::is_type_of"): (
        ("subsystem_is_type_of",), "A8c-3: H7 istype::subsystem_is_type_of"),
    (_HB + "rocks_native.cc", "rocks::become"): (
        ("object_init",), "A8c-3: H8 objects::object_init"),
    (_HB + "travel_native.cc", "travel::obstacles_for"): (
        ("_dauntless_host", "set_index_class_objects"), "A8c-3: H9 set_index_class_objects' body"),
    (_HB + "travel_native.cc", "travel::turn_rate"): (
        ("_dauntless_host", "motion_limits", "_PlayerControl", "TURN_RATE_RAD_PER_S"),
        "A8c-3: H10 motion_limits' core and kTurnRate (ship_motion_native.h)"),
    (_HB + "travel_native.cc", "travel::new_flight"): (
        ("_dauntless_host", "WarpFlight"), "A8c-3: H11 py::type::of<WarpFlight>()"),
    (_HB + "travel_native.cc", "travel::new_dash"): (
        ("_dauntless_host", "Dash"), "A8c-3: H11 py::type::of<Dash>()"),
    (_HB + "getters_rows.cc", "method_getters::detail::build"): (
        ("_dauntless_host", "point_copy"), "A8c-3: H12 g_point_copy_def's function"),
    (_HB + "getters_store.cc", "method_getters::detail::build"): (
        ("_dauntless_host", "transform_point"), "A8c-3: H13 g_transform_point_def's function"),
    (_HB + "torpedoes_native.cc", "torpedoes::reg::push_visual"): (
        ("combat_torp_set_visual",), "A8c-3: H14 the combat_torp_set_visual body"),
    (_HB + "travel_native.cc", "travel::set_parts_time_observer"): (
        ("_dauntless_host", "art_time_to_reach"),
        "A8c-3: finding (not in the plan): the parts-time observer's body fetched by name"),
    (_HB + "ships_native.cc", "ships::set_target"): (
        ("on_target_changed",),
        "A8c-3: finding (not in the plan): set_index.on_target_changed only forwards to "
        "_h.set_index_set_target (R4)"),
    # (ii) C App methods by attribute: A8c-4.
    (_HB + "torpedoes_native.cc", "torpedoes::register_torpedo"): (
        ("GetContainingSet",), "A8c-4: M1"),
    (_HB + "torpedoes_native.cc", "torpedoes::expire_torpedo"): (("GetName",), "A8c-4: M2"),
    (_HB + "torpedoes_native.cc", "torpedoes::reg::py_incoming_ids"): (
        ("GetWorldLocation", "GetVelocityTG"), "A8c-4: M3"),
    (_HB + "weapons_native.cc", "weapons::play_launch_sound"): (("GetNode",), "A8c-4: M4"),
    (_HB + "weapons_native.cc", "weapons::b_spawn"): (
        ("SetTranslateXYZ",), "A8c-4: M5 objects::write_position"),
    (_HB + "subsystems_native.cc", "subsystems::iter_subsystems"): (
        ("GetChildSubsystem",), "A8c-4: M6"),
    (_HB + "audio_attach.cc", "audio_attach::owner_set"): (
        ("GetContainingSet",), "A8c-4: M7 (re-mean g_python_containing)"),
    (_HB + "render_reconcile.cc", "render_reconcile::containing_set"): (
        ("GetContainingSet", "containing_set"),
        "A8c-4: M8 (the Python-override arm to frames.containing_set goes)"),
    (_HB + "objects_native.cc", "objects::place_object_by_name"): (
        ("GetObject", "GetWorldLocation", "GetWorldRotation"), "A8c-4: M9"),
    (_HB + "objects_native.cc", "objects::collect_in_set"): (("GetObject",), "A8c-4: M10"),
    (_HB + "objects_native.cc", "objects::py_broadcast_membership"): (
        ("GetName",), "A8c-4: M11"),
    (_HB + "aitree.cc", "aitree::detach_by_attributes"): (("HasFocus",), "A8c-4: M12"),
    (_HB + "aitree.cc", "aitree::plain_step_impl"): (
        ("GetScriptInstance",), "A8c-4: M13 (replay the AI vectors)"),
    (_HB + "damage_queues.cc", "damage_queues::blast"): (("GetName",), "A8c-4: M14"),
    (_HB + "breakup_native.cc", "breakup::mounted_subsystems"): (
        ("GetPosition",), "A8c-4: M15"),
    (_HB + "debris_chunks.cc", "debris_chunks::release_parent_mask_if_clear"): (
        ("GetWorldLocation",), "A8c-4: M16"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::location"): (
        ("GetWorldLocation",), "A8c-4: M17 kRowless -> the C getters"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::containing_set"): (
        ("containing_set",), "A8c-4: M17 kRowless -> the C getters"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::contact_radius"): (
        ("contact_radius",), "A8c-4: M17 kRowless -> the C getters"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::gone"): (
        ("IsDead", "containing_set"),
        "A8c-4: M17 finding (not in the plan): gone()'s kRowless arm reads type(obj).IsDead "
        "and frames.containing_set"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::unmask"): (
        ("EnableCollisionsWith",), "A8c-4: M18"),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::b_repair_add"): (
        ("AddToRepairList",), "A8c-4: M19 ncall1 -> call_native (its fast path needs kFixed "
                              "AND METH_O)"),
    (_HB + "host_bindings.cc", "rating::rate"): (
        ("ObjectGroupWithInfo_Cast",), "A8c-4: M20 the C function directly"),
    (_HB + "objects_native.cc", "objects::store_position"): (
        ("get_store",), "A8c-4: M21 the C store directly"),
    (_HB + "objects_native.cc", "objects::store_rotation"): (
        ("get_store",), "A8c-4: M21 the C store directly"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cnd_add_condition"): (
        ("RegisterExternalFunctions",),
        "A8c-4: finding (not in the plan): ConditionScript.RegisterExternalFunctions is C "
        "(ai.def) and is asked by attribute with no gate"),
    (_HB + "breakup_native.cc", "breakup::silence"): (
        ("stop_emitting",),
        "A8c-4: finding (not in the plan): AnimTSParticleController.stop_emitting is C "
        "(particle.def), called by attribute"),
    (_HB + "objects_native.cc", "objects::py_object_get_object"): (
        ("GetObject",), "A8c-4: finding (not in the plan): SetClass.GetObject is C (set.def); "
                        "M9/M10's shape"),
    (_HB + "objects_native.cc", "objects::py_physics_get_object"): (
        ("GetObject",), "A8c-4: finding (not in the plan): SetClass.GetObject is C (set.def); "
                        "M9/M10's shape"),
    (_HB + "objects_native.cc", "objects::py_broadcast_deleted"): (
        ("GetName",), "A8c-4: finding (not in the plan): M11's twin"),
    (_HB + "shuttle_native.cc", "shuttle_native::get_object"): (
        ("GetObject",), "A8c-4: finding (not in the plan): SetClass.GetObject is C (set.def; "
                        "the comment says Python, stale)"),
    (_HB + "proximity_pass.cc", "proxpass::location_is_stored"): (
        ("GetWorldLocation",),
        "A8c-4: finding (not in the plan): an override test (type's GetWorldLocation vs "
        "ObjectClass's) decides the stored-location path -- an unlisted honour arm"),
    (_HB + "weapons_native.cc", "weapons::firing_ship_node"): (
        ("GetNode",), "A8c-4: finding (not in the plan): M4's twin (ObjectClass.GetNode is C)"),
}

# method_table.h honour-list files whose honour is not a native lookup of the
# name (so no honour: ALLOW row can name it).
HONOUR_OUTSIDE = {
    "contacts_refresh.cc": "observer_position's GetTranslate honour runs in Python: a reach "
                           "that is not the stock getter calls perception._get_xyz, which "
                           "calls GetTranslate (owner T19b S5)",
}

UNRESOLVED_ALLOW = {
    (_HB + "ai_mutators.cc", "ai_mutators::builder_body"): (
        ("func_name.get()",), "a builder's own function name (data), read off the module"),
    (_HB + "ai_mutators.cc", "ai_mutators::py_test_method_flags"): (
        ("args[1]",), "TEST-ONLY binding: the method name a test passes"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::ai_call_external_function"): (
        ("fname.get()",), "CallExternalFunction's SDK-given function name"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::plain_set_script_module"): (
        ("module_name",), "SetScriptModule's SDK-given module name"),
    (_HB + "ai_native_objects.cc", "ai_objects::import_dotted"): (
        ("PyList_GET_ITEM(parts.get(), i)",), "a dotted SDK module path, walked part by part"),
    (_HB + "ai_teardown_native.cc", "ai_teardown::release_tree_body"): (
        ("key",), "the instance-dict keys of the tree being released (data)"),
    (_HB + "aitree.cc", "aitree::bind_method"): (
        ("f.method.get()",), "an SDK-named method of a script instance (data)"),
    (_HB + "aitree.cc", "aitree::load_stock_classes"): (
        ("kStockClasses[i].name",), "the stock AI class table's class names (module attrs)"),
    (_HB + "aitree.cc", "aitree::bad_ref"): (
        ("name",), "a row field's attribute name (data), for the error the Python raised"),
    (_HB + "breakup_native.cc", "breakup::push"): (
        ("fn",), "the posed-parts push function name the caller passes"),
    (_HB + "contacts_refresh.cc", "contacts_refresh::replaced"): (
        ("name",), "a Contact dataclass field name (data)"),
    (_HB + "event_bus.cc", "event_bus::resolve"): (
        ("func_name",), "a handler's registered function name (the event table's data)"),
    (_HB + "event_bus.cc", "event_bus::dispatch_body"): (
        ("L.method_name",), "a method handler's registered name (the event table's data)"),
    (_HB + "event_bus.cc", "event_bus::wrapper_process_event"): (
        ("name",), "the wrapper's registered method names (the event table's data)"),
    (_HB + "getters_owned.cc", "method_getters::detail::resolve_field"): (
        ("f.module", "f.owner"), "the owned-field table's module / owner (data)"),
    (_HB + "getters_owned.cc", "method_getters::detail::ask_python"): (
        ("f.name_str",), "the owned-field table's field name (data attribute)"),
    (_HB + "getters_owned.cc", "method_getters::detail::dict_field"): (
        ("f.name_str",), "the owned-field table's field name (data attribute)"),
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_forward"): (
        ("k.get_col",), "TGMatrix3.GetCol of a Python matrix (engine Python math)"),
    (_HB + "getters_relpos.cc", "method_getters::detail::get_relative_position_info"): (
        ("k->xyz[i]", "k->length", "k->xyz[0]", "k->xyz[1]", "k->xyz[2]"),
        "TGPoint3's x / y / z / Length (engine Python math)"),
    (_HB + "getters_rosters.cc", "method_getters::detail::planet_location"): (
        ("n",), "TGPoint3's x / y / z (engine Python math)"),
    (_HB + "getters_rows.cc", "method_getters::detail::instance_dict_of"): (
        ("g_ship_dict.name_str",), "the instance-dict field name (data attribute)"),
    (_HB + "getters_rows.cc", "method_getters::detail::is_doing_in_system_warp"): (
        ("get",), "dict.get on the instance dict"),
    (_HB + "hit_present.cc", "hit_present::lookup"): (
        ("c.module.ptr()", "c.attr"), "the callout table's module / attribute (by-name "
                                      "Python callouts, read at use)"),
    (_HB + "host_bindings.cc", "istype::subsystem_is_type_of"): (
        ("h.s_table",), "the subsystem-type table's module attribute (data)"),
    (_HB + "host_bindings.cc", "k1session::drift_now"): (
        ("h.s_now",), "native_combat's `now` (a module function); two Host structs name a "
                      "member s_now"),
    (_HB + "host_bindings.cc", "startfire::occ_now"): (
        ("h.s_now",), "the occlusion module's `_now` (a module function); two Host structs "
                      "name a member s_now"),
    (_HB + "host_bindings.cc", "rating::rate"): (
        ("h.s_weights[i]",), "SelectTarget's rating weight attributes (data)"),
    (_HB + "host_bindings.cc", "fire::exact_matrix"): (
        ("h.s_m[i]",), "TGMatrix3's element attributes (data)"),
    (_HB + "host_bindings.cc", "fire::vec_op"): (
        ("op_name(op)",), "TGPoint3's Add / Subtract / Scale by op (engine Python math)"),
    (_HB + "host_bindings.cc", "fire::rate_subsystem"): (
        ("h.s_ct_rows[i]",), "the CT_ class constants FireScript rates (module attributes)"),
    (_HB + "host_bindings.cc", "PYBIND11_MODULE"): (
        ("name.ptr()",), "TEST-ONLY bench binding: the attribute a benchmark names"),
    (_HB + "method_getters.cc", "method_getters::trampoline"): (
        ("g_slots[N]",), "a SLOT row's attribute (the getter pool, method_getters.cc)"),
    (_HB + "method_getters.cc", "method_getters::call_trampoline"): (
        ("g_calls[N]",), "a GLOBAL_CALL row's target (the call pool, method_getters.cc)"),
    (_HB + "objects_native.cc", "objects::objects_global"): (
        ("name",), "engine.appc.objects' module global the caller names"),
    (_HB + "objects_native.cc", "objects::forget_deleted_all"): (
        ("c.fn",), "the deleted-object callout table's function names (Python callouts)"),
    (_HB + "properties_native.cc", "properties::native_combat"): (
        ("nullptr",), "lazy_attr with no attribute: the module itself"),
    (_HB + "ships_native.cc", "ships::load"): (
        ("w.name",), "the ship load's module-attribute table (constants and classes)"),
    (_HB + "ships_native.cc", "ships::copy_hull_fields"): (
        ("p[0]", "p[1]"), "the hull getter / setter pair table, through the gated copy_pair"),
    (_HB + "ships_native.cc", "ships::pass1"): (
        ("p[0]", "p[1]"), "the property getter / setter pair table, through the gated ccall"),
    (_HB + "time_slice_bindings.cc", "timeslice::pmp_update"): (
        ("name",), "PythonMethodProcess's SDK-given method name (data)"),
}

# The M-2 renderer facade (Ruling CPA-17 OD-C6): their thin wrappers over a
# _dauntless_host builtin are the headless GPU stand-in tests patch.
ALLOW_FACADES = {
    "engine.host_io": "the renderer seam: headless, its _h answers empty and tests patch "
                      "these names as the GPU stand-in (Ruling CPA-17 OD-C6)",
    "engine.renderer": "the renderer seam (Ruling CPA-17 OD-C6)",
}


# ── The tree: the rule context ──────────────────────────────────────────────

_MODULES = {}


def _module(name):
    if name not in _MODULES:
        try:
            _MODULES[name] = importlib.import_module(name)
        except Exception as e:  # noqa: BLE001 -- reported as a guard failure
            _MODULES[name] = e
    return _MODULES[name]


def _is_host_builtin(obj):
    return (getattr(obj, "__self__", None) is _h
            or (callable(obj) and getattr(obj, "__module__", None) == "_dauntless_host"))


def _c_builtin(mod, attr):
    m = _module(mod)
    if isinstance(m, BaseException):
        return False
    return _is_host_builtin(getattr(m, attr, None))


def _thin_wrapper(mod, attr):
    """`mod.attr` is a Python function whose body (minus its docstring and
    `if _h is None: return ...` guards) only forwards to a _dauntless_host
    builtin: `return f(_h.g(...))` or `_h.g(...)`."""
    m = _module(mod)
    fn = getattr(m, attr, None) if not isinstance(m, BaseException) else None
    code = getattr(fn, "__code__", None)
    spec = importlib.util.find_spec(mod) if code is not None else None
    if spec is None or not spec.origin or not spec.origin.endswith(".py"):
        return False
    tree = ast.parse(open(spec.origin, encoding="utf-8").read())
    node = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == attr),
                None)
    if node is None:
        return False
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    body = [s for s in body if not (isinstance(s, ast.If) and "_h" in ast.unparse(s.test)
                                    and all(isinstance(x, ast.Return) for x in s.body))]
    if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
        return False
    call = body[0].value
    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and len(call.args) == 1
            and not call.keywords):
        call = call.args[0]  # a cast: float(...), list(...)
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)):
        return False
    return getattr(m, call.func.value.id, None) is _h


def _context():
    host_exports = {n for n in dir(_h) if not n.startswith("__")}
    return dict(host_exports=host_exports, method_names=cl.method_names(),
                c_builtin=_c_builtin, thin_wrapper=_thin_wrapper,
                facades=tuple(ALLOW_FACADES), honour=cl.honour_list())


@pytest.fixture(scope="module")
def tree_scan():
    return cl.scan(cl.sources())


# ── The tree: the guard ─────────────────────────────────────────────────────


def test_no_native_code_looks_c_up_by_name(tree_scan):
    bad = _check(tree_scan, helpers=HELPERS, allow=ALLOW, transitional=TRANSITIONAL,
                 unresolved_allow=UNRESOLVED_ALLOW, honour_outside=HONOUR_OUTSIDE,
                 **_context())
    for mod, m in _MODULES.items():
        if isinstance(m, BaseException):
            bad.append("module %s (named by a native lookup) does not import: %r -- the "
                       "guard cannot check R3/R4 for it" % (mod, m))
    for mod, why in ALLOW_FACADES.items():
        if not why.strip():
            bad.append("ALLOW_FACADES %s has no reason" % mod)
    assert not bad, "%d failure(s):\n%s" % (len(bad), "\n".join(bad))


def test_the_parser_still_finds_the_lookups(tree_scan):
    """Floors, not pins (plan §1.3 R6): a regex that stops matching fails
    here instead of passing the guard vacuously."""
    resolved = {(s.path, s.pos, s.name) for s in tree_scan.sites
                if s.name is not None and not s.param}
    floors = {"primitives": (tree_scan.primitives, 300),
              "helpers": (len(tree_scan.helpers), 25),
              "resolved names": (len(resolved), 250)}
    for what, (got, floor) in floors.items():
        assert got >= floor, ("the parser found %d %s (floor %d): the parser broke, not the "
                              "code" % (got, what, floor))
