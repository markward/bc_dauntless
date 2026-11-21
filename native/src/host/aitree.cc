// native/src/host/aitree.cc -- see aitree.h.
//
// THE REFERENCE was the Python oracle, tests/helpers/ai_walker_oracle.py
// (the former engine/appc/ai_driver.py `_tick_all_ai_python`,
// `_tick_ai_python` and the rest, verbatim at commit 1a9aa97af, kept equal
// to this walk until native App layer Stage 7c retired it; the walk is held
// to the vectors it recorded since, tests/fixtures/ai_walk_vectors/) and
// `_note_due`'s former Python body;
// each step below names the statement it stands for. The arithmetic is Python's, in its operand order,
// with no multiply-add contracted (the pragma here; -ffp-contract=off from
// CMake for other compilers).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "aitree.h"
#include "combat_write_apply.h"  // THE ROW OBJECT TABLE (rowobj)
#include "gil_guard.h"  // THE DEBUG GIL GUARD (Stage 11+12 Task A1)
#include "getters_internal.h"  // the owned-read type verdicts (owned_fast)
#include "host_bindings.h"  // owned::try_ref_store (the `_current_child` store)
#include "native_roster.h"

#include "instance_dict.h"
#include "condition_edges.h"  // the edges' row-proven reads (Stage 9+10 B1)
#include "focus_edges.h"      // the focus edges' captures (Stage 9+10 B2)
#include "evalfunc_verdict.h"  // the EvalFunc memo verdict (Stage 9+10 B3)
#include "ai_mutators.h"       // the BuilderAI activation (Stage 9+10 B5)
#include "game_rng.h"          // RandomAI's pick (C runtime phase 2 Task 4)
#include "walk_support.h"  // while_handling

#include "dauntless/combat/ai_walk.h"
#include "dauntless/combat/defensive_cloak.h"
#include "dauntless/combat/mirror.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <span>
#include <stdexcept>
#include <memory>
#include <new>
#include <unordered_map>
#include <utility>
#include <vector>

namespace dauntless::host::aitree {
namespace {

// An owned reference (steals on construction). Each release of a held
// reference is a DAUNTLESS_REQUIRE_GIL chokepoint (gil_guard.h; Stage
// 11+12 Task A1): a raw Py_DECREF pybind's Debug assert cannot see.
class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p_(o.p_) { o.p_ = nullptr; }
    Ref& operator=(Ref&& o) noexcept {
        PyObject* old = p_;
        p_ = o.p_;
        o.p_ = nullptr;
        if (old != nullptr) {
            DAUNTLESS_REQUIRE_GIL("aitree Ref (assign)");
            Py_DECREF(old);
        }
        return *this;
    }
    ~Ref() {
        if (p_ == nullptr) return;
        DAUNTLESS_REQUIRE_GIL("aitree Ref (release)");
        Py_DECREF(p_);
    }
    PyObject* get() const { return p_; }
    // Hands the reference to the caller.
    PyObject* steal() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_ = nullptr;
};

// THE PYTHON CALL COUNT (native App layer Stage 5c Task 9, plan PF10; our
// design, a test count: no answer depends on it). Every call this file makes
// into a Python callable -- each PyObject_Call* / PyObject_Vectorcall* site,
// inside a bridge op or not: manager_sync's Python fallback, the roster's
// prologue, the ops' bodies -- is wrapped in py_call(), which counts it.
// The roster's lookup of a ship that left every set (host_bindings.cc
// `registered`) reads THE ROW OBJECT TABLE in C and calls no Python (Stage
// 7e Task 3; until then `_registry.get`, counted here). A tick that enters
// no Python therefore reads 0 here
// (aitree_bridge_counts()["python_calls"]; process lifetime). The exit pin's
// source guard (tests/unit/test_ai_walk_nothing_due_no_python.py) fails on
// a call site here that is not wrapped. Not counted: the PyImport_* calls
// (one-shot caches filled on first use, and count_no_row's log-once import).
unsigned long long g_python_calls = 0;

// `result` of a call into Python, counted (THE PYTHON CALL COUNT).
inline PyObject* py_call(PyObject* result) {
    ++g_python_calls;
    return result;
}

// Interned names and constants, created on first use (the GIL held), never
// released. Names and constants only: every CALLEE is looked up per call.
struct Names {
    PyObject* dict;                 // "__dict__"
    PyObject* get;                  // "get"
    PyObject* get_ai;               // "GetAI"
    PyObject* clear_ai;             // "ClearAI"
    PyObject* max_sleep;            // "AI_MAX_SLEEP_TICKS"
    PyObject* tick_seconds;         // "_TICK_SECONDS"
    PyObject* fire_ai_done;         // "fire_ai_done"
    PyObject* ai_breakdown;         // "_AI_BREAKDOWN"
    PyObject* ai_ticks;             // "_AI_TICKS"
    PyObject* builtins;             // "__builtins__"
    // S2, the condition evaluation.
    PyObject* evaluation_function;  // "_evaluation_function"
    PyObject* evaluation_function_keep;  // "_evaluation_function_keep"
    PyObject* conditions;           // "_conditions"
    PyObject* status;               // "_status"
    PyObject* contained_ai;         // "_contained_ai"
    PyObject* get_status;           // "GetStatus"
    PyObject* us_active;            // "US_ACTIVE"
    PyObject* us_dormant;           // "US_DORMANT"
    PyObject* memo_key_types;       // "_MEMO_KEY_TYPES"
    PyObject* evalfn_cache;         // "_evalfn_cache"
    PyObject* evalfn_cache_keep;    // "_evalfn_cache_keep"
    // S4, the walk.
    PyObject* get_ship;              // "GetShip"
    PyObject* dispatch_by_type;      // "_DISPATCH_BY_TYPE"
    PyObject* unresolved;            // "_UNRESOLVED"
    PyObject* resolve_dispatch;      // "_resolve_dispatch"
    PyObject* timed_dispatch;        // "_timed_dispatch"
    PyObject* remove;                // "remove"
    PyObject* has_focus;             // "_has_focus"
    PyObject* next_update_time;      // "_next_update_time"
    PyObject* get_script_instance;   // "GetScriptInstance"
    PyObject* update;                // "Update"
    PyObject* get_next_update_time;  // "GetNextUpdateTime"
    PyObject* report_script_error;   // "_report_script_error"
    PyObject* got_focus_called;      // "_got_focus_called"
    PyObject* script_instance;       // "_script_instance"
    PyObject* preprocessing_instance; // "_preprocessing_instance"
    PyObject* preprocessing_instance_keep; // "_preprocessing_instance_keep"
    PyObject* script_instance_keep;  // "_script_instance_keep"
    PyObject* ais;                   // "_ais"
    PyObject* ais_unnamed;           // "_ais_unnamed"
    PyObject* conditional_cls;       // "ConditionalAI"
    PyObject* preprocessing_cls;     // "PreprocessingAI"
    PyObject* current_index;         // "_current_index"
    PyObject* loops_remaining;       // "_loops_remaining"
    PyObject* current_child;         // "_current_child"
    PyObject* untried;               // "_untried"
    PyObject* preprocessing_method;  // "_preprocessing_method"
    PyObject* preprocessing_method_keep; // "_preprocessing_method_keep"
    PyObject* damage_event;          // "DamageEvent"
    PyObject* pcodeai;               // "pCodeAI"
    PyObject* ensure_select;         // "_ensure_select_target_initialized"
    PyObject* arity_cache;           // "_preprocess_arity_cache"
    PyObject* arity_cache_keep;      // "_preprocess_arity_cache_keep"
    PyObject* inspect;               // "inspect"
    PyObject* signature;             // "signature"
    PyObject* parameters;            // "parameters"
    PyObject* values;                // "values"
    PyObject* kind;                  // "kind"
    PyObject* parameter;             // "Parameter"
    PyObject* positional_only;       // "POSITIONAL_ONLY"
    PyObject* positional_or_keyword; // "POSITIONAL_OR_KEYWORD"
    PyObject* last_preprocess_status; // "_last_preprocess_status"
    PyObject* sync_fire;             // "_sync_fire_script_target_subsystem"
    PyObject* codeaiset_done;        // "_dauntless_codeaiset_done"
    PyObject* lweapons;              // "lWeapons"
    PyObject* id_targeted_sub;       // "idTargetedSubsystem"
    PyObject* ps_normal;             // "PS_NORMAL"
    PyObject* ps_skip_active;        // "PS_SKIP_ACTIVE"
    PyObject* ps_skip_dormant;       // "PS_SKIP_DORMANT"
    PyObject* tick_preprocessing;    // "_tick_preprocessing"
    PyObject* tick_plain;            // "_tick_plain"
    PyObject* tick_priority_list;    // "_tick_priority_list"
    PyObject* tick_sequence;         // "_tick_sequence"
    PyObject* tick_random;           // "_tick_random"
    PyObject* tick_conditional;      // "_tick_conditional"
    PyObject* tick_builder;          // "_tick_builder"
    // S3, the root-end reconciliation.
    PyObject* focused_keep;          // "_focused_preprocessors_keep"
    PyObject* active_keep;           // "_active_nodes_keep"
    PyObject* lost_focus;            // "LostFocus"
    PyObject* got_focus;             // "GotFocus"
    PyObject* set_active;            // "SetActive"
    PyObject* set_inactive;          // "SetInactive"
    PyObject* is_active_in_tree;     // "_is_active_in_tree"
    PyObject* on_activated;          // "_on_activated"
    PyObject* on_deactivated;        // "_on_deactivated"
    // Stage 5a Task 5, the preprocessor kinds.
    PyObject* walk_kind;             // "_dauntless_walk_kind"
    PyObject* manage_power;          // "manage_power"
    PyObject* avoid_base;            // "_dauntless_avoid_base"
    PyObject* avoid_next;            // "_dauntless_avoid_next"
    PyObject* phase_applied;         // "_avoid_phase_applied"
    PyObject* phase_fallback;        // "_PHASE_FALLBACK"
    PyObject* get_obj_id;            // "GetObjID"
    PyObject* enabled;               // "_enabled"
    PyObject* scope;                 // "scope"
    PyObject* ai_avoid;              // "ai.avoid"
    PyObject* enter;                 // "__enter__"
    PyObject* exit;                  // "__exit__"
    PyObject* app;                   // "App"
    PyObject* ps_done;               // "PS_DONE"
    PyObject* nslot;                 // "_nslot"
    PyObject* whole_slice;          // slice(None, None) (`x[:]`)
    PyObject* inf;                  // float("inf")
    PyObject* zero;                 // 0
    PyObject* one;                  // 1
    PyObject* two;                  // 2
    PyObject* fzero;                // 0.0
    PyObject* fone;                 // 1.0
    PyObject* fthree;               // 3.0 (ManagePower's cadence)
};

Names* g_names = nullptr;

const Names* names() {
    if (g_names != nullptr) return g_names;
    auto* n = new Names();
    struct S {
        PyObject** slot;
        const char* text;
    };
    const S strs[] = {
        {&n->dict, "__dict__"},
        {&n->get, "get"},
        {&n->get_ai, "GetAI"},
        {&n->clear_ai, "ClearAI"},
        {&n->max_sleep, "AI_MAX_SLEEP_TICKS"},
        {&n->tick_seconds, "_TICK_SECONDS"},
        {&n->fire_ai_done, "fire_ai_done"},
        {&n->ai_breakdown, "_AI_BREAKDOWN"},
        {&n->ai_ticks, "_AI_TICKS"},
        {&n->builtins, "__builtins__"},
        {&n->evaluation_function, "_evaluation_function"},
        {&n->evaluation_function_keep, "_evaluation_function_keep"},
        {&n->conditions, "_conditions"},
        {&n->status, "_status"},
        {&n->contained_ai, "_contained_ai"},
        {&n->get_status, "GetStatus"},
        {&n->us_active, "US_ACTIVE"},
        {&n->us_dormant, "US_DORMANT"},
        {&n->memo_key_types, "_MEMO_KEY_TYPES"},
        {&n->evalfn_cache, "_evalfn_cache"},
        {&n->evalfn_cache_keep, "_evalfn_cache_keep"},
        {&n->get_ship, "GetShip"},
        {&n->dispatch_by_type, "_DISPATCH_BY_TYPE"},
        {&n->unresolved, "_UNRESOLVED"},
        {&n->resolve_dispatch, "_resolve_dispatch"},
        {&n->timed_dispatch, "_timed_dispatch"},
        {&n->remove, "remove"},
        {&n->has_focus, "_has_focus"},
        {&n->next_update_time, "_next_update_time"},
        {&n->get_script_instance, "GetScriptInstance"},
        {&n->update, "Update"},
        {&n->get_next_update_time, "GetNextUpdateTime"},
        {&n->report_script_error, "_report_script_error"},
        {&n->got_focus_called, "_got_focus_called"},
        {&n->script_instance, "_script_instance"},
        {&n->preprocessing_instance, "_preprocessing_instance"},
        {&n->preprocessing_instance_keep, "_preprocessing_instance_keep"},
        {&n->script_instance_keep, "_script_instance_keep"},
        {&n->ais, "_ais"},
        {&n->ais_unnamed, "_ais_unnamed"},
        {&n->conditional_cls, "ConditionalAI"},
        {&n->preprocessing_cls, "PreprocessingAI"},
        {&n->current_index, "_current_index"},
        {&n->loops_remaining, "_loops_remaining"},
        {&n->current_child, "_current_child"},
        {&n->untried, "_untried"},
        {&n->preprocessing_method, "_preprocessing_method"},
        {&n->preprocessing_method_keep, "_preprocessing_method_keep"},
        {&n->damage_event, "DamageEvent"},
        {&n->pcodeai, "pCodeAI"},
        {&n->ensure_select, "_ensure_select_target_initialized"},
        {&n->arity_cache, "_preprocess_arity_cache"},
        {&n->arity_cache_keep, "_preprocess_arity_cache_keep"},
        {&n->inspect, "inspect"},
        {&n->signature, "signature"},
        {&n->parameters, "parameters"},
        {&n->values, "values"},
        {&n->kind, "kind"},
        {&n->parameter, "Parameter"},
        {&n->positional_only, "POSITIONAL_ONLY"},
        {&n->positional_or_keyword, "POSITIONAL_OR_KEYWORD"},
        {&n->last_preprocess_status, "_last_preprocess_status"},
        {&n->sync_fire, "_sync_fire_script_target_subsystem"},
        {&n->codeaiset_done, "_dauntless_codeaiset_done"},
        {&n->lweapons, "lWeapons"},
        {&n->id_targeted_sub, "idTargetedSubsystem"},
        {&n->ps_normal, "PS_NORMAL"},
        {&n->ps_skip_active, "PS_SKIP_ACTIVE"},
        {&n->ps_skip_dormant, "PS_SKIP_DORMANT"},
        {&n->tick_preprocessing, "_tick_preprocessing"},
        {&n->tick_plain, "_tick_plain"},
        {&n->tick_priority_list, "_tick_priority_list"},
        {&n->tick_sequence, "_tick_sequence"},
        {&n->tick_random, "_tick_random"},
        {&n->tick_conditional, "_tick_conditional"},
        {&n->tick_builder, "_tick_builder"},
        {&n->focused_keep, "_focused_preprocessors_keep"},
        {&n->active_keep, "_active_nodes_keep"},
        {&n->lost_focus, "LostFocus"},
        {&n->got_focus, "GotFocus"},
        {&n->set_active, "SetActive"},
        {&n->set_inactive, "SetInactive"},
        {&n->is_active_in_tree, "_is_active_in_tree"},
        {&n->on_activated, "_on_activated"},
        {&n->on_deactivated, "_on_deactivated"},
        {&n->walk_kind, "_dauntless_walk_kind"},
        {&n->manage_power, "manage_power"},
        {&n->avoid_base, "_dauntless_avoid_base"},
        {&n->avoid_next, "_dauntless_avoid_next"},
        {&n->phase_applied, "_avoid_phase_applied"},
        {&n->phase_fallback, "_PHASE_FALLBACK"},
        {&n->get_obj_id, "GetObjID"},
        {&n->enabled, "_enabled"},
        {&n->scope, "scope"},
        {&n->ai_avoid, "ai.avoid"},
        {&n->enter, "__enter__"},
        {&n->exit, "__exit__"},
        {&n->app, "App"},
        {&n->ps_done, "PS_DONE"},
        {&n->nslot, "_nslot"},
    };
    for (const S& s : strs) {
        *s.slot = PyUnicode_InternFromString(s.text);
        if (*s.slot == nullptr) return nullptr;  // leaks a partial table: once
    }
    n->inf = PyFloat_FromDouble(Py_HUGE_VAL);
    n->zero = PyLong_FromLong(0);
    n->one = PyLong_FromLong(1);
    n->two = PyLong_FromLong(2);
    n->fzero = PyFloat_FromDouble(0.0);
    n->fone = PyFloat_FromDouble(1.0);
    n->fthree = PyFloat_FromDouble(3.0);
    n->whole_slice = PySlice_New(Py_None, Py_None, nullptr);
    if (!n->inf || !n->zero || !n->one || !n->two ||
        !n->fzero || !n->fone || !n->fthree || !n->whole_slice)
        return nullptr;
    g_names = n;
    return n;
}

// ai_driver's globals and the name table, for one native entry.
struct Ctx {
    PyObject* g;
    const Names* n;
};

// The walk (S4, below): the body of `tick_ai(node, game_time)`; `breakdown`
// the roster's read of `_AI_BREAKDOWN` (R15), or -1 to read it.
PyObject* tick_impl(const Ctx& c, PyObject* ai, PyObject* gt, int breakdown);

namespace aw = dauntless::combat::ai_walk;

// The walk's min-due slot (Python: `_walk_min_due[0]`) is the core's C
// double since Stage 5c Task 5 (plan P12; our design): `_note_due(when)`
// stores `float(when)`, so an int due time reads back as a float (the
// sleep stamp it feeds was a double already, Stage 3c Task 9).
unsigned long long g_roster_runs = 0;

// Truthiness of `a OP b`, as Python's COMPARE_OP then jump: two exact floats
// compare as doubles (float_richcompare's own arm); anything else is
// Python's operator. -1: an error is set.
int compare(PyObject* a, PyObject* b, int op) {
    if (PyFloat_CheckExact(a) && PyFloat_CheckExact(b)) {
        const double x = PyFloat_AS_DOUBLE(a);
        const double y = PyFloat_AS_DOUBLE(b);
        switch (op) {
            case Py_LT: return x < y;
            case Py_LE: return x <= y;
            case Py_EQ: return x == y;
            case Py_NE: return x != y;
            case Py_GT: return x > y;
            case Py_GE: return x >= y;
            default: break;
        }
    }
    Ref r(PyObject_RichCompare(a, b, op));
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

// getattr's lookup: 1 found (*r owned), 0 an AttributeError (cleared), -1
// any other error.
int lookup_attr(PyObject* o, PyObject* name, PyObject** r) {
#if PY_VERSION_HEX >= 0x030D0000
    return PyObject_GetOptionalAttr(o, name, r);
#else
    return _PyObject_LookupAttr(o, name, r);
#endif
}

// `getattr(o, name, default)`, owned.
PyObject* getattr_or(PyObject* o, PyObject* name, PyObject* dflt) {
    PyObject* r = nullptr;
    const int has = lookup_attr(o, name, &r);
    if (has < 0) return nullptr;
    return has ? r : Py_NewRef(dflt);
}

// LOAD_GLOBAL in a function of the module whose dict is `globals`: the
// globals, then its builtins, else NameError. Owned.
PyObject* load_global(PyObject* globals, PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(globals, name);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    const Names* n = names();
    if (n == nullptr) return nullptr;
    PyObject* b = PyDict_GetItemWithError(globals, n->builtins);
    if (b == nullptr && PyErr_Occurred()) return nullptr;
    if (b != nullptr && PyModule_Check(b)) b = PyModule_GetDict(b);
    if (b != nullptr) {
        v = PyObject_GetItem(b, name);
        if (v != nullptr) return v;
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return nullptr;
        PyErr_Clear();
    }
    PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
    return nullptr;
}

// ── The owned node scalars (native App layer Stage 5c Task 2) ─────────────
// `_status`, `_has_focus`, `_got_focus_called`, `_next_update_time`,
// `_is_active_in_tree`, PreprocessingAI's `_last_preprocess_status` and
// SequenceAI's `_current_index` / `_loops_remaining` are OWNED by the node's
// AiNode row (native_combat.OwnedScalar / PreprocessStatusField declared on
// the engine.appc.ai classes; spec §1 row 1, R2; our design). Every walk
// read and write of them goes by the node's handle: `__dict__["_nslot"]`,
// then the mirror's get_i / get_f / set_i / set_f (spec risk 6: one dict
// read per access until the walk core holds handles, Task 5).
//
// The row access is taken only where it is provably what the descriptor
// would do, with no Python run (the getters_owned owned-read precedent):
// the node's instance dict is built and holds only exact-str keys; its
// type resolves __getattribute__ to object's and the name to EXACTLY the descriptor its owner class
// declares (per type version); `_nslot` is an exact int within int64; and,
// for a write, this is the thread the descriptor calls main and the value
// is one the row holds as given (an exact float for the due time, True /
// False for a bool, an exact int within int64 for an int, an exact int 0-4
// for `_last_preprocess_status`, which PreprocessStatusField's R9 order
// also stores as given). Anything else -- a stale handle, a row-less
// node (a duck-typed test double; a node after forget_rows, or built
// before configure()), a value the row cannot hold exactly, a thread on
// which the descriptor would queue its push (on_descriptor_main_thread) -- is PyObject_GetAttr /
// PyObject_SetAttr, so the descriptor answers, validates, coerces (P17) or
// raises its own error. A subclass that shadows one of these names raises
// at construction (pre-flight PF2), so the type test only guards what that
// rule does not see (a __getattribute__ override). Counted
// (`aitree_owned_counts`).

// native_combat, imported once and held for good (borrowed by callers), or
// nullptr with the import's error (tried again next time). Test-only
// staleness (our design): a test that deletes engine.appc.native_combat from
// sys.modules and imports it again leaves this the OLD module, whose
// `_MAIN_IDENT` and `_enabled` the walk then reads; the engine never
// re-imports it.
PyObject* combat_module() {
    static PyObject* mod = nullptr;
    if (mod == nullptr) mod = PyImport_ImportModule("engine.appc.native_combat");
    return mod;
}

// The descriptor's own main-thread test (native_combat.OwnedField's write:
// `_get_ident() != _MAIN_IDENT` queues): `threading.get_ident` is
// `PyThread_get_thread_ident()`, compared with the module's `_MAIN_IDENT`
// read at each call, as the descriptor reads it (Stage 5c Task 2 review h4;
// our design: the same test, not an equivalent one). 1 on it, 0 off it, -1
// with an error. No Python runs once the module is imported.
int on_descriptor_main_thread() {
    static PyObject* name = nullptr;
    if (name == nullptr) {
        name = PyUnicode_InternFromString("_MAIN_IDENT");
        if (name == nullptr) return -1;
    }
    PyObject* mod = combat_module();
    if (mod == nullptr) return -1;
    PyObject* v = PyDict_GetItemWithError(PyModule_GetDict(mod), name);
    if (v == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "aitree: engine.appc.native_combat has no _MAIN_IDENT");
        return -1;
    }
    if (!PyLong_CheckExact(v)) return 0;    // the descriptor's != then queues
    const unsigned long ident = PyLong_AsUnsignedLong(v);
    if (ident == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
        PyErr_Clear();                      // out of range: never this thread
        return 0;
    }
    return PyThread_get_thread_ident() == ident ? 1 : 0;
}

// THE MAIN-THREAD WALK (Stage 9+10 A+B review M-1; our design): every
// walk entry (run_core: aitree_tick, aitree_run's kinds, the condition
// refresh and the main-thread halves of the forwarders; and the roster,
// aitree_tick_all) refuses a thread other than native_combat's
// `_MAIN_IDENT` (on_descriptor_main_thread, the descriptors' own test)
// with RuntimeError, before anything is walked, read or written. Since
// Track B the walk writes owned fields straight into the rows
// (`cond_active`, the focus latches, `ain_done_fired`, the verdicts), so
// off the main thread it would race an older queued push of the same
// field (the lost update B1 review M-3 closed for the forwarders). The
// Python-callable forwarders that branch off the main thread before
// reaching here (condition_set_active, `_dispatch_lost_focus`, the tree
// detach, the B5 mutators) keep their attribute bodies. Recorded for
// Stage 11: a worker walk needs this lifted with the direct writes made
// thread-aware. 0, or -1 with an error.
int require_main_walk() {
    const int main = on_descriptor_main_thread();
    if (main < 0) return -1;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "aitree: the AI tree walk runs on the main thread only "
                        "(native_combat._MAIN_IDENT)");
        return -1;
    }
    return 0;
}

// The walk's entries before configure() (Stage 7a spec §2.4; Task 5,
// review L3; our design): `native_combat._enabled` exactly True, else the
// native entries' shared RuntimeError naming configure() (the text of
// native_combat._require_live and host_bindings.cc require_configured),
// raised before anything is walked or written. It makes nothing live (P13
// retired): configure() runs in setup_sdk, before the first load. Read
// with no Python run once the module is imported. 0, or -1 with an error.
int require_configured() {
    static PyObject* name = nullptr;
    if (name == nullptr) {
        name = PyUnicode_InternFromString("_enabled");
        if (name == nullptr) return -1;
    }
    PyObject* mod = combat_module();
    if (mod == nullptr) return -1;
    PyObject* v = PyDict_GetItemWithError(PyModule_GetDict(mod), name);
    if (v == Py_True) return 0;
    if (v == nullptr && PyErr_Occurred()) return -1;
    PyErr_SetString(PyExc_RuntimeError,
                    "native combat: configure() has not run (it runs in setup_sdk, "
                    "before the first load); every native entry needs the mirror live");
    return -1;
}

enum OwnedType { kOwnedInt, kOwnedFloat, kOwnedBool, kOwnedStatus };

struct OwnedSlot {
    const char* owner;           // the engine.appc.ai class declaring it
    PyObject* Names::*name;
    dauntless::combat::Field fid;
    OwnedType type;
    PyObject* descr = nullptr;   // the owner's descriptor (strong), resolved once
    method_getters::detail::TypeVerdicts verdicts{};
};

OwnedSlot g_owned[] = {
    {"ArtificialIntelligence", &Names::status, dauntless::combat::Field::ain_status,
     kOwnedInt},
    {"ArtificialIntelligence", &Names::has_focus, dauntless::combat::Field::ain_has_focus,
     kOwnedBool},
    {"ArtificialIntelligence", &Names::got_focus_called,
     dauntless::combat::Field::ain_got_focus_called, kOwnedBool},
    {"ArtificialIntelligence", &Names::next_update_time,
     dauntless::combat::Field::ain_next_update_time, kOwnedFloat},
    {"ArtificialIntelligence", &Names::is_active_in_tree,
     dauntless::combat::Field::ain_is_active_in_tree, kOwnedBool},
    {"PreprocessingAI", &Names::last_preprocess_status,
     dauntless::combat::Field::ain_last_preprocess_status, kOwnedStatus},
    {"SequenceAI", &Names::current_index, dauntless::combat::Field::ain_current_index,
     kOwnedInt},
    {"SequenceAI", &Names::loops_remaining, dauntless::combat::Field::ain_loops_remaining,
     kOwnedInt},
};

// Row reads and writes, and the reads and writes left to the descriptor.
unsigned long long g_owned_counts[4] = {0, 0, 0, 0};

// The owned slot named `name` (an interned Names entry), or nullptr.
OwnedSlot* owned_slot(const Names* n, PyObject* name) {
    for (OwnedSlot& s : g_owned)
        if (n->*s.name == name) return &s;
    return nullptr;
}

// The owner class's descriptor for `s`, held for good. 0, or -1 with an
// error (tried again next time).
int resolve_owned(OwnedSlot& s, const Names* n) {
    if (s.descr != nullptr) return 0;
    Ref mod(PyImport_ImportModule("engine.appc.ai"));
    if (!mod) return -1;
    Ref cls(PyObject_GetAttrString(mod.get(), s.owner));
    if (!cls) return -1;
    if (!PyType_Check(cls.get())) {
        PyErr_Format(PyExc_SystemError, "aitree: engine.appc.ai.%s is not a type", s.owner);
        return -1;
    }
    PyObject* d = _PyType_Lookup(reinterpret_cast<PyTypeObject*>(cls.get()), n->*s.name);
    if (d == nullptr) {
        PyErr_Format(PyExc_SystemError, "aitree: engine.appc.ai.%s has no %U", s.owner,
                     n->*s.name);
        return -1;
    }
    if (s.descr == nullptr) s.descr = Py_NewRef(d);  // the imports may have run Python
    return 0;
}

