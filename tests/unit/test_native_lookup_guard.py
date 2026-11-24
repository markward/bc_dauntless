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
  attribute on an object, or read it off the object's class
  (`_PyType_Lookup`, an override test) unless method_table.h's honour list
  names it (R2),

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
HELPERS lacks, or the other way round, fails; an ALLOW / UNRESOLVED_ALLOW
name that matches no site is stale and fails; a TRANSITIONAL name is stale
once no rule flags its site (unless TRANSITIONAL_UNFLAGGED says why it names
one); a parameter's own name can never be UNRESOLVED_ALLOWed (it is a
helper); a table key written twice fails; and floors keep a parser that
stopped matching from passing vacuously.

Tables are keyed (file, function): `function` is the namespace-qualified
enclosing function at file depth (a lambda counts as the function it is
written in). A value is (names, reason) -- every resolved name the entry
covers, each of which must still match a site -- or a list of such pairs
when one function's sites need different reasons. An ALLOW reason for an
App method (R2) says which class it is: `fallback:` (name the gate),
`python callee:`, `honour:` (on method_table.h's honour list), `SDK caller
semantics:` (Ruling CPA-17 OD-C8). A TRANSITIONAL reason starts with the
commit that retires it: `A8c-4:` (an App method by attribute, plan §1.2
(ii)) or `A6-4:` (a record_of-shaped gate, Ruling CPA-25). A8c-3 (C fetched
by name, §1.2 (i)) retired every row it owned, so its prefix is no longer
accepted: a new by-name fetch of C is fixed, not listed.
"""
import ast
import functools
import re
import sys

import pytest

import _dauntless_host as _h
from tests.helpers import cpp_lookups as cl
from tests.helpers.cpp_lookups import H

# ── The rule engine (data-free: the tables are passed in) ───────────────────

# R2's reason classes (plan §1.3 R6, Ruling CPA-17 OD-C8: the native SDK-script
# stand-ins are "SDK caller semantics", a python callee).
_R2_REASONS = ("fallback:", "python callee:", "honour:", "SDK caller semantics:")
# A TRANSITIONAL row names the commit that retires it: A8c-4 (an App method by
# attribute, plan §1.2 (ii)) or A6-4 (a record_of-shaped gate, Ruling CPA-25).
_TRANSITIONAL_PREFIX = r"(?:A8c-4|A6-4): "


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
    if (site.kind == "attr" and site.module is None and not site.on_module
            and site.name in ctx["method_names"] and not ctx["gated"](site)
            and not (site.via == "_PyType_Lookup"
                     and site.name in ctx["honour"].get(site.path.rsplit("/", 1)[-1], ()))):
        # A class attribute read (`_PyType_Lookup`) is an override test: it
        # passes only where method_table.h's honour list names the method.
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
    """A GATED helper's body reaches a gate before its own lookup (or the
    helper IS a gate: resolve_fixed, reaches_fixed... read a class attribute
    only to find the C entry), or its only lookups are calls of GATED
    helpers (call_native's shape)."""
    if scan.gate_ok.get(key):
        return True
    inner = scan.helper_inner.get(key, set())
    return bool(inner) and None not in inner and all(
        helpers.get(k, H()).gated for k in inner)


def _check(scan, *, helpers, allow, transitional, unresolved_allow, host_exports,
           method_names, c_builtin=lambda m, a: False, thin_wrapper=lambda m, a: False,
           facades=(), honour=None, honour_outside=None, transitional_unflagged=None):
    """Every failure the tables leave, one string each (file:line, the
    function, the name and the fix)."""
    bad = list(scan.problems)
    honour_outside = honour_outside or {}
    unflagged_n = _allowed_names(transitional_unflagged or {})
    ctx = dict(host_exports=host_exports, method_names=method_names,
               c_builtin=c_builtin, thin_wrapper=thin_wrapper, facades=facades,
               honour=honour or {},
               gated=lambda s: s.helper is not None and helpers.get(s.helper, H()).gated)
    allow_n = _allowed_names(allow)
    trans_n = _allowed_names(transitional)
    unres_n = _allowed_names(unresolved_allow)
    used = set()
    unflagged_t = set()  # TRANSITIONAL names whose site no rule flags
    flagged_x = set()    # TRANSITIONAL_UNFLAGGED names a rule flags after all
    orphan_x = set()     # TRANSITIONAL_UNFLAGGED names with no TRANSITIONAL row
    honour_read = set()  # files whose honour-listed override test passed (R5)

    # The helper table against the helpers the source has.
    for key, got in scan.helpers.items():
        want = helpers.get(key)
        if want is None:
            bad.append("%s %s(): a new lookup helper (it passes its parameter as the name: "
                       "%s) -- register it in HELPERS" % (key[0], key[1], got))
        elif ((want.obj, want.mod, want.name, want.module, want.rows)
              != (got.obj, got.mod, got.name, got.module, got.rows)):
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
        if (s.via == "_PyType_Lookup" and s.name in method_names and not rules
                and s.name in ctx["honour"].get(s.path.rsplit("/", 1)[-1], ())):
            honour_read.add(s.path.rsplit("/", 1)[-1])
        if k in trans_n:
            # A TRANSITIONAL row is used while a rule flags its site; a row
            # for a site no rule flags (it now runs through a gated helper,
            # say) is stale -- unless TRANSITIONAL_UNFLAGGED says why it names
            # one (transform_store.get_store is no thin wrapper).
            if rules or k in unflagged_n:
                used.add(("T",) + k)
                if k in unflagged_n and rules:
                    flagged_x.add(k)
                elif k in unflagged_n:
                    used.add(("X",) + k)
            else:
                unflagged_t.add(k)
            continue
        if k in unflagged_n:
            orphan_x.add(k)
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

    for tag, table in (("A", allow), ("T", transitional), ("U", unresolved_allow),
                       ("X", transitional_unflagged or {})):
        label = {"A": "ALLOW", "T": "TRANSITIONAL", "U": "UNRESOLVED_ALLOW",
                 "X": "TRANSITIONAL_UNFLAGGED"}[tag]
        for path, fn, names, reason in _rows(table):
            if not reason.strip():
                bad.append("%s %s has no reason" % (label, (path, fn)))
            if tag == "T" and not re.match(_TRANSITIONAL_PREFIX, reason):
                bad.append("TRANSITIONAL %s: the reason must start with the commit "
                           "that retires it (\"A8c-4: \" or \"A6-4: \")" % ((path, fn),))
            for n in names:
                k = (path, fn, n)
                if tag == "T" and k in unflagged_t and (tag,) + k not in used:
                    bad.append("TRANSITIONAL %s %r: no rule flags it: stale, delete it (or "
                               "list it in TRANSITIONAL_UNFLAGGED with why it names an "
                               "unflagged site)" % ((path, fn), n))
                elif tag == "X" and k in orphan_x:
                    bad.append("TRANSITIONAL_UNFLAGGED %s %r: no TRANSITIONAL row names it"
                               % ((path, fn), n))
                elif tag == "X" and k in flagged_x:
                    bad.append("TRANSITIONAL_UNFLAGGED %s %r: a rule flags it now: delete "
                               "the exemption" % ((path, fn), n))
                elif (tag,) + k not in used:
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
                    if r.startswith("honour:")} | honour_read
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
    text = ('void f(PyObject* o) {\n'
            '    PyObject* names[3] = {next(), next(), next()};\n'
            '    PyObject_GetAttr(o, names[2]);\n}\n')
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
    # A8c-3 is done: its prefix no longer lists a site.
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "A8c-3: H1")})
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
                 unresolved_allow={}, host_exports=set(), method_names=set(),
                 transitional_unflagged={(_P, "f"): (("get_store",), "no thin wrapper")})
    assert bad == [], bad


# ── Self-tests, fix round 1: the reviewer's blind-spot probes must FAIL ─────


def test_self_a_module_dict_helper_with_a_literal_module_is_a_helper():
    """I1a (objects_global's shape): the module is a literal, the name the
    parameter. Its callers are sites, carrying the module; an
    UNRESOLVED_ALLOW on the parameter cannot hide them."""
    text = ('PyObject* og(const char* name) {\n'
            '    return PyDict_GetItemString(\n'
            '        PyModule_GetDict(PyImport_ImportModule("engine.appc.objects")), name);\n}\n'
            'void f() { og("rng_gauss"); }\n')
    _s, bad = _run(text, unresolved={(_P, "og"): (("name",), "the caller names")})
    assert any("og(): a new lookup helper" in b for b in bad), bad
    assert any("'name' matches no site: stale" in b for b in bad), bad
    assert any('probe.cc:5 f() og "rng_gauss" (R1)' in b for b in bad), bad
    found, bad = _run(text, helpers={(_P, "og"): H(name=0, module="engine.appc.objects")})
    assert len(bad) == 1 and '"rng_gauss" (R1)' in bad[0], bad
    assert [s.module for s in found.sites if s.function == "f"] == ["engine.appc.objects"]


def test_self_a_table_parameter_helper_is_a_helper():
    """I1b (breakup::push's shape): the (module, name) pairs are rows of a
    parameter, destructured by a range-for. Each caller row is a site."""
    text = ('int push(PyObject* s, std::initializer_list<std::pair<const char*, const char*>> o) {\n'
            '    for (auto [module, fn] : o) {\n'
            '        Ref m(PyImport_ImportModule(module));\n'
            '        PyObject_GetAttrString(m.get(), fn);\n'
            '    }\n'
            '    return 0;\n}\n'
            'void g(PyObject* s) { push(s, {{"engine.a", "ok"}, {"_dauntless_host", "rng_gauss"}}); }\n')
    _s, bad = _run(text, unresolved={(_P, "push"): (("fn", "module"), "the caller names")})
    assert any("push(): a new lookup helper" in b for b in bad), bad
    assert any('probe.cc:8 g() push "rng_gauss" (R1)' in b for b in bad), bad
    _s, bad = _run(text, helpers={(_P, "push"): H(mod=1, name=1, rows=(0, 1))})
    assert len(bad) == 1 and '"rng_gauss" (R1)' in bad[0], bad


def test_self_a_parameter_name_can_never_be_unresolved_allowed():
    """I1b: a lookup whose name is (a member or an element of) the function's
    own parameter is a helper; an UNRESOLVED_ALLOW row for it is refused."""
    text = 'PyObject* f(PyObject* o, PyObject** args) { return PyObject_GetAttr(o, args[1]); }\n'
    _s, bad = _run(text, unresolved={(_P, "f"): (("args[1]",), "a test passes it")})
    assert any("f(): a new lookup helper" in b for b in bad), bad
    assert any("'args[1]' matches no site: stale" in b for b in bad), bad


def test_self_a_macro_wrapper_is_a_helper():
    text = ('#define CALL0(o, n) PyObject_CallMethod(o, n, nullptr)\n'
            'void f(PyObject* o) { CALL0(o, "GetName"); }\n')
    _s, bad = _run(text, unresolved={(_P, "#define CALL0"): (("n",), "a probe")})
    assert any("CALL0(): a new lookup helper" in b for b in bad), bad
    _s, bad = _run(text, helpers={(_P, "CALL0"): H(obj=0, name=1)})
    assert len(bad) == 1 and 'probe.cc:2 f() CALL0 "GetName" (R2)' in bad[0], bad


def test_self_a_type_lookup_is_a_site_unless_the_honour_list_names_it():
    """I2: `_PyType_Lookup(type, name)` then a call honours a class patch."""
    text = ('static PyObject* kGetName = PyUnicode_InternFromString("GetName");\n'
            'PyObject* f(PyObject* o) {\n'
            '    PyObject* fn = _PyType_Lookup(Py_TYPE(o), kGetName);\n'
            '    return PyObject_CallOneArg(fn, o);\n}\n')
    _s, bad = _run(text)
    assert len(bad) == 1 and 'probe.cc:3 f() _PyType_Lookup "GetName" (R2)' in bad[0], bad
    _s, bad = _run(text, honour={"probe.cc": {"GetName"}})
    assert bad == [], bad
    _s, bad = _run(text, honour={"probe.cc": {"GetTranslate"}},
                   honour_outside={"probe.cc": "a probe"})
    assert len(bad) == 1 and '"GetName" (R2)' in bad[0], bad


def test_self_a_transitional_row_goes_stale_when_no_rule_flags_its_site():
    """I3: the site now runs through a GATED helper; the row is stale unless
    TRANSITIONAL_UNFLAGGED says why it names an unflagged site."""
    text = ('PyObject* nc(PyObject* o, const char* n) {\n'
            '    if (auto* e = method_table::resolve_fixed(o, n)) return e->impl.fn(o, nullptr);\n'
            '    return PyObject_CallMethod(o, n, nullptr);\n}\n'
            'void f(PyObject* o) { nc(o, "GetName"); }\n')
    helpers = {(_P, "nc"): H(obj=0, name=1, gated=True)}
    row = {(_P, "f"): (("GetName",), "A8c-4: M2")}
    _s, bad = _run(text, helpers=helpers, transitional=row)
    assert len(bad) == 1 and "no rule flags it: stale" in bad[0], bad
    _s, bad = _run(text, helpers=helpers, transitional=row,
                   transitional_unflagged={(_P, "f"): (("GetName",), "a probe")})
    assert bad == [], bad
    _s, bad = _run(text, helpers=helpers,
                   transitional_unflagged={(_P, "f"): (("GetName",), "a probe")})
    assert len(bad) == 1 and "TRANSITIONAL_UNFLAGGED" in bad[0], bad


def test_self_a_binding_through_any_function_is_not_its_literal():
    """m1: `n = pick(b, "Other")` is not the name "Other"."""
    text = ('PyObject* f(PyObject* o, PyObject* b) {\n'
            '    PyObject* n = pick(b, "GetName");\n'
            '    return PyObject_CallMethodNoArgs(o, n);\n}\n')
    _s, bad = _run(text)
    assert len(bad) == 1 and 'UNRESOLVED name "n"' in bad[0], bad
    _s, bad = _run(text.replace("pick(b, ", "PyUnicode_InternFromString("))
    assert len(bad) == 1 and '"GetName" (R2)' in bad[0], bad


def test_self_a_helpers_own_literal_and_fixed_module_are_kept():
    """m2: a literal name read off a parameter module is checked in the
    helper; a fixed module reaches the helper's callers (R3/R4)."""
    text = ('PyObject* hf(const char* mod) {\n'
            '    Ref m(PyImport_ImportModule(mod));\n'
            '    return PyObject_GetAttrString(m.get(), "rng_gauss");\n}\n'
            'void f() { hf("engine.x"); }\n')
    _s, bad = _run(text, helpers={(_P, "hf"): H(mod=0)})
    assert len(bad) == 1 and 'probe.cc:3 hf() PyObject_GetAttrString "rng_gauss" (R1)' in bad[0]
    text = ('PyObject* pres(const char* fn) {\n'
            '    Ref m(PyImport_ImportModule("engine.appc.death_cascade"));\n'
            '    return PyObject_GetAttrString(m.get(), fn);\n}\n'
            'void f() { pres("on_death"); }\n')
    builtin = lambda m, a: (m, a) == ("engine.appc.death_cascade", "on_death")
    _s, bad = _run(text, helpers={(_P, "pres"): H(name=0, module="engine.appc.death_cascade")},
                   c_builtin=builtin)
    assert len(bad) == 1 and 'f() pres "on_death" (R3)' in bad[0], bad


def test_self_sys_modules_and_member_held_module_reads_are_sites():
    """m6: `sys.modules.get(name)` is an import; a module dict read through a
    module held in a member is a module attribute (R1 by name)."""
    text = ('void f() {\n'
            '    PyObject* mods = PySys_GetObject("modules");\n'
            '    PyDict_GetItemString(mods, "_dauntless_host");\n'
            '    PyDict_GetItemString(PyModule_GetDict(n.an), "rng_gauss");\n}\n')
    _s, bad = _run(text)
    assert len(bad) == 2, bad
    assert any('probe.cc:3 f() PyDict_GetItemString "_dauntless_host" (R1)' in b for b in bad)
    assert any('probe.cc:4 f() PyDict_GetItemString "rng_gauss" (R1)' in b for b in bad)


def test_self_the_honour_list_parser_reads_only_method_names():
    """m7: an entry's names are METHOD rows, not any capitalised prose word."""
    text = ('// NOT yet hold everywhere. These existing native readers still honour a\n'
            '// patch:\n'
            '//   probe.cc   The Python fallback GetName and ProcessEvent (:12)  T20\n'
            '//              continued: GetTranslate on an override\n'
            '// (Ruling X removed ...)\n')
    got = cl.honour_list(text, method_names={"GetName", "ProcessEvent", "GetTranslate"})
    assert got == {"probe.cc": {"GetName", "ProcessEvent", "GetTranslate"}}, got


# ── The tree: tables ────────────────────────────────────────────────────────

_HB = "native/src/host/"

# Every lookup helper (re-derived from the source on each run: a helper
# missing here, or listed here and gone, fails).
HELPERS = {
    # ai_mutators.cc
    (_HB + "ai_mutators.cc", "ai_mutators::class_method_flag_c"): H(obj=0, name=1),
    (_HB + "ai_mutators.cc", "ai_mutators::member_or_attr"): H(obj=0, name=1),
    (_HB + "ai_mutators.cc", "ai_mutators::method_flag"): H(obj=0, name=1),
    (_HB + "ai_mutators.cc", "ai_mutators::method_flag_of"): H(obj=0, name=1),
    (_HB + "ai_mutators.cc", "ai_mutators::py_test_method_flags"): H(obj=1, name=1),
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
    (_HB + "aitree.cc", "aitree::arity_impl"): H(obj=2, name=2),
    (_HB + "aitree.cc", "aitree::arity_probe"): H(obj=0, name=0),
    (_HB + "aitree.cc", "aitree::bind_method"): H(obj=0, name=0),
    (_HB + "aitree.cc", "aitree::getattr_or"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::held_module"): H(mod=1),
    (_HB + "aitree.cc", "aitree::kept_value"): H(obj=0, name=3),
    (_HB + "aitree.cc", "aitree::lookup_attr"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::opt_ps"): H(name=1),
    (_HB + "aitree.cc", "aitree::owned_get"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::owned_get_or"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::owned_lookup"): H(obj=0, name=1),
    (_HB + "aitree.cc", "aitree::preprocess_step"): H(obj=0, name=0),
    (_HB + "aitree.cc", "aitree::preprocess_step_impl"): H(obj=3, name=3),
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
    (_HB + "breakup_native.cc", "breakup::push"): H(mod=1, name=1, rows=(0, 1)),
    # callout.h
    (_HB + "callout.h", "callout::call_mod"): H(mod=0, name=1),
    (_HB + "callout.h", "callout::mod_attr"): H(mod=0, name=1),
    (_HB + "callout.h", "callout::module"): H(mod=0),
    # collision_stops.cc
    (_HB + "collision_stops.cc", "collision_stops::module"): H(mod=0),
    # condition_edges.cc
    (_HB + "condition_edges.cc", "condition_edges::class_attr"): H(obj=0, name=1),
    (_HB + "condition_edges.cc", "condition_edges::instance_method_state"): H(obj=0, name=1),
    (_HB + "condition_edges.cc", "condition_edges::none_holds"): H(obj=0, name=1),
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
    (_HB + "death_native.cc", "death::implements"): H(name=1),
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
    (_HB + "event_bus.cc", "event_bus::dispatch_body"): H(obj=2, name=2),
    (_HB + "event_bus.cc", "event_bus::lookup_attr"): H(obj=0, name=1),
    # getters_internal.h
    (_HB + "getters_internal.h", "method_getters::detail::calls_own_fixed"): H(obj=0, name=2, gated=True),
    (_HB + "getters_internal.h", "method_getters::detail::decide"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::dict_ok"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::dict_shortcut"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::reaches_fixed"): H(obj=0, name=2, gated=True),
    # getters_owned.cc
    (_HB + "getters_owned.cc", "method_getters::detail::ask_python"): H(obj=1, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::attr_of"): H(obj=0, name=1),
    (_HB + "getters_owned.cc", "method_getters::detail::dict_field"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::fast_dict"): H(obj=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::field_type_fast"): H(obj=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_fast"): H(obj=0, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_opt_tuple"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_opt_tuple_object"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_point"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_point_object"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_presence"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_ref_list_row"): H(obj=0, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_ref_object"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_scalar"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::owned_scalar_object"): H(obj=1, mod=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::resolve_field"): H(mod=0, name=0),
    # getters_relpos.cc
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_attr_op"): H(obj=0, name=2),
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_forward"): H(name=1),
    # hit_present.cc
    (_HB + "hit_present.cc", "hit_present::call"): H(mod=0, name=0),
    (_HB + "hit_present.cc", "hit_present::lookup"): H(mod=0, name=0),
    (_HB + "hit_present.cc", "hit_present::tunable"): H(name=0, module='?'),
    # host_bindings.cc
    (_HB + "host_bindings.cc", "avoid::float_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fieldstr::host::h::cls"): H(mod=0, name=1),
    (_HB + "host_bindings.cc", "fieldstr::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "fieldstr::host::h::module"): H(mod=0),
    (_HB + "host_bindings.cc", "fire::app_call"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::call0"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::call1"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::exact_float_attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::global"): H(name=1),
    (_HB + "host_bindings.cc", "fire::host::h::globals_of"): H(mod=0),
    (_HB + "host_bindings.cc", "fire::method_of"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fire::ncall"): H(name=1, gated=True),
    (_HB + "host_bindings.cc", "fire::ps"): H(name=1),
    (_HB + "host_bindings.cc", "fire::read_attr_point"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::attr"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::call0"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "firesync::host::h::cls"): H(mod=0, name=1),
    (_HB + "host_bindings.cc", "firesync::lookup"): H(obj=0, name=1),
    (_HB + "host_bindings.cc", "fireupd::ao_global"): H(name=1, module='?'),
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
    (_HB + "method_getters.cc", "method_getters::dict_ok"): H(obj=0, name=0),
    (_HB + "method_getters.cc", "method_getters::from_dict"): H(obj=0, name=0),
    (_HB + "method_getters.cc", "method_getters::get"): H(obj=1, name=0),
    (_HB + "method_getters.cc", "method_getters::global_call"): H(name=0),
    # method_table.cc
    (_HB + "method_table.cc", "method_table::call_native"): H(name=2, gated=True),
    (_HB + "method_table.cc", "method_table::call_native_body"): H(name=2, gated=True),
    (_HB + "method_table.cc", "method_table::py_call_body"): H(name=0, gated=True),
    # objects_native.cc
    (_HB + "objects_native.cc", "objects::attr_float"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::attr_if_any"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::by_id_cast"): H(name=3, module='engine.appc.objects'),
    (_HB + "objects_native.cc", "objects::call_meth"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::call_meth_void"): H(obj=0, name=1),
    (_HB + "objects_native.cc", "objects::call_mod_none"): H(mod=0, name=1),
    (_HB + "objects_native.cc", "objects::cast_to"): H(name=0, module='engine.appc.objects'),
    (_HB + "objects_native.cc", "objects::is_mod_instance"): H(mod=1, name=2),
    (_HB + "objects_native.cc", "objects::new_event"): H(name=(0, 1), module='App'),
    (_HB + "objects_native.cc", "objects::objects_global"): H(name=0, module='engine.appc.objects'),
    (_HB + "objects_native.cc", "objects::set_get_object"): H(name=2, module='engine.appc.objects'),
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
    (_HB + "radiation_chunk.cc", "radiation_chunk::implements"): H(name=1),
    # rock_ghosts.cc
    (_HB + "rock_ghosts.cc", "rock_ghosts::isinstance_of"): H(mod=1, name=2),
    (_HB + "rock_ghosts.cc", "rock_ghosts::module_attr"): H(mod=0, name=1),
    # rocks_native.cc
    (_HB + "rocks_native.cc", "rocks::call_mod_void"): H(mod=0, name=1),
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
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::fire"): H(name=1, module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::has_attr"): H(obj=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::ncall0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::ncall1"): H(obj=0, name=1),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::post"): H(name=(0, 1), module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::repair_event"): H(name=1, module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::threshold_event"): H(name=1, module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::tractor"): H(name=1, module='App'),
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
    (_HB + "subsystems_native.cc", "subsystems::fire"): H(name=1, module='App'),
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
    (_HB + "torpedoes_native.cc", "torpedoes::post_set_transition"): H(name=1, module='App'),
    # walk_support.h
    (_HB + "walk_support.h", "walk_support::getattr_or_null"): H(obj=0, name=1),
    (_HB + "walk_support.h", "walk_support::present"): H(obj=0, name=1),
    # weapons_native.cc
    (_HB + "weapons_native.cc", "weapons::geom::has_attr"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::getattr_none"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::has"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::mattr"): H(mod=0, name=1),
    (_HB + "weapons_native.cc", "weapons::mcall"): H(mod=0, name=1),
    # Review m5, A8c-4's: gated by resolve_fixed, but a non-kFixed entry, METH_FASTCALL
    # without KEYWORDS and METH_VARARGS|METH_KEYWORDS still fall to the attribute (no
    # caller reaches one today: StopFiring, METH_O). Ungate it here if A8c-4 keeps it.
    (_HB + "weapons_native.cc", "weapons::ncall"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::ncall0"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::opt_attr"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::post"): H(name=(0, 1), module='App'),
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
_CLASS_PROBE = ("fallback: a class-MRO presence probe (engine.core.ids.implements' C twin, "
                "_PyType_Lookup): nothing is called by name; the call that follows is gated "
                "(ncall / call: call_native)")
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
    (_HB + "death_native.cc", "death::ship_begin"): [
        (("SetDying",), _PROBE), (("RunDeathScript",), _CLASS_PROBE)],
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
    # death_native.cc / radiation_chunk.cc / effect_drain.cc: class-MRO probes (fix round 1)
    (_HB + "death_native.cc", "death::route_zero_crossing"): (
        ("GetPowerSubsystem", "GetHull"), _CLASS_PROBE),
    (_HB + "death_native.cc", "death::is_breached_plant"): (("GetPowerSubsystem",), _CLASS_PROBE),
    (_HB + "death_native.cc", "death::check"): (("IsInvincible",), _CLASS_PROBE),
    (_HB + "death_native.cc", "death::out_of_action"): (("IsDying", "IsDead"), _CLASS_PROBE),
    (_HB + "radiation_chunk.cc", "radiation_chunk::shields_absorbing"): (
        ("IsDisabled",), "fallback: a class-MRO presence probe (implements' C twin); the "
                         "offline test that follows is subsystems._is_offline (Python)"),
    (_HB + "radiation_chunk.cc", "radiation_chunk::maybe_start_outage"): (
        ("GetSubsystems",), _CLASS_PROBE),
    (_HB + "radiation_chunk.cc", "radiation_chunk::apply_chunk"): (
        ("IsImmuneToDamage", "GetHull", "DamageSystem"), _CLASS_PROBE),
    (_HB + "effect_drain.cc", "effect_drain::gone"): (
        ("_owning_ship",), "fallback: a class-MRO presence probe before the C owning_ship "
                           "(no call by name)"),
    (_HB + "contacts_refresh.cc", "contacts_refresh::radius_of"): (
        ("GetRadius",), "fallback: an observer that is no ObjectClass (is_object_class false; "
                        "A8c-1 b): the class lookup tells absent (0.0) from the attribute"),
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
    # getters_store.cc
    (_HB + "getters_store.cc", "method_getters::detail::build"): (
        ("_dauntless_host",),
        "python callee: the host module object itself, NativeTransformStore(host)'s "
        "constructor argument for the rotation getters' body route (no attribute of it "
        "is fetched here; transform_point is the C body since A8c-3 H13)"),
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
    (_HB + "host_bindings.cc", "fire::predict_after_cast"): (
        ("Add",), "python callee: TGPoint3.Add (engine/appc/math.py); the name collides with "
                  "TimeSliceProcessManager.Add"),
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
    (_HB + "host_bindings.cc", "firesync::in_subsystems"): (
        ("GetSubsystems",), "fallback: the target is no ShipClass (is_a(target, "
                            "h.ShipClass) false; plan §1.2 (iii) target helpers)"),
    (_HB + "host_bindings.cc", "firesync::belongs_to"): (
        ("_climb_to_ship",), "fallback: a getattr probe after the native climb_to_ship "
                             "(plan §1.2 (iii) target helpers)"),
    (_HB + "host_bindings.cc", "firesync::get_target"): (
        ("GetTarget",), "fallback: the ship is no ShipClass (ship_class false; plan §1.2 "
                        "(iii) target helpers)"),
    (_HB + "host_bindings.cc", "firesync::sync"): (
        ("GetShip", "SetTargetSubsystem", "GetTargetSubsystem"),
        "fallback: pCodeAI is no AI (is_a(code_ai, h.AI) false) / the ship is no ShipClass "
        "(ship_class false) / a getattr probe of the setter (plan §1.2 (iii) target helpers)"),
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

# Owed retirements (plan prepass-slices-plan.md §1.2, Rulings CPA-17 / CPA-25):
# each names the commit that retires it, and goes stale once no rule flags
# its site (TRANSITIONAL_UNFLAGGED lists the few that name an unflagged one).
TRANSITIONAL = {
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
        ("GetContainingSet",),
        "A8c-4: M7 -- A8c-4 adds the ObjectClass -> objects::get_containing_set arm; the "
        "attribute arm stays for a non-ObjectClass owner, and this row then becomes a "
        "`fallback:` ALLOW (re-mean g_python_containing)"),
    (_HB + "render_reconcile.cc", "render_reconcile::containing_set"): (
        ("GetContainingSet", "containing_set"),
        "A8c-4: M8 -- the Python-override arm to frames.containing_set goes; an "
        "ObjectClass reads its C getter; the attribute arm stays for a non-ObjectClass "
        "player and becomes a `fallback:` ALLOW"),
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
        ("GetWorldLocation",),
        "A8c-4: M16 -- an ObjectClass parent reads mg::get_world_location; the attribute arm "
        "stays for a non-ObjectClass parent and becomes a `fallback:` ALLOW"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::location"): (
        ("GetWorldLocation",),
        "A8c-4: M17 kRowless -> the C getters; the kNone arm (no ObjectClass) keeps the "
        "attribute and becomes a `fallback:` ALLOW"),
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
    (_HB + "frames_rows.cc", "frames_rows::sim_world_location"): (
        ("GetWorldLocation",), "A6-4: the record_of-shaped gate (no store row) -- a real "
                               "ObjectClass before configure() takes the attribute; A6-4 "
                               "re-gates by type (Ruling CPA-25)"),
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

# TRANSITIONAL rows whose site no rule flags, and why the row names it anyway
# (each must also be a TRANSITIONAL row; it goes stale when a rule flags it).
TRANSITIONAL_UNFLAGGED = {
    (_HB + "objects_native.cc", "objects::store_position"): (
        ("get_store",), "M21: transform_store.get_store is a Python function, no thin wrapper "
                        "(R4) and no host builtin (R3), yet it hands back the C store"),
    (_HB + "objects_native.cc", "objects::store_rotation"): (
        ("get_store",), "M21: as store_position"),
    (_HB + "render_reconcile.cc", "render_reconcile::containing_set"): (
        ("containing_set",), "M8's override arm calls frames.containing_set, a Python "
                             "function (no rule flags a Python callee); A8c-4 deletes it"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::containing_set"): (
        ("containing_set",), "M17's kRowless arm calls frames.containing_set (Python); A8c-4 "
                             "reads the C getter for a row-less ObjectClass"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::contact_radius"): (
        ("contact_radius",), "M17's kRowless arm calls collisions.contact_radius (Python); "
                             "A8c-4 reads the C radius for a row-less ObjectClass"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::gone"): (
        ("containing_set",), "M17's kRowless arm of gone() calls frames.containing_set "
                             "(Python); A8c-4 reads the C getter"),
}

# method_table.h honour-list files whose honour is not a native lookup of the
# name (so no honour: ALLOW row can name it).
HONOUR_OUTSIDE = {
    "contacts_refresh.cc": "observer_position's GetTranslate honour runs in Python: a reach "
                           "that is not the stock getter calls perception._get_xyz, which "
                           "calls GetTranslate (owner T19b S5)",
}

UNRESOLVED_ALLOW = {
    # Fix round 1 (each a local or a global holding data, never the function's
    # own parameter: that is a helper, refused here).
    (_HB + "event_bus.cc", "event_bus::resolve"): [
        (("func_name",), "a handler's registered function name (the event table's data)"),
        (("mod_name",), "a handler function's own __module__ (data), looked up in "
                        "sys.modules")],
    (_HB + "event_bus.cc", "event_bus::dispatch"): (
        ("L",), "the dispatch locals (DispatchLocals) carrying the event table's registered "
                "method name to dispatch_body"),
    (_HB + "getters_relpos.cc", "method_getters::detail::point_type_stock"): (
        ("g_vec.n_xyz[k]",), "TGPoint3's x / y / z, interned at registration (type-layout check)"),
    (_HB + "getters_relpos.cc", "method_getters::detail::matrix_type_stock"): (
        ("g_vec.n_col1[k]",), "TGMatrix3's column names, interned at registration "
                              "(type-layout check)"),
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_register_vectors"): (
        ("modname",), "the registered class's own __module__ (data), looked up in sys.modules"),
    (_HB + "hit_present.cc", "hit_present::smoke"): (
        ("st().py->emit_smoke",), "a callout table entry (module, attribute) installed from "
                                  "Python, read at use"),
    (_HB + "hit_present.cc", "hit_present::dispatch"): (
        ("st().py->play_audio",), "a callout table entry (module, attribute) installed from "
                                  "Python, read at use"),
    (_HB + "host_bindings.cc", "k1session::launches_stale"): (
        ("script",), "the pulse-module table's keys (data), looked up in sys.modules"),
    (_HB + "method_getters.cc", "method_getters::install_slot"): (
        ("s",), "a SLOT row's attribute (the getter pool's data)"),
    (_HB + "method_getters.cc", "method_getters::slot_getter_path"): (
        ("g_slots[idx]",), "a SLOT row's attribute (the getter pool's data)"),
    (_HB + "method_getters.cc", "method_getters::init_names"): (
        ("g_getattribute_name",), "the interned __getattribute__ (getters_internal.h's "
                                  "getattribute_name binds it in another file)"),
    (_HB + "ai_mutators.cc", "ai_mutators::builder_body"): (
        ("func_name.get()",), "a builder's own function name (data), read off the module"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::ai_call_external_function"): (
        ("fname.get()",), "CallExternalFunction's SDK-given function name"),
    (_HB + "ai_native_objects.cc", "ai_objects::methods::plain_set_script_module"): (
        ("module_name",), "SetScriptModule's SDK-given module name"),
    (_HB + "ai_native_objects.cc", "ai_objects::import_dotted"): (
        ("PyList_GET_ITEM(parts.get(), i)",), "a dotted SDK module path, walked part by part"),
    (_HB + "ai_teardown_native.cc", "ai_teardown::release_tree_body"): (
        ("key",), "the instance-dict keys of the tree being released (data)"),
    (_HB + "aitree.cc", "aitree::load_stock_classes"): (
        ("kStockClasses[i].name",), "the stock AI class table's class names (module attrs)"),
    (_HB + "aitree.cc", "aitree::bad_ref"): (
        ("name",), "a row field's attribute name (data), for the error the Python raised"),
    (_HB + "contacts_refresh.cc", "contacts_refresh::replaced"): (
        ("name",), "a Contact dataclass field name (data)"),
    (_HB + "event_bus.cc", "event_bus::wrapper_process_event"): (
        ("name",), "the wrapper's registered method names (the event table's data)"),
    (_HB + "getters_relpos.cc", "method_getters::detail::get_relative_position_info"): (
        ("k->xyz[i]", "k->length", "k->xyz[0]", "k->xyz[1]", "k->xyz[2]", "*k"),
        "TGPoint3's x / y / z / Length (engine Python math)"),
    (_HB + "getters_rosters.cc", "method_getters::detail::planet_location"): (
        ("n",), "TGPoint3's x / y / z (engine Python math)"),
    (_HB + "getters_rows.cc", "method_getters::detail::instance_dict_of"): (
        ("g_ship_dict.name_str",), "the instance-dict field name (data attribute)"),
    (_HB + "getters_rows.cc", "method_getters::detail::is_doing_in_system_warp"): (
        ("get",), "dict.get on the instance dict"),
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

# R3 / R4 read the Python SOURCE of the module a native lookup names: no
# engine module is imported into the shared pytest process for the guard
# (review m8). The one exception is a module already imported (App, the
# shim every test loads): its attributes are read as they are.


def _module_source(mod):
    """The tree's source file of `mod` (a module or a package), else None:
    a stdlib or SDK-script module, never a _dauntless_host builtin's home."""
    rel = mod.replace(".", "/")
    for cand in (cl.ROOT / (rel + ".py"), cl.ROOT / rel / "__init__.py"):
        if cand.is_file():
            return cand
    return None


@functools.lru_cache(maxsize=None)
def _module_ast(mod):
    path = _module_source(mod)
    return ast.parse(path.read_text(encoding="utf-8")) if path is not None else None


@functools.lru_cache(maxsize=None)
def _host_aliases(mod):
    """The names `mod` binds to the _dauntless_host module (`import
    _dauntless_host as _h`, in a try block too), and the names it imports
    from it (`from _dauntless_host import f as g`: g -> f)."""
    tree = _module_ast(mod)
    aliases, imported = set(), {}
    for node in ast.walk(tree) if tree is not None else ():
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "_dauntless_host":
                    aliases.add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "_dauntless_host":
            for a in node.names:
                imported[a.asname or a.name] = a.name
    return frozenset(aliases), imported


def _is_host_builtin(obj):
    return (getattr(obj, "__self__", None) is _h
            or (callable(obj) and getattr(obj, "__module__", None) == "_dauntless_host"))


def _c_builtin(mod, attr):
    """`mod.attr` is a _dauntless_host builtin: read off the module when it is
    already imported, else from its source (`attr = _h.f`, or imported from
    _dauntless_host under that name)."""
    if mod == "_dauntless_host":
        return _is_host_builtin(getattr(_h, attr, None))
    m = sys.modules.get(mod)
    if m is not None:
        return _is_host_builtin(getattr(m, attr, None))
    tree = _module_ast(mod)
    if tree is None:
        return False
    aliases, imported = _host_aliases(mod)
    if attr in imported:
        return True
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == attr
                and isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name) and node.value.value.id in aliases):
            return True
    return False


def _thin_wrapper(mod, attr):
    """`mod.attr` is a Python function whose body (minus its docstring and
    `if _h is None: return ...` guards) only forwards to a _dauntless_host
    builtin: `return f(_h.g(...))` or `_h.g(...)`. Read from source."""
    tree = _module_ast(mod)
    if tree is None:
        return False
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
    return call.func.value.id in _host_aliases(mod)[0]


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
                 transitional_unflagged=TRANSITIONAL_UNFLAGGED, **_context())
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


_TABLES = ("HELPERS", "ALLOW", "TRANSITIONAL", "TRANSITIONAL_UNFLAGGED", "UNRESOLVED_ALLOW",
           "HONOUR_OUTSIDE", "ALLOW_FACADES")


def _duplicate_keys(text):
    """A key written twice in a table literal: Python keeps the LAST, so the
    first row would vanish without a failure."""
    out = []
    for node in ast.parse(text).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in _TABLES
                and isinstance(node.value, ast.Dict)):
            continue
        seen = set()
        for k in node.value.keys:
            key = ast.unparse(k)
            if key in seen:
                out.append("%s: the key %s is written twice (line %d): merge the rows"
                           % (node.targets[0].id, key, k.lineno))
            seen.add(key)
    return out


def test_self_a_table_key_written_twice_is_found():
    assert _duplicate_keys('ALLOW = {("a", "f"): 1, ("b", "f"): 2}\n') == []
    bad = _duplicate_keys('ALLOW = {\n    ("a", "f"): 1,\n    ("a", "f"): 2,\n}\n')
    assert len(bad) == 1 and "written twice (line 3)" in bad[0]


def test_the_tables_have_no_key_written_twice():
    bad = _duplicate_keys(open(__file__, encoding="utf-8").read())
    assert not bad, "\n".join(bad)
