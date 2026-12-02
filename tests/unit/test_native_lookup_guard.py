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

except where an entry below says why (ALLOW). No retirement is still owed:
the TRANSITIONAL table is empty and accepts no row (below).

THE SOURCE GUARD reads native/src/host (tests/helpers/cpp_lookups.py, no
build): every lookup primitive (GetAttr / CallMethod / .attr / import...)
and every call of a lookup HELPER (a function that passes one of its own
parameters to a primitive as the name: HELPERS below, re-derived from the
source on every run, so the class cannot regrow behind a new wrapper). A
name is a string literal or an identifier traced in its file to one; any
other name is UNRESOLVED and fails unless UNRESOLVED_ALLOW says why. The
files host_bindings.cc is split into (tests/helpers/host_sources.SPLIT)
count as ONE file for that tracing (Ruling H-28), but each site is still
keyed by the file it is in.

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
semantics:` (Ruling CPA-17 OD-C8). A TRANSITIONAL reason started with the
commit that retires it. Every such commit has landed -- A8c-3 (C fetched by
name, §1.2 (i)), A8c-4 (an App method by attribute, §1.2 (ii)) and A6-4 (a
gate that must route by type, Rulings CPA-25 / CPA-28; its last row,
proxpass::location_is_stored, went at A6-4e) -- so no prefix is accepted
any more: a new site of any of these classes is fixed, not listed.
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
# A TRANSITIONAL row names the commit that retires it. A8c-3, A8c-4 and A6-4
# (route by type, Rulings CPA-25 / CPA-28) are done and no retirement is
# owed: None accepts NO prefix, so any TRANSITIONAL row fails. (The rule
# engine still takes a prefix, for its self-tests of the row mechanics.)
_TRANSITIONAL_PREFIX = None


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
           facades=(), honour=None, honour_outside=None, transitional_unflagged=None,
           transitional_prefix=_TRANSITIONAL_PREFIX):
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
            if tag == "T" and (transitional_prefix is None
                               or not re.match(transitional_prefix, reason)):
                bad.append("TRANSITIONAL %s: the reason must start with the commit "
                           "that retires it (%s)"
                           % ((path, fn), "none is accepted: every retirement has "
                              "landed, fix the site" if transitional_prefix is None
                              else repr(transitional_prefix)))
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


# A prefix for the self-tests of the TRANSITIONAL row mechanics (the tree
# accepts none: _TRANSITIONAL_PREFIX).
_PROBE_PREFIX = r"PROBE: "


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
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "PROBE: a probe")},
                   transitional_prefix=_PROBE_PREFIX)
    assert bad == []
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "later")},
                   transitional_prefix=_PROBE_PREFIX)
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
                 allow={}, transitional={(_P, "f"): (("get_store",), "PROBE: a probe")},
                 transitional_prefix=_PROBE_PREFIX,
                 unresolved_allow={}, host_exports=set(), method_names=set(),
                 transitional_unflagged={(_P, "f"): (("get_store",), "no thin wrapper")})
    assert bad == [], bad


# ── Self-tests, fix round 1: the reviewer's blind-spot probes must FAIL ─────


def test_self_a_default_capture_lambda_forwards_its_functions_parameter():
    """N1: `[&]` / `[=]` capture every parameter of the function around them;
    a lookup in such a lambda (named or not) on that parameter makes the
    FUNCTION a helper, never an UNRESOLVED_ALLOW row."""
    for cap in ("&", "="):
        text = ('PyObject* f(PyObject* self, PyObject* module_name) {\n'
                '    auto body = [%s]() { return PyObject_GetAttr(self, module_name); };\n'
                '    return body();\n}\n' % cap)
        _s, bad = _run(text, unresolved={(_P, "f"): (("module_name",), "SDK-given")})
        assert any("f(): a new lookup helper" in b for b in bad), (cap, bad)
        assert any("'module_name' matches no site: stale" in b for b in bad), (cap, bad)
    # An explicit capture of something else does not capture the parameter.
    text = ('PyObject* f(PyObject* self, PyObject* module_name) {\n'
            '    PyObject* local = g_table[3];\n'
            '    auto body = [self, local]() { return PyObject_GetAttr(self, local); };\n'
            '    return body();\n}\n')
    _s, bad = _run(text)
    assert len(bad) == 1 and 'UNRESOLVED name "local"' in bad[0], bad


def test_self_a_parameter_through_a_trivial_accessor_is_a_helper():
    """N1: `nm.c_str()` / `nm.data()` is the parameter `nm`."""
    for acc in ("c_str", "data"):
        text = ('PyObject* f(PyObject* o, const std::string& nm) {\n'
                '    return PyObject_GetAttrString(o, nm.%s());\n}\n' % acc)
        _s, bad = _run(text, unresolved={(_P, "f"): (("nm.%s()" % acc,), "a probe")})
        assert any("f(): a new lookup helper" in b for b in bad), (acc, bad)
        assert any("matches no site: stale" in b for b in bad), (acc, bad)


def test_self_a8c4_is_no_longer_a_transitional_prefix():
    """A8c-4 landed (Ruling CPA-28 moved its last row to A6-4): its prefix
    lists no site any more, as A8c-3's did not."""
    text = 'void f(PyObject* o) { PyObject_CallMethod(o, "GetName", nullptr); }\n'
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "A8c-4: M2")})
    assert len(bad) == 1 and "must start with the commit" in bad[0], bad


def test_self_a6_4_is_no_longer_a_transitional_prefix():
    """A6-4e retired the last row (proxpass::location_is_stored decides by
    type, Ruling CPA-28): "A6-4: " lists no site any more, and with it gone
    NO prefix is accepted -- any TRANSITIONAL row fails, whatever it says."""
    text = 'void f(PyObject* o) { PyObject_CallMethod(o, "GetName", nullptr); }\n'
    for reason in ("A6-4: a probe", "A6-4e: one more", "PROBE: a probe", "later"):
        _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), reason)})
        assert len(bad) == 1 and "must start with the commit" in bad[0], (reason, bad)
    # The row mechanics themselves still work under a prefix handed in.
    _s, bad = _run(text, transitional={(_P, "f"): (("GetName",), "PROBE: a probe")},
                   transitional_prefix=_PROBE_PREFIX)
    assert bad == [], bad


def test_the_tree_owes_no_retirement():
    """The guard has no transitional set left: both tables are empty, and
    the tree is checked with no prefix accepted."""
    assert _TRANSITIONAL_PREFIX is None
    assert TRANSITIONAL == {} and TRANSITIONAL_UNFLAGGED == {}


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
    row = {(_P, "f"): (("GetName",), "PROBE: a probe")}
    _s, bad = _run(text, helpers=helpers, transitional=row,
                   transitional_prefix=_PROBE_PREFIX)
    assert len(bad) == 1 and "no rule flags it: stale" in bad[0], bad
    _s, bad = _run(text, helpers=helpers, transitional=row,
                   transitional_prefix=_PROBE_PREFIX,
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


# The split set (host_sources.SPLIT, Ruling H-28): the files host_bindings.cc
# is split into are read as one text, so a name bound or a helper defined in
# one resolves from another; each site still names its own file and line.
_SPLIT_A = ('namespace {\nnamespace avoid {\n'
            'struct Host { PyObject* s_obj_id; };\n'
            'Host& host() { static Host h; return h; }\n'
            'void init(Host& h) { h.s_obj_id = PyUnicode_InternFromString("_obj_id"); }\n'
            '}  // namespace avoid\n}  // namespace\n'
            'namespace {\nnamespace fire {\n'
            'PyObject* attr_of(PyObject* o, PyObject* name) { return PyObject_GetAttr(o, name); }\n'
            '}  // namespace fire\n}  // namespace\n')
_SPLIT_B = ('namespace {\nnamespace fire {\n'
            'PyObject* obj_id(PyObject* o) {\n'
            '    return attr_of(o, avoid::host().s_obj_id);\n'
            '}\n'
            '}  // namespace fire\n}  // namespace\n')


def test_self_a_split_set_resolves_across_its_files_and_keys_each_by_its_own():
    found = cl.scan([cl.split_source([("split_a.cc", _SPLIT_A), ("split_b.cc", _SPLIT_B)])])
    site = next(s for s in found.sites if s.function == "fire::obj_id")
    assert (site.path, site.line, site.via, site.name) == (
        _HB + "split_b.cc", 4, "attr_of", "_obj_id"), site
    assert site.helper == (_HB + "split_a.cc", "fire::attr_of")
    assert list(found.helpers) == [(_HB + "split_a.cc", "fire::attr_of")]
    assert found.problems == []
    # (Read as two separate files, the member's binding is not found.)
    apart = cl.scan([cl.Source(_HB + "split_a.cc", _SPLIT_A),
                     cl.Source(_HB + "split_b.cc", _SPLIT_B)])
    assert [s.name for s in apart.sites if s.function == "fire::obj_id"] == [None]


_GATED_CALL1 = ('namespace {\nnamespace fire {\n'
                'PyObject* call1(PyObject* o, PyObject* name) {\n'
                '    if (resolve_fixed(o)) return nullptr;\n'
                '    return PyObject_CallMethodNoArgs(o, name);\n}\n'
                '}  // namespace fire\n}  // namespace\n')
_CALLERS = ('namespace {\nnamespace rating {\n'
            'PyObject* call1(PyObject* o, PyObject* name);\n'
            'PyObject* rate(PyObject* o) { return call1(o, intern("GetName")); }\n'
            '}  // namespace rating\n'
            'namespace other {\n'
            'PyObject* stray(PyObject* o) { return call1(o, intern("GetName")); }\n'
            '}  // namespace other\n}  // namespace\n')
_RATING_CALL1 = ('namespace {\nnamespace rating {\n'
                 'PyObject* call1(PyObject* o, PyObject* name) {\n'
                 '    return PyObject_CallMethodNoArgs(o, name);\n}\n'
                 '}  // namespace rating\n}  // namespace\n')


def test_self_an_unqualified_call_in_the_split_set_finds_its_own_namespaces_helper():
    """The split set's offset order is SPLIT order: a family's helper in a
    later file (its header) than its callers must still win over another
    namespace's same-named helper earlier in the set -- here a GATED one,
    whose callers are exempt from R2. A call no enclosing namespace has a
    helper for is a problem, never another namespace's pick."""
    found = cl.scan([cl.split_source([("split_fire.cc", _GATED_CALL1),
                                      ("split_rating.cc", _CALLERS),
                                      ("split_rating.h", _RATING_CALL1)])])
    rate = [s for s in found.sites if s.function == "rating::rate"]
    assert [(s.path, s.line, s.name, s.helper) for s in rate] == [
        (_HB + "split_rating.cc", 4, "GetName", (_HB + "split_rating.h", "rating::call1"))]
    assert not [s for s in found.sites if s.function == "other::stray"]
    assert len(found.problems) == 1, found.problems
    assert found.problems[0].startswith(_HB + "split_rating.cc:7 call1(): ")
    assert "outside its namespace (other)" in found.problems[0]


def test_self_one_namespaces_same_named_helpers_in_two_split_files_must_agree():
    other_sig = ('namespace {\nnamespace rating {\n'
                 'PyObject* call1(PyObject* name, PyObject* o) {\n'
                 '    return PyObject_CallMethodNoArgs(o, name);\n}\n'
                 '}  // namespace rating\n}  // namespace\n')
    found = cl.scan([cl.split_source([("split_rating.cc", _CALLERS.split("namespace other")[0]
                                       + "}  // namespace\n"),
                                      ("split_rating.h", _RATING_CALL1),
                                      ("split_rating2.h", other_sig)])])
    assert any("in two files of the split set with different signatures" in p
               for p in found.problems), found.problems


# ── The tree: tables ────────────────────────────────────────────────────────

_HB = "native/src/host/"

# Every lookup helper (re-derived from the source on each run: a helper
# missing here, or listed here and gone, fails).
HELPERS = {
    # ai_memo_bindings.cc
    (_HB + "ai_memo_bindings.cc", "avoid::float_attr"): H(obj=0, name=1),
    (_HB + "ai_memo_bindings.cc", "rating::app_call"): H(obj=0, name=1),
    (_HB + "ai_memo_bindings.cc", "rating::attr"): H(obj=0, name=1),
    (_HB + "ai_memo_bindings.cc", "rating::call1"): H(obj=0, name=1),
    (_HB + "ai_memo_bindings.cc", "rating::ncall0"): H(name=2, gated=True),
    (_HB + "ai_memo_bindings.cc", "rating::ncall1"): H(name=2, gated=True),
    (_HB + "ai_memo_bindings.cc", "rating::number_attr"): H(obj=0, name=1),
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
    # PlainAI.SetScriptModule (METH_O): Python passes the module name; no C caller.
    (_HB + "ai_native_objects.cc", "ai_objects::methods::plain_set_script_module"): H(name=1),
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
    (_HB + "death_native.cc", "death::defer_whole"): H(name=1),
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
    # field_strength_bindings.cc
    (_HB + "field_strength_bindings.cc", "fieldstr::host::h::cls"): H(mod=0, name=1),
    (_HB + "field_strength_bindings.cc", "fieldstr::host::h::globals_of"): H(mod=0),
    (_HB + "field_strength_bindings.cc", "fieldstr::host::h::module"): H(mod=0),
    # fire_script_bindings.cc
    (_HB + "fire_script_bindings.cc", "fire::app_call"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fire::attr"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fire::call0"): H(name=1, gated=True),
    (_HB + "fire_script_bindings.cc", "fire::call1"): H(name=1, gated=True),
    (_HB + "fire_script_bindings.cc", "fire::exact_float_attr"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fire::global"): H(name=1),
    (_HB + "fire_script_bindings.cc", "fire::host::h::globals_of"): H(mod=0),
    (_HB + "fire_script_bindings.cc", "fire::method_of"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fire::ncall"): H(name=1, gated=True),
    (_HB + "fire_script_bindings.cc", "fire::ps"): H(name=1),
    (_HB + "fire_script_bindings.cc", "fire::read_attr_point"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "firesync::attr"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "firesync::call0"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "firesync::host::h::cls"): H(mod=0, name=1),
    (_HB + "fire_script_bindings.cc", "firesync::lookup"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fireupd::ao_global"): H(name=1, module='?'),
    (_HB + "fire_script_bindings.cc", "fireupd::attr_of"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fireupd::getattr"): H(obj=0, name=1),
    (_HB + "fire_script_bindings.cc", "fireupd::mod_attr"): H(obj=0, name=1),
    # getters_internal.h
    (_HB + "getters_internal.h", "method_getters::detail::calls_own_fixed"): H(obj=0, name=2, gated=True),
    (_HB + "getters_internal.h", "method_getters::detail::decide"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::dict_ok"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::dict_shortcut"): H(obj=0, name=1),
    (_HB + "getters_internal.h", "method_getters::detail::reaches_fixed"): H(obj=0, name=2, gated=True),
    # getters_owned.cc
    (_HB + "getters_owned.cc", "method_getters::detail::attr_of"): H(obj=0, name=1),
    (_HB + "getters_owned.cc", "method_getters::detail::field_type_fast"): H(obj=0, name=0),
    (_HB + "getters_owned.cc", "method_getters::detail::resolve_field"): H(mod=0, name=0),
    # getters_relpos.cc
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_attr_op"): H(obj=0, name=2),
    (_HB + "getters_relpos.cc", "method_getters::detail::relpos_forward"): H(name=1),
    # hit_present.cc
    (_HB + "hit_present.cc", "hit_present::call"): H(mod=0, name=0),
    (_HB + "hit_present.cc", "hit_present::lookup"): H(mod=0, name=0),
    (_HB + "hit_present.cc", "hit_present::tunable"): H(name=0, module='?'),
    # moved out of host_bindings.cc before Task 3: kernel_session.cc,
    # set_frames.cc, mirror_globals.cc, class_facts.cc, kernel_drivers.cc,
    # pyhelp.h
    (_HB + "kernel_session.cc", "kernel_session::call_global"): H(name=1, module='?'),
    # set_frames.cc (T20 slice 20-I3b): `o.name` of engine Python data (a
    # frame, a map, a body, a Profile and its rows), the deleted Python's
    # attribute reads.
    (_HB + "set_frames.cc", "set_frames::attr"): H(obj=0, name=1),
    # `from <pkg> import <name>` as the import statement binds it: the
    # package's attribute, the submodule imported first when it has none
    # (T20 slice 20-I3b: engine.systems' frames / resolve; engine.core's
    # game and the globals table's modules).
    (_HB + "set_frames.cc", "set_frames::from_import"): H(mod=0, name=1),
    (_HB + "mirror_globals.cc", "mirror_globals::from_import"): H(mod=0, name=1),
    # mirror_globals.cc (T20 slice 20-I3b): `o.name` of a module, a class
    # or the current game (engine Python data), the globals table's reads.
    (_HB + "mirror_globals.cc", "mirror_globals::attr"): H(obj=0, name=1),
    # THE CLASS FACTS (class_facts.cc; T20 slice 20-G5a): `o.name` of a
    # module (an engine class), and `from engine.appc import <module>` as
    # the import statement binds it (the deleted per-class functions').
    (_HB + "class_facts.cc", "class_facts::attr"): H(obj=0, name=1),
    (_HB + "class_facts.cc", "class_facts::from_import"): H(mod=0, name=1),
    (_HB + "kernel_session.cc", "kernel_session::host::h::globals_of"): H(mod=0),
    (_HB + "kernel_drivers.cc", "kernel_drivers::call_mod"): H(mod=0, name=1),
    (_HB + "kernel_drivers.cc", "kernel_drivers::mod_attr"): H(mod=0, name=1),
    (_HB + "pyhelp.h", "pyhelp::global"): H(name=1, module='?'),
    (_HB + "pyhelp.h", "pyhelp::lookup_attr"): H(obj=0, name=1),
    # k1_session_bindings.cc
    # THE SDK ROUTES (T20 slice 20-Z2 A4, k1_sdk_routes.h): the glue's
    # attribute call and hasattr under Option A (resolve_native first, the
    # attribute only for an object no App class declares the name on).
    (_HB + "k1_session_bindings.cc", "k1session::fixed_call"): H(name=1, gated=True),
    (_HB + "k1_session_bindings.cc", "k1session::has_attr"): H(obj=0, name=1, gated=True),
    (_HB + "k1_session_bindings.cc", "startfire::attr"): H(obj=0, name=1),
    # (Slice 3.0 fix round 1) its `global(host().ws_d, name)` is pyhelp::global
    # (startfire's `using pyhelp::global;`): a name read off weapon_subsystems'
    # globals, a module the guard cannot name. The scanner read fire::global
    # until it resolved unqualified calls by namespace.
    (_HB + "k1_session_bindings.cc", "startfire::gate"): H(name=0, module='?'),
    (_HB + "k1_session_bindings.cc", "startfire::has"): H(obj=0, name=1),
    (_HB + "k1_session_bindings.cc", "startfire::host::h::globals_of"): H(mod=0),
    (_HB + "k1_session_bindings.cc", "startfire::method"): H(name=1),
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
    (_HB + "objects_native.cc", "objects::ncall"): H(name=1, gated=True),
    (_HB + "objects_native.cc", "objects::new_event"): H(name=(0, 1), module='App'),
    (_HB + "objects_native.cc", "objects::objects_global"): H(name=0, module='engine.appc.objects'),
    (_HB + "objects_native.cc", "objects::set_get_object"): H(name=2, module='engine.appc.objects'),
    # particle_records.cc
    (_HB + "particle_records.cc", "particles::class_from"): H(mod=0, name=1),
    (_HB + "particle_records.cc", "particles::has_attr"): H(obj=0, name=1),
    (_HB + "particle_records.cc", "particles::lookup_attr"): H(obj=0, name=1),
    # preprocessor_entry_bindings.cc
    (_HB + "preprocessor_entry_bindings.cc", "ppentry::call_on_class"): H(obj=0, name=1),
    (_HB + "preprocessor_entry_bindings.cc", "ppentry::ncall"): H(name=2, gated=True),
    (_HB + "preprocessor_entry_bindings.cc", "ppentry::sdk_call"): H(obj=0, name=1),
    # promotion_native.cc
    (_HB + "promotion_native.cc", "promotion_native::call"): H(name=1, gated=True),
    (_HB + "promotion_native.cc", "promotion_native::call_attr"): H(obj=0, name=1),
    # properties_native.cc
    (_HB + "properties_native.cc", "properties::float_attr"): H(obj=0, name=1),
    (_HB + "properties_native.cc", "properties::has_attr"): H(obj=0, name=1),
    (_HB + "properties_native.cc", "properties::lazy_attr"): H(mod=1, name=2),
    # proximity_pass.cc
    (_HB + "proximity_pass.cc", "proxpass::lookup_attr"): H(obj=0, name=1),
    # proximity_query_bindings.cc
    (_HB + "proximity_query_bindings.cc", "proxnear::call_planet"): H(name=0),
    (_HB + "proximity_query_bindings.cc", "proxnear::list_attr"): H(obj=0, name=1),
    # radiation_chunk.cc
    (_HB + "radiation_chunk.cc", "radiation_chunk::call"): H(name=1, gated=True),
    (_HB + "radiation_chunk.cc", "radiation_chunk::call_attr"): H(obj=0, name=1),
    (_HB + "radiation_chunk.cc", "radiation_chunk::implements"): H(name=1),
    # rock_ghosts.cc
    (_HB + "rock_ghosts.cc", "rock_ghosts::module_attr"): H(mod=0, name=1),
    # rocks_native.cc
    (_HB + "rocks_native.cc", "rocks::any_call"): H(obj=0, name=1, gated=True),
    (_HB + "rocks_native.cc", "rocks::call_mod_void"): H(mod=0, name=1),
    (_HB + "rocks_native.cc", "rocks::module_float"): H(mod=0, name=1),
    (_HB + "rocks_native.cc", "rocks::ncall"): H(name=1, gated=True),
    # ships_native.cc
    (_HB + "ships_native.cc", "ships::call_attr"): H(obj=0, name=1),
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
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::ncall1"): H(name=1, gated=True),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::post"): H(name=(0, 1), module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::repair_event"): H(name=1, module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::threshold_event"): H(name=1, module='App'),
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::tractor"): H(name=1, module='App'),
    # subsystems_native.cc
    (_HB + "subsystems_native.cc", "subsystems::c_call0"): H(obj=0, name=1, gated=True),
    (_HB + "subsystems_native.cc", "subsystems::c_truth0"): H(obj=0, name=1, gated=True),
    # T20 slice 20-NC: a power class default's read off `type(self)` (a
    # class constant, no App method), the deleted OwnedClassDefault's.
    (_HB + "subsystems_native.cc", "subsystems::class_default"): H(name=1),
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
    (_HB + "torpedoes_native.cc", "torpedoes::ncall"): H(name=1, gated=True),
    (_HB + "torpedoes_native.cc", "torpedoes::post_set_transition"): H(name=1, module='App'),
    # travel_native.cc (T20 slice 20-WE: the warp engine's slide, the silence)
    (_HB + "travel_native.cc", "travel::ncall"): H(name=1, gated=True),
    # walk_support.h
    (_HB + "walk_support.h", "walk_support::getattr_or_null"): H(obj=0, name=1),
    (_HB + "walk_support.h", "walk_support::present"): H(obj=0, name=1),
    # weapons_native.cc
    (_HB + "weapons_native.cc", "weapons::geom::has_attr"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::getattr_none"): H(obj=0, name=1),
    (_HB + "weapons_native.cc", "weapons::has"): H(obj=0, name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::mattr"): H(mod=0, name=1),
    (_HB + "weapons_native.cc", "weapons::mcall"): H(mod=0, name=1),
    # Review m5: method_table::call_native since A8c-4 (every calling convention).
    # T20 slice 20-W: the watcher's FRW_* class constant read. (Its AddEvent
    # helper fixed_call1 went with CPA-80's stand-in arm, T20 slice 20-Z2:
    # the post is resolve_fixed's C function, a manager no App class
    # declares AddEvent on refused.)
    (_HB + "watcher_native.cc", "watcher::class_constant"): H(name=0),
    (_HB + "weapons_native.cc", "weapons::ncall"): H(name=1, gated=True),
    (_HB + "weapons_native.cc", "weapons::ncall0"): H(obj=0, name=1, gated=True),
    # THE MOUNT's port (T20 slice 20-Xb X-1b): ncall0, an AttributeError
    # answered as the deleted body's `hasattr` miss.
    (_HB + "weapons_native.cc", "weapons::call_or_missing"): H(obj=0, name=1, gated=True),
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
_ROWLESS_ART = ("fallback: a PART or PROPERTY argument that is no template / native property "
                "(a double, a physical_parents.PropRef; Ruling CPA-17 OD-A3: these stay). The "
                "SHIP argument is routed by type and refused (A6-4)")
_CLASS_PROBE = ("fallback: a class-MRO presence probe (engine.core.ids.implements' C twin, "
                "_PyType_Lookup): nothing is called by name; the call that follows is gated "
                "(ncall / call: call_native)")

ALLOW = {
    # kernel_drivers.cc (T20 slice 20-I1a)
    (_HB + "kernel_drivers.cc", "kernel_drivers::tractor_step"): (
        ("GetTractorBeamSystem",),
        "fallback: `object_slot(ship) < 0` -- a ship with NO Object row (none is "
        "called: `getattr(ship, \"GetTractorBeamSystem\", None) is not None` only counts "
        "it row-less, tractor_force_step's own presence test; t20-deep-I-F.md I1 order)"),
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
    (_HB + "ai_native_objects.cc", "ai_objects::methods::cnd_add_condition"): [
        (("AddHandler",), "fallback: condition_handle(cond) < 0: no Condition row"),
        (("RegisterExternalFunctions",),
         "fallback: resolve_fixed(cond, \"RegisterExternalFunctions\") is null (no App "
         "class declares it: a TGCondition, a double); a ConditionScript's is call_native "
         "(A8c-4)")],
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
    (_HB + "audio_attach.cc", "audio_attach::owner_set"): (
        ("GetContainingSet",),
        "fallback: objects::is_object_class(owner) is 0 (an owner that is no ObjectClass); "
        "an ObjectClass owner's set is its C getter (A8c-4 M7), counted python_containing "
        "otherwise"),
    (_HB + "audio_attach.cc", "audio_attach::node_position"): (
        ("GetWorldLocation",), "python callee: the attach node is engine Python "
                               "(objects._ObjectNodeRef), not an App object"),
    # breakup_native.cc
    (_HB + "breakup_native.cc", "breakup::lookup_part"): (("structure_part_at",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::mounted_subsystems"): (
        ("GetPosition",),
        "fallback: resolve_fixed(sub, \"GetPosition\") is null (a double's hasattr probe); "
        "the call is ncall (call_native; A8c-4 M15)"),
    (_HB + "breakup_native.cc", "breakup::destroy_subsystems_inside"): (
        ("GetPosition", "IsDestroyed"), _PROBE),
    # part_slots.cc (T20 slice 20-I3a): the deleted _part_slot's
    # `hasattr(sub, "GetPosition")`.
    (_HB + "part_slots.cc", "part_slots::part_slot"): (
        ("GetPosition",),
        "fallback: resolve_fixed(sub, \"GetPosition\") is null (a double's hasattr probe); "
        "the call is subsystems::shared::c_call0 (call_fixed for an App object)"),
    (_HB + "breakup_native.cc", "breakup::destroy_orphan"): (("destroy_instance",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::burst"): (("breach_burst",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::split"): [
        (("hull_split_parts",), _FACADE),
        (("GetMass",), _PROBE)],
    (_HB + "breakup_native.cc", "breakup::severed_mask"): (("instance_severed_parts",), _FACADE),
    (_HB + "breakup_native.cc", "breakup::max_hull"): (("GetHull",), _PROBE),
    (_HB + "breakup_native.cc", "breakup::install"): (
        ("breakup_after_wear", "severance_record_hit", "chunk_spawn_from_parent"),
        "python callee: A2's and 20-R0's TEST-ONLY seam bodies -- the observer is handed the host's own "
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
    (_HB + "damage_queues.cc", "damage_queues::blast"): (("GetName",), _PROBE),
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
    # (T20 slice 20-L, commit L-A-C2: the GetEventType / GetDestination
    # honours retired, Ruling T20-25 L-3 (a); table_lookup and drop_dead_for
    # read the type through get_event_type.)
    (_HB + "event_bus.cc", "event_bus::get_event_type"): (
        ("GetEventType",), "fallback: method_table::resolve_slot(type, \"GetEventType\") is "
                           "null (event_getters): no App class on the event's MRO declares it, "
                           "a duck"),
    (_HB + "event_bus.cc", "event_bus::get_destination"): (
        ("GetDestination",), "fallback: method_table::resolve_slot(type, \"GetDestination\") "
                             "is null (event_getters): no App class on the event's MRO "
                             "declares it, a duck"),
    (_HB + "event_bus.cc", "event_bus::dispatch_body"): (
        ("ProcessEvent",), "honour: method_table.h's list -- a Python-implemented App method "
                           "(engine TGAction / TGSequence / ... implement it in Python), kept by "
                           "Ruling T20-25 L-3 (a)"),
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
    # sensor_queries.cc: the sensor queries' two clocks (T20 slice 20k-c; they
    # were k1session::drift_now's and startfire::occ_now's rows, which now
    # delegate / are gone)
    (_HB + "sensor_queries.cc", "sensor_queries::drift_now"): (("GetGameTime",), _CLOCK),
    (_HB + "sensor_queries.cc", "sensor_queries::occ_now"): (("GetGameTime",), _CLOCK),
    # host_bindings.cc and its split files: the native SDK-script stand-ins (OD-C8)
    # and their clocks (OD-C7)
    (_HB + "ai_memo_bindings.cc", "avoid::filtered_live"): (("IsTypeOf",), _SDK),
    (_HB + "kernel_session.cc", "kernel_session::weapons_now"): (("GetGameTime",), _CLOCK),
    (_HB + "k1_session_bindings.cc", "k1session::system_ships"): (("GetParentShip",), _SDK),
    (_HB + "k1_session_bindings.cc", "startfire::base_python"): (
        ("GetParentShip", "_can_engage"), _SDK),
    (_HB + "k1_session_bindings.cc", "startfire::fallback"): (
        ("GetCurrentAmmoType", "GetAvailable"), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::get_target"): (("ObjectClass_GetObject",), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::predict_after_cast"): (
        ("Add",), "python callee: TGPoint3.Add (engine/appc/math.py); the name collides with "
                  "TimeSliceProcessManager.Add"),
    (_HB + "fire_script_bindings.cc", "fire::predict_after_ship"): (("PhysicsObjectClass_Cast",), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::predict_target_location"): (
        ("PhysicsObjectClass_Cast",), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::child_targets"): (("GetNumChildSubsystems",), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::rate_subsystem"): (("IsHittableFromLocation",), _SDK),
    (_HB + "fire_script_bindings.cc", "fire::choose_by_rating"): (
        ("keys",), "python callee: dict.keys of dTargetSubsystemRating (the name is also a "
                   "host export)"),
    (_HB + "fire_script_bindings.cc", "fireupd::call_base"): (("Update",), _SDK),
    (_HB + "preprocessor_entry_bindings.cc", "ppentry::names"): (
        ("count",), "python callee: a Python module's `count` function (the name collides "
                    "with TimeSliceProcessManager.count)"),
    (_HB + "fire_script_bindings.cc", "firesync::in_subsystems"): (
        ("GetSubsystems",), "fallback: the target is no ShipClass (is_a(target, "
                            "h.ShipClass) false; plan §1.2 (iii) target helpers)"),
    (_HB + "fire_script_bindings.cc", "firesync::belongs_to"): (
        ("_climb_to_ship",), "fallback: a getattr probe after the native climb_to_ship "
                             "(plan §1.2 (iii) target helpers)"),
    (_HB + "fire_script_bindings.cc", "firesync::get_target"): (
        ("GetTarget",), "fallback: the ship is no ShipClass (ship_class false; plan §1.2 "
                        "(iii) target helpers)"),
    (_HB + "fire_script_bindings.cc", "firesync::sync"): (
        ("GetShip", "SetTargetSubsystem", "GetTargetSubsystem"),
        "fallback: pCodeAI is no AI (is_a(code_ai, h.AI) false) / the ship is no ShipClass "
        "(ship_class false) / a getattr probe of the setter (plan §1.2 (iii) target helpers)"),
    # object_ids.cc
    (_HB + "object_ids.cc", "object_ids::obj_id"): (
        ("GetObjID",), "fallback: not a native base (native_base::check false)"),
    # objects_native.cc
    (_HB + "objects_native.cc", "objects::collect_in_set"): (("GetObject",), _PROBE),
    (_HB + "objects_native.cc", "objects::py_object_get_object"): (("GetObject",), _PROBE),
    (_HB + "objects_native.cc", "objects::py_physics_get_object"): (("GetObject",), _PROBE),
    (_HB + "objects_native.cc", "objects::py_broadcast_deleted"): (("GetName",), _PROBE),
    (_HB + "objects_native.cc", "objects::py_broadcast_membership"): (("GetName",), _PROBE),
    (_HB + "objects_native.cc", "objects::set_object_named"): (
        ("GetObject",),
        "python callee: the null set's own GetObject (engine/appc/sets.py _NullSet, BC's "
        "NULL pSet: the engine's search of every set; gate: the set's real type, PyObject_TypeCheck); "
        "every other set's is SetClass's C GetObject (ncall: call_native, A8c-4)"),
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
    (_HB + "ships_native.cc", "ships::target_from_menu"): (
        ("GetShip",), "python callee: the target menu's children are Python UI objects"),
    (_HB + "ships_native.cc", "ships::get_target_offset_tg"): (("GetPositionTG",), _PROBE),
    (_HB + "ships_native.cc", "ships::attach_subsystem"): (("SetParentShip",), _PROBE),
    (_HB + "ships_native.cc", "ships::set_tractor"): (("TurnOn",), _PROBE),
    (_HB + "ships_native.cc", "ships::stop_firing_weapons"): (("StopFiring",), _PROBE),
    (_HB + "ships_native.cc", "ships::pass1"): (("SetSingleFire",), _PROBE),
    # (T20 slice 20-Xb: the emitters' GetName left this row: pass6 asks it
    # as native code calls it, ccall.)
    (_HB + "ships_native.cc", "ships::pass6"): (
        ("SetParentShip",),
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
    (_HB + "subsystem_deliveries.cc", "subsystem_deliveries::b_repair_add"): (
        ("AddToRepairList",), _PROBE),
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
    # render_reconcile.cc
    (_HB + "render_reconcile.cc", "render_reconcile::containing_set"): (
        ("GetContainingSet",),
        "fallback: objects::is_object_class(player) is 0 (a player that is no ObjectClass: "
        "its type's GetContainingSet, probed then called, counted python_containing); an "
        "ObjectClass player's set is its C getter (A8c-4 M8)"),
    # rock_ghosts.cc
    (_HB + "rock_ghosts.cc", "rock_ghosts::gone"): (
        ("IsDead",),
        "fallback: Kind::kRowless (a peer that is no ObjectClass: objects::is_object_class "
        "is 0, the deleted Python's getattr(type(obj), \"IsDead\", None)); a row-less "
        "ObjectClass is kParked, its C IsDead (A8c-4 M17)"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::location"): (
        ("GetWorldLocation",),
        "fallback: Kind::kRowless (a peer that is no ObjectClass); kRow and kParked read "
        "the C getter (A8c-4 M17)"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::mask"): (
        ("EnableCollisionsWith",),
        "fallback: resolve_fixed(x, \"EnableCollisionsWith\") is null (a type no App class "
        "declares it on: probed on its type, skipped without it -- a Planet -- else called "
        "by attribute, as the deleted _set_pairs did); an App object's is call_fixed "
        "(20-R3a)"),
    (_HB + "rock_ghosts.cc", "rock_ghosts::unmask"): (
        ("EnableCollisionsWith",),
        "fallback: resolve_fixed(x, \"EnableCollisionsWith\") is null (a type no App class "
        "declares it on: probed, skipped without it -- a Planet); the call is call_native "
        "(A8c-4 M18)"),
    # rocks_native.cc
    (_HB + "rocks_native.cc", "rocks::is_immovable"): (
        ("IsImmobile",),
        "fallback: resolve_fixed(obj, \"IsImmobile\") is null (a killer no App class "
        "declares it on: getattr(type(obj), \"IsImmobile\", None), as the deleted "
        "_is_immovable did); an App killer's is call_fixed (20-R3a)"),
    (_HB + "rocks_native.cc", "rocks::break_up_body"): (("GetGameTime",), _CLOCK),
    (_HB + "rocks_native.cc", "rocks::install"): (
        ("rock_death_break_up_body", "rock_death_ghost_body", "rock_breakup_plan"),
        _OBSERVER),
    # time_slice_bindings.cc
    (_HB + "time_slice_bindings.cc", "timeslice::update"): (
        ("Update",), "python callee: the process's Update -- SDK TimeSliceProcess subclasses "
                     "override it (the dispatch, ProcessEvent's shape)"),
    # torpedoes_native.cc
    (_HB + "torpedoes_native.cc", "torpedoes::reg::install_list_type"): (
        ("clear",), "python callee: list.clear read off the list type"),
    # travel_native.cc
    # weapons_native.cc
    (_HB + "weapons_native.cc", "weapons::geom::within_range_gu"): (
        ("GetWorldLocation",), _PROBE),
    (_HB + "weapons_native.cc", "weapons::ws_should_be_aimed"): (
        ("IsAimedWeapon",), "fallback: resolve_fixed(prop, \"IsAimedWeapon\") is null"),
    (_HB + "weapons_native.cc", "weapons::pu_get_launch_speed"): (
        ("GetLaunchSpeed",), _TORP_MOD),
    # launch_cache.cc (T20 slice 20-I2a, Ruling T20-9 I2-2): tube_launch_params'
    # hasattr and call of the RESOLVED module object's GetLaunchSpeed.
    (_HB + "launch_cache.cc", "launch_cache::tube_launch_params"): (
        ("GetLaunchSpeed",), _TORP_MOD),
    (_HB + "weapons_native.cc", "weapons::b_fire_sound"): (
        ("SetPriority",), "python callee: the sound object (engine Python, plan P)"),
    (_HB + "weapons_native.cc", "weapons::py_set_register_observer"): (
        ("torpedo_register",), _OBSERVER),
}

# Owed retirements (plan prepass-slices-plan.md §1.2, Rulings CPA-17 / CPA-25):
# none. A8c-3, A8c-4 and A6-4 retired every row (the last, proxpass::
# location_is_stored, at A6-4e: stored-ness is decided by type, Ruling
# CPA-28), and no prefix is accepted any more, so a row added here fails.
TRANSITIONAL = {
}

# TRANSITIONAL rows whose site no rule flags, and why the row names it anyway
# (each must also be a TRANSITIONAL row; it goes stale when a rule flags it).
TRANSITIONAL_UNFLAGGED = {
}

# method_table.h honour-list files whose honour is not a native lookup of the
# name (so no honour: ALLOW row can name it).
HONOUR_OUTSIDE = {
}

UNRESOLVED_ALLOW = {
    # THE GLOBALS TABLE (mirror_globals.cc kRows; T20 slice 20-I3b, Ruling
    # T20-13 I3-2): each row's module and attribute are the table's data,
    # every one an engine module's own constant, dial getter or class (no
    # _dauntless_host builtin: tests/unit/test_mirror_globals_native.py
    # test_no_globals_row_reads_a_c_builtin checks each row at run time).
    (_HB + "set_frames.cc", "set_frames::from_import"): (
        ("full.p",), "the submodule `<pkg>.<name>` a from-import names (its caller's literal "
                     "package and name), imported when the package has no such attribute"),
    (_HB + "mirror_globals.cc", "mirror_globals::from_import"): (
        ("full.p",), "the submodule `<pkg>.<name>` a from-import names (its caller's literal "
                     "package and name, or a globals table row's), imported when the "
                     "package has no such attribute"),
    (_HB + "class_facts.cc", "class_facts::from_import"): (
        ("full.p",), "the submodule `<pkg>.<name>` a from-import names (its caller's literal "
                     "package and name), imported when the package has no such attribute"),
    (_HB + "mirror_globals.cc", "mirror_globals::read_globals"): (
        ("r.mod", "r.attr"), "a globals table row's module / attribute (kRows data)"),
    (_HB + "mirror_globals.cc", "mirror_globals::dotted"): (
        ("part.c_str()",), "one step of a globals table row's dotted attribute (kRows data: "
                           "a class's constant)"),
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
    (_HB + "launch_cache.cc", "launch_cache::launches_stale"): (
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
    (_HB + "ai_memo_bindings.cc", "rating::rate"): (
        ("h.s_weights[i]",), "SelectTarget's rating weight attributes (data)"),
    (_HB + "fire_script_bindings.cc", "fire::exact_matrix"): (
        ("h.s_m[i]",), "TGMatrix3's element attributes (data)"),
    (_HB + "fire_script_bindings.cc", "fire::vec_op"): (
        ("op_name(op)",), "TGPoint3's Add / Subtract / Scale by op (engine Python math)"),
    (_HB + "fire_script_bindings.cc", "fire::rate_subsystem"): (
        ("h.s_ct_rows[i]",), "the CT_ class constants FireScript rates (module attributes)"),
    (_HB + "method_getters.cc", "method_getters::trampoline"): (
        ("g_slots[N]",), "a SLOT row's attribute (the getter pool, method_getters.cc)"),
    (_HB + "method_getters.cc", "method_getters::call_trampoline"): (
        ("g_calls[N]",), "a GLOBAL_CALL row's target (the call pool, method_getters.cc)"),
    (_HB + "objects_native.cc", "objects::forget_deleted_all"): (
        ("c.fn",), "the deleted-object callout table's function names (Python callouts)"),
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


# The kernel session's and drivers' by-name callouts (T20 slice 20-I1a fix
# round 1, review X I-1): each reads native_combat by name through
# pyhelp::global / kernel_session::call_global, a module-globals reader
# (cpp_lookups.GLOBALS_READERS) the scanner derives as a helper, reached
# through `using` declarations. A file move or a lost derivation that drops
# them fails here, not silently.
_KERNEL_SITE_FLOORS = {
    # (T20 slice 20-I2a: the launch cache is C, launch_cache.h -- K2's
    # `_pulse_stale` read and refresh_stale_pulse_params call, the K1
    # entry's `_pulse_stale` / `_pulse_modules` reads and its
    # _refresh_stale_launches call left these three files.)
    # (T20 slice 20-I3a: K2's step-6 resolve_stale_part_slots by name left
    # here, kernel_session.h's K1 entry one and render_feeds.cc's and
    # step_drivers.cc's below: each driver calls the C sweep directly.)
    # (T20 slice 20-F2: the K2 and K0 drivers' native_combat.drain by name
    # left: they call THE DRAIN's C, combat_drain.h.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C; and the compute rows'
    # _prof / _compute_record / _SITE_HOME / TIMER_TRACTORS and the
    # no-fire's _k1_no_fire: kernel_session.h, C.)
    "native/src/host/kernel_drivers.cc": (35, 0),
    # (T20 slice 20-I3a: the K1 entry's part check is C, part_slots.h --
    # its `_part_swept` / `_part_gen` / `_part_pending` reads left.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/kernel_session.cc": (22, 3),
    # (kernel_session.h: T20 slice 20-F2 took its last by-name site, the K1
    # entry's native_combat.drain -- it calls THE DRAIN's C -- so its floor
    # (1, 1) is gone with it.)
    # The render feeds (T20 slice 20-I1b): native_combat._log_once and
    # resolve_stale_part_slots by name, and the three feeds' callouts.
    # (T20 slice 20-I2b: the `_k3_proj` read left with the Python K3
    # driver, and the beam context's head -- its map's `version` read and
    # the cheat callout -- is kernel_drivers.cc's context_head, shared
    # with K2 and K3.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/render_feeds.cc": (27, 0),
    # The launch cache (T20 slice 20-I2a): native_combat._enabled by name,
    # the SDK resolves and weapon_subsystems._projectile_modules,
    # properties.WeaponSystemProperty, App's property manager and its
    # stores, a module's GetLaunchSpeed. (T20 slice 20-G5a: the pulse
    # cannon test's native_combat._weapon_kind by name left: it is THE
    # CLASS FACTS' C weapon kind, class_facts.h.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/launch_cache.cc": (14, 0),
    # The step drivers (T20 slice 20-I2b): the step scan's
    # resolve_stale_part_slots and _log_once, K3's drain and K3's and K4's
    # _log_once by name; K3's module reads (projectiles, its `_active`,
    # TrackedInstances, host_io._h, frames.view_offset,
    # step_memo.forget_tables), K4's (damage_eligibility, its three
    # constants, set_current), the player's GetContainingSet (c_call0) and
    # the scan's attribute reads.
    # (T20 slice 20-F2: K3's native_combat.drain by name left.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/step_drivers.cc": (16, 0),
    # THE PART STATE (T20 slice 20-I3a): native_combat._enabled by name
    # (the bump's push); the pose table's part_pose.IDENTITY, `_parts_
    # detached` and the poses' dict methods; native_combat._log_once,
    # hull_bounds.sync_native_pieces and physical_parents.property_of by
    # name (I3-1); ShipClass / TGPoint3; GetSubsystems / GetPosition through
    # c_call0 (and the double's hasattr probe); a TGPoint3's x / y / z.
    # (T20 slice 20-I3b, commit C6: push_art_detached's ship.__dict__ read
    # and its .get on a dict that is no exact dict.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/part_slots.cc": (21, 0),
    # THE SET FRAMES AND THE PROFILE TABLE (T20 slice 20-I3b): frames.
    # frame_of, resolve.map_of, native_combat._log_once / available by
    # name (callout.h); the frame's, map's, bodies' and
    # Profile's attributes (set_frames::attr), as often as the Python read
    # them; an exception type's __name__. (Fix: `from engine.systems import
    # frames / resolve` as the package's attribute, from_import.) (T20 slice
    # 20-F2: the replace's native_combat.unregister_handle by name left: it
    # records the free through THE DRAIN's C defer, combat_drain.h.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/set_frames.cc": (32, 0),
    # THE GLOBALS TABLE (T20 slice 20-I3b, commit C5): each module bound
    # where the Python imported it, the rows' attributes (kRows data,
    # UNRESOLVED_ALLOW), native_combat._enabled, the current game's
    # _current_game / _player / __dict__, a dial's get. (Commit C6:
    # push_player's native_combat._enabled. Fix: each import as the
    # package's attribute, from_import.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/mirror_globals.cc": (18, 0),
    # THE DRAIN (T20 slice 20-F2, combat_drain.h): native_combat._log_once
    # (the bound's line, the boundary's skipped drain), available and
    # _queued_push_raised by name, and engine.appc.transform_store.get_store
    # (pending_frees' store), through callout.h.
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.)
    "native/src/host/combat_drain.cc": (3, 0),
    # THE CLASS FACTS (T20 slice 20-G5a, class_facts.h): the classes the
    # deleted `_flags` and per-class functions read -- MetaNebula,
    # DamageableObject, ShipClass, WeaponSystem and RepairSubsystem through
    # callout.h; engine.appc's weapon_subsystems / subsystems as the
    # package's attribute (from_import) and the stock tables' classes off
    # them (attr).
    "native/src/host/class_facts.cc": (25, 0),
    # THE COLLISION WALK'S STOPS (collision_stops.h): the presentation and
    # step-memo reads, the developer flag's module, the damage entry's
    # module reads (native_combat._require_live / _dmg_no_row, the current
    # game, combat, effect_queue, the cheats) and the three SDK event
    # callouts. (T20 slice 20-J: the ASK stop's native_collisions._ask by
    # name left with the ASK path; a refused pair never stops here.)
    # (T20 slice 20-Z: native_combat._enabled / available / _log_once /
    # _queued_push_raised by name left: THE LIVE FLAG, row_register.h, and
    # THE ONCE TABLE, dev_log.h, are read in C.) (T20 slice 20-Z2 A3:
    # native_collisions._counts by name left: THE WALK COUNTS are C.)
    "native/src/host/collision_stops.cc": (36, 0),
    # (THE SDK COLLISION DOORS, collision_doors.cc, lost their entry at (0, 0)
    # in T20 slice 20-Z2 B2: the keyless refusal is C, no longer
    # engine.appc.collision_state._refuse by name.)
}


def test_the_kernel_globals_readers_are_derived_helpers(tree_scan):
    for key in (("native/src/host/pyhelp.h", "pyhelp::global"),
                ("native/src/host/kernel_session.cc", "kernel_session::call_global")):
        assert key in tree_scan.helpers, key
        assert tree_scan.helpers[key] == H(name=1, module="?"), tree_scan.helpers[key]


def test_the_kernel_sessions_and_drivers_sites_are_judged(tree_scan):
    """Floors (all sites; the call_global / global ones) per file, each
    caller site's name resolved (a helper's own lookup of its parameter is
    the helper's)."""
    for path, (all_floor, globals_floor) in _KERNEL_SITE_FLOORS.items():
        sites = [s for s in tree_scan.sites if s.path == path]
        via_globals = [s for s in sites if s.via in ("call_global", "global")]
        assert len(sites) >= all_floor, (path, len(sites))
        assert len(via_globals) >= globals_floor, (path, len(via_globals))
        assert all(s.name is not None for s in via_globals if not s.param), [
            (s.line, s.function) for s in via_globals
            if s.name is None and not s.param]


# A namespace-qualified call of a helper a `using` declaration re-exports
# (T20 slice 20-I1b fix round 1, review X I-1): `ks::global` is
# kernel_session.h's `using pyhelp::global;`. Planted in memory into
# render_feeds.cc (no file is touched), each must be judged like the
# unqualified call: a literal naming a _dauntless_host export is R1, a
# non-literal name is UNRESOLVED.
_RF = "native/src/host/render_feeds.cc"
_RF_ANCHOR = '    kd::resolve_stale_parts(kd::ResolveSite::BeamFeed, ships.p);\n'
_REEXPORT_PLANTS = [
    ('        Ref p1 = ks::global(h.nc_d, nm("combat_beam_feed"));\n',
     '"combat_beam_feed" (R1)'),
    ('        PyObject* p2 = nullptr;\n'
     '        ks::lookup_attr(h.nc_d, nm("combat_beam_feed"), &p2);\n',
     '"combat_beam_feed" (R1)'),
    ('        Ref p3 = kernel_session::global(h.nc_d, nm("combat_beam_feed"));\n',
     '"combat_beam_feed" (R1)'),
    ('        Ref nn = own(PyUnicode_FromString("x"));\n'
     '        Ref p4 = ks::global(h.nc_d, nn.p);\n',
     "UNRESOLVED name"),
]


def _guard_with(rel, text):
    """The tree's guard verdicts with `rel`'s text replaced (in memory)."""
    srcs = [cl.Source(rel, text) if s.rel == rel else s for s in cl.sources()]
    return _check(cl.scan(srcs), helpers=HELPERS, allow=ALLOW, transitional=TRANSITIONAL,
                  unresolved_allow=UNRESOLVED_ALLOW, honour_outside=HONOUR_OUTSIDE,
                  transitional_unflagged=TRANSITIONAL_UNFLAGGED, **_context())


@pytest.mark.parametrize("plant, verdict", _REEXPORT_PLANTS,
                         ids=["ks_global", "ks_lookup_attr", "kernel_session_global",
                              "ks_global_unresolved"])
def test_a_qualified_call_of_a_reexported_helper_is_judged(plant, verdict):
    src = next(s for s in cl.sources() if s.rel == _RF)
    # Scope offsets index `bt` and the re-export map reads `st`: one length.
    assert len(src.bt) == len(src.st)
    assert src.raw.count(_RF_ANCHOR) == 1, "the plant's anchor moved"
    bad = _guard_with(_RF, src.raw.replace(_RF_ANCHOR, _RF_ANCHOR + plant))
    mine = [b for b in bad if b.startswith(_RF) and verdict in b]
    assert len(mine) == 1 and len(bad) == 1, bad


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