// Does the row access apply to `node` (the conditions above, the main
// thread aside)? 1 with *h, 0 the descriptor decides, -1 with an error.
// Everything that can run Python (the imports) is done before the instance
// dict is borrowed.
int owned_fast(OwnedSlot& s, const Names* n, PyObject* node, long long* h) {
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as getters_owned's).
    (void)s;
    (void)n;
    (void)node;
    (void)h;
    return 0;
#else
    namespace mg = method_getters::detail;
    if (resolve_owned(s, n) < 0) return -1;
    // No off-main read-your-writes branch here (Stage 11+12 Task A2, spec
    // ruling 8): owned_get runs only inside the walk, which refuses any
    // thread but native_combat._MAIN_IDENT first (require_main_walk); the
    // off-main bodies that reach owned_set (dispatch_lost_focus_impl) and
    // memo_row (aitree_eval_conditional) take the descriptor there by their
    // own main-thread test, which follows this.
    PyObject* d = k1_built_dict(node);
    if (d == nullptr || !mg::str_keys_only(d)) return 0;
    PyObject* const name = n->*s.name;
    PyObject* const descr = s.descr;
    const bool ok = s.verdicts.get(Py_TYPE(node), [name, descr](PyTypeObject* t) {
        return _PyType_Lookup(t, mg::getattribute_name()) == mg::object_getattribute() &&
               _PyType_Lookup(t, name) == descr;
    });
    if (!ok) return 0;
    PyObject* v = PyDict_GetItemWithError(d, n->nslot);  // str keys: no Python runs
    if (v == nullptr) return PyErr_Occurred() ? -1 : 0;
    if (!PyLong_CheckExact(v)) return 0;
    int overflow = 0;
    *h = PyLong_AsLongLongAndOverflow(v, &overflow);
    if (overflow != 0) return 0;
    if (*h == -1 && PyErr_Occurred()) return -1;
    return 1;
#endif
}

// `node.<name>` for an owned node scalar: the row's value as the
// descriptor returns it (an int, a float, a bool), or PyObject_GetAttr.
// Any other name is PyObject_GetAttr. Owned.
PyObject* owned_get(PyObject* node, PyObject* name) {
    namespace cb = dauntless::combat;
    const Names* n = names();
    if (n == nullptr) return nullptr;
    OwnedSlot* s = owned_slot(n, name);
    if (s == nullptr) return PyObject_GetAttr(node, name);
    long long h = 0;
    const int fast = owned_fast(*s, n, node, &h);
    if (fast < 0) return nullptr;
    if (fast) {
        try {
            PyObject* r;
            if (s->type == kOwnedFloat) {
                r = PyFloat_FromDouble(cb::mirror().get_f(h, s->fid));
            } else {
                const std::int64_t v = cb::mirror().get_i(h, s->fid);
                r = s->type == kOwnedBool ? PyBool_FromLong(v != 0) : PyLong_FromLongLong(v);
            }
            ++g_owned_counts[0];
            return r;
        } catch (const std::exception&) {
            // A stale handle: the descriptor's own read decides.
        }
    }
    ++g_owned_counts[2];
    return PyObject_GetAttr(node, name);
}

// `node.<name> = value` for an owned node scalar: into the row when it
// holds `value` as given, else PyObject_SetAttr (the descriptor validates,
// coerces or raises). Any other name is PyObject_SetAttr. 0 / -1.
int owned_set(PyObject* node, PyObject* name, PyObject* value) {
    namespace cb = dauntless::combat;
    const Names* n = names();
    if (n == nullptr) return -1;
    OwnedSlot* s = owned_slot(n, name);
    if (s == nullptr) return PyObject_SetAttr(node, name, value);
    long long h = 0;
    const int fast = owned_fast(*s, n, node, &h);
    if (fast < 0) return -1;
    const int main = fast ? on_descriptor_main_thread() : 0;
    if (main < 0) return -1;
    if (main) {
        bool held = false;
        double f = 0.0;
        std::int64_t i = 0;
        if (s->type == kOwnedFloat) {
            held = PyFloat_CheckExact(value);
            if (held) f = PyFloat_AS_DOUBLE(value);
        } else if (s->type == kOwnedBool) {
            held = value == Py_True || value == Py_False;
            i = value == Py_True ? 1 : 0;
        } else if (PyLong_CheckExact(value)) {
            int overflow = 0;
            i = PyLong_AsLongLongAndOverflow(value, &overflow);
            if (i == -1 && PyErr_Occurred()) return -1;
            held = overflow == 0 && (s->type == kOwnedInt || (i >= 0 && i <= 4));
        }
        if (held) {
            try {
                if (s->type == kOwnedFloat) cb::mirror().set_f(h, s->fid, f);
                else cb::mirror().set_i(h, s->fid, i);
                ++g_owned_counts[1];
                return 0;
            } catch (const std::exception&) {
                // A stale handle: the descriptor raises its own error.
            }
        }
    }
    ++g_owned_counts[3];
    return PyObject_SetAttr(node, name, value);
}

// The RandomAI draw's `ai._current_child = child` (Stage 5c final review
// M1; Stage 7c Task 3, spec §7; our design). `_current_child` is an
// OwnedRef("AiNode", key="ain_current_child"): its main-thread store is
// OwnedRef._write's, made in C by the shared
// dauntless::host::owned::ref_store (the row, the name popped, the keep)
// when RandomAI's descriptor is the STOCK one. ref_store leaves part of
// that check to its caller (Task 2 review m3), so the WHOLE exact-type
// check is here: `type(d) is native_combat.OwnedRef` exactly, `_name`
// "_current_child", `_key` "ain_current_child", `_target` "AiNode", `_keep`
// "_current_child_keep", `_lazy` and `_part_key` False (as firesync's
// stock_descr), decided per RandomAI version tag. Anything else -- another
// descriptor, a -2 referent, an off-main write, a stale handle, a row-less
// node -- is PyObject_SetAttr, so the descriptor runs.
struct StockChild {
    PyObject* cls = nullptr;        // engine.appc.ai.RandomAI (strong)
    PyObject* owned_ref = nullptr;  // engine.appc.native_combat.OwnedRef (strong)
    unsigned int tag = 0;           // RandomAI's version tag at the verdict
    PyObject* descr = nullptr;      // the stock descriptor, or nullptr (strong)
};
StockChild g_stock_child;
// Draw stores made in C (ref_store) and left to the descriptor (setattr):
// test-only (aitree_list_counts).
unsigned long long g_child_stores[2] = {0, 0};

// `d.<attr>` from the descriptor's own instance dict (no descriptor or
// __getattr__ runs: the caller checked its exact type), borrowed; nullptr
// when absent (no error) or with an error.
PyObject* descr_attr(PyObject* d, const char* attr) {
    PyObject** dp = _PyObject_GetDictPtr(d);
    if (dp == nullptr || *dp == nullptr || !PyDict_CheckExact(*dp)) return nullptr;
    return PyDict_GetItemString(*dp, attr);  // str keys: no Python runs
}

bool descr_str_is(PyObject* d, const char* attr, const char* want) {
    PyObject* v = descr_attr(d, attr);
    return v != nullptr && PyUnicode_CheckExact(v) &&
           PyUnicode_CompareWithASCIIString(v, want) == 0;
}

// *out: RandomAI's stock `_current_child` descriptor (borrowed), or
// nullptr. 0, or -1 with an error (the imports; tried again next time).
int stock_child_descr(const Names* n, PyObject** out) {
    namespace mg = method_getters::detail;
    StockChild& s = g_stock_child;
    *out = nullptr;
    if (s.cls == nullptr || s.owned_ref == nullptr) {
        Ref ai_mod(PyImport_ImportModule("engine.appc.ai"));
        if (!ai_mod) return -1;
        Ref cls(PyObject_GetAttrString(ai_mod.get(), "RandomAI"));
        if (!cls) return -1;
        Ref nc(PyImport_ImportModule("engine.appc.native_combat"));
        if (!nc) return -1;
        Ref owned_ref(PyObject_GetAttrString(nc.get(), "OwnedRef"));
        if (!owned_ref) return -1;
        if (!PyType_Check(cls.get()) || !PyType_Check(owned_ref.get())) {
            PyErr_SetString(PyExc_SystemError,
                            "aitree: RandomAI / OwnedRef is not a type");
            return -1;
        }
        Py_XSETREF(s.cls, cls.steal());
        Py_XSETREF(s.owned_ref, owned_ref.steal());
        s.tag = 0;
    }
    PyTypeObject* t = reinterpret_cast<PyTypeObject*>(s.cls);
    const unsigned int tag = mg::valid_tag(t);
    if (tag == 0 || tag != s.tag) {
        Py_CLEAR(s.descr);
        s.tag = tag;
        PyObject* d = PyDict_GetItemWithError(t->tp_dict, n->current_child);
        if (d == nullptr && PyErr_Occurred()) return -1;
        if (d != nullptr && reinterpret_cast<PyObject*>(Py_TYPE(d)) == s.owned_ref &&
            descr_str_is(d, "_name", "_current_child") &&
            descr_str_is(d, "_key", "ain_current_child") &&
            descr_str_is(d, "_target", "AiNode") &&
            descr_str_is(d, "_keep", "_current_child_keep") &&
            descr_attr(d, "_lazy") == Py_False && descr_attr(d, "_part_key") == Py_False)
            s.descr = Py_NewRef(d);
        if (PyErr_Occurred()) return -1;
    }
    *out = s.descr;
    return 0;
}

int current_child_set(PyObject* ai, PyObject* value) {
    const Names* n = names();
    if (n == nullptr) return -1;
    PyObject* descr = nullptr;
    if (stock_child_descr(n, &descr) < 0) return -1;
    if (descr != nullptr) {
        Ref held(Py_NewRef(descr));  // the store may run a finaliser
        const int stored = dauntless::host::owned::try_ref_store(
            ai, descr, dauntless::combat::Field::ain_current_child,
            dauntless::combat::Kind::AiNode, value);
        if (stored < 0) return -1;
        if (stored > 0) {
            ++g_child_stores[0];
            return 0;
        }
    }
    ++g_child_stores[1];
    return PyObject_SetAttr(ai, n->current_child, value);
}

// The native memos (Stage 5c Task 4, spec R8, R14; our design). The
// EvalFunc memo and the arity cache are OWNED by the node's row: the
// attributes `_evalfn_cache` / `_preprocess_arity_cache` are views
// (native_combat.EvalMemoField / ArityCacheField). The walk TESTS them in
// C from the row (a hit runs no Python and builds no tuple) and WRITES
// them into the row in C (write_memo, the arity miss) by the descriptors'
// rule, which is therefore kept TWICE: native_combat._OwnedMemo's
// subclasses and here. test_ai_node_memos.py's
// test_both_walkers_keep_the_same_entries (the oracle writes through the
// descriptors) keeps them in step; anything the row arm does not admit
// goes through the attribute. The same row
// check gates the SelectTarget latch. `memo_row` answers whether the row
// arm applies to `node`: owned_fast's conditions for the attribute (a live
// mirror, a plain instance dict, object's __getattribute__, the type's
// attribute IS the descriptor), the descriptor's main thread, and a live
// AiNode row. 1 with *h, 0 the attribute decides, -1 with an error.
OwnedSlot g_memo_slots[] = {
    {"ConditionalAI", &Names::evalfn_cache, dauntless::combat::Field::ain_memo_set,
     kOwnedInt},
    {"PreprocessingAI", &Names::arity_cache, dauntless::combat::Field::ain_arity_set,
     kOwnedInt},
};
enum MemoSlot { kEvalMemo = 0, kArityCache = 1 };

int memo_row(MemoSlot which, const Names* n, PyObject* node, long long* h) {
    const int fast = owned_fast(g_memo_slots[which], n, node, h);
    if (fast <= 0) return fast;
    const int main = on_descriptor_main_thread();
    if (main <= 0) return main;
    return dauntless::combat::mirror().ai_node(*h) != nullptr ? 1 : 0;
}

// The row's AiNode fields for a handle memo_row admitted (nullptr: the row
// went stale since, e.g. a forget_rows inside Python the walk just ran).
const dauntless::combat::AiNodeRow* memo_node(long long h) {
    return dauntless::combat::mirror().ai_node(h);
}

// An object's address as the row records `id()`.
std::int64_t addr_of(PyObject* o) {
    return static_cast<std::int64_t>(reinterpret_cast<std::intptr_t>(o));
}

// An exact int within int64: true with *v.
bool exact_int64(PyObject* o, long long* v) {
    if (!PyLong_CheckExact(o)) return false;
    int overflow = 0;
    *v = PyLong_AsLongLongAndOverflow(o, &overflow);
    return overflow == 0;
}

// The keep slot `key` of a node memo_row admitted: `held` stored, or
// (nullptr) deleted, in the instance dict, as _OwnedMemo._write does it
// last. Replacing or deleting the old entry releases its object here, where
// the descriptor's dict write releases it. 0 / -1.
int set_keep(PyObject* node, PyObject* key, PyObject* held) {
    PyObject* d = k1_built_dict(node);
    if (d == nullptr) {
        PyErr_SetString(PyExc_SystemError, "aitree: a memo node lost its instance dict");
        return -1;
    }
    if (held != nullptr) return PyDict_SetItem(d, key, held);
    if (PyDict_DelItem(d, key) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return -1;
        PyErr_Clear();
    }
    return 0;
}

// Is the node's `_preprocessing_method` still the very object `method`?
// The field is an OwnedKeptMethod (Stage 7c Task 3, spec §4.4): the row's
// ain_pre_method_set says whether it is set, and the object itself is
// `_preprocessing_method_keep` (its identity, which the visit's local and
// ain_pre_method_id stand for). 1 / 0, -1 with an error. Only for a node
// memo_row admitted (row `h`; a plain str-keyed dict: no Python runs).
int method_is_current(const Names* n, PyObject* ai, long long h, PyObject* method) {
    const dauntless::combat::AiNodeRow* r = dauntless::combat::mirror().ai_node(h);
    if (r == nullptr || r->ain_pre_method_set == 0) return 0;
    PyObject* d = k1_built_dict(ai);
    if (d == nullptr) return 0;
    PyObject* m = PyDict_GetItemWithError(d, n->preprocessing_method_keep);
    if (m == nullptr) return PyErr_Occurred() ? -1 : 0;
    return m == method ? 1 : 0;
}

// `ai._evalfn_cache = (eval_fn, key, status)` (Stage 5c Task 4): straight
// into the row, by EvalMemoField._write's rule, when memo_row admits the
// node (an entry only for a key of exact ints within int64 and such a
// status; anything else clears the entry, plan P14); else through the
// attribute. `keyv` is the key when `key` is nullptr (the row arm copied
// it out of the args), else `key` is the key tuple. No Python runs on the
// row path but the old keep's release. 0 / -1.
int write_memo(const Names* n, PyObject* ai, PyObject* eval_fn,
               const std::vector<std::int64_t>& keyv, PyObject* key, PyObject* status) {
    namespace cb = dauntless::combat;
    long long h = 0;
    const int row = memo_row(kEvalMemo, n, ai, &h);
    if (row < 0) return -1;
    if (row) {
        std::vector<std::int64_t> ints;
        long long st = 0;
        bool held = exact_int64(status, &st);
        if (key == nullptr) {
            ints = keyv;
        } else {
            const Py_ssize_t len = PyTuple_GET_SIZE(key);
            ints.reserve(static_cast<size_t>(len));
            for (Py_ssize_t i = 0; i < len && held; ++i) {
                long long v = 0;
                held = exact_int64(PyTuple_GET_ITEM(key, i), &v);
                ints.push_back(v);
            }
        }
        try {
            if (held) {
                cb::mirror().set_i(h, cb::Field::ain_memo_fn_addr, addr_of(eval_fn));
                cb::mirror().set_ids(h, cb::Field::ain_memo_key, ints);
                cb::mirror().set_i(h, cb::Field::ain_memo_status, st);
            }
            cb::mirror().set_i(h, cb::Field::ain_memo_set, held ? 1 : 0);
        } catch (const std::exception& e) {
            PyErr_Format(PyExc_ValueError, "aitree: the memo's row: %s", e.what());
            return -1;
        }
        return set_keep(ai, n->evalfn_cache_keep, held ? eval_fn : nullptr);
    }
    Ref t;
    if (key == nullptr) {
        t = Ref(PyTuple_New(static_cast<Py_ssize_t>(keyv.size())));
        if (!t) return -1;
        for (size_t i = 0; i < keyv.size(); ++i) {
            PyObject* v = PyLong_FromLongLong(keyv[i]);
            if (v == nullptr) return -1;
            PyTuple_SET_ITEM(t.get(), static_cast<Py_ssize_t>(i), v);
        }
        key = t.get();
    }
    Ref entry(PyTuple_Pack(3, eval_fn, key, status));
    if (!entry) return -1;
    return PyObject_SetAttr(ai, n->evalfn_cache, entry.get());
}

// `game_time + max_sleep * _TICK_SECONDS`, `_TICK_SECONDS` read from the
// module now. Plain float / int / float is the double arithmetic float_mul
// and float_add do (the int converted by PyLong_AsDouble, as theirs is);
// anything else is Python's operators. Owned.
PyObject* cap_of(PyObject* game_time, PyObject* max_sleep, PyObject* globals) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    Ref ts(load_global(globals, n->tick_seconds));
    if (!ts) return nullptr;
    if (PyFloat_CheckExact(game_time) && PyLong_CheckExact(max_sleep) &&
        PyFloat_CheckExact(ts.get())) {
        const double ms = PyLong_AsDouble(max_sleep);
        if (ms == -1.0 && PyErr_Occurred()) return nullptr;
        const double prod = ms * PyFloat_AS_DOUBLE(ts.get());
        const double cap = PyFloat_AS_DOUBLE(game_time) + prod;
        return PyFloat_FromDouble(cap);
    }
    Ref prod(PyNumber_Multiply(max_sleep, ts.get()));
    if (!prod) return nullptr;
    return PyNumber_Add(game_time, prod.get());
}

// Ships the roster refused because they had no live Object row: their tree
// is not walked (native App layer Stage 3e Task 6, spec §4; our design --
// before, they were walked every tick with no stamp kept). Only a test's
// forget_rows or a test fake makes one. `g_no_row_logged`: the one log
// line since the count was last reset (native_combat._log_once's).
unsigned long long g_no_row = 0;
bool g_no_row_logged = false;

// Count `n` refused row-less ships (g_no_row) and log once, naming the
// type `what`. -1 with a Python error set when the log call raised, else 0.
int count_no_row(unsigned long long n, const char* what) {
    if (n == 0) return 0;
    g_no_row += n;
    if (g_no_row_logged) return 0;
    g_no_row_logged = true;
    Ref mod(PyImport_ImportModule("engine.appc.native_combat"));
    if (!mod) return -1;
    Ref fn(PyObject_GetAttrString(mod.get(), "_log_once"));
    if (!fn) return -1;
    Ref key(Py_BuildValue("(s)", "ai-roster-no-row"));
    if (!key) return -1;
    Ref msg(PyUnicode_FromFormat(
        "native AI roster: refused a %s with no mirror row (roster_"
        "refusals no_row): its AI tree is not walked",
        what));
    if (!msg) return -1;
    Ref r(py_call(PyObject_CallFunctionObjArgs(fn.get(), key.get(), msg.get(), nullptr)));
    return r ? 0 : -1;
}

// Stage 4d Task 3 (spec 2026-11-16-native-app-stage4d-main §2.3; our
// design): a ship the defensive-cloak controller hides is its row's
// def_hiding (combat defensive_cloak.h), read by the roster's handle with no
// Python call. A ship with no live row is not hiding (it is then refused,
// counted).
bool is_defensive(std::int64_t handle) {
    return dauntless::combat::defensive_cloak::hiding(
        dauntless::combat::mirror(), handle);
}

// The Python roster's frame locals that hold objects, in its co_varnames
// order (game_time, the parameter, is borrowed; `due` and `status` are C
// values since Stage 5c Task 8, P12; still_installed is a bool and never
// held), less the two imported names (iter_non_rock_ships, defensive_cloak)
// the native roster no longer uses. Each keeps its object until the
// statement that rebinds that name, as a Python local does: rebinding is a
// move-assign, which stores the new object and THEN releases the old one
// (STORE_FAST's order), so a finaliser (SDK conditions tear down in
// __del__) runs at the same point. At a normal return they are released in
// index order, as _PyFrame_Clear does. Since Stage 5c Task 8 (spec R11)
// `ship` and `ai` are HELD SLOTS: filled only when that ship's walk enters
// the bridge (THE ROSTER'S HELD SLOTS below), released where the oracle
// rebinds them.
struct Frame {
    Ref max_sleep, ship, ai, clear;

    void release() {
        max_sleep = Ref();
        ship = Ref();
        ai = Ref();
        clear = Ref();
    }
    ~Frame() { release(); }
};

// THE ROSTER'S HELD SLOTS (native App layer Stage 5c Task 8; spec R11, plan
// PF6; our design). The roster walks by handle: it takes no reference to a
// ship or its root while it reads their rows (the defensive, row, sleep
// and `ai_root` reads) and while that ship's walk makes no bridge op. The
// first bridge op of a ship's walk (its pin step, pin_held) fills the
// frame's `ship` slot (a ship that left every set is held from its yield
// instead: fix round 1) (the roster's object(): the set index's member, else
// the registry's) and its `ai` slot (THE ROW TABLE's object of the root),
// which then hold them as the oracle's locals did, until the oracle's
// rebinding: `ship` at the next ship yielded, `ai` at the next ship that
// reaches the GetAI statement. The roster's own ops (`get_ai`,
// `root_done`) fill them the same way. `g_slots` is the running roster's
// (a roster run inside another saves and restores it).
struct RosterSlots {
    native_roster::NonRockShips* roster = nullptr;
    Frame* f = nullptr;
    std::int64_t root = -1;   // the ship's root (AiNode), once at GetAI
    bool ship_due = false;    // the ship not yet in f->ship
    bool ai_due = false;      // the root not yet in f->ai
};
RosterSlots* g_slots = nullptr;
// Ship-slot fills since the process started (aitree_bridge_counts
// "held_ships"; tests): a walk that made no bridge op adds none.
unsigned long long g_held_ships = 0;

struct SlotsScope {
    RosterSlots* prev;
    explicit SlotsScope(RosterSlots* s) : prev(g_slots) { g_slots = s; }
    ~SlotsScope() { g_slots = prev; }
    SlotsScope(const SlotsScope&) = delete;
    SlotsScope& operator=(const SlotsScope&) = delete;
};

// Stage 3c Task 10 (our design): the native roster reads the set order the
// REGISTERED set manager pushes (engine/appc/sets.py), so a replaced
// App.g_kSetManager (a mission harness, a test) must be registered first,
// as every stage reading the native roster does through
// sets.current_manager_sync() (the motion, rock drift, tractor and publish
// rosters too: host_bindings.cc roster::Cursor::begin and roster::Lazy::begin
// call this through sets_manager_sync; the roster below syncs again at its
// first next(), which is the dict test alone once this call registered the
// manager). The identity test is made here with dict reads only (no Python
// call in the usual case): App.g_kSetManager against sets._current_manager. Anything this cannot read as plain module dicts
// (a stand-in App object, no g_kSetManager in its dict) calls the Python
// function, which decides. Not in the oracle: its roster reads the Python
// sets themselves. -1: an error is set.
int manager_sync() {
    static PyObject* s_app = PyUnicode_InternFromString("App");
    static PyObject* s_sets = PyUnicode_InternFromString("engine.appc.sets");
    static PyObject* s_mgr = PyUnicode_InternFromString("g_kSetManager");
    static PyObject* s_cur = PyUnicode_InternFromString("_current_manager");
    static PyObject* s_sync = PyUnicode_InternFromString("current_manager_sync");
    if (!s_app || !s_sets || !s_mgr || !s_cur || !s_sync) return -1;
    PyObject* modules = PyImport_GetModuleDict();  // borrowed
    PyObject* sets_mod = PyDict_GetItemWithError(modules, s_sets);
    if (sets_mod == nullptr) return PyErr_Occurred() ? -1 : 0;  // no manager yet
    PyObject* app = PyDict_GetItemWithError(modules, s_app);
    if (app == nullptr) return PyErr_Occurred() ? -1 : 0;  // getattr(None, ...)
    if (PyModule_CheckExact(app) && PyModule_CheckExact(sets_mod)) {
        PyObject* mgr = PyDict_GetItemWithError(PyModule_GetDict(app), s_mgr);
        if (mgr == nullptr && PyErr_Occurred()) return -1;
        PyObject* cur = PyDict_GetItemWithError(PyModule_GetDict(sets_mod), s_cur);
        if (cur == nullptr && PyErr_Occurred()) return -1;
        if (mgr == Py_None || (mgr != nullptr && mgr == cur)) return 0;
    }
    Ref fn(PyObject_GetAttr(sets_mod, s_sync));
    if (!fn) return -1;
    Ref r(py_call(PyObject_CallNoArgs(fn.get())));
    return r ? 0 : -1;
}

// The roster: the oracle's `_tick_all_ai_python`, defined after THE BRIDGE.
PyObject* tick_all_impl(PyObject* game_time, PyObject* g);

// ── S2: the condition evaluation ────────────────────────────────────────────
// THE REFERENCE is the (retired) oracle's
// `_refresh_conditional_status_python`, `_eval_conditional_python`,
// `_condition_statuses_python` and `_any_condition_python`; each step names the statement (and, where the
// order of effects matters, the bytecode) it stands for. Every frame-local
// lifetime follows the rule in aitree.h, comprehensions and generator
// expressions included: their iterator (`.0`) and loop variable are their
// own frame's locals, released in that order when they return (or, for a
// generator `any`/`all` stopped early, when it is dropped right after).

// `seq[i]` (BINARY_SUBSCR with a constant int): an exact tuple in range is
// read directly; anything else is Python's subscript. Owned.
PyObject* subscript(PyObject* seq, Py_ssize_t i, PyObject* index) {
    if (PyTuple_CheckExact(seq) && i < PyTuple_GET_SIZE(seq))
        return Py_NewRef(PyTuple_GET_ITEM(seq, i));
    return PyObject_GetItem(seq, index);
}

// `a OP b` jumped on, as COMPARE_OP then POP_JUMP_IF_*: the operands are
// released (left, then right) before the result's truth is taken, and the
// result after. Two exact floats compare as doubles. -1: an error is set.
int compare_owned(Ref a, Ref b, int op) {
    if (PyFloat_CheckExact(a.get()) && PyFloat_CheckExact(b.get())) {
        const int r = compare(a.get(), b.get(), op);
        a = Ref();
        b = Ref();
        return r;
    }
    Ref r(PyObject_RichCompare(a.get(), b.get(), op));
    a = Ref();
    b = Ref();
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

// `all(type(a) in _MEMO_KEY_TYPES for a in args)`: 1, 0, or -1 (error).
// `_MEMO_KEY_TYPES` is looked up per element, as the generator does.
int all_key_types(PyObject* args, PyObject* g, const Names* n) {
    Ref it(PyObject_GetIter(args));
    if (!it) return -1;
    Ref a;  // the generator's frame: `.0` (it), `a`
    int all = 1;
    for (;;) {
        {
            Ref next(PyIter_Next(it.get()));
            if (!next) {
                if (PyErr_Occurred()) return -1;
                break;
            }
            a = std::move(next);
        }
        Ref t(Py_NewRef(reinterpret_cast<PyObject*>(Py_TYPE(a.get()))));
        Ref types(load_global(g, n->memo_key_types));
        if (!types) return -1;
        // CONTAINS_OP: the operands released (left, right) after the test.
        const int in = PySequence_Contains(types.get(), t.get());
        t = Ref();
        types = Ref();
        if (in < 0) return -1;
        if (!in) {
            all = 0;
            break;
        }
    }
    it = Ref();
    a = Ref();
    return all;
}

// Set the pending-exception context: the fetched exception (et, ev, etb) is
// the context of the one now raised. Takes the three references.
// 3.11 has `_PyErr_ChainExceptions(type, value, tb)`; 3.12 replaced it with
// `_PyErr_ChainExceptions1(exc)` and 3.13 removed the old name. The #else arm
// is UNCOMPILED here (only 3.11 headers are installed): written from the 3.12
// API, to be checked on first build against a newer Python.
void chain_exceptions(PyObject* et, PyObject* ev, PyObject* etb) {
#if PY_VERSION_HEX < 0x030C0000
    _PyErr_ChainExceptions(et, ev, etb);
#else
    PyErr_NormalizeException(&et, &ev, &etb);
    if (ev != nullptr && etb != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    _PyErr_ChainExceptions1(ev);
#endif
}

// The oracle's `_eval_conditional_python(ai, eval_fn, args)`, statement for statement.
// Owned status. `row_tested`: the walk core has already found no hit on the
// row for this key (R8, ai_walk memo_hit), so a key of exact ints goes
// straight to the miss body (Stage 5c Task 7: the `eval_conditional` op);
// a key with any other status still gets Python's `cache[1] == key` here.
PyObject* eval_impl(PyObject* ai, PyObject* eval_fn, PyObject* args, PyObject* g,
                    const Names* n, bool row_tested = false) {
    // The frame's own locals (co_varnames: ai, eval_fn, args, key, cache,
    // raised, status; the verdict is the row's since Stage 9+10 Task B3),
    // released at return in that order.
    struct Frame {
        Ref key, cache, status;
        void release() {
            key = Ref();
            cache = Ref();
            status = Ref();
        }
        ~Frame() { release(); }
    } f;
    bool raised = false;
    // The memo's row arm (Stage 5c Task 4, spec R8): the view's entry is
    // the row's, so `cache[0] is eval_fn` is the recorded address against
    // eval_fn's (the keep holds the function: the address is not reused
    // while the entry lives) and `cache[1] == key` compares the recorded
    // int64 statuses with the key, element by element as tuple equality
    // does. Args that are an exact list or tuple of exact ints within
    // int64 are copied out here, before anything runs, and no key tuple is
    // built unless an entry is written: `tuple(args)` of those runs no
    // Python, so when it is taken cannot be seen. Our design.
    long long h = 0;
    const int row = memo_row(kEvalMemo, n, ai, &h);
    if (row < 0) return nullptr;
    std::vector<std::int64_t> keyv;
    bool key_ints = false;
    if (row && (PyList_CheckExact(args) || PyTuple_CheckExact(args))) {
        const Py_ssize_t len = PySequence_Fast_GET_SIZE(args);
        PyObject** items = PySequence_Fast_ITEMS(args);
        key_ints = true;
        keyv.reserve(static_cast<size_t>(len));
        for (Py_ssize_t i = 0; i < len && key_ints; ++i) {
            if (!PyLong_CheckExact(items[i])) {
                key_ints = false;
                break;
            }
            int overflow = 0;
            const long long v = PyLong_AsLongLongAndOverflow(items[i], &overflow);
            if (overflow != 0) key_ints = false;
            else keyv.push_back(v);
        }
    }
    // key = tuple(args)
    if (!key_ints) {
        f.key = Ref(PySequence_Tuple(args));
        if (!f.key) return nullptr;
    }
    if (row && row_tested && key_ints) {
        // The core's miss (no Python ran since): straight to the call.
    } else if (row) {
        // if cache is not None and cache[0] is eval_fn and cache[1] == key:
        //     return cache[2]
        const dauntless::combat::AiNodeRow* r = memo_node(h);
        if (r != nullptr && r->ain_memo_set && r->ain_memo_fn_addr == addr_of(eval_fn)) {
            // Copied: comparing a non-int key item may run Python.
            const std::vector<std::int64_t> stored = r->ain_memo_key;
            const std::int64_t status = r->ain_memo_status;
            int eq = 1;
            if (key_ints) {
                eq = stored == keyv ? 1 : 0;
            } else {
                const Py_ssize_t klen = PyTuple_GET_SIZE(f.key.get());
                const Py_ssize_t slen = static_cast<Py_ssize_t>(stored.size());
                for (Py_ssize_t i = 0; i < klen && i < slen && eq; ++i) {
                    PyObject* item = PyTuple_GET_ITEM(f.key.get(), i);
                    if (PyLong_CheckExact(item)) {
                        int overflow = 0;
                        const long long v = PyLong_AsLongLongAndOverflow(item, &overflow);
                        eq = overflow == 0 && v == stored[static_cast<size_t>(i)];
                    } else {
                        Ref sv(PyLong_FromLongLong(stored[static_cast<size_t>(i)]));
                        if (!sv) return nullptr;
                        eq = PyObject_RichCompareBool(sv.get(), item, Py_EQ);
                        if (eq < 0) return nullptr;
                    }
                }
                if (eq) eq = klen == slen;
            }
            if (eq) {
                f.release();
                return PyLong_FromLongLong(status);
            }
        }
    } else {
        // cache = getattr(ai, "_evalfn_cache", None)
        f.cache = Ref(getattr_or(ai, n->evalfn_cache, Py_None));
        if (!f.cache) return nullptr;
        // if cache is not None and cache[0] is eval_fn and cache[1] == key:
        //     return cache[2]
        if (f.cache.get() != Py_None) {
            bool same_fn;
            {
                Ref c0(subscript(f.cache.get(), 0, n->zero));
                if (!c0) return nullptr;
                same_fn = c0.get() == eval_fn;
            }
            if (same_fn) {
                Ref c1(subscript(f.cache.get(), 1, n->one));
                if (!c1) return nullptr;
                const int eq = compare_owned(std::move(c1), Ref(Py_NewRef(f.key.get())), Py_EQ);
                if (eq < 0) return nullptr;
                if (eq) {
                    Ref hit(subscript(f.cache.get(), 2, n->two));
                    if (!hit) return nullptr;
                    f.release();
                    return hit.steal();
                }
            }
        }
    }
    // raised = False
    // try: status = eval_fn(*args)
    // except Exception: raised = True; status = US_DORMANT
    {
        Ref result;
        {
            Ref callargs(PyTuple_CheckExact(args) ? Py_NewRef(args) : PySequence_Tuple(args));
            if (callargs)
                result = Ref(py_call(PyObject_Call(eval_fn, callargs.get(), nullptr)));
        }  // CALL_FUNCTION_EX drops its argument tuple before the store
        if (result) {
            f.status = std::move(result);
        } else {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
            // The handled exception lives until POP_EXCEPT, after the body.
            PyObject *et, *ev, *etb;
            PyErr_Fetch(&et, &ev, &etb);
            raised = true;
            Ref dormant(load_global(g, n->us_dormant));
            if (!dormant) {
                // Raised inside the handler: the caught one is its context.
                chain_exceptions(et, ev, etb);
                return nullptr;
            }
            f.status = std::move(dormant);
            Py_XDECREF(et);
            Py_XDECREF(ev);
            Py_XDECREF(etb);
        }
    }
    // if status is None: status = US_DORMANT
    if (f.status.get() == Py_None) {
        Ref dormant(load_global(g, n->us_dormant));
        if (!dormant) return nullptr;
        f.status = std::move(dormant);
    }
    // status = int(status)
    {
        Ref as_int(PyNumber_Long(f.status.get()));
        if (!as_int) return nullptr;
        f.status = std::move(as_int);
    }
    // The verdict (Stage 9+10 Task B3, spec §5.2 B-memo; our design):
    // Python's `ai.__dict__["_evalfn_memoisable"] = (eval_fn,
    // _memoisable_evalfunc(eval_fn))`, taken again when `verdict[0] is not
    // eval_fn`, is the row's ain_memo_verdict_fn_addr + ain_memo_verdict.
    // Taken (evalfunc_verdict::memoisable, the former Python body; a patch
    // of the `_memoisable_evalfunc` forwarder is not seen) when the row has
    // none for this very function, and stored only for the node's OWN kept
    // EvalFunc (ain_eval_fn_addr): `_evaluation_function_keep` holds that
    // function while the row names it, and OwnedKeptCallable drops the
    // verdict when the EvalFunc is rebound to another object, so the
    // address cannot outlive its function. Any other function (a direct
    // `_eval_conditional` call; a node the row arm does not admit) has its
    // verdict taken at each miss and not stored: the answer is the same.
    int memoise = -1;
    {
        namespace cb = dauntless::combat;
        const std::int64_t fn_addr = addr_of(eval_fn);
        long long vh = 0;
        int vrow = memo_row(kEvalMemo, n, ai, &vh);  // Python ran since the top
        if (vrow < 0) return nullptr;
        const cb::AiNodeRow* vr = vrow ? memo_node(vh) : nullptr;
        if (vr != nullptr && vr->ain_memo_verdict_fn_addr == fn_addr)
            memoise = vr->ain_memo_verdict != 0 ? 1 : 0;
        if (memoise < 0) {
            memoise = evalfunc_verdict::memoisable(eval_fn);
            if (memoise < 0) return nullptr;
            vrow = memo_row(kEvalMemo, n, ai, &vh);  // a duck EvalFunc's reads ran Python
            if (vrow < 0) return nullptr;
            vr = vrow ? memo_node(vh) : nullptr;
            if (vr != nullptr && vr->ain_eval_fn_set != 0 && vr->ain_eval_fn_addr == fn_addr) {
                try {
                    cb::mirror().set_i(vh, cb::Field::ain_memo_verdict_fn_addr, fn_addr);
                    cb::mirror().set_i(vh, cb::Field::ain_memo_verdict, memoise);
                } catch (const std::exception& e) {
                    PyErr_Format(PyExc_ValueError, "aitree: the verdict's row: %s", e.what());
                    return nullptr;
                }
            }
        }
    }
    // if verdict[1] and not raised and all(type(a) in _MEMO_KEY_TYPES
    //                                      for a in args):
    //     ai._evalfn_cache = (eval_fn, key, status)
    // (write_memo: into the row by the descriptor's rule, or through the
    // attribute.)
    if (memoise && !raised) {
        memoise = all_key_types(args, g, n);
        if (memoise < 0) return nullptr;
        if (memoise &&
            write_memo(n, ai, eval_fn, keyv, f.key.get(), f.status.get()) < 0)
            return nullptr;
    }
    // return status
    Ref ret(Py_NewRef(f.status.get()));
    f.release();
    return ret.steal();
}

// ── S4: the walk ────────────────────────────────────────────────────────────
// THE REFERENCE is the oracle's `_tick_ai_python`, `_dispatch_ai`, the
// stock `_tick_*` handlers and the helpers they call by global name
// (`_dispatch_priority_child`, `_queue_got_focus`, `_focus_instance_of`,
// `_retain_subtree_focus`, `_note_due_ret`); each step names the statement it
// stands for. The rules (aitree.h) in short:
//  - since Stage 5c Task 5 the walk's dispatch and root end, since Task 6
//    the leaf kinds and since Task 7 the containers (PriorityListAI,
//    SequenceAI, RandomAI, ConditionalAI and the condition evaluation) run
//    in the Python-free core (native/src/combat/src/ai_walk.cc), which holds
//    AI rows by handle and owns the walk state (the depth, the out-of-action
//    slot, the reached and reached-all lists); every arm that needs Python
//    is one op of `HostBridge` below (THE BRIDGE), which makes that arm's
//    Python calls in the oracle's order;
//  - the driver functions (`tick_ai`, `_dispatch_ai`, the `_tick_*`
//    handlers, the helpers above, the reconcilers, the S2 names) run their
//    native bodies directly, with no lookup of their module globals (Stage
//    5a Task 6a, spec R1 / R8 class i), and a node's handler is its row's
//    kind (Stage 5c P5); glue with a Python body of its own
//    (`fire_ai_done`, ...) is still called by its module-global name at
//    the call (R8 class ii; `_activate_builder`'s body is C since Stage
//    9+10 Task B5, ai_mutators.h, run directly);
//  - each Python local is an owned slot at function scope, rebound by
//    move-assignment where Python rebinds it, released in co_varnames order
//    at return (cells after plain locals).

enum Kind {
    kNotStock = 0,
    kPlain = 1,  // aitree_walk_counts' order (ai_walk::NodeKind's)
    kPriorityList,
    kSequence,
    kRandom,
    kConditional,
    kPreprocessing,
    kBuilder,
    kKinds
};

// `ain_kind` holds a Kind (kind_of) and the core reads it as an
// aw::NodeKind: the two enums are one numbering (Stage 5c final review M5).
#define AITREE_SAME_KIND(k, nk) \
    static_assert(static_cast<std::int64_t>(k) == static_cast<std::int64_t>(aw::NodeKind::nk), \
                  "aitree Kind and ai_walk::NodeKind disagree on " #nk)
AITREE_SAME_KIND(kNotStock, NotStock);
AITREE_SAME_KIND(kPlain, Plain);
AITREE_SAME_KIND(kPriorityList, PriorityList);
AITREE_SAME_KIND(kSequence, Sequence);
AITREE_SAME_KIND(kRandom, Random);
AITREE_SAME_KIND(kConditional, Conditional);
AITREE_SAME_KIND(kPreprocessing, Preprocessing);
AITREE_SAME_KIND(kBuilder, Builder);
#undef AITREE_SAME_KIND
static_assert(kKinds == static_cast<int>(aw::NodeKind::Builder) + 1,
              "aitree Kind has a kind ai_walk::NodeKind lacks");

// ── THE BRIDGE (native App layer Stage 5c Task 5; spec R4, R5, R6; plan P2,
// P3, P6, P7, P19, P21; our design) ──────────────────────────────────────────

// The TEST-ONLY walk observer (P6; aitree_set_walk_observer), owned.
PyObject* g_walk_observer = nullptr;

// How many bridge ops are running (any HostBridge): the host pins what the
// core holds whenever control comes back to Python-running code inside one
// (THE PINS below).
long g_op_depth = 0;

// THE OPS PER TICK (native App layer Stage 11+12 Task B4, spec §5.2 B4 and
// §15; our design, a Stage T sizing input; no answer depends on it): every
// bridge op since the process started (OpScope: one plain increment, Release
// too), and the ops of the last `aitree_tick_all` and the most in one
// (aitree_bridge_counts()["ops_last_tick"] / ["ops_max_tick"]). A tick's ops
// include those of walks nested in its ops' Python.
unsigned long long g_ops = 0;
unsigned long long g_ops_last_tick = 0;
unsigned long long g_ops_max_tick = 0;

// R4's lookup: the live object of AiNode / Condition row `h`, owned;
// nullptr with ValueError (stale or unknown) or RuntimeError (the row is
// live, its object gone). Defined with THE ROW TABLE below.
PyObject* live_object(std::int64_t h);

// THE PINS (spec R6, plan P3). Each held item the core reports
// (ai_walk::unpinned) gets one owned reference here, counted per item, at
// every bridge op's entry and when a walk nested in a bridge op returns to
// Python-running code; ai_walk::unpin releases them where Python released
// the item. A node is pinned through THE ROW TABLE (a dead weak reference,
// a live row whose object is gone, is R4's RuntimeError). A loop's child
// list (Task 7, R7: the list a Python iterator holds) is pinned by its
// node's `ain_ais_version` (Stage 7c Task 3, spec §5.4): `_ais` is owned
// by the row, so there is no list object; while the version is the row's,
// the row holds the content and `_ais_keep` the members. The pin checks the
// row is still on that version (no Python ran since the loop began, else
// SystemError) and holds nothing yet. A REBIND (aitree_set_children) of a
// pinned version saves the old content into the pin first: the STASH (the
// row's old handles and priorities, a reference to the old `_ais_keep` and
// `_ais_unnamed`), which `child_entry` reads for the diverged loop and the
// pin's last release lets go -- where Python's iterator lets go of the old
// list (R6).
struct Stash {
    bool set = false;
    std::vector<std::int64_t> ids, prios;
    PyObject* keep = nullptr;      // the old `_ais_keep` (strong), or nullptr
    PyObject* unnamed = nullptr;   // the old `_ais_unnamed` (strong), or nullptr
};
struct Pin {
    PyObject* obj;  // a node pin's object (strong); nullptr for a list pin
    long count;
    Stash stash;    // a list pin's, once a rebind took its version
};
std::unordered_map<std::int64_t, Pin>* g_pins = nullptr;       // by node handle
std::unordered_map<std::int64_t, Pin>* g_list_pins = nullptr;  // by `_ais` version
// Rebinds that stashed a pinned version's content (aitree_list_counts;
// test-only).
unsigned long long g_stashed = 0;

int capture_visits();

// The object of node pin `p` (owned), or nullptr with an error. A list pin
// (`p.version` != 0) has no object: 1 when the node's row is still on that
// version (the pin is taken), else SystemError (-1); node pins: 0.
int check_list_pin(const aw::PinRef& p) {
    const dauntless::combat::AiNodeRow* r = dauntless::combat::mirror().ai_node(p.h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_SystemError, "aitree: a loop's node row is stale at its pin (R7)");
        return -1;
    }
    if (r->ain_ais_version != p.version) {
        Ref node(live_object(p.h));
        PyErr_Format(PyExc_SystemError,
                     "aitree: a loop's child list is no longer %.200s._ais at its pin (R7)",
                     node ? Py_TYPE(node.get())->tp_name : "?");
        return -1;
    }
    return 1;
}

// One pin of `p` released (`p` pinned): a release that frees the item (a
// node, or a stash's old members) runs its finaliser here. Errors are the
// caller's to keep aside.
void release_pin(const aw::PinRef& p) {
    if (p.capture) {  // a focus capture (Stage 9+10 Task B2)
        focus_edges::capture_release(p.h);
        return;
    }
    auto* table = p.version != 0 ? g_list_pins : g_pins;
    if (table == nullptr) return;
    auto it = table->find(p.version != 0 ? p.version : p.h);
    if (it == table->end()) return;
    if (--it->second.count > 0) return;
    PyObject* o = it->second.obj;
    PyObject* keep = it->second.stash.keep;
    PyObject* unnamed = it->second.stash.unnamed;
    table->erase(it);  // erased first: the release may run a walk
    Py_XDECREF(o);
    Py_XDECREF(keep);
    Py_XDECREF(unnamed);
}

// THE ROSTER'S HELD SLOTS' fill (R11): the running roster's current ship
// and root into its frame's `ship` / `ai` slots, the first time a bridge op
// runs for that ship's walk (no Python ran since the roster read them by
// handle, so both are alive). 0 / -1.
int fill_slots() {
    RosterSlots* s = g_slots;
    if (s == nullptr) return 0;
    if (s->ship_due) {
        PyObject* o = s->roster->object();
        if (o == nullptr) {
            if (!PyErr_Occurred())
                PyErr_SetString(PyExc_SystemError,
                                "aitree: the roster's ship is gone before its walk's first op");
            return -1;
        }
        s->ship_due = false;
        s->f->ship = Ref(o);  // empty since the yield
        ++g_held_ships;
    }
    if (s->ai_due) {
        PyObject* o = live_object(s->root);
        if (o == nullptr) return -1;
        s->ai_due = false;
        s->f->ai = Ref(o);  // empty since the GetAI statement
    }
    return 0;
}

int pin_held() {
    if (fill_slots() < 0) return -1;
    static std::vector<aw::PinRef> want;  // no Python runs while it is used
    want.clear();
    aw::unpinned(&want);
    if (want.empty()) return capture_visits();
    if (g_pins == nullptr) g_pins = new std::unordered_map<std::int64_t, Pin>();
    if (g_list_pins == nullptr) g_list_pins = new std::unordered_map<std::int64_t, Pin>();
    for (std::size_t i = 0; i < want.size(); ++i) {
        const bool list = want[i].version != 0;
        auto* table = list ? g_list_pins : g_pins;
        const std::int64_t key = list ? want[i].version : want[i].h;
        auto it = table->find(key);
        if (it != table->end()) {
            ++it->second.count;
            continue;
        }
        PyObject* o = nullptr;
        const bool ok = list ? check_list_pin(want[i]) > 0 : (o = live_object(want[i].h)) != nullptr;
        if (!ok) {
            // Undo this step's pins (each object had a reference of its own
            // before, so no release here can finalise it).
            for (std::size_t k = i; k-- > 0;) release_pin(want[k]);
            return -1;
        }
        table->emplace(key, Pin{o, 1, {}});
    }
    aw::mark_pinned();
    return capture_visits();
}

// The pin step with any pending error set aside (an error unwinding the
// core; Stage 5c final review M2, M3): its dict reads test PyErr_Occurred
// (an absent key would read as a failure) and the roster's registry fetch
// may call Python, so neither may run with an exception set. The pending
// error is restored after; a failing step's own error is raised with the
// pending one as its context, as Python chains an error raised while
// another propagates. 0 / -1.
int pin_held_keeping_error() {
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    const int p = pin_held();
    if (et != nullptr) {
        if (p < 0) chain_exceptions(et, ev, etb);
        else PyErr_Restore(et, ev, etb);
    }
    return p;
}

// Release one pin of each item, in order, with any pending error kept
// aside (a frame's locals are released while its exception propagates).
// Never fails.
int unpin_items(std::span<const aw::PinRef> items) {
    if (items.empty()) return 0;
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    for (const aw::PinRef& p : items) release_pin(p);
    PyErr_Restore(et, ev, etb);
    return 0;
}

// THE VISIT LOCALS (ai_walk.h; Stage 5c Task 6; our design): one record per
// captured PreprocessingAI visit, outermost first. A record is the visit's
// Python frame: `inst` / `method` as its frame read them (the node's
// __dict__ at the capture: no Python ran since the visit started), and the
// locals its ops assign (the arity statement's `cache`, `sig`, `arity`,
// `bound`; the step's `result`, `next_update_fn`, `nxt`, `interval`,
// `bound`), each kept, as Python's frame keeps it, until the visit returns
// (`unpin`), or until an op rebinds it. The leaf ops work on the top record.
// Records are heap-allocated so an op's reference to its own survives
// nested walks pushing more. Never freed (the vector).

// _tick_preprocessing's Python locals in co_varnames order (`contained` and
// `last` are the core's; `bound` is the cell, cleared last).
struct PreFrame {
    Ref inst, method, cache, sig, arity, result, next_update_fn, nxt, interval, bound;
    // co_varnames up to `contained`, which the core releases between the
    // two halves (THE VISIT LOCALS).
    void release_head() {
        inst = Ref();
        method = Ref();
        cache = Ref();
        sig = Ref();
        arity = Ref();
    }
    void release_tail() {
        result = Ref();
        next_update_fn = Ref();
        nxt = Ref();
        interval = Ref();
        bound = Ref();
    }
    void release() {
        release_head();
        release_tail();
    }
    ~PreFrame() { release(); }
};

struct VisitRecord {
    std::int64_t node;
    PreFrame f;
};
std::vector<std::unique_ptr<VisitRecord>>* g_visits = nullptr;

// A kept field's value as its descriptor reads it (native_combat.OwnedKept,
// Stage 7c Task 3, spec §4.4; our design), with no Python run: AiNode row
// `h`'s presence field `presence` is 0 -> None; 1 -> the instance dict's
// `keep` (absent, which only a write the descriptor did not make could
// leave: the attribute). A row-less or stale `h`, or a dict the C read
// cannot use: `getattr(o, name, None)`. Owned; nullptr with an error.
PyObject* kept_value(PyObject* o, std::int64_t h, dauntless::combat::Field presence,
                     PyObject* name, PyObject* keep) {
    namespace cb = dauntless::combat;
    PyObject* d = k1_built_dict(o);
    if (d != nullptr && cb::mirror().ai_node(h) != nullptr) {
        std::int64_t set = 0;
        try {
            set = cb::mirror().get_i(h, presence);
        } catch (const std::exception&) {
            set = -1;
        }
        if (set == 0) return Py_NewRef(Py_None);
        if (set > 0) {
            PyObject* v = PyDict_GetItemWithError(d, keep);
            if (v != nullptr) return Py_NewRef(v);
            if (PyErr_Occurred()) return nullptr;
        }
    }
    PyObject* r = nullptr;
    const int has = lookup_attr(o, name, &r);
    if (has < 0) return nullptr;
    return has ? r : Py_NewRef(Py_None);
}

// The row's `ain_isa` bit for PreprocessingAI (native_combat._ain_isa:
// bit k-1 for handler kind k; PreprocessingAI is kind 6).
constexpr std::int64_t kIsaPreprocessingNode = std::int64_t{1} << 5;
// ... and for PlainAI (kind 1).
constexpr std::int64_t kIsaPlainNode = std::int64_t{1} << 0;

// `o`'s AiNode handle from its `_nslot` (no Python runs), or -1.
std::int64_t nslot_of(PyObject* o) {
    const Names* n = names();
    if (n == nullptr) return -1;
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return -1;
    PyObject* v = PyDict_GetItemWithError(d, n->nslot);
    if (v == nullptr || !PyLong_CheckExact(v)) {
        PyErr_Clear();
        return -1;
    }
    int overflow = 0;
    const long long x = PyLong_AsLongLongAndOverflow(v, &overflow);
    if (overflow != 0 || (x == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return -1;
    }
    return x;
}

// The pin step's second half: a record for every live visit not captured
// yet. 0 / -1 (this step's records undone: each object had a reference of
// its own, so no release here can finalise it).
int capture_visits() {
    static std::vector<std::int64_t> want;  // no Python runs while it is used
    want.clear();
    aw::uncaptured_visits(&want);
    if (want.empty()) return 0;
    const Names* n = names();
    if (n == nullptr) return -1;
    if (g_visits == nullptr) g_visits = new std::vector<std::unique_ptr<VisitRecord>>();
    const std::size_t start = g_visits->size();
    auto undo = [&]() {
        g_visits->resize(start);
        return -1;
    };
    for (const std::int64_t h : want) {
        Ref o(live_object(h));
        if (!o) return undo();
        auto rec = std::make_unique<VisitRecord>();
        rec->node = h;
        // inst = ai._preprocessing_instance; method = ai._preprocessing_method
        // (the kept fields: the row's presence, then the keep)
        rec->f.inst = Ref(kept_value(o.get(), h, dauntless::combat::Field::ain_pre_inst_set,
                                     n->preprocessing_instance, n->preprocessing_instance_keep));
        if (!rec->f.inst) return undo();
        rec->f.method = Ref(kept_value(o.get(), h, dauntless::combat::Field::ain_pre_method_set,
                                       n->preprocessing_method, n->preprocessing_method_keep));
        if (!rec->f.method) return undo();
        g_visits->push_back(std::move(rec));
    }
    aw::mark_captured();
    return 0;
}

// The current visit's record (the top one, which must be `node`'s), or
// nullptr with SystemError.
PreFrame* visit_frame(std::int64_t node) {
    if (g_visits == nullptr || g_visits->empty() || g_visits->back()->node != node) {
        PyErr_SetString(PyExc_SystemError,
                        "aitree: a PreprocessingAI op without its visit's locals");
        return nullptr;
    }
    return &g_visits->back()->f;
}

// `unpin`'s release: visit `visit`'s record (-1: none), which must be the
// top one, its head locals, then the items (the frame's `contained`), then
// its tail locals (co_varnames order); any pending error kept aside (a
// frame's locals go while its exception propagates). 0; -1 with
// SystemError when the top record is another node's (Task 6 review n4:
// the core and the bridge disagree on the visit stack; the items are
// still released, the record kept), any pending error its context.
int release_frame(std::int64_t visit, std::span<const aw::PinRef> items) {
    std::unique_ptr<VisitRecord> rec;
    bool mismatch = false;
    if (visit != -1) {
        if (g_visits != nullptr && !g_visits->empty() && g_visits->back()->node == visit) {
            rec = std::move(g_visits->back());
            g_visits->pop_back();  // popped first: a release may run a walk
        } else {
            mismatch = true;
        }
    }
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    if (rec) rec->f.release_head();
    unpin_items(items);
    if (rec) rec->f.release_tail();
    rec.reset();
    if (mismatch) {
        PyErr_Format(PyExc_SystemError,
                     "aitree: the visit record released is not node %lld's (THE VISIT LOCALS)",
                     static_cast<long long>(visit));
        if (et != nullptr) chain_exceptions(et, ev, etb);
        return -1;
    }
    PyErr_Restore(et, ev, etb);
    return 0;
}

// After an exception unwound the core (out of memory): the records past the
// core's captured count dropped, unreleased (as the pins are).
void trim_visits() {
    if (g_visits == nullptr) return;
    while (g_visits->size() > aw::captured_visits()) {
        (void)g_visits->back().release();  // leaked, as the pins
        g_visits->pop_back();
    }
}

// The AiNode handle of `o` (spec R3, R4, plan P7): its `__dict__["_nslot"]`
// naming a live AiNode row whose table entry is `o`. Anything else -- an
// object that is no ArtificialIntelligence (a duck-typed double), a node
// after forget_rows -- raises TypeError naming its type. 0 / -1. With
// `condition`, a TGCondition's Condition row (Task 7).
int handle_of(PyObject* o, std::int64_t* h, bool condition = false) {
    const Names* n = names();
    if (n == nullptr) return -1;
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) d = k2_dict_of(o);
    PyObject* v = d != nullptr ? PyDict_GetItemWithError(d, n->nslot) : nullptr;
    if (v == nullptr && PyErr_Occurred()) return -1;
    if (v != nullptr && PyLong_CheckExact(v)) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(v, &overflow);
        if (x == -1 && PyErr_Occurred()) return -1;
        const bool live = condition ? dauntless::combat::mirror().condition(x) != nullptr
                                    : dauntless::combat::mirror().ai_node(x) != nullptr;
        if (overflow == 0 && live) {
            PyObject* got = live_object(x);
            if (got == nullptr) {
                PyErr_Clear();
            } else {
                Py_DECREF(got);  // borrowed back: `o` holds it
                if (got == o) {
                    *h = x;
                    return 0;
                }
            }
        }
    }
    if (condition) {
        PyErr_Format(PyExc_TypeError,
                     "aitree: the AI walk reached a %.200s, which has no Condition row "
                     "(every condition must be an engine.appc.ai.TGCondition; "
                     "spec R3, plan P7)",
                     Py_TYPE(o)->tp_name);
        return -1;
    }
    PyErr_Format(PyExc_TypeError,
                 "aitree: the AI walk reached a %.200s, which has no AiNode row "
                 "(every node must be an engine.appc.ai.ArtificialIntelligence; "
                 "spec R3)",
                 Py_TYPE(o)->tp_name);
    return -1;
}

// The bridge of one entry into the walk (a host tick, the roster's root
// walk, a condition-evaluation entry, the walk-state release). `c.g` is
// ai_driver's globals (nullptr where no op needs them); `gt` the entry's
// game time object, handed to Python as it came (the core gets it as a
// double, P12). The breakdown flag is the entry's (R15: the roster reads
// `_AI_BREAKDOWN` once per run and hands it to every root walk; any other
// entry reads it once, at init). Every op starts with the pin step (P3)
// and runs with the GIL held. Defined after the handlers.
class HostBridge final : public aw::Bridge {
public:
    HostBridge(const Ctx& c, PyObject* gt) : c_(c), gt_(gt) {}
    // `_AI_BREAKDOWN is not None`: `known` (0 / 1, the roster's read) or,
    // with -1, read now. 0 / -1.
    int init(int known = -1);
    int foreign(std::int64_t node, double gt, std::int64_t* status) override;
    int timed(std::int64_t node, aw::NodeKind kind, double gt, std::int64_t* status) override;
    int activation_hook(std::int64_t node, bool activated) override;
    int store_root_keep(std::int64_t root, aw::RootList which) override;
    int observe_root(std::int64_t node) override;
    int unpin(std::span<const aw::PinRef> items, std::int64_t visit) override;
    bool breakdown() const override { return breakdown_; }
    bool observing() const override { return g_walk_observer != nullptr; }
    int plain_step(std::int64_t node, double gt) override;
    int preprocess_step(std::int64_t node, double gt, std::int64_t arity,
                        std::int64_t* result) override;
    int select_target_init(std::int64_t node) override;
    int arity_probe(std::int64_t node, std::int64_t* arity) override;
    int activate_builder(std::int64_t node) override;
    int retain_subtree_focus(std::int64_t node, std::vector<std::int64_t>* found) override;
    int bad_ref(std::int64_t node, dauntless::combat::Field field) override;
    int eval_conditional(std::int64_t node, std::span<const std::int64_t> statuses,
                         std::int64_t* pre_fold) override;
    int random_draw(std::int64_t node, std::int64_t* child) override;
    int child_entry(std::int64_t node, std::int64_t version, std::int64_t index,
                    std::int64_t* child, bool* end) override;
    int get_ai(std::int64_t ship, std::int64_t* root) override;
    int root_done(std::int64_t ship, std::int64_t root) override;
    int tree_nodes(std::int64_t root, std::vector<std::int64_t>* nodes) override;
    int condition_activate(std::int64_t cond, bool on) override;
    int condition_hook(std::int64_t cond, bool on) override;
    aw::VerdictState verdict_state(std::int64_t h, aw::Verdict v, bool on) override {
        AllowPythonScope allow;
        return static_cast<aw::VerdictState>(
            condition_edges::verdict_state(h, static_cast<int>(v), on));
    }
    int refresh_verdict(std::int64_t h) override;
    int condition_super(std::int64_t cond, bool on) override;
    int focus_hook(std::int64_t node, aw::FocusHook which, std::int64_t keep,
                   std::int64_t* captured) override;
    std::int64_t focus_capture(std::int64_t node) override;
    // (verdict_state, focus_capture, capture_has_no_hook and
    // release_capture_quiet are NOT ops, but read Python objects -- the row
    // object table, an instance's dict and type, a capture's reference --
    // with no Python code run: each declares it with an AllowPythonScope,
    // THE CORE'S GUARD below.)
    bool capture_has_no_hook(std::int64_t keep, bool got) override {
        AllowPythonScope allow;
        return focus_edges::capture_has_no_hook(keep, got);
    }
    bool release_capture_quiet(std::int64_t keep) override {
        AllowPythonScope allow;
        return focus_edges::capture_release_quiet(keep);
    }

private:
    const Ctx& c_;
    PyObject* gt_;
    bool breakdown_ = false;
};

// One op's extent (g_op_depth) and its P3 pin step. Every op's entry is a
// DAUNTLESS_REQUIRE_GIL chokepoint (gil_guard.h; Stage 11+12 Task A1).
// THE CORE'S GUARD (Stage 11+12 Task B4, spec §5.2 B4, ruling 2; our
// design): enter_core runs the core under a NoPythonScope; an op may run
// Python, so it runs under an AllowPythonScope (`allow_`, a member: it is
// in place before the GIL check, and restores the core's scope as the op
// returns). Each op is counted (THE OPS PER TICK).
struct OpScope {
    OpScope() {
        DAUNTLESS_REQUIRE_GIL("aitree HostBridge op");
        ++g_op_depth;
        ++g_ops;
    }
    ~OpScope() { --g_op_depth; }
    OpScope(const OpScope&) = delete;
    OpScope& operator=(const OpScope&) = delete;

private:
    AllowPythonScope allow_;
};

template <auto F>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)(void)>(F));
}

// `_note_due(when)`'s body: `float(when)` into the core's slot (P12:
// `if when < slot: slot = when`, as doubles). 0, or -1.
int note_due_value(PyObject* when) {
    double d;
    if (PyFloat_CheckExact(when)) {
        d = PyFloat_AS_DOUBLE(when);
    } else {
        Ref f(PyUnicode_CheckExact(when) ? PyFloat_FromString(when) : PyNumber_Float(when));
        if (!f) return -1;
        d = PyFloat_AS_DOUBLE(f.get());
    }
    aw::note_due(d);
    return 0;
}

PyObject* call2(PyObject* fn, PyObject* a, PyObject* b) {
    PyObject* args[2] = {a, b};
    return py_call(PyObject_Vectorcall(fn, args, 2, nullptr));
}

PyObject* call3(PyObject* fn, PyObject* a, PyObject* b, PyObject* d) {
    PyObject* args[3] = {a, b, d};
    return py_call(PyObject_Vectorcall(fn, args, 3, nullptr));
}

// `a + b` (BINARY_OP +): two exact floats add as doubles (float_add);
// anything else is Python's operator. Owned.
PyObject* add_obj(PyObject* a, PyObject* b) {
    if (PyFloat_CheckExact(a) && PyFloat_CheckExact(b)) {
        const double s = PyFloat_AS_DOUBLE(a) + PyFloat_AS_DOUBLE(b);
        return PyFloat_FromDouble(s);
    }
    return PyNumber_Add(a, b);
}

// `float(x)` (float_new: a str parses, anything else is PyNumber_Float).
PyObject* py_float(PyObject* x) {
    if (PyUnicode_CheckExact(x)) return PyFloat_FromString(x);
    return PyNumber_Float(x);
}

// `local OP <global>` jumped on. 1, 0, or -1.
int local_cmp_global(const Ctx& c, PyObject* local, PyObject* gname, int op) {
    Ref b(load_global(c.g, gname));
    if (!b) return -1;
    return compare_owned(Ref(Py_NewRef(local)), std::move(b), op);
}

// `d.get(key)` / `d.get(key, dflt)` (dflt nullptr: the one-argument form).
PyObject* dict_get(PyObject* d, PyObject* key, PyObject* dflt, const Names* n) {
    if (PyDict_CheckExact(d)) {
        PyObject* v = PyDict_GetItemWithError(d, key);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
        return Py_NewRef(dflt != nullptr ? dflt : Py_None);
    }
    if (dflt == nullptr) return py_call(PyObject_CallMethodOneArg(d, n->get, key));
    return py_call(PyObject_CallMethodObjArgs(d, n->get, key, dflt, nullptr));
}

// `obj.__dict__.get(key[, dflt])`.
PyObject* obj_dict_get(PyObject* obj, PyObject* key, PyObject* dflt, const Names* n) {
    Ref d(PyObject_GetAttr(obj, n->dict));
    if (!d) return nullptr;
    return dict_get(d.get(), key, dflt, n);
}

// UNPACK_SEQUENCE 2 (CPython 3.11's, messages included). The sequence is
// released by the caller after the items are taken, before they are stored.
int unpack2(PyObject* seq, Ref* a, Ref* b) {
    if ((PyTuple_CheckExact(seq) && PyTuple_GET_SIZE(seq) == 2) ||
        (PyList_CheckExact(seq) && PyList_GET_SIZE(seq) == 2)) {
        PyObject** items = PyTuple_CheckExact(seq) ? &PyTuple_GET_ITEM(seq, 0)
                                                   : &PyList_GET_ITEM(seq, 0);
        *a = Ref(Py_NewRef(items[0]));
        *b = Ref(Py_NewRef(items[1]));
        return 0;
    }
    Ref it(PyObject_GetIter(seq));
    if (!it) {
        if (PyErr_ExceptionMatches(PyExc_TypeError) && Py_TYPE(seq)->tp_iter == nullptr &&
            !PySequence_Check(seq)) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                         Py_TYPE(seq)->tp_name);
        }
        return -1;
    }
    Ref x(PyIter_Next(it.get()));
    if (!x) {
        if (!PyErr_Occurred())
            PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %d, got %d)",
                         2, 0);
        return -1;
    }
    Ref y(PyIter_Next(it.get()));
    if (!y) {
        if (!PyErr_Occurred())
            PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %d, got %d)",
                         2, 1);
        return -1;
    }
    Ref z(PyIter_Next(it.get()));
    if (z) {
        z = Ref();
        PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %d)", 2);
        return -1;
    }
    if (PyErr_Occurred()) return -1;
    *a = std::move(x);
    *b = std::move(y);
    return 0;
}

// `_note_due(obj._next_update_time)` as a statement: the attribute, then the
// native body (note_due_value), with no lookup of the module global. 0 / -1.
int note_due_attr_stmt(const Ctx& c, PyObject* obj) {
    Ref when(owned_get(obj, c.n->next_update_time));
    if (!when) return -1;
    return note_due_value(when.get());
}

// while_handling: walk_support.h (the ONE copy of its 3.11-3.14 gate).
using dauntless::host::walk_support::while_handling;

// The end of a script step (native App layer Stage 5a Task 4; our design):
// `result` is what calling the SDK script entry point returned (owned, or
// nullptr with the error set). This is `_run_script_step`'s `except
// Exception as exc:` with no Python frame of ours: an error that is not an
// Exception propagates as is; one that is gets its traceback attached, is
// made the exception being handled (the thread's topmost exc_info item:
// sys.exc_info(), and the __context__ of anything raised while reporting),
// and goes to the module global
// `_report_script_error(ai, type(exc), exc, exc.__traceback__)`, whose
// policy (record, dedup, header, printed traceback) stays one Python body;
// the handled exception is then restored. None after a report; nullptr when
// the error propagates or the report raised. See aitree.h.
PyObject* script_step_result(const Ctx& c, PyObject* ai, PyObject* result) {
    if (result != nullptr) return result;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    Ref type(t), exc(v), trace(tb != nullptr ? tb : Py_NewRef(Py_None));
    if (tb != nullptr && PyException_SetTraceback(exc.get(), tb) < 0) return nullptr;
    Ref r(while_handling(exc.get(), [&]() -> PyObject* {
        Ref fn(load_global(c.g, c.n->report_script_error));
        if (!fn) return nullptr;
        PyObject* exc_type = reinterpret_cast<PyObject*>(Py_TYPE(exc.get()));
        PyObject* args[] = {ai, exc_type, exc.get(), trace.get()};
        return py_call(PyObject_Vectorcall(fn.get(), args, 4, nullptr));
    }));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

// `_run_script_step(ai, call)`'s statement, made natively: `call()` under
// the script-step policy (script_step_result). Owned.
PyObject* run_script_step(const Ctx& c, PyObject* ai, PyObject* call) {
    return script_step_result(c, ai, py_call(PyObject_CallNoArgs(call)));
}

// `_focus_instance_of(node)`'s body. Owned.
PyObject* focus_instance_of_impl(const Ctx& c, PyObject* node) {
    const Names* n = c.n;
    namespace cb = dauntless::combat;
    // The row's class bits, read anew after every step that can run
    // Python (a row pointer is never held across a callout).
    auto isa_of = [&](std::int64_t h) -> std::int64_t {
        const cb::AiNodeRow* r = h >= 0 ? cb::mirror().ai_node(h) : nullptr;
        return r != nullptr ? r->ain_isa : 0;
    };
    std::int64_t h = nslot_of(node);
    // script_inst = node._script_instance   (Stage 9+10 Task A2: on a
    // PlainAI the field is an OwnedKeptInstance, read as its descriptor
    // reads it -- the row's ain_script_inst_set, then the keep. Any other
    // node's class declares no such field: its instance dict answers, as
    // `getattr(node, "__dict__", {}).get("_script_instance")` did.)
    Ref script_inst;
    if ((isa_of(h) & kIsaPlainNode) != 0) {
        script_inst = Ref(kept_value(node, h, cb::Field::ain_script_inst_set,
                                     n->script_instance, n->script_instance_keep));
    } else {
        PyObject* got = nullptr;
        const int has = lookup_attr(node, n->dict, &got);
        if (has < 0) return nullptr;
        Ref d(has ? got : PyDict_New());
        if (!d) return nullptr;
        script_inst = Ref(dict_get(d.get(), n->script_instance, nullptr, n));
    }
    if (!script_inst) return nullptr;
    // if script_inst is not None: return script_inst
    if (script_inst.get() != Py_None) return script_inst.steal();
    script_inst = Ref();
    // return getattr(node, "_preprocessing_instance", None)   (Stage 7c
    // Task 3: on a PreprocessingAI the field is an OwnedKeptInstance, read
    // as its descriptor reads it -- the row's ain_pre_inst_set, then the
    // keep. Any other node's class declares no such field, so the row has
    // nothing to say: the attribute lookup answers, as Python's getattr
    // does (a plain instance attribute of that name included; review M1).)
    h = nslot_of(node);
    if ((isa_of(h) & kIsaPreprocessingNode) != 0) {
        return kept_value(node, h, cb::Field::ain_pre_inst_set, n->preprocessing_instance,
                          n->preprocessing_instance_keep);
    }
    PyObject* v = nullptr;
    const int has = lookup_attr(node, n->preprocessing_instance, &v);
    if (has < 0) return nullptr;
    return has ? v : Py_NewRef(Py_None);
}

// `_retain_subtree_focus(ai)`'s body: the `retain_subtree_focus` op, for a
// subtree the core's row walk cannot follow (ai_walk.h THE LEAF KINDS).
// `_reached_this_tick.append(n)` is n's handle appended to *found (the
// core pushes them when the op returns; `keep` holds each until then).
// Owned None.
PyObject* retain_subtree_focus_impl(const Ctx& c, PyObject* ai, std::vector<std::int64_t>* found,
                                    std::vector<Ref>* keep) {
    const Names* n = c.n;
    struct Frame {
        Ref node;
        std::vector<Ref> stack;  // a local list nothing else can see
        Ref nn, child, cc;       // n, child, c
        void release() {
            node = Ref();
            stack.clear();
            nn = Ref();
            child = Ref();
            cc = Ref();
        }
        ~Frame() { release(); }
    } f;
    // node = ai._contained_ai
    {
        Ref v(PyObject_GetAttr(ai, n->contained_ai));
        if (!v) return nullptr;
        f.node = std::move(v);
    }
    // if node is None: return
    if (f.node.get() == Py_None) {
        f.release();
        Py_RETURN_NONE;
    }
    // stack = [node]
    f.stack.emplace_back(Py_NewRef(f.node.get()));
    // while stack:
    while (!f.stack.empty()) {
        // n = stack.pop()
        {
            Ref top = std::move(f.stack.back());
            f.stack.pop_back();
            f.nn = std::move(top);
        }
        // if n._has_focus: _reached_this_tick.append(n)
        {
            Ref v(owned_get(f.nn.get(), n->has_focus));
            if (!v) return nullptr;
            const int t = PyObject_IsTrue(v.get());
            if (t < 0) return nullptr;
            v = Ref();
            if (t) {
                std::int64_t h = -1;
                if (handle_of(f.nn.get(), &h) < 0) return nullptr;
                found->push_back(h);
                keep->emplace_back(Py_NewRef(f.nn.get()));
            }
        }
        // child = getattr(n, "_contained_ai", None)   (Stage 7c Task 3: an
        // owned field; only the container classes declare it, so any
        // other node reads None)
        {
            PyObject* r = nullptr;
            const int has = lookup_attr(f.nn.get(), n->contained_ai, &r);
            if (has < 0) return nullptr;
            f.child = Ref(has ? r : Py_NewRef(Py_None));
        }
        // if child is not None: stack.append(child)
        if (f.child.get() != Py_None) f.stack.emplace_back(Py_NewRef(f.child.get()));
        // for c in (getattr(n, "_ais", None) or ()):
        //     stack.append(c[1] if isinstance(c, tuple) else c)
        // (Stage 7c Task 3: an owned field read as a tuple)
        Ref it;
        {
            PyObject* r = nullptr;
            const int has = lookup_attr(f.nn.get(), n->ais, &r);
            if (has < 0) return nullptr;
            Ref v(has ? r : Py_NewRef(Py_None));
            const int t = PyObject_IsTrue(v.get());
            if (t < 0) return nullptr;
            if (!t) v = Ref(PyTuple_New(0));
            if (!v) return nullptr;
            it = Ref(PyObject_GetIter(v.get()));
            if (!it) return nullptr;
        }
        for (;;) {
            Ref next(PyIter_Next(it.get()));
            if (!next) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            f.cc = std::move(next);
            const int is_tuple =
                PyObject_IsInstance(f.cc.get(), reinterpret_cast<PyObject*>(&PyTuple_Type));
            if (is_tuple < 0) return nullptr;
            Ref item(is_tuple ? subscript(f.cc.get(), 1, n->one) : Py_NewRef(f.cc.get()));
            if (!item) return nullptr;
            f.stack.push_back(std::move(item));
        }
    }
    f.release();
    Py_RETURN_NONE;
}

// ── S3: the root end's Python arms ──────────────────────────────────────────
// THE REFERENCE is the oracle's `_dispatch_lost_focus` and
// `_flush_pending_got_focus`. Since Stage 5c Task 5 the reconcilers run in
// the core (ai_walk.cc); since Stage 9+10 Task B2 so do the GotFocus queue,
// its flush and each departure's decision and latches (ai_walk.h THE FOCUS
// EDGES). What stays here is the `focus_hook` op's Python (below, with the
// bridge) and `_dispatch_lost_focus` off the main thread, whole.

// `lost = getattr(inst, "LostFocus", None) if inst is not None else None`,
// `if callable(lost): _run_script_step(node, lost)` on `node`'s focus
// instance as it is now. 0 / -1.
int lost_focus_call(const Ctx& c, PyObject* node) {
    Ref inst(focus_instance_of_impl(c, node));
    if (!inst) return -1;
    Ref lost(inst.get() != Py_None ? getattr_or(inst.get(), c.n->lost_focus, Py_None)
                                   : Py_NewRef(Py_None));
    if (!lost) return -1;
    if (PyCallable_Check(lost.get())) {
        Ref r(run_script_step(c, node, lost.get()));
        if (!r) return -1;
    }
    return 0;
}

// `_dispatch_lost_focus(node)`'s body off the main thread (the forwarder's;
// the B1 review M-3 precedent): the walk core is the main thread's, so the
// latches are written through their owned descriptors, which queue the
// pushes. Owned None.
PyObject* dispatch_lost_focus_impl(const Ctx& c, PyObject* node) {
    const Names* n = c.n;
    if (lost_focus_call(c, node) < 0) return nullptr;
    // node._has_focus = False
    if (owned_set(node, n->has_focus, Py_False) < 0) return nullptr;
    // node._got_focus_called = False
    if (owned_set(node, n->got_focus_called, Py_False) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── the stock handlers ──────────────────────────────────────────────────────

// _tick_plain's due arm, the `plain_step` op (Stage 5c Task 6, plan P11:
// the core ran the status gate, the focus, the queue and the not-due arm).
// Owned None.
PyObject* plain_step_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    const Names* n = c.n;
    struct Frame {
        Ref inst, update_fn, status, next_update_fn, next_update, interval;
        void release() {
            inst = Ref();
            update_fn = Ref();
            status = Ref();
            next_update_fn = Ref();
            next_update = Ref();
            interval = Ref();
        }
        ~Frame() { release(); }
    } f;
    // inst = ai.GetScriptInstance(), whose body is
    //     if self._script_instance is None: <build the lazy data-bag>
    //     return self._script_instance
    // read here (Stage 5a Task 2): `ai._script_instance` by generic
    // attribute lookup, and the method called only when that is None (the
    // lazy _AIScriptInstance stays Python). An override of GetScriptInstance
    // is not seen while the instance is set (the Appc contract). Our design.
    // Since Stage 9+10 Task A2 the field is owned on a PlainAI: read as its
    // descriptor reads it (kept_value: the row's ain_script_inst_set, then
    // the keep), no Python; any other node, the attribute lookup.
    {
        const std::int64_t h = nslot_of(ai);
        const dauntless::combat::AiNodeRow* r =
            h >= 0 ? dauntless::combat::mirror().ai_node(h) : nullptr;
        Ref v((r != nullptr && (r->ain_isa & kIsaPlainNode) != 0)
                  ? kept_value(ai, h, dauntless::combat::Field::ain_script_inst_set,
                               n->script_instance, n->script_instance_keep)
                  : PyObject_GetAttr(ai, n->script_instance));
        if (!v) return nullptr;
        if (v.get() == Py_None) {
            v = Ref(py_call(PyObject_CallMethodNoArgs(ai, n->get_script_instance)));
            if (!v) return nullptr;
        }
        f.inst = std::move(v);
    }
    // update_fn = getattr(inst, "Update", None)
    {
        Ref v(getattr_or(f.inst.get(), n->update, Py_None));
        if (!v) return nullptr;
        f.update_fn = std::move(v);
    }
    // if update_fn is None or not callable(update_fn): return ai._status
    // (the core reads the status)
    if (f.update_fn.get() == Py_None || !PyCallable_Check(f.update_fn.get())) {
        f.release();
        Py_RETURN_NONE;
    }
    // status = _run_script_step(ai, update_fn)
    {
        Ref v(run_script_step(c, ai, f.update_fn.get()));
        if (!v) return nullptr;
        f.status = std::move(v);
    }
    // if status is None: status = US_ACTIVE
    if (f.status.get() == Py_None) {
        Ref v(load_global(c.g, n->us_active));
        if (!v) return nullptr;
        f.status = std::move(v);
    }
    // ai._status = int(status)
    {
        Ref v(PyNumber_Long(f.status.get()));
        if (!v) return nullptr;
        if (owned_set(ai, n->status, v.get()) < 0) return nullptr;
    }
    // next_update_fn = getattr(inst, "GetNextUpdateTime", None)
    {
        Ref v(getattr_or(f.inst.get(), n->get_next_update_time, Py_None));
        if (!v) return nullptr;
        f.next_update_fn = std::move(v);
    }
    // next_update = next_update_fn() if callable(next_update_fn) else None
    {
        Ref v(PyCallable_Check(f.next_update_fn.get())
                  ? py_call(PyObject_CallNoArgs(f.next_update_fn.get()))
                  : Py_NewRef(Py_None));
        if (!v) return nullptr;
        f.next_update = std::move(v);
    }
    // interval = float(next_update) if next_update is not None else 0.0
    {
        Ref v(f.next_update.get() != Py_None ? py_float(f.next_update.get())
                                             : Py_NewRef(n->fzero));
        if (!v) return nullptr;
        f.interval = std::move(v);
    }
    // ai._next_update_time = game_time + interval
    {
        Ref v(add_obj(gt, f.interval.get()));
        if (!v) return nullptr;
        if (owned_set(ai, n->next_update_time, v.get()) < 0) return nullptr;
    }
    // _note_due(ai._next_update_time)
    if (note_due_attr_stmt(c, ai) < 0) return nullptr;
    // return ai._status   (the core reads it, after the locals go)
    f.release();
    Py_RETURN_NONE;
}

// `bound = getattr(inst, method)`: the builtin's own check of the name, then
// the lookup. 0 / -1.
int bind_method(PreFrame& f) {
    if (!PyUnicode_Check(f.method.get())) {
        PyErr_SetString(PyExc_TypeError, "getattr(): attribute name must be string");
        return -1;
    }
    Ref b(PyObject_GetAttr(f.inst.get(), f.method.get()));
    if (!b) return -1;
    f.bound = std::move(b);
    return 0;
}

// The arity probe's try body:
//     sig = inspect.signature(bound)
//     arity = sum(1 for p in sig.parameters.values()
//                 if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
//                               inspect.Parameter.POSITIONAL_OR_KEYWORD))
// 0, or -1 with the exception set (the caller's `except` decides).
int arity_try(const Ctx& c, PreFrame& f) {
    const Names* n = c.n;
    {
        Ref insp(load_global(c.g, n->inspect));
        if (!insp) return -1;
        Ref sig(py_call(PyObject_CallMethodOneArg(insp.get(), n->signature, f.bound.get())));
        if (!sig) return -1;
        insp = Ref();
        f.sig = std::move(sig);
    }
    Ref it;
    {
        Ref params(PyObject_GetAttr(f.sig.get(), n->parameters));
        if (!params) return -1;
        Ref vals(py_call(PyObject_CallMethodNoArgs(params.get(), n->values)));
        if (!vals) return -1;
        params = Ref();
        it = Ref(PyObject_GetIter(vals.get()));
        if (!it) return -1;
    }
    Py_ssize_t count = 0;
    Ref p;  // the generator's frame: `.0` (it), `p`
    for (;;) {
        Ref next(PyIter_Next(it.get()));
        if (!next) {
            if (PyErr_Occurred()) return -1;
            break;
        }
        p = std::move(next);
        Ref kind(PyObject_GetAttr(p.get(), n->kind));
        if (!kind) return -1;
        Ref pair;
        {
            Ref first, second;
            {
                Ref insp(load_global(c.g, n->inspect));
                if (!insp) return -1;
                Ref param(PyObject_GetAttr(insp.get(), n->parameter));
                if (!param) return -1;
                first = Ref(PyObject_GetAttr(param.get(), n->positional_only));
                if (!first) return -1;
            }
            {
                Ref insp(load_global(c.g, n->inspect));
                if (!insp) return -1;
                Ref param(PyObject_GetAttr(insp.get(), n->parameter));
                if (!param) return -1;
                second = Ref(PyObject_GetAttr(param.get(), n->positional_or_keyword));
                if (!second) return -1;
            }
            pair = Ref(PyTuple_Pack(2, first.get(), second.get()));
            if (!pair) return -1;
        }
        // CONTAINS_OP: both operands released after the test.
        const int in = PySequence_Contains(pair.get(), kind.get());
        kind = Ref();
        pair = Ref();
        if (in < 0) return -1;
        if (in) ++count;
    }
    it = Ref();
    p = Ref();
    Ref arity(PyLong_FromSsize_t(count));
    if (!arity) return -1;
    f.arity = std::move(arity);
    return 0;
}

// The due arm's PS_* tests on the raw `result`, in the oracle's order:
// `result == PS_SKIP_ACTIVE`, `result == PS_SKIP_DORMANT`, `result !=
// PS_NORMAL` (Python's comparisons, each operand loaded as the oracle loads
// it; the core then makes the writes, which run no Python). *out:
// kPsSkipActive, kPsSkipDormant, kPsDone for "not normal" (the core only
// tests it against kPsNormal: Task 6 review n6), or kPsNormal. 0 / -1.
int ps_decision(const Ctx& c, PyObject* value, std::int64_t* out) {
    const Names* n = c.n;
    int eq = local_cmp_global(c, value, n->ps_skip_active, Py_EQ);
    if (eq < 0) return -1;
    if (eq) {
        *out = aw::kPsSkipActive;
        return 0;
    }
    eq = local_cmp_global(c, value, n->ps_skip_dormant, Py_EQ);
    if (eq < 0) return -1;
    if (eq) {
        *out = aw::kPsSkipDormant;
        return 0;
    }
    const int ne = local_cmp_global(c, value, n->ps_normal, Py_NE);
    if (ne < 0) return -1;
    *out = ne ? aw::kPsDone : aw::kPsNormal;
    return 0;
}

// ── Stage 5a Task 5: our preprocessor wrappers, decided in the walk ─────────
//
// Two preprocessor kinds of ours (engine/appc/ai_optimized.py) are run here
// from a class flag, with none of our Python frames (our design; the SDK
// cannot see them):
//  - phased avoidance (`_dauntless_avoid_base` on the type): the SDK base
//    class's `Update` (looked up on the base at call time, as
//    `_non_lethal_class`'s body does) under the `ai.avoid` profiler scope
//    while the profiler is on, PS_DONE read as PS_NORMAL; and the first
//    reschedule's phase factor (`_phase_factor`) computed here;
//  - ManagePower (`_dauntless_walk_kind == "manage_power"`): PS_NORMAL every
//    3.0 s with no call at all.
// Only for an instance with no `Update` / `GetNextUpdateTime` of its own
// (Python's own attribute lookup order: an instance attribute shadows the
// class's non-data descriptor, so that shadow is what Python would call,
// and it is called here too).

PyObject* g_ai_optimized = nullptr;   // engine.appc.ai_optimized, held for good
PyObject* g_frame_profiler = nullptr; // engine.core.frame_profiler, held for good

// The module `name`, imported once into `*slot` and held for good. Borrowed,
// or nullptr with the import's error (tried again next time).
PyObject* held_module(PyObject** slot, const char* name) {
    if (*slot == nullptr) *slot = PyImport_ImportModule(name);
    return *slot;
}

// ai_optimized's module global `name` (LOAD_GLOBAL in one of its functions).
// Owned.
PyObject* opt_global(PyObject* name) {
    PyObject* mod = held_module(&g_ai_optimized, "engine.appc.ai_optimized");
    if (mod == nullptr) return nullptr;
    return load_global(PyModule_GetDict(mod), name);
}

// `App.PreprocessingAI.<name>` as ai_optimized's bodies read it, at call time.
// Owned.
PyObject* opt_ps(const Names* n, PyObject* name) {
    Ref app(opt_global(n->app));
    if (!app) return nullptr;
    Ref cls(PyObject_GetAttr(app.get(), n->preprocessing_cls));
    if (!cls) return nullptr;
    return PyObject_GetAttr(cls.get(), name);
}

// Is `key` a key of `obj.__dict__`? 1 / 0 / -1.
int in_own_dict(PyObject* obj, PyObject* key, const Names* n) {
    Ref d(PyObject_GetAttr(obj, n->dict));
    if (!d) return -1;
    return PySequence_Contains(d.get(), key);
}

// `_phase_key(node)`'s answer for `node`, a phased avoidance instance: the
// ship's abs(ObjID) for a real int, else the next `_PHASE_FALLBACK` ordinal.
// Owned.
PyObject* phase_key(const Names* n, PyObject* node) {
    {
        // ai = node.__dict__.get("pCodeAI")
        Ref ai(obj_dict_get(node, n->pcodeai, nullptr, n));
        if (!ai) return nullptr;
        // get_ship = getattr(ai, "GetShip", None) if ai is not None else None
        Ref get_ship(ai.get() != Py_None ? getattr_or(ai.get(), n->get_ship, Py_None)
                                         : Py_NewRef(Py_None));
        if (!get_ship) return nullptr;
        if (PyCallable_Check(get_ship.get())) {
            // try: ship = get_ship() / except Exception: ship = None
            Ref ship(py_call(PyObject_CallNoArgs(get_ship.get())));
            if (!ship) {
                if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
                PyErr_Clear();
                ship = Ref(Py_NewRef(Py_None));
            }
            if (ship.get() != Py_None) {
                // try: obj_id = ship.GetObjID() / except Exception: obj_id = None
                Ref obj_id(py_call(PyObject_CallMethodNoArgs(ship.get(), n->get_obj_id)));
                if (!obj_id) {
                    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
                    PyErr_Clear();
                    obj_id = Ref(Py_NewRef(Py_None));
                }
                // if isinstance(obj_id, int) and not isinstance(obj_id, bool):
                //     return abs(obj_id)
                if (PyLong_Check(obj_id.get()) && !PyBool_Check(obj_id.get()))
                    return PyNumber_Absolute(obj_id.get());
            }
        }
    }
    // _PHASE_FALLBACK[0] += 1; return _PHASE_FALLBACK[0]  (read at call time)
    {
        Ref box(opt_global(n->phase_fallback));
        if (!box) return nullptr;
        Ref v(PySequence_GetItem(box.get(), 0));
        if (!v) return nullptr;
        Ref nv(PyNumber_InPlaceAdd(v.get(), n->one));
        if (!nv) return nullptr;
        if (PySequence_SetItem(box.get(), 0, nv.get()) < 0) return nullptr;
    }
    Ref box(opt_global(n->phase_fallback));
    if (!box) return nullptr;
    return PySequence_GetItem(box.get(), 0);
}

// The TEST-ONLY phase-key seam (`aitree_set_phase_key_fn`; precedent
// `ai_memo_force_off`): when set, `phase_factor` calls it with the node,
// where `_phase_factor` calls `_phase_key(node)`, and hashes its answer. A
// patch of `ai_optimized._phase_key` itself is NOT seen by the walk (spec
// R1); tests/helpers/k1_fight.py's `_deterministic_loop` sets both. None by
// default; the conftest per-test reset clears it. Held for good while set.
PyObject* g_phase_key_fn = nullptr;

// `_phase_factor(node)`: the key through ai_optimized.py's avalanche, then
// `((h % 16) + 1) / 16.0`. Owned float.
PyObject* phase_factor(const Names* n, PyObject* node) {
    Ref key;
    if (g_phase_key_fn != nullptr) {
        Ref fn(Py_NewRef(g_phase_key_fn));
        key = Ref(py_call(PyObject_CallOneArg(fn.get(), node)));
    } else {
        key = Ref(phase_key(n, node));
    }
    if (!key) return nullptr;
    // h = (key * 2654435761) & 0xFFFFFFFF: for an int, only key mod 2**32
    // matters; anything else (a hook's answer) takes Python's operators.
    unsigned long long k;
    if (PyLong_Check(key.get())) {
        k = PyLong_AsUnsignedLongLongMask(key.get());
        if (k == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
        k = ((k & 0xFFFFFFFFull) * 2654435761ull) & 0xFFFFFFFFull;
    } else {
        Ref mul(PyLong_FromUnsignedLong(2654435761ul));
        Ref mask(PyLong_FromUnsignedLong(0xFFFFFFFFul));
        if (!mul || !mask) return nullptr;
        Ref prod(PyNumber_Multiply(key.get(), mul.get()));
        if (!prod) return nullptr;
        Ref masked(PyNumber_And(prod.get(), mask.get()));
        if (!masked) return nullptr;
        if (!PyLong_Check(masked.get())) {
            PyErr_SetString(PyExc_TypeError, "aitree: phase key hash is not an int");
            return nullptr;
        }
        k = PyLong_AsUnsignedLongLongMask(masked.get());
        if (k == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
    }
    uint32_t h = static_cast<uint32_t>(k);
    h ^= h >> 15;
    h = static_cast<uint32_t>(static_cast<uint64_t>(h) * 2246822519ull);
    h ^= h >> 13;
    return PyFloat_FromDouble(static_cast<double>((h % 16) + 1) / 16.0);
}

// The phased avoidance step: `PhasedAvoidObstacles.Update` +
// `_non_lethal_class`'s Update, with neither frame. `arg` is
// `game_time + 1.0` (already computed, as the lambda did before the call)
// or nullptr for arity 0. Owned result, or nullptr with the error set.
PyObject* phased_update_body(const Names* n, PyObject* inst, PyObject* base, PyObject* arg) {
    // result = base.Update(self, *args)   (the base's attribute at call time)
    Ref upd(PyObject_GetAttr(base, n->update));
    if (!upd) return nullptr;
    PyObject* args[] = {inst, arg};
    Ref result(py_call(PyObject_Vectorcall(upd.get(), args, arg != nullptr ? 2 : 1, nullptr)));
    if (!result) return nullptr;
    upd = Ref();
    // if result == App.PreprocessingAI.PS_DONE: return App.PreprocessingAI.PS_NORMAL
    {
        Ref done(opt_ps(n, n->ps_done));
        if (!done) return nullptr;
        const int eq = compare_owned(Ref(Py_NewRef(result.get())), std::move(done), Py_EQ);
        if (eq < 0) return nullptr;
        if (eq) return opt_ps(n, n->ps_normal);
    }
    return result.steal();
}

// The step under `with frame_profiler.scope("ai.avoid"):` while
// `frame_profiler._enabled` (read at call time) is true; with the profiler
// off, no scope at all (our design: the off path's generator did nothing).
// `base` is the type's `_dauntless_avoid_base`, held by the caller (as the
// enclosing scope's cell held it).
PyObject* phased_update(const Names* n, PyObject* inst, PyObject* base, PyObject* arg) {
    PyObject* fp = held_module(&g_frame_profiler, "engine.core.frame_profiler");
    if (fp == nullptr) return nullptr;
    int on;
    {
        Ref e(PyObject_GetAttr(fp, n->enabled));
        if (!e) return nullptr;
        on = PyObject_IsTrue(e.get());
        if (on < 0) return nullptr;
    }
    if (!on) return phased_update_body(n, inst, base, arg);
    // with frame_profiler.scope("ai.avoid"):  (BEFORE_WITH's order: the
    // manager, __enter__, __exit__, then __enter__ called)
    Ref cm;
    {
        Ref scope(PyObject_GetAttr(fp, n->scope));
        if (!scope) return nullptr;
        cm = Ref(py_call(PyObject_CallOneArg(scope.get(), n->ai_avoid)));
        if (!cm) return nullptr;
    }
    Ref enter(PyObject_GetAttr(cm.get(), n->enter));
    if (!enter) return nullptr;
    Ref exit(PyObject_GetAttr(cm.get(), n->exit));
    if (!exit) return nullptr;
    {
        Ref r(py_call(PyObject_CallNoArgs(enter.get())));
        if (!r) return nullptr;
    }
    enter = Ref();
    Ref result(phased_update_body(n, inst, base, arg));
    if (result) {
        PyObject* args[] = {Py_None, Py_None, Py_None};
        Ref r(py_call(PyObject_Vectorcall(exit.get(), args, 3, nullptr)));
        if (!r) return nullptr;
        return result.steal();
    }
    // The body raised: __exit__(type, value, tb) with the exception being
    // handled (WITH_EXCEPT_START); a true answer swallows it, and the body
    // then falls off its end (None).
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    Ref type(t), exc(v), trace(tb != nullptr ? tb : Py_NewRef(Py_None));
    if (tb != nullptr && PyException_SetTraceback(exc.get(), tb) < 0) return nullptr;
    Ref r(while_handling(exc.get(), [&]() -> PyObject* {
        PyObject* args[] = {type.get(), exc.get(), trace.get()};
        return py_call(PyObject_Vectorcall(exit.get(), args, 3, nullptr));
    }));
    if (!r) return nullptr;
    const int swallow = PyObject_IsTrue(r.get());
    if (swallow < 0) return nullptr;
    if (swallow) Py_RETURN_NONE;
    PyErr_Restore(type.steal(), exc.steal(), tb != nullptr ? trace.steal() : nullptr);
    return nullptr;
}

// `PhasedAvoidObstacles.GetNextUpdateTime(inst)` with no frame of ours:
// `_dauntless_avoid_next` (the SDK's, captured at class build; None reads
// 0.0), then the first-call-only phase latch in the instance's __dict__.
// `next_fn` (None or a callable) is held by the caller. Owned.
PyObject* phased_next(const Names* n, PyObject* inst, PyObject* next_fn) {
    Ref delay(next_fn != Py_None ? py_call(PyObject_CallOneArg(next_fn, inst))
                                 : Py_NewRef(n->fzero));
    if (!delay) return nullptr;
    Ref state(PyObject_GetAttr(inst, n->dict));
    if (!state) return nullptr;
    {
        Ref applied(dict_get(state.get(), n->phase_applied, nullptr, n));
        if (!applied) return nullptr;
        const int t = PyObject_IsTrue(applied.get());
        if (t < 0) return nullptr;
        if (t) return delay.steal();
    }
    if (PyObject_SetItem(state.get(), n->phase_applied, Py_True) < 0) return nullptr;
    state = Ref();
    Ref factor(phase_factor(n, inst));
    if (!factor) return nullptr;
    return PyNumber_Multiply(delay.get(), factor.get());
}

// Which of our kinds a preprocessing instance is, for the walk's step.
enum class PreKind { kNone, kManagePower, kPhased };

// The instance's kind by its type's flags (raw type lookups: nothing runs).
// For kPhased, `base` and `next` hold the type's `_dauntless_avoid_base` and
// `_dauntless_avoid_next` (None when the latter is absent), owned, taken at
// the decision so a later Python call cannot free them under the walk.
PreKind pre_kind(const Names* n, PyObject* inst, Ref* base, Ref* next) {
    PyTypeObject* tp = Py_TYPE(inst);
    PyObject* wk = _PyType_Lookup(tp, n->walk_kind);  // borrowed
    if (wk != nullptr && PyUnicode_Check(wk) && PyUnicode_Compare(wk, n->manage_power) == 0)
        return PreKind::kManagePower;
    PyObject* b = _PyType_Lookup(tp, n->avoid_base);  // borrowed
    if (b == nullptr) return PreKind::kNone;
    PyObject* nx = _PyType_Lookup(tp, n->avoid_next);  // borrowed
    *base = Ref(Py_NewRef(b));
    *next = Ref(Py_NewRef(nx != nullptr ? nx : Py_None));
    return PreKind::kPhased;
}

// Is `method` the str "Update"? (getattr's name: a str equal to it.)
bool is_update_method(const Names* n, PyObject* method) {
    return PyUnicode_Check(method) && PyUnicode_Compare(method, n->update) == 0;
}

// ── _tick_preprocessing's Python arms (Stage 5c Task 6, plan P11) ─────────
// The core (ai_walk.cc) runs the body; these are its ops. `inst` / `method`
// are the visit's locals (THE VISIT LOCALS), never re-read from the node.

// The SelectTarget gate asked of Python, the `select_target_init` op:
// `if callable(getattr(inst, "DamageEvent", None)) and getattr(inst,
// "pCodeAI", None) is not None: _ensure_select_target_initialized(inst)`.
// Stage 5c Task 4 (spec R14; our design): the core asks only while the
// row's class flag for this instance is not 0 and not latched; a flag-1
// instance whose sentinel reads true is latched here, and while latched the
// core reads nothing. Stage 5a Task 3: the callee's first statement, `if
// getattr(inst, "_dauntless_codeaiset_done", False): return`, is decided
// here; the body stays Python and is called by name when the gate passes.
// Owned None.
PyObject* select_target_impl(const Ctx& c, PyObject* ai, PyObject* inst) {
    const Names* n = c.n;
    long long h = 0;
    int pre_row = memo_row(kArityCache, n, ai, &h);
    if (pre_row < 0) return nullptr;
    std::int64_t damage_flag = -1;  // -1: the row does not decide
    if (pre_row) {
        const dauntless::combat::AiNodeRow* r = memo_node(h);
        if (r != nullptr && r->ain_pre_inst_set && r->ain_pre_inst_addr == addr_of(inst)) {
            damage_flag = r->ain_pre_inst_damage_event;
            if (damage_flag != 1) damage_flag = -1;
        }
    }
    int go;
    {
        Ref de(getattr_or(inst, n->damage_event, Py_None));
        if (!de) return nullptr;
        go = PyCallable_Check(de.get());
    }
    if (go) {
        Ref pc(getattr_or(inst, n->pcodeai, Py_None));
        if (!pc) return nullptr;
        go = pc.get() != Py_None;
    }
    if (go) {
        Ref done(getattr_or(inst, n->codeaiset_done, Py_False));
        if (!done) return nullptr;
        const int t = PyObject_IsTrue(done.get());
        if (t < 0) return nullptr;
        go = !t;
        if (t && damage_flag == 1) {
            // Latch: the row is looked up again (the reads above may have
            // run Python) and still names this instance.
            const int again = memo_row(kArityCache, n, ai, &h);
            if (again < 0) return nullptr;
            const dauntless::combat::AiNodeRow* r = again ? memo_node(h) : nullptr;
            if (r != nullptr && r->ain_pre_inst_addr == addr_of(inst) &&
                r->ain_pre_inst_damage_event == 1) {
                try {
                    dauntless::combat::mirror().set_i(
                        h, dauntless::combat::Field::ain_select_latched, 1);
                } catch (const std::exception&) {
                    // A stale handle: not latched; the gate runs again.
                }
            }
        }
    }
    if (go) {
        Ref fn(load_global(c.g, n->ensure_select));
        if (!fn) return nullptr;
        Ref r(py_call(PyObject_CallOneArg(fn.get(), inst)));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

// The arity statement, the `arity_probe` op (the core proved no hit):
//     cache = getattr(ai, "_preprocess_arity_cache", None)
//     if cache is None or cache[0] is not inst or cache[1] != method:
//         <probe>; ai._preprocess_arity_cache = (inst, method, arity)
//         cache = ai._preprocess_arity_cache
//     arity = cache[2]
// The row arm (Stage 5c Task 4, spec R8; our design): the view's entry is
// the row's, so `cache[0] is not inst` is the recorded address against
// inst's (the keep holds the instance) and, for an exact str method,
// `cache[1] != method` is the recorded name id against ain_pre_method_id,
// the mirrored `_preprocessing_method`'s id. That id is the LOCAL
// `method`'s only while the node's `_preprocessing_method` is still that
// very object (an earlier op may have run Python that rebound it: Task 4
// fix round 1), so the row arm is taken only then (method_is_current).
// Any other method, or no row: the attribute and Python's comparisons.
// *arity: the arity (an exact int within int64: a probe's count, or a
// stored entry's). 0 / -1.
int arity_impl(const Ctx& c, PyObject* ai, PreFrame& f, std::int64_t* arity) {
    const Names* n = c.n;
    long long h = 0;
    int miss = -1;
    int pre_row = PyUnicode_CheckExact(f.method.get()) ? memo_row(kArityCache, n, ai, &h) : 0;
    if (pre_row < 0) return -1;
    if (pre_row) {
        const int current = method_is_current(n, ai, h, f.method.get());
        if (current < 0) return -1;
        pre_row = current;
    }
    if (pre_row) {
        const dauntless::combat::AiNodeRow* r = memo_node(h);
        if (r != nullptr) {
            miss = !(r->ain_arity_set && r->ain_arity_inst_addr == addr_of(f.inst.get()) &&
                     r->ain_pre_method_id >= 0 && r->ain_arity_method_id == r->ain_pre_method_id);
            if (!miss) {
                Ref v(PyLong_FromLongLong(r->ain_arity));
                if (!v) return -1;
                f.arity = std::move(v);
            }
        }
    }
    if (miss < 0) {
        f.cache = Ref(getattr_or(ai, n->arity_cache, Py_None));
        if (!f.cache) return -1;
        miss = f.cache.get() == Py_None;
        if (!miss) {
            Ref c0(subscript(f.cache.get(), 0, n->zero));
            if (!c0) return -1;
            miss = c0.get() != f.inst.get();
        }
        if (!miss) {
            Ref c1(subscript(f.cache.get(), 1, n->one));
            if (!c1) return -1;
            miss = compare_owned(std::move(c1), Ref(Py_NewRef(f.method.get())), Py_NE);
            if (miss < 0) return -1;
        }
    }
    if (miss) {
        // bound = getattr(inst, method)
        if (bind_method(f) < 0) return -1;
        // try: ... except (TypeError, ValueError): arity = 0
        if (arity_try(c, f) < 0) {
            if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
                !PyErr_ExceptionMatches(PyExc_ValueError))
                return -1;
            PyErr_Clear();
            f.arity = Ref(Py_NewRef(n->zero));
        }
        // ai._preprocess_arity_cache = (inst, method, arity)
        // cache = ai._preprocess_arity_cache
        // Stage 5c Task 4 (spec R8; our design): straight into the row, by
        // ArityCacheField._write's rule, when memo_row admits the node, the
        // method is an exact str that is still the node's
        // `_preprocessing_method` object (so the mirrored ain_pre_method_id
        // is its id; the probe above ran Python) and the arity an exact int
        // within int64; the read back is then the arity just written.
        // Otherwise both statements go through the attribute.
        int wrote = 0;
        long long ar = 0;
        if (PyUnicode_CheckExact(f.method.get()) && exact_int64(f.arity.get(), &ar)) {
            const int row = memo_row(kArityCache, n, ai, &h);
            if (row < 0) return -1;
            const dauntless::combat::AiNodeRow* r = row ? memo_node(h) : nullptr;
            const int current = r != nullptr ? method_is_current(n, ai, h, f.method.get()) : 0;
            if (current < 0) return -1;
            if (current && r->ain_pre_method_id >= 0) {
                namespace cb = dauntless::combat;
                const std::int64_t method_id = r->ain_pre_method_id;
                try {
                    cb::mirror().set_i(h, cb::Field::ain_arity_inst_addr, addr_of(f.inst.get()));
                    cb::mirror().set_i(h, cb::Field::ain_arity_method_id, method_id);
                    cb::mirror().set_i(h, cb::Field::ain_arity, ar);
                    cb::mirror().set_i(h, cb::Field::ain_arity_set, 1);
                } catch (const std::exception& e) {
                    PyErr_Format(PyExc_ValueError, "aitree: the arity cache's row: %s",
                                 e.what());
                    return -1;
                }
                if (set_keep(ai, n->arity_cache_keep, f.inst.get()) < 0) return -1;
                wrote = 1;
            }
        }
        if (wrote) {
            f.cache = Ref();    // the arity is f.arity; no stale entry is read
        } else {
            {
                Ref t(PyTuple_Pack(3, f.inst.get(), f.method.get(), f.arity.get()));
                if (!t) return -1;
                if (PyObject_SetAttr(ai, n->arity_cache, t.get()) < 0) return -1;
            }
            {
                Ref v(PyObject_GetAttr(ai, n->arity_cache));
                if (!v) return -1;
                f.cache = std::move(v);
            }
        }
    }
    // arity = cache[2] (a row hit read it above)
    if (f.cache) {
        Ref v(subscript(f.cache.get(), 2, n->two));
        if (!v) return -1;
        f.arity = std::move(v);
    }
    long long out = 0;
    if (!exact_int64(f.arity.get(), &out)) {
        PyErr_Format(PyExc_TypeError,
                     "aitree: a preprocessor arity must be an int within int64, not %.200s",
                     Py_TYPE(f.arity.get())->tp_name);
        return -1;
    }
    *arity = out;
    return 0;
}

// _tick_preprocessing's due arm, the `preprocess_step` op (P11), from
// `bound = getattr(inst, method)` to `_note_due(ai._next_update_time)`,
// then the PS_* tests on the raw result (ps_decision). 0 / -1.
int preprocess_step_impl(const Ctx& c, PyObject* ai, PyObject* gt, PreFrame& f,
                         std::int64_t arity, std::int64_t* decision) {
    const Names* n = c.n;
    // Stage 5a Task 5: our two preprocessor kinds (see pre_kind). The
    // method must be "Update"; ManagePower also needs both methods
    // un-shadowed, phased avoidance each one for its own half.
    Ref avoid_base, avoid_next;
    PreKind kind = is_update_method(n, f.method.get())
                       ? pre_kind(n, f.inst.get(), &avoid_base, &avoid_next)
                       : PreKind::kNone;
    bool fast_update = false;
    if (kind == PreKind::kManagePower) {
        for (PyObject* name : {n->update, n->get_next_update_time}) {
            const int own = in_own_dict(f.inst.get(), name, n);
            if (own < 0) return -1;
            if (own) kind = PreKind::kNone;
        }
        fast_update = kind == PreKind::kManagePower;
    } else if (kind == PreKind::kPhased) {
        const int own = in_own_dict(f.inst.get(), n->update, n);
        if (own < 0) return -1;
        fast_update = !own;
    }
    // bound = getattr(inst, method): only for a step that calls it (the
    // lookup runs nothing for our kinds' un-shadowed methods)
    if (!fast_update && bind_method(f) < 0) return -1;
    // if arity >= 1: result = _run_script_step(ai, lambda: bound(game_time + 1.0))
    // else:          result = _run_script_step(ai, bound)
    // Stage 5a Task 4: the call is made here, under the script-step
    // policy; `game_time + 1.0` sits inside the guarded region, as it
    // did inside the lambda. The arity is an exact int (arity_impl).
    if (kind == PreKind::kManagePower) {
        // ManagePower.Update: `return App.PreprocessingAI.PS_NORMAL`.
        Ref v(opt_ps(n, n->ps_normal));
        if (!v) return -1;
        f.result = std::move(v);
    } else {
        PyObject* raw;
        Ref arg;
        if (arity >= 1) {
            arg = Ref(add_obj(gt, n->fone));
            if (!arg) {
                raw = nullptr;
            } else if (fast_update) {
                raw = phased_update(n, f.inst.get(), avoid_base.get(), arg.get());
            } else {
                raw = py_call(PyObject_CallOneArg(f.bound.get(), arg.get()));
            }
        } else if (fast_update) {
            raw = phased_update(n, f.inst.get(), avoid_base.get(), nullptr);
        } else {
            raw = py_call(PyObject_CallNoArgs(f.bound.get()));
        }
        Ref v(script_step_result(c, ai, raw));
        if (!v) return -1;
        f.result = std::move(v);
    }
    // if result is None: result = PS_NORMAL
    if (f.result.get() == Py_None) {
        Ref v(load_global(c.g, n->ps_normal));
        if (!v) return -1;
        f.result = std::move(v);
    }
    // ai._last_preprocess_status = result
    if (owned_set(ai, n->last_preprocess_status, f.result.get()) < 0) return -1;
    // _sync_fire_script_target_subsystem(inst)
    // Stage 5a Task 3: the callee's first two statements decided here
    // (`hasattr(inst, "lWeapons")`, then `"idTargetedSubsystem" in
    // getattr(inst, "__dict__", {})`); the body stays Python.
    {
        int go;
        {
            PyObject* w = nullptr;
            go = lookup_attr(f.inst.get(), n->lweapons, &w);
            Py_XDECREF(w);
            if (go < 0) return -1;
        }
        if (go) {
            Ref empty(PyDict_New());
            if (!empty) return -1;
            Ref d(getattr_or(f.inst.get(), n->dict, empty.get()));
            if (!d) return -1;
            go = PySequence_Contains(d.get(), n->id_targeted_sub);
            if (go < 0) return -1;
        }
        if (go) {
            Ref fn(load_global(c.g, n->sync_fire));
            if (!fn) return -1;
            Ref r(py_call(PyObject_CallOneArg(fn.get(), f.inst.get())));
            if (!r) return -1;
        }
    }
    // Stage 5a Task 5: ManagePower's GetNextUpdateTime is 3.0; phased
    // avoidance's (un-shadowed, looked at now: the step may have written
    // the instance's dict) is phased_next. Otherwise:
    // next_update_fn = getattr(inst, "GetNextUpdateTime", None)
    // nxt = next_update_fn() if callable(next_update_fn) else None
    bool fast_next = kind == PreKind::kManagePower;
    if (kind == PreKind::kPhased) {
        const int own = in_own_dict(f.inst.get(), n->get_next_update_time, n);
        if (own < 0) return -1;
        fast_next = !own;
    }
    if (kind == PreKind::kManagePower) {
        f.nxt = Ref(Py_NewRef(n->fthree));
    } else if (fast_next) {
        Ref v(phased_next(n, f.inst.get(), avoid_next.get()));
        if (!v) return -1;
        f.nxt = std::move(v);
    } else {
        {
            Ref v(getattr_or(f.inst.get(), n->get_next_update_time, Py_None));
            if (!v) return -1;
            f.next_update_fn = std::move(v);
        }
        Ref v(PyCallable_Check(f.next_update_fn.get())
                  ? py_call(PyObject_CallNoArgs(f.next_update_fn.get()))
                  : Py_NewRef(Py_None));
        if (!v) return -1;
        f.nxt = std::move(v);
    }
    // interval = float(nxt) if nxt is not None else 0.0
    {
        Ref v(f.nxt.get() != Py_None ? py_float(f.nxt.get()) : Py_NewRef(n->fzero));
        if (!v) return -1;
        f.interval = std::move(v);
    }
    // ai._next_update_time = game_time + interval
    {
        Ref v(add_obj(gt, f.interval.get()));
        if (!v) return -1;
        if (owned_set(ai, n->next_update_time, v.get()) < 0) return -1;
    }
    // _note_due(ai._next_update_time)
    if (note_due_attr_stmt(c, ai) < 0) return -1;
    // the PS_* mapping's tests on `result` (its writes are the core's)
    return ps_decision(c, f.result.get(), decision);
}

// ── the handler kind of a node type (Stage 5a Task 6a, spec R9) ───────────
// Our design. A node's kind is the first stock node class of
// engine.appc.ai its type subclasses, in `_resolve_dispatch`'s order
// (BuilderAI, PreprocessingAI, ConditionalAI, PriorityListAI, SequenceAI,
// RandomAI, PlainAI; `issubclass`, PyObject_IsSubclass), decided once per
// type and cached: kNotStock for a type that subclasses none of them (a
// test type), which alone is dispatched through `_DISPATCH_BY_TYPE` /
// `_resolve_dispatch`. A handler put in `_DISPATCH_BY_TYPE` for a stock
// type is not looked at. The cache holds a strong reference to each type
// (5a spec R9): `aitree_kind_cache_clear()` drops them (the test reset).
struct StockClass {
    const char* name;
    int kind;
};
constexpr StockClass kStockClasses[] = {
    {"BuilderAI", kBuilder},       {"PreprocessingAI", kPreprocessing},
    {"ConditionalAI", kConditional}, {"PriorityListAI", kPriorityList},
    {"SequenceAI", kSequence},     {"RandomAI", kRandom},
    {"PlainAI", kPlain},
};
constexpr std::size_t kStockCount = sizeof(kStockClasses) / sizeof(kStockClasses[0]);
PyObject* g_stock_classes[kStockCount] = {};  // held for good
std::unordered_map<PyObject*, int>* g_kind_cache = nullptr;  // type (owned) -> kind

// The stock classes, imported once. 0, or -1 with an error (tried again
// next time).
int load_stock_classes() {
    if (g_stock_classes[kStockCount - 1] != nullptr) return 0;
    Ref mod(PyImport_ImportModule("engine.appc.ai"));
    if (!mod) return -1;
    PyObject* got[kStockCount] = {};
    for (std::size_t i = 0; i < kStockCount; ++i) {
        PyObject* cls = PyObject_GetAttrString(mod.get(), kStockClasses[i].name);
        if (cls != nullptr && !PyType_Check(cls)) {
            Py_DECREF(cls);
            cls = nullptr;
            PyErr_Format(PyExc_TypeError, "aitree: engine.appc.ai.%s is not a type",
                         kStockClasses[i].name);
        }
        if (cls == nullptr) {
            for (std::size_t k = 0; k < i; ++k) Py_DECREF(got[k]);
            return -1;
        }
        got[i] = cls;
    }
    for (std::size_t i = 0; i < kStockCount; ++i) g_stock_classes[i] = got[i];
    return 0;
}

// `type`'s handler kind (kNotStock for none), or -1 with an error set.
int kind_of(PyObject* type) {
    if (g_kind_cache != nullptr) {
        auto it = g_kind_cache->find(type);
        if (it != g_kind_cache->end()) return it->second;
    }
    if (load_stock_classes() < 0) return -1;
    int kind = kNotStock;
    for (std::size_t i = 0; i < kStockCount; ++i) {
        const int r = PyObject_IsSubclass(type, g_stock_classes[i]);
        if (r < 0) return -1;
        if (r) {
            kind = kStockClasses[i].kind;
            break;
        }
    }
    if (g_kind_cache == nullptr) g_kind_cache = new std::unordered_map<PyObject*, int>();
    if (g_kind_cache->emplace(type, kind).second) Py_INCREF(type);
    return kind;
}

// Drop every cached type (the map emptied first: a release may run Python).
void kind_cache_clear() {
    if (g_kind_cache == nullptr || g_kind_cache->empty()) return;
    std::unordered_map<PyObject*, int> old;
    old.swap(*g_kind_cache);
    for (auto& entry : old) Py_DECREF(entry.first);
}

// ── THE ROW TABLE (native App layer Stage 5c Task 1, spec R4; our design) ──
// From an AiNode or Condition row's handle back to its Python object, for
// the bridge code. Since Stage 7e Task 3 it is THE ROW OBJECT TABLE
// (combat_write_apply.h), the one native handle -> object weak table every
// row kind shares, filled at registration (native_combat._register_row): an
// AI row costs one weakref, not two. Weak, not the row's py_id: a row whose
// object died waits for the drain (spec R3), and the mirror cannot tell. A
// live row whose referent is gone is a bug (RuntimeError); a stale handle,
// a row of another kind, or a live row the table was never told of, is a
// ValueError. combat_unregister empties a freed row's entry;
// combat_rows_clear() (native_combat.forget_rows) empties them all.

// Whether `h` is a live AiNode or Condition row.
bool is_ai_row(std::int64_t h) {
    namespace cb = dauntless::combat;
    return cb::mirror().ai_node(h) != nullptr || cb::mirror().condition(h) != nullptr;
}

PyObject* live_object(std::int64_t h) {
    const rowobj::Entry* e = is_ai_row(h) ? rowobj::entry(h) : nullptr;
    if (e == nullptr) {
        PyErr_Format(PyExc_ValueError, "aitree: stale or unknown AI row handle %lld",
                     static_cast<long long>(h));
        return nullptr;
    }
    // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
    PyObject* o = PyWeakref_GetObject(e->ref);  // borrowed
    if (o == nullptr) return nullptr;
    if (o == Py_None) {
        PyErr_Format(PyExc_RuntimeError, "aitree: row %lld is live but its object is gone",
                     static_cast<long long>(h));
        return nullptr;
    }
    return Py_NewRef(o);
}

// The ai_driver global naming kind `kind`'s forwarder (`_tick_plain`, ...).
PyObject* tick_name_of(const Names* n, int kind) {
    switch (kind) {
        case kPlain: return n->tick_plain;
        case kPriorityList: return n->tick_priority_list;
        case kSequence: return n->tick_sequence;
        case kRandom: return n->tick_random;
        case kConditional: return n->tick_conditional;
        case kPreprocessing: return n->tick_preprocessing;
        case kBuilder: return n->tick_builder;
        default: return nullptr;
    }
}

// ── HostBridge's ops (THE BRIDGE above; Stage 5c Task 5) ──────────────────
// Each op: the P3 pin step, then the Python arm in the oracle's statement
// order, the node fetched by handle (R4). 0, or -1 with a Python error.

int HostBridge::init(int known) {
    DAUNTLESS_REQUIRE_GIL("aitree HostBridge::init");
    if (known >= 0) {
        breakdown_ = known != 0;
        return 0;
    }
    if (c_.g == nullptr) return 0;
    Ref bd(load_global(c_.g, c_.n->ai_breakdown));
    if (!bd) return -1;
    breakdown_ = bd.get() != Py_None;
    return 0;
}

// A handler's result as the walk's status (P19): an exact int within int64,
// else TypeError naming the handler. 0 / -1.
int status_of(PyObject* result, PyObject* handler, std::int64_t* status) {
    if (PyLong_CheckExact(result)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(result, &overflow);
        if (v == -1 && PyErr_Occurred()) return -1;
        if (overflow == 0) {
            *status = v;
            return 0;
        }
    }
    PyErr_Format(PyExc_TypeError,
                 "aitree: the AI handler %R returned %.200s, not an int within int64 "
                 "(plan P19)",
                 handler, Py_TYPE(result)->tp_name);
    return -1;
}

int HostBridge::foreign(std::int64_t node, double, std::int64_t* status) {
    OpScope op;
    if (pin_held() < 0) return -1;
    const Names* n = c_.n;
    struct Frame {
        Ref ai, node_type, handler;
        void release() {
            node_type = Ref();
            handler = Ref();
        }
        ~Frame() { release(); }
    } f;
    f.ai = Ref(live_object(node));
    if (!f.ai) return -1;
    // node_type = type(ai)
    f.node_type = Ref(Py_NewRef(reinterpret_cast<PyObject*>(Py_TYPE(f.ai.get()))));
    // handler = _DISPATCH_BY_TYPE.get(node_type, _UNRESOLVED)
    {
        Ref table(load_global(c_.g, n->dispatch_by_type));
        if (!table) return -1;
        Ref unresolved(load_global(c_.g, n->unresolved));
        if (!unresolved) return -1;
        Ref v(dict_get(table.get(), f.node_type.get(), unresolved.get(), n));
        if (!v) return -1;
        table = Ref();
        unresolved = Ref();
        f.handler = std::move(v);
    }
    // if handler is _UNRESOLVED:
    //     handler = _DISPATCH_BY_TYPE[node_type] = _resolve_dispatch(node_type)
    {
        bool unresolved;
        {
            Ref u(load_global(c_.g, n->unresolved));
            if (!u) return -1;
            unresolved = f.handler.get() == u.get();
        }
        if (unresolved) {
            Ref v;
            {
                Ref fn(load_global(c_.g, n->resolve_dispatch));
                if (!fn) return -1;
                v = Ref(py_call(PyObject_CallOneArg(fn.get(), f.node_type.get())));
                if (!v) return -1;
            }
            f.handler = Ref(Py_NewRef(v.get()));
            Ref table(load_global(c_.g, n->dispatch_by_type));
            if (!table) return -1;
            if (PyObject_SetItem(table.get(), f.node_type.get(), v.get()) < 0) return -1;
        }
    }
    // if handler is None: return ai._status
    if (f.handler.get() == Py_None) {
        Ref st(owned_get(f.ai.get(), n->status));
        if (!st) return -1;
        return status_of(st.get(), Py_None, status);
    }
    // if _AI_BREAKDOWN is not None: return _timed_dispatch(handler, ai, game_time)
    Ref r;
    if (breakdown_) {
        Ref fn(load_global(c_.g, n->timed_dispatch));
        if (!fn) return -1;
        r = Ref(call3(fn.get(), f.handler.get(), f.ai.get(), gt_));
    } else {
        // return handler(ai, game_time)
        r = Ref(call2(f.handler.get(), f.ai.get(), gt_));
    }
    if (!r) return -1;
    return status_of(r.get(), f.handler.get(), status);
}

int HostBridge::timed(std::int64_t node, aw::NodeKind kind, double, std::int64_t* status) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // return _timed_dispatch(handler, ai, game_time): a stock kind's handler
    // is the ai_driver global `_tick_<kind>` (its forwarder), read by name
    // here (a diagnostic path, aitree.h).
    Ref h(load_global(c_.g, tick_name_of(c_.n, static_cast<int>(kind))));
    if (!h) return -1;
    Ref fn(load_global(c_.g, c_.n->timed_dispatch));
    if (!fn) return -1;
    Ref r(call3(fn.get(), h.get(), ai.get(), gt_));
    if (!r) return -1;
    return status_of(r.get(), h.get(), status);
}

int HostBridge::activation_hook(std::int64_t node, bool activated) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // self._on_activated() / self._on_deactivated()   (Python's own method
    // lookup: a subclass's hook is called; ConditionalAI's is the
    // conditions' SetActive / Activate)
    Ref r(py_call(PyObject_CallMethodNoArgs(ai.get(), activated ? c_.n->on_activated
                                                               : c_.n->on_deactivated)));
    return r ? 0 : -1;
}

// ── Stage 9+10 Task B1: the activation edges' ops (spec §5.2 B-E1/E3) ──

// `cond.SetActive()` / `cond.SetInactive()`: Python's own method lookup (a
// condition class with its own; cond_hook 2).
int HostBridge::condition_activate(std::int64_t cond, bool on) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref o(live_object(cond));
    if (!o) return -1;
    static PyObject* const set_active = PyUnicode_InternFromString("SetActive");
    static PyObject* const set_inactive = PyUnicode_InternFromString("SetInactive");
    if (set_active == nullptr || set_inactive == nullptr) return -1;
    Ref r(py_call(PyObject_CallMethodNoArgs(o.get(), on ? set_active : set_inactive)));
    return r ? 0 : -1;
}

// ConditionScript.SetActive / SetInactive's tail, after the core wrote
// `_active` (the deleted Python body, statement for statement):
//   inst = self._instance       # owned kept field: read once
//   activate = getattr(inst, "Activate", None) if inst else None
//   if callable(activate):
//       try: activate()
//       except Exception as _e: dev_mode.log_swallowed("condition Activate", _e)
// A BaseException that is not an Exception propagates; `log_swallowed` is
// looked up on engine.dev_mode at the call (a test may replace it).
// The tail after `inst` is read: `if inst`, the getattr, callable, the
// call under the swallow (also the binding's off-main path). 0 / -1.
// Accepted (B1 review N-2): the swallowed exception's traceback starts at
// the Activate frame; there is no ConditionScript.SetActive frame above it
// any more (dev-mode log text only).
int instance_hook_call(PyObject* inst_obj, bool on) {
    Ref inst(Py_NewRef(inst_obj));
    const int truth = PyObject_IsTrue(inst.get());
    if (truth < 0) return -1;
    if (truth == 0) return 0;
    static PyObject* const activate = PyUnicode_InternFromString("Activate");
    static PyObject* const deactivate = PyUnicode_InternFromString("Deactivate");
    if (activate == nullptr || deactivate == nullptr) return -1;
    Ref fn(getattr_or(inst.get(), on ? activate : deactivate, Py_None));
    if (!fn) return -1;
    if (!PyCallable_Check(fn.get())) return 0;
    Ref r(py_call(PyObject_CallNoArgs(fn.get())));
    if (r) return 0;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    Ref type(t), exc(v), trace(tb);
    if (tb != nullptr && PyException_SetTraceback(exc.get(), tb) < 0) return -1;
    Ref logged(while_handling(exc.get(), [&]() -> PyObject* {
        static PyObject* dev_mode = nullptr;
        if (dev_mode == nullptr) dev_mode = PyImport_ImportModule("engine.dev_mode");
        if (dev_mode == nullptr) return nullptr;
        Ref log(PyObject_GetAttrString(dev_mode, "log_swallowed"));
        if (!log) return nullptr;
        Ref what(PyUnicode_FromString(on ? "condition Activate" : "condition Deactivate"));
        if (!what) return nullptr;
        return py_call(PyObject_CallFunctionObjArgs(log.get(), what.get(), exc.get(), nullptr));
    }));
    return logged ? 0 : -1;
}

int HostBridge::condition_hook(std::int64_t cond, bool on) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref o(live_object(cond));
    if (!o) return -1;
    Ref inst(condition_edges::condition_instance(o.get(), cond));
    if (!inst) return -1;
    return instance_hook_call(inst.get(), on);
}

// `super(ConditionScript, cond).SetActive()` / `SetInactive()` (B1 review
// I-1): ConditionScript's super() target is not TGCondition's own (a patch
// on TGCondition, a mixin between them), so the old body's super() call is
// made in Python. Its result is discarded, as the old body discarded it.
int super_set_active(PyObject* cond, bool on) {
    PyObject* cs = condition_edges::condition_script_type();
    if (cs == nullptr) {
        PyErr_SetString(PyExc_SystemError,
                        "aitree: ConditionScript was not frozen (freeze_stock_hooks)");
        return -1;
    }
    static PyObject* const set_active = PyUnicode_InternFromString("SetActive");
    static PyObject* const set_inactive = PyUnicode_InternFromString("SetInactive");
    if (set_active == nullptr || set_inactive == nullptr) return -1;
    Ref sup(py_call(PyObject_CallFunctionObjArgs(reinterpret_cast<PyObject*>(&PySuper_Type),
                                                 cs, cond, nullptr)));
    if (!sup) return -1;
    Ref r(py_call(PyObject_CallMethodNoArgs(sup.get(), on ? set_active : set_inactive)));
    return r ? 0 : -1;
}

int HostBridge::condition_super(std::int64_t cond, bool on) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref o(live_object(cond));
    if (!o) return -1;
    return super_set_active(o.get(), on);
}

// ── Stage 9+10 Task B2: the focus edges' op (ai_walk.h THE FOCUS EDGES) ──

// Got: `got = getattr(inst, "GotFocus", None)`, `if callable(got):
// _run_script_step(node, got)` on capture `keep` (the instance the queue
// captured). Lost: lost_focus_call (the instance as it is now). Queue (a
// node the rows cannot describe): `inst = _focus_instance_of(node)`; None,
// or the node already pending, *captured -1; else captured.
int HostBridge::focus_hook(std::int64_t node, aw::FocusHook which, std::int64_t keep,
                           std::int64_t* captured) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    switch (which) {
        case aw::FocusHook::Got: {
            PyObject* held = focus_edges::capture_get(keep);
            if (held == nullptr) {
                PyErr_SetString(PyExc_SystemError, "aitree: a GotFocus without its capture");
                return -1;
            }
            Ref inst(Py_NewRef(held));
            Ref got(getattr_or(inst.get(), c_.n->got_focus, Py_None));
            if (!got) return -1;
            if (!PyCallable_Check(got.get())) return 0;
            Ref r(run_script_step(c_, ai.get(), got.get()));
            return r ? 0 : -1;
        }
        case aw::FocusHook::Lost:
            return lost_focus_call(c_, ai.get());
        case aw::FocusHook::Queue: {
            *captured = -1;
            Ref inst(focus_instance_of_impl(c_, ai.get()));
            if (!inst) return -1;
            if (inst.get() == Py_None || aw::pending_has(node)) return 0;
            *captured = focus_edges::capture_put(inst.get());
            return *captured < 0 ? -1 : 0;
        }
    }
    PyErr_SetString(PyExc_SystemError, "aitree: focus_hook was given an unknown arm");
    return -1;
}

// NOT an op: node `node`'s focus instance (the row says one is set, on a
// PlainAI / PreprocessingAI row) captured. focus_instance_of reads the
// owned fields' keeps there: no Python code runs.
std::int64_t HostBridge::focus_capture(std::int64_t node) {
    AllowPythonScope allow;  // THE CORE'S GUARD (Task B4): not an op
    DAUNTLESS_REQUIRE_GIL("aitree HostBridge::focus_capture");
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref inst(focus_instance_of_impl(c_, ai.get()));
    if (!inst) return -1;
    if (inst.get() == Py_None) {
        PyErr_SetString(PyExc_SystemError,
                        "aitree: the row names a focus instance the node does not have");
        return -1;
    }
    return focus_edges::capture_put(inst.get());
}

// A3 review M5: row `h`'s verdicts decided again from its classes as they
// are now (native_combat.refresh_verdicts(obj), which rewrites the row's
// verdicts and their tags).
int HostBridge::refresh_verdict(std::int64_t h) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref o(live_object(h));
    if (!o) return -1;
    PyObject* mod = combat_module();
    if (mod == nullptr) return -1;
    Ref fn(PyObject_GetAttrString(mod, "refresh_verdicts"));
    if (!fn) return -1;
    Ref r(py_call(PyObject_CallOneArg(fn.get(), o.get())));
    return r ? 0 : -1;
}

// R10, P20 (Task 8): the root's `<name>_keep` replaced by a tuple of its
// row list's members, the root itself left out (a root lists itself in
// `_active_nodes`: the self-reference would hand its death to the cyclic
// collector), as native_combat.RootNodeList's write does. The instance dict
// is written directly (the row is already written; the descriptor would
// write it again): replacing the old tuple releases the departed members
// here, at the store statement.
int HostBridge::store_root_keep(std::int64_t root, aw::RootList which) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(root));
    if (!ai) return -1;
    const dauntless::combat::AiNodeRow* r = dauntless::combat::mirror().ai_node(root);
    if (r == nullptr) {
        PyErr_SetString(PyExc_SystemError, "aitree: a root list's row is gone at its keep");
        return -1;
    }
    const bool focused = which == aw::RootList::Focused;
    const std::vector<std::int64_t>& hs = focused ? r->ain_focused : r->ain_active;
    Py_ssize_t count = 0;
    for (const std::int64_t h : hs) count += h != root;
    Ref keep(PyTuple_New(count));
    if (!keep) return -1;
    Py_ssize_t i = 0;
    for (const std::int64_t h : hs) {  // live_object runs no Python
        if (h == root) continue;
        PyObject* o = live_object(h);
        if (o == nullptr) return -1;
        PyTuple_SET_ITEM(keep.get(), i++, o);
    }
    Ref d(PyObject_GenericGetDict(ai.get(), nullptr));
    if (!d) return -1;
    return PyDict_SetItem(d.get(), focused ? c_.n->focused_keep : c_.n->active_keep, keep.get());
}

int HostBridge::observe_root(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    if (g_walk_observer == nullptr) return 0;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref fn(Py_NewRef(g_walk_observer));  // the call may clear the hook
    Ref r(py_call(PyObject_CallOneArg(fn.get(), ai.get())));
    return r ? 0 : -1;
}

// The pin step first (Task 7 review o4; every op's contract): what the core
// still holds unpinned -- a loop's list, the retain finds, a frame's later
// locals -- is pinned before a release below can run a finaliser. A frame
// released while an error unwinds the core takes that step with the error
// set aside (final review M2: its dict reads test PyErr_Occurred). The items
// are released even when the pin step failed (its error kept, theirs
// chained), so no pin leaks.
int HostBridge::unpin(std::span<const aw::PinRef> items, std::int64_t visit) {
    OpScope op;
    const int p = pin_held_keeping_error();
    const int r = release_frame(visit, items);
    return (p < 0 || r < 0) ? -1 : 0;
}

// ── Task 6: the leaf kinds' ops (plan P11). Each starts with the pin step
// (which captures the live visits' locals), then makes its arm's Python
// calls in the oracle's order. ──

int HostBridge::plain_step(std::int64_t node, double) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref r(plain_step_impl(c_, ai.get(), gt_));
    return r ? 0 : -1;
}

int HostBridge::preprocess_step(std::int64_t node, double, std::int64_t arity,
                                std::int64_t* result) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    PreFrame* f = visit_frame(node);
    if (f == nullptr) return -1;
    return preprocess_step_impl(c_, ai.get(), gt_, *f, arity, result);
}

int HostBridge::select_target_init(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    PreFrame* f = visit_frame(node);
    if (f == nullptr) return -1;
    Ref inst(Py_NewRef(f->inst.get()));
    Ref r(select_target_impl(c_, ai.get(), inst.get()));
    return r ? 0 : -1;
}

int HostBridge::arity_probe(std::int64_t node, std::int64_t* arity) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    PreFrame* f = visit_frame(node);
    if (f == nullptr) return -1;
    return arity_impl(c_, ai.get(), *f, arity);
}

int HostBridge::activate_builder(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // _activate_builder(ai): its body is C since Stage 9+10 Task B5
    // (ai_mutators.h), run directly: a patch of the ai_driver name is not
    // seen (as B3's `_memoisable_evalfunc`). Counted as the one Python call
    // the op made before (THE PYTHON CALL COUNT): its body calls the SDK's
    // BuilderCreateN functions.
    ++g_python_calls;
    return dauntless::host::ai_mutators::activate_builder(ai.get(), c_.g);
}

int HostBridge::retain_subtree_focus(std::int64_t node, std::vector<std::int64_t>* found) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    std::vector<Ref> keep;
    Ref r(retain_subtree_focus_impl(c_, ai.get(), found, &keep));
    return r ? 0 : -1;
}

int HostBridge::bad_ref(std::int64_t node, dauntless::combat::Field field) {
    namespace cb = dauntless::combat;
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    const Names* n = c_.n;
    if (field == cb::Field::ain_conditions) {
        // `c.GetStatus()` for the first member with no Condition row: None's
        // AttributeError, else R3's TypeError naming its type (P7).
        Ref conds(PyObject_GetAttr(ai.get(), n->conditions));
        if (!conds) return -1;
        Ref it(PyObject_GetIter(conds.get()));
        if (!it) return -1;
        for (;;) {
            Ref c(PyIter_Next(it.get()));
            if (!c) {
                if (PyErr_Occurred()) return -1;
                break;
            }
            if (c.get() == Py_None) {
                Ref m(PyObject_GetAttr(c.get(), n->get_status));
                if (!m) return -1;
            }
            std::int64_t h = -1;
            if (handle_of(c.get(), &h, /*condition=*/true) < 0) return -1;
        }
    } else {
        // `node.<field>` through Python, then the error Python's next read
        // of it raises: None's `_status` (AttributeError), or R3's
        // TypeError naming a row-less object's type (handle_of).
        PyObject* name = field == cb::Field::ain_contained       ? n->contained_ai
                         : field == cb::Field::ain_current_child ? n->current_child
                                                                  : nullptr;
        if (name == nullptr) {
            PyErr_Format(PyExc_SystemError, "aitree: bad_ref for an unexpected field %s",
                         cb::field_name(field));
            return -1;
        }
        Ref v(PyObject_GetAttr(ai.get(), name));
        if (!v) return -1;
        if (v.get() == Py_None) {
            Ref st(PyObject_GetAttr(v.get(), n->status));
            if (!st) return -1;
        } else {
            std::int64_t h = -1;
            if (handle_of(v.get(), &h) < 0) return -1;
        }
    }
    PyErr_Format(PyExc_RuntimeError,
                 "aitree: the AI walk's row for %.200s.%s disagrees with Python",
                 Py_TYPE(ai.get())->tp_name, cb::field_name(field));
    return -1;
}

// ── Task 7: the containers' ops (spec R7, R8; plan P14). Each starts with
// the pin step, then makes its arm's Python calls in the oracle's order. ──

int HostBridge::eval_conditional(std::int64_t node, std::span<const std::int64_t> statuses,
                                 std::int64_t* pre_fold) {
    OpScope op;
    if (pin_held() < 0) return -1;
    const Names* n = c_.n;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // args = [c.GetStatus() for c in ai._conditions]   (the core's reads:
    // each the Condition row's int, Stage 7c Task 3)
    Ref args(PyList_New(static_cast<Py_ssize_t>(statuses.size())));
    if (!args) return -1;
    for (std::size_t i = 0; i < statuses.size(); ++i) {
        PyObject* v = PyLong_FromLongLong(statuses[i]);
        if (v == nullptr) return -1;
        PyList_SET_ITEM(args.get(), static_cast<Py_ssize_t>(i), v);
    }
    // eval_fn = ai._evaluation_function   (its row address is the one the
    // core tested: no Python ran since; an OwnedKeptCallable since Stage 7c
    // Task 3, read as its descriptor reads it: the row's presence, then the
    // keep)
    Ref eval_fn(kept_value(ai.get(), node, dauntless::combat::Field::ain_eval_fn_set,
                           n->evaluation_function, n->evaluation_function_keep));
    if (!eval_fn) return -1;
    // ai._status = _eval_conditional(ai, eval_fn, args)
    Ref v(eval_impl(ai.get(), eval_fn.get(), args.get(), c_.g, n, /*row_tested=*/true));
    if (!v) return -1;
    eval_fn = Ref();
    args = Ref();
    long long x = 0;
    if (exact_int64(v.get(), &x)) {
        *pre_fold = x;
        return 0;
    }
    // An answer the int64 row cannot hold: the assignment itself, whose
    // descriptor raises as Python's `ai._status = ...` does.
    if (owned_set(ai.get(), n->status, v.get()) < 0) return -1;
    PyErr_Format(PyExc_SystemError,
                 "aitree: %.200s._status took a value its row cannot hold",
                 Py_TYPE(ai.get())->tp_name);
    return -1;
}

// `list(ai._ais)` for a Sequence / Random node with row `h`, made from the
// row as native_combat.OwnedChildList's read makes the tuple (Stage 7c Task
// 3): each handle's live object, each -2 the next member of the instance
// dict's `_ais_unnamed` side list, in order. No Python runs. A dict the C
// read cannot use, or a side list that is not a list: the attribute's own
// read (`list(ai._ais)`). Owned; nullptr with an error.
PyObject* ais_list(const Names* n, PyObject* ai, std::int64_t h) {
    namespace cb = dauntless::combat;
    const cb::AiNodeRow* r = cb::mirror().ai_node(h);
    PyObject* d = k1_built_dict(ai);
    PyObject* side = nullptr;
    if (r != nullptr && d != nullptr) {
        side = PyDict_GetItemWithError(d, n->ais_unnamed);   // borrowed
        if (side == nullptr && PyErr_Occurred()) return nullptr;
    }
    if (r == nullptr || d == nullptr || (side != nullptr && !PyList_Check(side))) {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        return PySequence_List(ais.get());
    }
    const std::vector<std::int64_t> ids = r->ain_ais;   // a copy: lookups below
    Ref side_ref(side != nullptr ? Py_NewRef(side) : nullptr);
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    Py_ssize_t k = 0;
    for (const std::int64_t t : ids) {
        Ref m;
        if (t == cb::kRefUnrepresentable) {
            if (side_ref && k < PyList_GET_SIZE(side_ref.get()))
                m = Ref(Py_NewRef(PyList_GET_ITEM(side_ref.get(), k)));
            else
                m = Ref(Py_NewRef(Py_None));
            ++k;
        } else {
            m = Ref(live_object(t));
            if (!m) return nullptr;
        }
        if (PyList_Append(out.get(), m.get()) < 0) return nullptr;
    }
    return out.steal();
}

int HostBridge::random_draw(std::int64_t node, std::int64_t* child) {
    OpScope op;
    if (pin_held() < 0) return -1;
    const Names* n = c_.n;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // if not ai._untried: ai._untried = list(ai._ais)
    {
        Ref u(PyObject_GetAttr(ai.get(), n->untried));
        if (!u) return -1;
        const int t = PyObject_IsTrue(u.get());
        if (t < 0) return -1;
        u = Ref();
        if (!t) {
            // list(ai._ais): `_ais` is owned (Stage 7c Task 3), built from
            // the row as its descriptor's read builds it (ais_list).
            Ref l(ais_list(n, ai.get(), node));
            if (!l) return -1;
            if (PyObject_SetAttr(ai.get(), n->untried, l.get()) < 0) return -1;
        }
    }
    // child = random.choice(ai._untried), drawn from the ONE game stream
    // (game_rng.h; C runtime phase 2 Task 4): CPython's choice, an index
    // randbelow(len) into the list, IndexError on an empty one.
    Ref c;
    {
        Ref u(PyObject_GetAttr(ai.get(), n->untried));
        if (!u) return -1;
        const Py_ssize_t len = PyObject_Length(u.get());
        if (len < 0) return -1;
        if (len == 0) {
            PyErr_SetString(PyExc_IndexError, "Cannot choose from an empty sequence");
            return -1;
        }
        const auto k = static_cast<Py_ssize_t>(
            dauntless::rng::game_stream().randbelow(static_cast<std::uint64_t>(len)));
        c = Ref(PySequence_GetItem(u.get(), k));
        if (!c) return -1;
    }
    // ai._untried.remove(child)
    {
        Ref u(PyObject_GetAttr(ai.get(), n->untried));
        if (!u) return -1;
        Ref r(py_call(PyObject_CallMethodOneArg(u.get(), n->remove, c.get())));
        if (!r) return -1;
    }
    // child._status = US_ACTIVE
    {
        Ref active(load_global(c_.g, n->us_active));
        if (!active) return -1;
        if (owned_set(c.get(), n->status, active.get()) < 0) return -1;
    }
    // ai._current_child = child   (the descriptor's store in C, M1)
    if (current_child_set(ai.get(), c.get()) < 0) return -1;
    // The local `child` the walk goes on with (R3: a row-less one raises).
    return handle_of(c.get(), child);
}

int HostBridge::child_entry(std::int64_t node, std::int64_t version, std::int64_t index,
                            std::int64_t* child, bool* end) {
    namespace cb = dauntless::combat;
    OpScope op;
    if (pin_held() < 0) return -1;
    const Names* n = c_.n;
    Ref ai(live_object(node));
    if (!ai) return -1;
    const cb::AiNodeRow* r = cb::mirror().ai_node(node);
    if (r == nullptr) {
        PyErr_SetString(PyExc_SystemError, "aitree: child_entry on a stale node row (R7)");
        return -1;
    }
    const bool priority =
        (r->ain_kind & 7) == static_cast<std::int64_t>(aw::NodeKind::PriorityList);
    Ref c;
    if (end != nullptr && r->ain_ais_version != version) {
        // A diverged loop (Stage 7c §5.4): the list it began on is the
        // stash its pin holds -- the content the rebind replaced. Its
        // entries were well formed when written (a PriorityList's are
        // (int, node) pairs: the unpack cannot fail); a -2 entry is the
        // next member of the stashed side list.
        const Stash* st = nullptr;
        if (g_list_pins != nullptr) {
            auto it = g_list_pins->find(version);
            if (it != g_list_pins->end() && it->second.stash.set) st = &it->second.stash;
        }
        if (st == nullptr) {
            PyErr_Format(PyExc_SystemError,
                         "aitree: %.200s's loop diverged with no stash of its list (R7)",
                         Py_TYPE(ai.get())->tp_name);
            return -1;
        }
        if (index < 0 || index >= static_cast<std::int64_t>(st->ids.size())) {
            *end = true;
            return 0;
        }
        *end = false;
        const std::int64_t t = st->ids[static_cast<std::size_t>(index)];
        if (t != cb::kRefUnrepresentable) {
            *child = t;
            return 0;
        }
        Py_ssize_t k = 0;
        for (std::int64_t i = 0; i < index; ++i)
            if (st->ids[static_cast<std::size_t>(i)] == cb::kRefUnrepresentable) ++k;
        if (st->unnamed == nullptr || !PyList_Check(st->unnamed) ||
            k >= PyList_GET_SIZE(st->unnamed)) {
            PyErr_Format(PyExc_SystemError,
                         "aitree: %.200s's stashed list has no member for its -2 entry (R7)",
                         Py_TYPE(ai.get())->tp_name);
            return -1;
        }
        c = Ref(Py_NewRef(PyList_GET_ITEM(st->unnamed, k)));
    } else {
        // The node's current `_ais`, read through the attribute as Python
        // reads it (a fresh tuple; Stage 7c Task 3): a loop step at a -2
        // entry (its version still the row's), or the Sequence's
        // `ai._ais[idx]` (an index the row could not serve).
        Ref l(PyObject_GetAttr(ai.get(), n->ais));
        if (!l) return -1;
        Ref item;
        if (end != nullptr) {
            // The list iterator's next: index `index` while it is in range,
            // else the end.
            const Py_ssize_t len = PyObject_Length(l.get());
            if (len < 0) return -1;
            if (index < 0 || index >= len) {
                *end = true;
                return 0;
            }
            *end = false;
        }
        // ai._ais[idx]
        Ref i(PyLong_FromLongLong(index));
        if (!i) return -1;
        item = Ref(PyObject_GetItem(l.get(), i.get()));
        if (!item) return -1;
        l = Ref();
        // `for _prio, child in ai._ais` unpacks a PriorityList's entry;
        // every other read takes the item.
        if (end != nullptr && priority) {
            Ref prio;
            if (unpack2(item.get(), &prio, &c) < 0) return -1;
        } else {
            c = std::move(item);
        }
    }
    return handle_of(c.get(), child);
}

// ── Task 8: the roster's ops (spec R11; our design). Each starts with the
// pin step, which fills the roster's held slots (THE ROSTER'S HELD SLOTS),
// then makes the oracle roster's Python calls for that statement. ──

// The slots of the roster running now, with its ship filled; nullptr with
// SystemError outside a roster.
RosterSlots* roster_slots() {
    RosterSlots* s = g_slots;
    if (s == nullptr || !s->f->ship) {
        PyErr_SetString(PyExc_SystemError, "aitree: a roster op outside the roster");
        return nullptr;
    }
    return s;
}

int HostBridge::get_ai(std::int64_t, std::int64_t* root) {
    OpScope op;
    if (pin_held() < 0) return -1;
    RosterSlots* s = roster_slots();
    if (s == nullptr) return -1;
    Frame& f = *s->f;
    // ai = ship.GetAI() if hasattr(ship, "GetAI") else None
    {
        PyObject* probe = nullptr;
        const int has = lookup_attr(f.ship.get(), c_.n->get_ai, &probe);
        if (has < 0) return -1;
        Py_XDECREF(probe);
        Ref value;
        if (has) {
            value = Ref(py_call(PyObject_CallMethodNoArgs(f.ship.get(), c_.n->get_ai)));
            if (!value) return -1;
        } else {
            value = Ref(Py_NewRef(Py_None));
        }
        f.ai = std::move(value);
    }
    if (f.ai.get() == Py_None) {
        *root = -1;
        return 0;
    }
    // The walk's handle for it (R3: TypeError naming a row-less one's type)
    return handle_of(f.ai.get(), root);
}

int HostBridge::root_done(std::int64_t, std::int64_t) {
    OpScope op;
    if (pin_held() < 0) return -1;
    RosterSlots* s = roster_slots();
    if (s == nullptr) return -1;
    Frame& f = *s->f;
    const Names* n = c_.n;
    // (the roster decided on the rows: `_done_event_fired` was clear and is
    // now set, and the ship's `ai_root` is still this root; Stage 9+10 Task
    // B4)
    // clear = getattr(ship, "ClearAI", None)
    // if callable(clear): clear()  else: fire_ai_done(ship, ai)
    {
        Ref value(getattr_or(f.ship.get(), n->clear_ai, Py_None));
        if (!value) return -1;
        f.clear = std::move(value);
    }
    if (PyCallable_Check(f.clear.get())) {
        Ref r(py_call(PyObject_CallNoArgs(f.clear.get())));
        return r ? 0 : -1;
    }
    Ref fn(load_global(c_.g, n->fire_ai_done));
    if (!fn) return -1;
    PyObject* a[2] = {f.ship.get(), f.ai.get()};
    Ref r(py_call(PyObject_Vectorcall(fn.get(), a, 2, nullptr)));
    return r ? 0 : -1;
}

// THE TREE DETACH's op (Stage 9+10 Task B4): `get_tree = getattr(root,
// "GetAllAIsInTree", None)`, `if not callable(get_tree): return` (1),
// `for node in get_tree()`: each node's handle (R3's TypeError for a
// row-less one). The returned list is released here: a member only it
// held (an override building nodes) is not kept to the loop (accepted:
// only a tree the rows cannot follow comes here).
int HostBridge::tree_nodes(std::int64_t root, std::vector<std::int64_t>* nodes) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(root));
    if (!ai) return -1;
    static PyObject* const get_all = PyUnicode_InternFromString("GetAllAIsInTree");
    if (get_all == nullptr) return -1;
    Ref get_tree(getattr_or(ai.get(), get_all, Py_None));
    if (!get_tree) return -1;
    if (!PyCallable_Check(get_tree.get())) return 1;
    Ref it;
    {
        Ref list(py_call(PyObject_CallNoArgs(get_tree.get())));
        if (!list) return -1;
        it = Ref(PyObject_GetIter(list.get()));
        if (!it) return -1;
    }
    while (PyObject* item = PyIter_Next(it.get())) {
        Ref node(item);
        std::int64_t h = -1;
        if (handle_of(node.get(), &h) < 0) return -1;
        nodes->push_back(h);
    }
    return PyErr_Occurred() ? -1 : 0;
}

// One host entry into the core (`body`, given the bridge and the game time
// as a double): Python would raise RecursionError on a cyclic tree;
// Py_EnterRecursiveCall keeps the C stack from overflowing on one through
// host entries (one level per entry, not Python's) and the core's own
// depth limit through core-to-core recursion (kDepthError, raised here as
// RecursionError). A walk nested inside a bridge op returns to
// Python-running code: what it left in the walk state is pinned (P3), on
// the error path too (final review M3). 0, or -1 with an error.
// THE CORE'S GUARD (Stage 11+12 Task B4, spec §5.2 B4, ruling 2): the core
// segment runs under a NoPythonScope (gil_guard.h), each bridge op and
// Python-touching bridge call under an AllowPythonScope (OpScope, the
// HostBridge declarations), so in Debug a Python touch reached from the
// core outside them aborts, naming the chokepoint. The walk stays GIL-held.
template <typename F>
int enter_core(HostBridge& b, double g, std::int64_t* status, F&& body) {
    if (Py_EnterRecursiveCall(" in the AI tree walk")) return -1;
    int r;
    try {
        NoPythonScope core;
        r = body(b, g, status);
    } catch (const std::bad_alloc&) {
        trim_visits();
        PyErr_NoMemory();
        r = -1;
    }
    Py_LeaveRecursiveCall();
    if (r < 0) {
        if (!PyErr_Occurred()) {
            const char* e = aw::error();
            PyErr_SetString(std::strcmp(e, aw::kDepthError) == 0 ? PyExc_RecursionError
                                                                  : PyExc_RuntimeError,
                            e);
        }
        // A walk nested in an op that the core cut short returns to
        // Python-running code as a successful one does (final review M3):
        // what it left in the walk state is pinned.
        if (g_op_depth > 0) (void)pin_held_keeping_error();
        return -1;
    }
    if (g_op_depth > 0 && pin_held() < 0) return -1;
    return 0;
}

// enter_core with a bridge of its own: `breakdown` the roster's read of
// `_AI_BREAKDOWN` (0 / 1, R15), or -1 to read it here. `gt` nullptr: an
// entry with no game time (the condition refresh). Owned status (an int),
// or nullptr with an error.
template <typename F>
PyObject* run_core(const Ctx& c, PyObject* gt, int breakdown, F&& body) {
    // P12: the game time as a double for the core (an int is exact below
    // 2**53); the bridge hands Python the object itself.
    if (require_main_walk() < 0) return nullptr;
    double g = 0.0;
    if (gt != nullptr) {
        g = PyFloat_AsDouble(gt);
        if (g == -1.0 && PyErr_Occurred()) return nullptr;
    }
    HostBridge b(c, gt);
    if (b.init(breakdown) < 0) return nullptr;
    std::int64_t status = 0;
    if (enter_core(b, g, &status, std::forward<F>(body)) < 0) return nullptr;
    return PyLong_FromLongLong(status);
}

// The oracle's `tick_ai(ai, game_time)` from the host: the node's handle
// (R3: a row-less object raises TypeError naming its type, before any
// walk), then the core's walk (run_core). `breakdown` as run_core's.
PyObject* tick_impl(const Ctx& c, PyObject* ai, PyObject* gt, int breakdown) {
    std::int64_t h = -1;
    if (ai != Py_None && handle_of(ai, &h) < 0) return nullptr;
    return run_core(c, gt, breakdown, [&](HostBridge& b, double g, std::int64_t* status) {
        return aw::tick(dauntless::combat::mirror(), b, h, g, status);
    });
}

// The roster: the oracle's `_tick_all_ai_python`, statement for statement,
// except where it reads Python to decide a skip (Stage 3c Task 10, spec 5.2;
// Stage 5c Task 8, spec R11, R15; our design). The ships come from the
// native set index in iter_non_rock_ships' order, its lazy per-set snapshot
// included (native_roster.h), BY HANDLE (no reference taken);
// `defensive_cloak.is_defensive(ship)` is the row's def_hiding (Stage 4d
// Task 3); `ai = ship.GetAI()` is the row's `ai_root` (R11: -1 None, the
// ship skipped; -2, an AI with no AiNode row, asks GetAI through the
// `get_ai` op; an overridden GetAI is not seen: the Appc contract); the
// sleep test and the stamp are doubles (P12) against the cap the prologue
// computed once (R15: AI_MAX_SLEEP_TICKS, _TICK_SECONDS and _AI_BREAKDOWN
// are read once per run); `status == US_DONE` is the walk's int against the
// core's constant, and the tail is the `root_done` op. The frame's `ship` /
// `ai` are held slots (THE ROSTER'S HELD SLOTS): a ship whose walk makes no
// bridge op is never referenced, and its path makes no CPython call. A ship
// with no live row is refused (the no_row count; Stage 3e Task 6): not
// walked.
PyObject* tick_all_impl(PyObject* game_time, PyObject* g) {
    namespace cb = dauntless::combat;
    const Names* n = names();
    if (n == nullptr) return nullptr;
    if (manager_sync() < 0) return nullptr;
    ++g_roster_runs;
    Frame f;
    // ── the prologue (R15) ──
    // if _AI_BREAKDOWN is not None: _AI_TICKS[0] += 1
    int breakdown = 0;
    {
        Ref bd(load_global(g, n->ai_breakdown));
        if (!bd) return nullptr;
        breakdown = bd.get() != Py_None ? 1 : 0;
        if (bd.get() != Py_None) {
            Ref ticks(load_global(g, n->ai_ticks));
            if (!ticks) return nullptr;
            Ref v(PyObject_GetItem(ticks.get(), n->zero));
            if (!v) return nullptr;
            Ref v2(PyNumber_InPlaceAdd(v.get(), n->one));
            if (!v2) return nullptr;
            if (PyObject_SetItem(ticks.get(), n->zero, v2.get()) < 0) return nullptr;
        }
    }
    // max_sleep = AI_MAX_SLEEP_TICKS; its truth, and the cap
    // `game_time + max_sleep * _TICK_SECONDS`, once (R15), as doubles (P12)
    f.max_sleep = Ref(load_global(g, n->max_sleep));
    if (!f.max_sleep) return nullptr;
    const int ms = PyObject_IsTrue(f.max_sleep.get());
    if (ms < 0) return nullptr;
    const double gt = PyFloat_AsDouble(game_time);
    if (gt == -1.0 && PyErr_Occurred()) return nullptr;
    double cap = 0.0;
    if (ms) {
        Ref c(cap_of(game_time, f.max_sleep.get(), g));
        if (!c) return nullptr;
        cap = PyFloat_AsDouble(c.get());
        if (cap == -1.0 && PyErr_Occurred()) return nullptr;
    }
    const Ctx ctx{g, n};
    HostBridge b(ctx, game_time);
    if (b.init(breakdown) < 0) return nullptr;
    // for ship in iter_non_rock_ships():   (the native set index; the cursor
    // holds the set order, as the generator's frames held their lists)
    native_roster::NonRockShips roster;
    RosterSlots slots;
    slots.roster = &roster;
    slots.f = &f;
    {
        SlotsScope scope(&slots);
        for (;;) {
            std::int64_t handle = -1;  // the ship's row, from the set index
            PyObject* owned = nullptr;  // a member found in the registry
            if (!roster.next_handle(&handle, &owned)) {
                slots.ship_due = false;
                if (PyErr_Occurred()) return nullptr;
                // A row-less ship that left every set mid-walk was passed
                // over with no object to name: counted as a refused one.
                if (count_no_row(roster.passed_row_less(), "ship that left every set") < 0)
                    return nullptr;
                break;
            }
            // `ship` rebound, the previous one (held only if its walk used
            // Python) released here. A ship a set holds is the slot's to
            // fill at its walk's first op; one that left every set is held
            // from the yield, as the oracle's generator list held it (only a
            // cycle may keep it now: a collection must not take it before
            // its walk; fix round 1).
            if (owned != nullptr) {
                slots.ship_due = false;
                f.ship = Ref(owned);
                ++g_held_ships;
            } else {
                slots.ship_due = true;
                f.ship = Ref();
            }
            // if defensive_cloak.is_defensive(ship): continue  (the row)
            if (is_defensive(handle)) continue;
            // No live row: refused, not walked (Stage 3e Task 6; our design),
            // the log naming its type.
            const cb::ObjectRow* row = handle >= 0 ? cb::mirror().object(handle) : nullptr;
            if (row == nullptr) {
                Ref o(f.ship ? Py_NewRef(f.ship.get()) : roster.object());
                if (!o && PyErr_Occurred()) return nullptr;
                if (count_no_row(1, o ? Py_TYPE(o.get())->tp_name : "ship") < 0) return nullptr;
                continue;
            }
            // if max_sleep:
            //     due = ship._ai_next_walk_due (the row; NaN reads None)
            //     if due is not None and game_time < due <= <cap>: continue
            if (ms) {
                const double due = row->ai_next_walk_due;
                if (!std::isnan(due) && gt < due && due <= cap) continue;
            }
            // ai = ship.GetAI() if hasattr(ship, "GetAI") else None: the row's
            // ai_root (R11). The rebinding releases the last walked ship's AI
            // here, as Python's.
            // (-2: `get_ai` rebinds `ai` to GetAI's answer, the previous
            // root released after the call returns, STORE_FAST's order; a
            // raising GetAI leaves it to the frame's release.)
            slots.ai_due = false;
            std::int64_t root = cb::mirror().get_ref(handle, cb::Field::ai_root);
            if (root == cb::kRefUnrepresentable) {
                aw::note_op(aw::Op::GetAI);
                if (b.get_ai(handle, &root) < 0) return nullptr;
            } else {
                f.ai = Ref();
            }
            // if ai is not None:
            if (root == -1) continue;
            slots.root = root;
            slots.ai_due = !f.ai;
            // _walk_min_due[0] = float("inf"); status = tick_ai(ai, game_time)
            aw::min_due_reset();
            std::int64_t status = 0;
            if (enter_core(b, gt, &status, [&](HostBridge& hb, double t, std::int64_t* st) {
                    return aw::tick(cb::mirror(), hb, root, t, st);
                }) < 0)
                return nullptr;
            // if max_sleep and "_nslot" in ship.__dict__:
            //     ship._ai_next_walk_due = min(_walk_min_due[0], <cap>)
            // (P12: doubles; min(a, b) is b only when b < a). The row as it
            // is now: re-read through the set index when the walk ran Python
            // (the ship is then held; a test's forget_rows inside it leaves
            // no row, which stores nothing), else the yielded handle.
            if (ms) {
                const double cur = aw::min_due();
                const double v = cap < cur ? cap : cur;
                const std::int64_t h =
                    f.ship ? native_roster::current_handle(f.ship.get(), handle) : handle;
                if (h >= 0) {
                    try {
                        cb::mirror().set_f(h, cb::Field::ai_next_walk_due, v);
                    } catch (const std::invalid_argument&) {
                    }
                }
            }
            // if status == US_DONE and not getattr(ai, "_done_event_fired",
            //         False):
            //     ai._done_event_fired = True
            // (the root's row: ain_done_fired, owned since Stage 9+10 Task
            // B4; the root lives: the walk's pins hold it if Python ran)
            if (status != aw::kUsDone) continue;
            {
                const cb::AiNodeRow* rr = cb::mirror().ai_node(root);
                if (rr == nullptr) {
                    PyErr_SetString(PyExc_SystemError,
                                    "aitree: a US_DONE root's row is gone at the root end");
                    return nullptr;
                }
                if (rr->ain_done_fired_set != 0 && rr->ain_done_fired != 0) continue;
                try {
                    cb::mirror().set_i(root, cb::Field::ain_done_fired, 1);
                    cb::mirror().set_i(root, cb::Field::ain_done_fired_set, 1);
                } catch (const std::exception&) {
                    PyErr_SetString(PyExc_SystemError,
                                    "aitree: could not set a root's _done_event_fired");
                    return nullptr;
                }
            }
            //     still_installed = ship.GetAI() is ai: the ship row's
            //     `ai_root` (GetAI is the C getter of `_ai`; an override is
            //     not seen: the Appc contract), re-found through the set
            //     index when the walk ran Python (as the stamp above); a ship
            //     whose row went inside its own walk (a test's forget_rows)
            //     reads not installed
            //     if not still_installed: continue
            {
                const std::int64_t h =
                    f.ship ? native_roster::current_handle(f.ship.get(), handle) : handle;
                if (h < 0 || cb::mirror().object(h) == nullptr) continue;
                if (cb::mirror().get_ref(h, cb::Field::ai_root) != root) continue;
            }
            //     ClearAI, else fire_ai_done: the `root_done` op
            aw::note_op(aw::Op::RootDone);
            if (b.root_done(handle, root) < 0) return nullptr;
        }
    }
    // The cursor's exhaustion released the last set's members, then the set
    // order (the generators' lists, as FOR_ITER's exhaustion drops them); the
    // return then clears the frame's locals in index order.
    f.release();
    Py_RETURN_NONE;
}

// A stock kind's handler called by name (aitree_run: ai_driver's `_tick_*`
// forwarders, which the breakdown's `_timed_dispatch` calls): the core's
// body on the node (Stage 5c Tasks 6-7; R3: a row-less object raises
// TypeError naming its type). Owned status.
PyObject* run_node_impl(const Ctx& c, int kind, PyObject* ai, PyObject* gt) {
    std::int64_t h = -1;
    if (handle_of(ai, &h) < 0) return nullptr;
    return run_core(c, gt, -1, [&](HostBridge& b, double g, std::int64_t* status) {
        return aw::run_node(dauntless::combat::mirror(), b, h, static_cast<aw::NodeKind>(kind),
                            g, status);
    });
}

// `_refresh_conditional_status(ai)` from Python (aitree_refresh_
// conditional): the core's body on the node (Stage 5c Task 7; R3). None.
PyObject* refresh_entry(const Ctx& c, PyObject* ai) {
    std::int64_t h = -1;
    if (handle_of(ai, &h) < 0) return nullptr;
    Ref r(run_core(c, nullptr, -1, [&](HostBridge& b, double, std::int64_t* status) {
        *status = 0;
        return aw::refresh_conditional(dauntless::combat::mirror(), b, h);
    }));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

// `_eval_conditional(ai, eval_fn, args)` from Python (aitree_eval_
// conditional; Stage 5c Task 7): R8's hit tested on the row by the core
// when `args` is an exact list or tuple of exact ints within int64 (R3: a
// node with no row raises), else the whole body here (Python's `==`).
// Owned status.
PyObject* eval_entry(const Ctx& c, PyObject* ai, PyObject* eval_fn, PyObject* args) {
    aw::note_s2_run();
    std::int64_t h = -1;
    if (handle_of(ai, &h) < 0) return nullptr;
    if (PyList_CheckExact(args) || PyTuple_CheckExact(args)) {
        const Py_ssize_t len = PySequence_Fast_GET_SIZE(args);
        PyObject** items = PySequence_Fast_ITEMS(args);
        std::vector<std::int64_t> key;
        key.reserve(static_cast<std::size_t>(len));
        bool ints = true;
        for (Py_ssize_t i = 0; i < len && ints; ++i) {
            long long v = 0;
            ints = exact_int64(items[i], &v);
            key.push_back(v);
        }
        std::int64_t status = 0;
        if (ints && aw::memo_hit(dauntless::combat::mirror(), h, addr_of(eval_fn), key, &status))
            return PyLong_FromLongLong(status);
        if (ints) return eval_impl(ai, eval_fn, args, c.g, c.n, /*row_tested=*/true);
    }
    return eval_impl(ai, eval_fn, args, c.g, c.n);
}

PyObject* tick(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyDict_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError, "aitree_tick(ai, game_time, globals: dict)");
        return nullptr;
    }
    if (require_configured() < 0) return nullptr;
    try {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        const Ctx c{args[2], n};
        return tick_impl(c, args[0], args[1], -1);
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    }
}

PyObject* reconcile_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_reconcile_counts()");
        return nullptr;
    }
    const aw::Counts& k = aw::counts();
    return Py_BuildValue("(KKKK)", k.reconcile[0], k.reconcile[1], k.reconcile[2],
                         k.no_edge_tests);
}

PyObject* set_phase_key_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "aitree_set_phase_key_fn(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_phase_key_fn, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

PyObject* phase_key_fn(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_phase_key_fn()");
        return nullptr;
    }
    return Py_NewRef(g_phase_key_fn != nullptr ? g_phase_key_fn : Py_None);
}

PyObject* death_checks(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_death_checks()");
        return nullptr;
    }
    return PyLong_FromUnsignedLongLong(aw::counts().death_checks);
}

PyObject* walk_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_walk_counts()");
        return nullptr;
    }
    const aw::Counts& k = aw::counts();
    return Py_BuildValue("(KKKKKKKK)", k.walks, k.kind_runs[kPlain],
                         k.kind_runs[kPriorityList], k.kind_runs[kSequence],
                         k.kind_runs[kRandom], k.kind_runs[kConditional],
                         k.kind_runs[kPreprocessing], k.kind_runs[kBuilder]);
}

template <typename F>
PyObject* guarded(F&& body) {
    try {
        return body();
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    }
}

PyObject* refresh_conditional(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "aitree_refresh_conditional(ai, globals: dict)");
        return nullptr;
    }
    if (require_configured() < 0) return nullptr;
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        return refresh_entry(Ctx{args[1], n}, args[0]);
    });
}

PyObject* eval_conditional(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4 || !PyDict_Check(args[3])) {
        PyErr_SetString(PyExc_TypeError,
                        "aitree_eval_conditional(ai, eval_fn, args, globals: dict)");
        return nullptr;
    }
    if (require_configured() < 0) return nullptr;
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        return eval_entry(Ctx{args[3], n}, args[0], args[1], args[2]);
    });
}

// condition_set_active off the main thread (B1 review M-3): `body` -1
// `cond.SetActive()` (its class's method: a stock one forwards with its
// body, landing here again); 0 `cond._active = on` (the descriptor queues
// the push); 1 that, unless its super() target is not TGCondition's own
// (then that call), then `inst = cond._instance` and the instance hook.
// The checks run no Python code. 0 / -1.
int off_main_set_active(PyObject* cond, bool on, int body) {
    static PyObject* const set_active = PyUnicode_InternFromString("SetActive");
    static PyObject* const set_inactive = PyUnicode_InternFromString("SetInactive");
    static PyObject* const active = PyUnicode_InternFromString("_active");
    static PyObject* const instance = PyUnicode_InternFromString("_instance");
    if (!set_active || !set_inactive || !active || !instance) return -1;
    if (body < 0) {
        Ref r(py_call(PyObject_CallMethodNoArgs(cond, on ? set_active : set_inactive)));
        return r ? 0 : -1;
    }
    bool own = true;
    if (body == 1) {
        std::int64_t h = -1;
        if (handle_of(cond, &h, /*condition=*/true) < 0) return -1;
        own = condition_edges::verdict_state(h, condition_edges::kCondSuper, on) ==
              condition_edges::kCurrent;
    }
    if (own) {
        if (PyObject_SetAttr(cond, active, on ? Py_True : Py_False) < 0) return -1;
    } else if (super_set_active(cond, on) < 0) {
        return -1;
    }
    if (body != 1) return 0;
    Ref inst(PyObject_GetAttr(cond, instance));
    if (!inst) return -1;
    return instance_hook_call(inst.get(), on);
}

// `_h.condition_set_active(cond, on, body=-1)` (Stage 9+10 Task B1, spec
// §5.2 B-E1/E3): with `body` -1, `cond.SetActive()` / `SetInactive()` as
// the core dispatches it (the class's own method when its row's cond_hook is
// 2, else its stock body); with `body` 0 / 1, that stock body itself
// (TGCondition's / ConditionScript's): what the forwarders pass, so a
// subclass's own SetActive calling super() never re-enters itself. A
// condition with no Condition row is R3's TypeError.
PyObject* condition_set_active_py(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 2 || nargs > 3) {
        PyErr_SetString(PyExc_TypeError, "condition_set_active(cond, on, body=-1)");
        return nullptr;
    }
    const int on = PyObject_IsTrue(args[1]);
    if (on < 0) return nullptr;
    long body = -1;
    if (nargs == 3) {
        body = PyLong_AsLong(args[2]);
        if (body == -1 && PyErr_Occurred()) return nullptr;
        if (body < -1 || body > 1) {
            PyErr_SetString(PyExc_ValueError, "condition_set_active: body is -1, 0 or 1");
            return nullptr;
        }
    }
    if (require_configured() < 0) return nullptr;
    // Off the main thread (B1 review M-3; the owned descriptors' own test):
    // the walk core is the main thread's, and `_active` is an owned field
    // whose write the descriptor queues there. So the stock bodies run as
    // their Python did, through the attributes: the dispatch is the
    // method, `self._active = on` takes the descriptor's queue, and
    // ConditionScript's instance hook follows.
    const int main = on_descriptor_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) return guarded([&]() -> PyObject* {
        if (off_main_set_active(args[0], on != 0, static_cast<int>(body)) < 0) return nullptr;
        Py_RETURN_NONE;
    });
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        std::int64_t h = -1;
        if (handle_of(args[0], &h, /*condition=*/true) < 0) return nullptr;
        Ref r(run_core(Ctx{nullptr, n}, nullptr, 0,
                       [&](HostBridge& b, double, std::int64_t* status) {
                           *status = 0;
                           auto& m = dauntless::combat::mirror();
                           return body < 0 ? aw::condition_set_active(m, b, h, on != 0)
                                           : aw::condition_body(m, b, h, on != 0,
                                                                static_cast<int>(body));
                       }));
        if (!r) return nullptr;
        Py_RETURN_NONE;
    });
}

// THE TREE DETACH (Stage 9+10 Task B4, spec §5.2 B-E5): ai_driver's
// module dict (the script step's `_report_script_error`, `_dispatch_lost_
// focus` for the attribute body). Borrowed, or nullptr with an error.
PyObject* g_ai_driver = nullptr;  // engine.appc.ai_driver, held for good
PyObject* driver_globals() {
    PyObject* mod = held_module(&g_ai_driver, "engine.appc.ai_driver");
    return mod != nullptr ? PyModule_GetDict(mod) : nullptr;
}

// `_deactivate_ai_tree(ai)` through the attributes, statement for
// statement as its Python was: a root with no AiNode row (an AI slot
// holding a non-engine object; `object()` has no GetAllAIsInTree: nothing
// to do), or the detach off the main thread (the B1 review M-3 pattern:
// the walk core is the main thread's; every latch and list is written
// through its owned descriptor, which queues the push; the departure is
// `ai_driver._dispatch_lost_focus`, whose forwarder takes its own
// off-main body). 0 / -1.
int detach_by_attributes(PyObject* g, PyObject* ai) {
    static PyObject* const get_all = PyUnicode_InternFromString("GetAllAIsInTree");
    static PyObject* const has_focus = PyUnicode_InternFromString("HasFocus");
    static PyObject* const set_inactive_name = PyUnicode_InternFromString("SetInactive");
    static PyObject* const dispatch = PyUnicode_InternFromString("_dispatch_lost_focus");
    static PyObject* const focused = PyUnicode_InternFromString("_focused_preprocessors");
    static PyObject* const active = PyUnicode_InternFromString("_active_nodes");
    if (!get_all || !has_focus || !set_inactive_name || !dispatch || !focused || !active)
        return -1;
    // get_tree = getattr(ai, "GetAllAIsInTree", None)
    // if not callable(get_tree): return
    Ref get_tree(getattr_or(ai, get_all, Py_None));
    if (!get_tree) return -1;
    if (!PyCallable_Check(get_tree.get())) return 0;
    // from engine.appc.ai_driver import _dispatch_lost_focus
    Ref lost(load_global(g, dispatch));
    if (!lost) return -1;
    // The locals, released in co_varnames order at the return (`node`,
    // then `set_inactive`), the loop's iterator (and its list) before them
    // (declared last: destroyed first).
    Ref set_inactive, node, it;
    {
        Ref list(py_call(PyObject_CallNoArgs(get_tree.get())));
        if (!list) return -1;
        it = Ref(PyObject_GetIter(list.get()));
        if (!it) return -1;
    }
    // for node in get_tree():
    while (PyObject* item = PyIter_Next(it.get())) {
        node = Ref(item);
        //     if node.HasFocus(): _dispatch_lost_focus(node)
        Ref focus(py_call(PyObject_CallMethodNoArgs(node.get(), has_focus)));
        if (!focus) return -1;
        const int t = PyObject_IsTrue(focus.get());
        if (t < 0) return -1;
        if (t) {
            Ref r(py_call(PyObject_CallOneArg(lost.get(), node.get())));
            if (!r) return -1;
        }
        //     set_inactive = getattr(node, "SetInactive", None)
        //     if callable(set_inactive): set_inactive()
        set_inactive = Ref(getattr_or(node.get(), set_inactive_name, Py_None));
        if (!set_inactive) return -1;
        if (PyCallable_Check(set_inactive.get())) {
            Ref r(py_call(PyObject_CallNoArgs(set_inactive.get())));
            if (!r) return -1;
        }
    }
    if (PyErr_Occurred()) return -1;
    it = Ref();
    // ai._focused_preprocessors = []; ai._active_nodes = []
    for (PyObject* name : {focused, active}) {
        Ref empty(PyList_New(0));
        if (!empty || PyObject_SetAttr(ai, name, empty.get()) < 0) return -1;
    }
    node = Ref();
    set_inactive = Ref();
    return 0;
}

// The detach of `root` (aitree.h deactivate_tree). Owned None.
PyObject* deactivate_tree_impl(PyObject* root) {
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        PyObject* g = driver_globals();
        if (g == nullptr) return nullptr;
        const int main = on_descriptor_main_thread();
        if (main < 0) return nullptr;
        std::int64_t h = -1;
        if (main == 1 && handle_of(root, &h) < 0) {
            if (!PyErr_ExceptionMatches(PyExc_TypeError)) return nullptr;
            PyErr_Clear();  // no AiNode row: not an engine AI
            h = -1;
        }
        if (h < 0) {
            if (detach_by_attributes(g, root) < 0) return nullptr;
            Py_RETURN_NONE;
        }
        if (require_configured() < 0) return nullptr;
        Ref r(run_core(Ctx{g, n}, nullptr, 0, [&](HostBridge& b, double, std::int64_t* status) {
            *status = 0;
            return aw::deactivate_tree(dauntless::combat::mirror(), b, h);
        }));
        if (!r) return nullptr;
        Py_RETURN_NONE;
    });
}

// `_h.aitree_deactivate_tree(root)` (Stage 9+10 Task B4, spec §5.2 B-E5):
// ShipClass._deactivate_ai_tree's body.
PyObject* deactivate_tree_py(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_deactivate_tree(root)");
        return nullptr;
    }
    return deactivate_tree_impl(args[0]);
}

PyObject* kind_cache_clear_py(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_kind_cache_clear()");
        return nullptr;
    }
    kind_cache_clear();
    Py_RETURN_NONE;
}

PyObject* conditional_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_conditional_counts()");
        return nullptr;
    }
    const aw::Counts& k = aw::counts();
    return Py_BuildValue("(KK)", k.s2_runs, k.status_reads);
}

// The walk state dropped (the oracle's `release_root_scratch()`, now the
// core's release through a bridge with no globals: only its unpin and
// pending ops run). 1 dropped, 0 not, -1 with an error.
int release_walk_state() {
    const Names* n = names();
    if (n == nullptr) return -1;
    const Ctx c{nullptr, n};
    HostBridge b(c, nullptr);
    NoPythonScope core;  // a core segment (THE CORE'S GUARD, Task B4)
    return aw::release_walk_state(b);
}

// THE OPS PER TICK: one aitree_tick_all's ops (the roster's and the walk
// state's release after it), recorded as it returns (the error path too).
struct TickOps {
    unsigned long long start = g_ops;
    ~TickOps() {
        g_ops_last_tick = g_ops - start;
        if (g_ops_last_tick > g_ops_max_tick) g_ops_max_tick = g_ops_last_tick;
    }
};

PyObject* tick_all(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "aitree_tick_all(game_time, globals: dict)");
        return nullptr;
    }
    const TickOps tick_ops;
    // Before the roster, which has touched no walk state yet.
    if (require_configured() < 0) return nullptr;
    if (require_main_walk() < 0) return nullptr;
    PyObject* r;
    try {
        r = tick_all_impl(args[0], args[1]);
    } catch (const std::bad_alloc&) {
        r = PyErr_NoMemory();
    }
    // The roster has returned (its locals released): the walk state is
    // dropped, as the game loop's `release_root_scratch()` after
    // `tick_all_ai` did (spec §2 item 6), with an error pending too. Its own error, on
    // the error path, has the roster's as its context.
    if (r == nullptr) {
        PyObject *et, *ev, *etb;
        PyErr_Fetch(&et, &ev, &etb);
        if (release_walk_state() < 0) {
            chain_exceptions(et, ev, etb);
            return nullptr;
        }
        PyErr_Restore(et, ev, etb);
        return nullptr;
    }
    if (release_walk_state() < 0) {
        Py_DECREF(r);
        return nullptr;
    }
    return r;
}

PyObject* focus_depth_py(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_focus_depth()");
        return nullptr;
    }
    return PyLong_FromLong(aw::depth());
}

PyObject* release_walk_state_py(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_release_walk_state()");
        return nullptr;
    }
    const int r = release_walk_state();
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

// _note_due(when): `if when < _walk_min_due[0]: _walk_min_due[0] = when`.
PyObject* note_due(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_Format(PyExc_TypeError, "_note_due() takes 1 positional argument but %zd were given",
                     nargs);
        return nullptr;
    }
    if (note_due_value(args[0]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* walk_min_due(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_walk_min_due()");
        return nullptr;
    }
    return PyFloat_FromDouble(aw::min_due());
}

PyObject* walk_min_due_reset(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_walk_min_due_reset()");
        return nullptr;
    }
    aw::min_due_reset();
    Py_RETURN_NONE;
}

PyObject* roster_no_row(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_roster_no_row(reset=False)");
        return nullptr;
    }
    const unsigned long long v = g_no_row;
    if (nargs == 1) {
        const int t = PyObject_IsTrue(args[0]);
        if (t < 0) return nullptr;
        if (t) {
            g_no_row = 0;
            g_no_row_logged = false;
        }
    }
    return PyLong_FromUnsignedLongLong(v);
}

// aitree_is_defensive(handle): the roster's defensive-cloak skip for
// Object handle `handle` (tests: the differential compares it with the
// oracle's is_defensive).
PyObject* is_defensive_py(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_is_defensive(handle)");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(args[0]);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    return PyBool_FromLong(is_defensive(static_cast<std::int64_t>(h)));
}

PyObject* roster_count(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_roster_count()");
        return nullptr;
    }
    return PyLong_FromUnsignedLongLong(g_roster_runs);
}

// aitree_run(name, globals, *args): the native body of one of ai_driver's
// forwarders with a Python caller outside the walk (Stage 5a Task 6a): the
// seven `_tick_*` handlers (`_resolve_dispatch`'s answers, which
// `_timed_dispatch` and a foreign type's handler call) and
// `_dispatch_lost_focus` (ships._deactivate_ai_tree). The walk itself runs
// these bodies directly. `name` is the Python function's name; globals is
// ai_driver's module dict.
PyObject* run(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 2 || !PyUnicode_Check(args[0]) || !PyDict_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "aitree_run(name, globals: dict, *args)");
        return nullptr;
    }
    struct Entry {
        const char* name;
        int arity;   // positional arguments after globals
        int kind;    // a handler kind, else 0
    };
    static const Entry kEntries[] = {
        {"_tick_plain", 2, kPlain},
        {"_tick_priority_list", 2, kPriorityList},
        {"_tick_sequence", 2, kSequence},
        {"_tick_random", 2, kRandom},
        {"_tick_conditional", 2, kConditional},
        {"_tick_preprocessing", 2, kPreprocessing},
        {"_tick_builder", 2, kBuilder},
        {"_dispatch_lost_focus", 1, 0},
    };
    const Entry* e = nullptr;
    for (const Entry& cand : kEntries) {
        if (PyUnicode_CompareWithASCIIString(args[0], cand.name) == 0) {
            e = &cand;
            break;
        }
    }
    if (e == nullptr) {
        PyErr_Format(PyExc_ValueError, "aitree_run: unknown function %R", args[0]);
        return nullptr;
    }
    if (nargs - 2 != e->arity) {
        PyErr_Format(PyExc_TypeError, "%s() takes %d positional arguments but %zd were given",
                     e->name, e->arity, nargs - 2);
        return nullptr;
    }
    if (require_configured() < 0) return nullptr;
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        const Ctx c{args[1], n};
        PyObject* const* a = args + 2;
        if (e->kind != 0) return run_node_impl(c, e->kind, a[0], a[1]);
        // `_dispatch_lost_focus` (Stage 9+10 Task B2): the core's body on
        // the main thread (a row-less node is R3's TypeError); off it, the
        // whole body here, its latches through the descriptors' queue.
        const int main = on_descriptor_main_thread();
        if (main < 0) return nullptr;
        if (main == 0) return dispatch_lost_focus_impl(c, a[0]);
        std::int64_t h = -1;
        if (handle_of(a[0], &h) < 0) return nullptr;
        Ref r(run_core(c, nullptr, 0, [&](HostBridge& b, double, std::int64_t* status) {
            *status = 0;
            return aw::lost_focus(dauntless::combat::mirror(), b, h);
        }));
        if (!r) return nullptr;
        Py_RETURN_NONE;
    });
}

// aitree_kind_of(type) -> int: kind_of (the walk's handler kind of a node
// type, kNotStock 0 for none), for native_combat._flags (Stage 5c P5).
PyObject* kind_of_py(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyType_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "aitree_kind_of(type)");
        return nullptr;
    }
    const int kind = kind_of(args[0]);
    if (kind < 0) return nullptr;
    return PyLong_FromLong(kind);
}

// aitree_object_of(handle) -> object: the live object of AiNode or
// Condition row `handle` (spec R4). ValueError for a stale or unknown
// handle (a row of another kind, or one this table was never told of);
// RuntimeError for a live row whose object is gone.
PyObject* object_of(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_object_of(handle)");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(args[0]);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    return guarded([&]() -> PyObject* { return live_object(h); });
}

// aitree_owned_counts() -> (row reads, row writes, reads left to the
// descriptor, writes left to the descriptor) of the walk's owned node
// scalars, in this process (Stage 5c Task 2; test-only, no answer depends
// on them).
PyObject* owned_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_owned_counts()");
        return nullptr;
    }
    return Py_BuildValue("(KKKK)", g_owned_counts[0], g_owned_counts[1], g_owned_counts[2],
                         g_owned_counts[3]);
}

// aitree_set_children(h, ids, prios, rebind, old_keep, old_unnamed) -> None:
// a container node's `_ais` written into AiNode row `h` in ONE step
// (native_combat.OwnedChildList; Stage 7c Task 3, spec §5.2, §5.4; our
// design). `ids`: the entries' handles in list order (-2 a member with no
// AiNode row, None included); `prios`: a PriorityList's priorities, one per
// entry, or empty. `rebind` true (an assignment): the row takes a fresh
// version -- and when a loop's pin holds the version being replaced (a
// rebind inside a bridge op while a loop over the list is open), the old
// content is STASHED into that pin first: the row's old handles and
// priorities, and a reference to `old_keep` / `old_unnamed` (the old
// `_ais_keep` / `_ais_unnamed`: the members the old list held), which the
// pin's last release lets go. A rebind with no open loop stashes nothing
// (one hash lookup). `rebind` false (an in-place edit): the version is
// kept. ValueError for a stale handle or an entry that is not an AiNode
// handle (nothing written, nothing stashed).
PyObject* set_children(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    namespace cb = dauntless::combat;
    if (nargs != 6) {
        PyErr_SetString(PyExc_TypeError,
                        "aitree_set_children(h, ids, prios, rebind, old_keep, old_unnamed)");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(args[0]);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    auto ints = [](PyObject* seq, std::vector<std::int64_t>* out) -> int {
        Ref fast(PySequence_Fast(seq, "aitree_set_children: ids / prios must be sequences"));
        if (!fast) return -1;
        const Py_ssize_t n = PySequence_Fast_GET_SIZE(fast.get());
        out->reserve(static_cast<std::size_t>(n));
        for (Py_ssize_t i = 0; i < n; ++i) {
            const long long v = PyLong_AsLongLong(PySequence_Fast_GET_ITEM(fast.get(), i));
            if (v == -1 && PyErr_Occurred()) return -1;
            out->push_back(v);
        }
        return 0;
    };
    std::vector<std::int64_t> ids, prios;
    if (ints(args[1], &ids) < 0 || ints(args[2], &prios) < 0) return nullptr;
    const int rebind = PyObject_IsTrue(args[3]);
    if (rebind < 0) return nullptr;
    return guarded([&]() -> PyObject* {
        const cb::AiNodeRow* r = cb::mirror().ai_node(h);
        if (r == nullptr) {
            PyErr_Format(PyExc_ValueError, "aitree_set_children: stale AiNode handle %lld", h);
            return nullptr;
        }
        // The pin of the version a rebind replaces, if a loop holds it.
        Pin* pin = nullptr;
        std::vector<std::int64_t> old_ids, old_prios;
        if (rebind && g_list_pins != nullptr) {
            auto it = g_list_pins->find(r->ain_ais_version);
            if (it != g_list_pins->end() && !it->second.stash.set) {
                pin = &it->second;
                old_ids = r->ain_ais;
                old_prios = r->ain_ais_priority;
            }
        }
        try {
            cb::mirror().set_ai_children(h, std::move(ids), std::move(prios), rebind != 0);
        } catch (const std::exception& e) {
            PyErr_Format(PyExc_ValueError, "aitree_set_children: %s", e.what());
            return nullptr;
        }
        if (pin != nullptr) {
            Stash& st = pin->stash;
            st.set = true;
            st.ids = std::move(old_ids);
            st.prios = std::move(old_prios);
            st.keep = args[4] == Py_None ? nullptr : Py_NewRef(args[4]);
            st.unnamed = args[5] == Py_None ? nullptr : Py_NewRef(args[5]);
            ++g_stashed;
        }
        Py_RETURN_NONE;
    });
}

// aitree_list_counts() -> {"stashed", "child_store_c", "child_store_attr"}:
// rebinds that stashed a pinned version's content (Stage 7c §5.4), and the
// RandomAI draw's `_current_child` stores made in C (ref_store) and left
// to the descriptor. Process lifetime; test-only reads.
PyObject* list_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_list_counts()");
        return nullptr;
    }
    return Py_BuildValue("{s:K,s:K,s:K}", "stashed", g_stashed, "child_store_c",
                         g_child_stores[0], "child_store_attr", g_child_stores[1]);
}

// aitree_bridge_counts() -> dict: the core's walks, the walks during
// which no bridge op ran, and how many times each op ran (Stage 5c Task 5),
// the roster's held ships (Task 8) and every call into Python this file
// made, `python_calls` (Task 9; THE PYTHON CALL COUNT). Process lifetime;
// tests. And THE OPS PER TICK (Stage 11+12 Task B4): `ops_last_tick`, the
// bridge ops of the last aitree_tick_all, and `ops_max_tick`, the most in
// one (Stage T's sizing).
PyObject* bridge_counts(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_bridge_counts()");
        return nullptr;
    }
    const aw::Counts& k = aw::counts();
    Ref d(PyDict_New());
    if (!d) return nullptr;
    auto put = [&](const char* key, unsigned long long v) {
        Ref x(PyLong_FromUnsignedLongLong(v));
        return x && PyDict_SetItemString(d.get(), key, x.get()) == 0;
    };
    if (!put("walks", k.walks) || !put("bridge_free_walks", k.bridge_free_walks)) return nullptr;
    for (std::size_t i = 0; i < static_cast<std::size_t>(aw::Op::kCount); ++i)
        if (!put(aw::op_name(static_cast<aw::Op>(i)), k.ops[i])) return nullptr;
    // The roster's ship-slot fills (THE ROSTER'S HELD SLOTS, Task 8).
    if (!put("held_ships", g_held_ships)) return nullptr;
    // Every call into Python this file made (THE PYTHON CALL COUNT, Task 9).
    if (!put("python_calls", g_python_calls)) return nullptr;
    // THE OPS PER TICK (Stage 11+12 Task B4): gauges, not counts.
    if (!put("ops_last_tick", g_ops_last_tick) || !put("ops_max_tick", g_ops_max_tick))
        return nullptr;
    return d.steal();
}

// aitree_set_walk_observer(fn_or_None): the TEST-ONLY walk observer (plan
// P6; precedent aitree_set_phase_key_fn): with a callable, the walk calls
// fn(node) at each node dispatch, where `_dispatch_ai` calls
// `ai.GetShip()`. The conftest per-test reset clears it.
PyObject* set_walk_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "aitree_set_walk_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_walk_observer, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

// aitree_constants() -> dict: the core's US_* / PS_* (R15) and
// DYING_THRESHOLD (R12) twins, for the test that pins them to ai.py's and
// objects.py's.
PyObject* constants(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_constants()");
        return nullptr;
    }
    return Py_BuildValue("{s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:L,s:d}",
                         "US_ACTIVE", static_cast<long long>(aw::kUsActive),
                         "US_DONE", static_cast<long long>(aw::kUsDone),
                         "US_DORMANT", static_cast<long long>(aw::kUsDormant),
                         "PS_NORMAL", static_cast<long long>(aw::kPsNormal),
                         "PS_SKIP_ACTIVE", static_cast<long long>(aw::kPsSkipActive),
                         "PS_SKIP_DORMANT", static_cast<long long>(aw::kPsSkipDormant),
                         "PS_DONE", static_cast<long long>(aw::kPsDone),
                         "PS_INVALID", static_cast<long long>(aw::kPsInvalid),
                         "DYING_THRESHOLD", aw::kDyingThreshold);
}

PyMethodDef kDefs[] = {
    {"aitree_set_children", fast<set_children>(), METH_FASTCALL,
     "aitree_set_children(h, ids, prios, rebind, old_keep, old_unnamed): a container "
     "node's `_ais` into its row in one step; a rebind takes a fresh version and "
     "stashes the old content into an open loop's pin (Stage 7c §5)."},
    {"condition_set_active", fast<condition_set_active_py>(), METH_FASTCALL,
     "condition_set_active(cond, on, body=-1): cond.SetActive() (on) / "
     "SetInactive() on the condition's row (Stage 9+10 Task B1); body 0 / 1 runs "
     "TGCondition's / ConditionScript's stock body itself (the forwarders')."},
    {"aitree_deactivate_tree", fast<deactivate_tree_py>(), METH_FASTCALL,
     "aitree_deactivate_tree(root): ShipClass._deactivate_ai_tree (Stage 9+10 "
     "Task B4): per node of GetAllAIsInTree on the rows, LostFocus where it has "
     "focus, then the SetInactive edge; then the root's two lists emptied."},
    {"aitree_list_counts", fast<list_counts>(), METH_FASTCALL,
     "aitree_list_counts() -> {stashed, child_store_c, child_store_attr} (test-only)."},
    {"aitree_bridge_counts", fast<bridge_counts>(), METH_FASTCALL,
     "aitree_bridge_counts() -> {walks, bridge_free_walks, <op>: count, "
     "held_ships, python_calls, ops_last_tick, ops_max_tick}: the AI walk "
     "core's bridge ops, the calls into Python the walk's host made (Stage 5c), "
     "and the ops of the last aitree_tick_all and the most in one (Stage 11+12)."},
    {"aitree_set_walk_observer", fast<set_walk_observer>(), METH_FASTCALL,
     "aitree_set_walk_observer(fn_or_None): TEST-ONLY. With a callable, the "
     "walk calls fn(node) at each node dispatch, where _dispatch_ai calls "
     "ai.GetShip(); None (the default) calls nothing."},
    {"aitree_constants", fast<constants>(), METH_FASTCALL,
     "aitree_constants() -> the walk core's US_*, PS_* and DYING_THRESHOLD."},
    {"aitree_run", fast<run>(), METH_FASTCALL,
     "aitree_run(name, globals, *args): the native body of the ai_driver "
     "forwarder `name` (a _tick_* handler, or _dispatch_lost_focus)."},
    {"aitree_tick_all", fast<tick_all>(), METH_FASTCALL,
     "aitree_tick_all(game_time, globals): ai_driver's per-tick roster and "
     "sleep scheduling; each root walk is the native walk (ai_driver's "
     "tick_ai is not looked up); `globals` is ai_driver's module dict."},
    {"aitree_note_due", fast<note_due>(), METH_FASTCALL,
     "aitree_note_due(when): record a node's next-update time in the walk in "
     "progress (ai_driver._note_due)."},
    {"aitree_walk_min_due", fast<walk_min_due>(), METH_FASTCALL,
     "aitree_walk_min_due() -> the earliest due time noted since the reset."},
    {"aitree_walk_min_due_reset", fast<walk_min_due_reset>(), METH_FASTCALL,
     "aitree_walk_min_due_reset(): the slot back to float('inf')."},
    {"aitree_roster_no_row", fast<roster_no_row>(), METH_FASTCALL,
     "aitree_roster_no_row(reset=False) -> (zeroed after, when reset) ships the roster refused (not walked) "
     "because they had no mirror row (ai_roster_refusals no_row)."},
    {"aitree_is_defensive", fast<is_defensive_py>(), METH_FASTCALL,
     "aitree_is_defensive(handle) -> whether the AI roster skips the ship "
     "as hiding (its row's def_hiding)."},
    {"aitree_roster_count", fast<roster_count>(), METH_FASTCALL,
     "aitree_roster_count() -> how many native rosters have started."},
    {"aitree_refresh_conditional", fast<refresh_conditional>(), METH_FASTCALL,
     "aitree_refresh_conditional(ai, globals): ai_driver's "
     "_refresh_conditional_status (the memoised EvalFunc, or the "
     "any-non-zero rule, then the contained-DONE fold)."},
    {"aitree_eval_conditional", fast<eval_conditional>(), METH_FASTCALL,
     "aitree_eval_conditional(ai, eval_fn, args, globals) -> ai_driver's "
     "_eval_conditional: the pre-fold status, through the memo."},
    {"aitree_tick", fast<tick>(), METH_FASTCALL,
     "aitree_tick(ai, game_time, globals): ai_driver's tick_ai (the native "
     "walk: _dispatch_ai and every stock _tick_* handler); `globals` is "
     "ai_driver's module dict."},
    {"aitree_walk_counts", fast<walk_counts>(), METH_FASTCALL,
     "aitree_walk_counts() -> (native walks started, then native runs of each "
     "stock handler kind: plain, priority list, sequence, random, "
     "conditional, preprocessing, builder)."},
    {"aitree_kind_cache_clear", fast<kind_cache_clear_py>(), METH_FASTCALL,
     "aitree_kind_cache_clear(): drop the walk's per-type handler-kind cache "
     "(it holds a strong reference to each node type it has seen; the test "
     "suite's per-test reset calls this)."},
    {"aitree_kind_of", fast<kind_of_py>(), METH_FASTCALL,
     "aitree_kind_of(type) -> the walk's handler kind of a node type (0 "
     "NotStock, 1 Plain ... 7 Builder)"},
    {"aitree_object_of", fast<object_of>(), METH_FASTCALL,
     "aitree_object_of(handle) -> the live object of an AiNode / Condition "
     "row; ValueError stale or unknown, RuntimeError object gone"},
    {"aitree_owned_counts", fast<owned_counts>(), METH_FASTCALL,
     "aitree_owned_counts() -> (row reads, row writes, descriptor reads, "
     "descriptor writes) of the walk's owned node scalars (Stage 5c)."},
    {"aitree_set_phase_key_fn", fast<set_phase_key_fn>(), METH_FASTCALL,
     "aitree_set_phase_key_fn(fn_or_None): TEST-ONLY. With a callable, the "
     "walk's avoidance phase factor keys on fn(node), where "
     "ai_optimized._phase_factor calls _phase_key(node); None (the default) "
     "keys natively. A patch of _phase_key itself is not seen by the walk."},
    {"aitree_phase_key_fn", fast<phase_key_fn>(), METH_FASTCALL,
     "aitree_phase_key_fn() -> the phase-key test hook, or None."},
    {"aitree_death_checks", fast<death_checks>(), METH_FASTCALL,
     "aitree_death_checks() -> how many times the walk has computed a "
     "ship's out-of-action fact in C: every miss of the one-slot cache, "
     "non-DamageableObject decisions included; process lifetime."},
    {"aitree_focus_depth", fast<focus_depth_py>(), METH_FASTCALL,
     "aitree_focus_depth() -> the walk's nesting depth (0 between walks)."},
    {"aitree_release_walk_state", fast<release_walk_state_py>(), METH_FASTCALL,
     "aitree_release_walk_state() -> bool: drop the last root walk's state "
     "(the out-of-action slot's ship, the reached and pending lists) as "
     "aitree_tick_all does when it returns. False, dropping nothing, inside "
     "a walk; else whether it dropped something (the test reset)."},
    {"aitree_reconcile_counts", fast<reconcile_counts>(), METH_FASTCALL,
     "aitree_reconcile_counts() -> (native runs of _reconcile_focus, "
     "_flush_pending_got_focus and _reconcile_active, then native SetActive / "
     "SetInactive edge tests on an ArtificialIntelligence that found no edge)."},
    {"aitree_conditional_counts", fast<conditional_counts>(), METH_FASTCALL,
     "aitree_conditional_counts() -> (native condition-evaluation entries, "
     "TGCondition statuses read from _status)."},
};

}  // namespace

std::span<PyMethodDef> method_defs() { return kDefs; }

int deactivate_tree(PyObject* root) {
    PyObject* r = deactivate_tree_impl(root);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

int sets_manager_sync() { return manager_sync(); }

}  // namespace dauntless::host::aitree
