// native/src/host/aitree.cc -- see aitree.h.
//
// THE REFERENCE is the Python oracle, tests/helpers/ai_walker_oracle.py (the
// former engine/appc/ai_driver.py `_tick_all_ai_python`, `_tick_ai_python`
// and the rest, verbatim at commit 1a9aa97af, kept equal to this walk since)
// and `_note_due`'s former Python body;
// each step below names the statement it stands for. The arithmetic is Python's, in its operand order,
// with no multiply-add contracted (the pragma here; -ffp-contract=off from
// CMake for other compilers).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "aitree.h"
#include "getters_internal.h"  // the owned-read type verdicts (owned_fast)
#include "native_roster.h"

#include "instance_dict.h"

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

// An owned reference (steals on construction).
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
        Py_XDECREF(old);
        return *this;
    }
    ~Ref() { Py_XDECREF(p_); }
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

// Interned names and constants, created on first use (the GIL held), never
// released. Names and constants only: every CALLEE is looked up per call.
struct Names {
    PyObject* dict;                 // "__dict__"
    PyObject* get;                  // "get"
    PyObject* get_ai;               // "GetAI"
    PyObject* clear_ai;             // "ClearAI"
    PyObject* done_fired;           // "_done_event_fired"
    PyObject* max_sleep;            // "AI_MAX_SLEEP_TICKS"
    PyObject* tick_seconds;         // "_TICK_SECONDS"
    PyObject* us_done;              // "US_DONE"
    PyObject* fire_ai_done;         // "fire_ai_done"
    PyObject* ai_breakdown;         // "_AI_BREAKDOWN"
    PyObject* ai_ticks;             // "_AI_TICKS"
    PyObject* builtins;             // "__builtins__"
    // S2, the condition evaluation.
    PyObject* evaluation_function;  // "_evaluation_function"
    PyObject* conditions;           // "_conditions"
    PyObject* status;               // "_status"
    PyObject* contained_ai;         // "_contained_ai"
    PyObject* get_status;           // "GetStatus"
    PyObject* us_active;            // "US_ACTIVE"
    PyObject* us_dormant;           // "US_DORMANT"
    PyObject* memoisable;           // "_memoisable_evalfunc"
    PyObject* memo_key_types;       // "_MEMO_KEY_TYPES"
    PyObject* evalfn_cache;         // "_evalfn_cache"
    PyObject* evalfn_cache_keep;    // "_evalfn_cache_keep"
    PyObject* evalfn_memoisable;    // "_evalfn_memoisable"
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
    PyObject* ais;                   // "_ais"
    PyObject* conditional_cls;       // "ConditionalAI"
    PyObject* preprocessing_cls;     // "PreprocessingAI"
    PyObject* current_index;         // "_current_index"
    PyObject* loops_remaining;       // "_loops_remaining"
    PyObject* skip_dormant;          // "_skip_dormant"
    PyObject* current_child;         // "_current_child"
    PyObject* untried;               // "_untried"
    PyObject* random;                // "random"
    PyObject* choice;                // "choice"
    PyObject* preprocessing_method;  // "_preprocessing_method"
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
    PyObject* is_interruptable;      // "IsInterruptable"
    PyObject* interruptable;         // "_interruptable"
    PyObject* last_preprocess_status; // "_last_preprocess_status"
    PyObject* sync_fire;             // "_sync_fire_script_target_subsystem"
    PyObject* codeaiset_done;        // "_dauntless_codeaiset_done"
    PyObject* lweapons;              // "lWeapons"
    PyObject* id_targeted_sub;       // "idTargetedSubsystem"
    PyObject* ps_normal;             // "PS_NORMAL"
    PyObject* ps_skip_active;        // "PS_SKIP_ACTIVE"
    PyObject* ps_skip_dormant;       // "PS_SKIP_DORMANT"
    PyObject* activation_failed;     // "_activation_failed"
    PyObject* activated;             // "_activated"
    PyObject* activate_builder;      // "_activate_builder"
    PyObject* tick_preprocessing;    // "_tick_preprocessing"
    PyObject* tick_plain;            // "_tick_plain"
    PyObject* tick_priority_list;    // "_tick_priority_list"
    PyObject* tick_sequence;         // "_tick_sequence"
    PyObject* tick_random;           // "_tick_random"
    PyObject* tick_conditional;      // "_tick_conditional"
    PyObject* tick_builder;          // "_tick_builder"
    // S3, the root-end reconciliation.
    PyObject* focused_preprocessors; // "_focused_preprocessors"
    PyObject* active_nodes;          // "_active_nodes"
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
        {&n->done_fired, "_done_event_fired"},
        {&n->max_sleep, "AI_MAX_SLEEP_TICKS"},
        {&n->tick_seconds, "_TICK_SECONDS"},
        {&n->us_done, "US_DONE"},
        {&n->fire_ai_done, "fire_ai_done"},
        {&n->ai_breakdown, "_AI_BREAKDOWN"},
        {&n->ai_ticks, "_AI_TICKS"},
        {&n->builtins, "__builtins__"},
        {&n->evaluation_function, "_evaluation_function"},
        {&n->conditions, "_conditions"},
        {&n->status, "_status"},
        {&n->contained_ai, "_contained_ai"},
        {&n->get_status, "GetStatus"},
        {&n->us_active, "US_ACTIVE"},
        {&n->us_dormant, "US_DORMANT"},
        {&n->memoisable, "_memoisable_evalfunc"},
        {&n->memo_key_types, "_MEMO_KEY_TYPES"},
        {&n->evalfn_cache, "_evalfn_cache"},
        {&n->evalfn_cache_keep, "_evalfn_cache_keep"},
        {&n->evalfn_memoisable, "_evalfn_memoisable"},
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
        {&n->ais, "_ais"},
        {&n->conditional_cls, "ConditionalAI"},
        {&n->preprocessing_cls, "PreprocessingAI"},
        {&n->current_index, "_current_index"},
        {&n->loops_remaining, "_loops_remaining"},
        {&n->skip_dormant, "_skip_dormant"},
        {&n->current_child, "_current_child"},
        {&n->untried, "_untried"},
        {&n->random, "random"},
        {&n->choice, "choice"},
        {&n->preprocessing_method, "_preprocessing_method"},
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
        {&n->is_interruptable, "IsInterruptable"},
        {&n->interruptable, "_interruptable"},
        {&n->last_preprocess_status, "_last_preprocess_status"},
        {&n->sync_fire, "_sync_fire_script_target_subsystem"},
        {&n->codeaiset_done, "_dauntless_codeaiset_done"},
        {&n->lweapons, "lWeapons"},
        {&n->id_targeted_sub, "idTargetedSubsystem"},
        {&n->ps_normal, "PS_NORMAL"},
        {&n->ps_skip_active, "PS_SKIP_ACTIVE"},
        {&n->ps_skip_dormant, "PS_SKIP_DORMANT"},
        {&n->activation_failed, "_activation_failed"},
        {&n->activated, "_activated"},
        {&n->activate_builder, "_activate_builder"},
        {&n->tick_preprocessing, "_tick_preprocessing"},
        {&n->tick_plain, "_tick_plain"},
        {&n->tick_priority_list, "_tick_priority_list"},
        {&n->tick_sequence, "_tick_sequence"},
        {&n->tick_random, "_tick_random"},
        {&n->tick_conditional, "_tick_conditional"},
        {&n->tick_builder, "_tick_builder"},
        {&n->focused_preprocessors, "_focused_preprocessors"},
        {&n->active_nodes, "_active_nodes"},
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

// The walk (S4, below): the body of `tick_ai(node, game_time)`.
PyObject* tick_impl(const Ctx& c, PyObject* ai, PyObject* gt);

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
// `native_combat._enabled` is exactly True; the node's instance dict is
// built and holds only exact-str keys; its type resolves __getattribute__
// to object's and the name to EXACTLY the descriptor its owner class
// declares (per type version); `_nslot` is an exact int within int64; and,
// for a write, this is the thread the descriptor calls main and the value
// is one the row holds as given (an exact float for the due time, True /
// False for a bool, an exact int within int64 for an int, an exact int 0-4
// for `_last_preprocess_status`, which PreprocessStatusField's R9 order
// also stores as given). Anything else -- a stale handle, a row-less
// node (a duck-typed test double; a node after forget_rows), the mirror
// off, a value the row cannot hold exactly, a thread on which the descriptor
// would queue its push (on_descriptor_main_thread) -- is PyObject_GetAttr /
// PyObject_SetAttr, so the descriptor answers, validates, coerces (P17) or
// raises its own error. A subclass that shadows one of these names raises
// at construction (pre-flight PF2), so the type test only guards what that
// rule does not see (a __getattribute__ override). Counted
// (`aitree_owned_counts`).

// native_combat, imported once and held for good (borrowed by callers), or
// nullptr with the import's error (tried again next time). Test-only
// staleness (our design): a test that deletes engine.appc.native_combat from
// sys.modules and imports it again leaves this the OLD module, whose
// `_enabled` / `_require_live` the walk then reads; the engine never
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

// `native_combat._enabled` is exactly True: 1; any other value, or none:
// 0; -1 with an error. No Python runs once the module is imported.
int mirror_live(const Names* n) {
    PyObject* mod = combat_module();
    if (mod == nullptr) return -1;
    PyObject* v = PyDict_GetItemWithError(PyModule_GetDict(mod), n->enabled);
    if (v == Py_True) return 1;
    if (v == nullptr && PyErr_Occurred()) return -1;
    return 0;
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
    const int live = mirror_live(n);
    if (live <= 0) return live;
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

// Is the node's `_preprocessing_method` (its instance dict, which a
// MethodNameField keeps as the truth and mirrors into ain_pre_method_id)
// still the very object `method`? 1 / 0, -1 with an error. Only for a node
// memo_row admitted (a plain str-keyed dict: no Python runs).
int method_is_current(const Names* n, PyObject* ai, PyObject* method) {
    PyObject* d = k1_built_dict(ai);
    if (d == nullptr) return 0;
    PyObject* m = PyDict_GetItemWithError(d, n->preprocessing_method);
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

// `getattr(node, name, dflt)` for an owned node scalar (owned_get; an
// AttributeError is the default, as getattr's). Owned.
PyObject* owned_get_or(PyObject* node, PyObject* name, PyObject* dflt) {
    PyObject* r = owned_get(node, name);
    if (r != nullptr) return r;
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
    PyErr_Clear();
    return Py_NewRef(dflt);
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

// The ship's live Object row, or -1 (no handle, or one whose row is gone):
// the roster refuses a -1 ship, counted (g_no_row) and logged once through
// native_combat._log_once. `h` is the handle the roster yielded with the
// ship (the set index's, Stage 3e Task 7: no dict read). Returns -2 with a
// Python error set when the log call raised.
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
    Ref r(PyObject_CallFunctionObjArgs(fn.get(), key.get(), msg.get(),
                                       nullptr));
    return r ? 0 : -1;
}

std::int64_t admitted_row(PyObject* ship, std::int64_t h) {
    if (h >= 0 && dauntless::combat::mirror().object(h) != nullptr) return h;
    if (count_no_row(1, Py_TYPE(ship)->tp_name) < 0) return -2;
    return -1;
}

// The ship's due stamp (row `h`, the live Object row admitted_row just
// found) as a Python float, or None when it has none (NaN, or the row is
// gone since: a stale handle reads as no stamp), owned.
PyObject* walk_due_of(std::int64_t h) {
    double v;
    try {
        v = dauntless::combat::mirror().get_f(
            h, dauntless::combat::Field::ai_next_walk_due);
    } catch (const std::invalid_argument&) {
        Py_RETURN_NONE;
    }
    if (std::isnan(v)) Py_RETURN_NONE;
    return PyFloat_FromDouble(v);
}

// Store `v` (a number) as the ship's due stamp, in its row as it is now:
// the set index's handle for it, re-read here since the tree just walked
// is Python (a test's forget_rows inside it leaves the ship with no row,
// which stores nothing), or `found` (the handle the roster yielded) when no
// set holds the ship any more (Stage 3e Task 7: no dict read). Returns
// false with a Python error set when `v` is no number.
bool set_walk_due(PyObject* ship, PyObject* v, std::int64_t found) {
    const double d = PyFloat_AsDouble(v);
    if (d == -1.0 && PyErr_Occurred()) return false;
    const std::int64_t h = native_roster::current_handle(ship, found);
    if (h < 0) return true;
    try {
        dauntless::combat::mirror().set_f(
            h, dauntless::combat::Field::ai_next_walk_due, d);
    } catch (const std::invalid_argument&) {
    }
    return true;
}

// Stage 4d Task 3 (spec 2026-11-16-native-app-stage4d-main §2.3; our
// design): a ship the defensive-cloak controller hides is its row's
// def_hiding (combat defensive_cloak.h), read by the roster's handle with no
// Python call. A ship with no live row is not hiding (it is then refused by
// admitted_row, counted).
bool is_defensive(std::int64_t handle) {
    return dauntless::combat::defensive_cloak::hiding(
        dauntless::combat::mirror(), handle);
}

// The ship's has_ai row flag (ShipClass._ai is not None, pushed by every
// write of the slot) for row `h`, the live Object row admitted_row found:
// 1 or 0, or -1 when that row is gone since (only a test's forget_rows
// inside a Python compare can do that), whose AI the roster then asks
// Python for.
int has_ai(std::int64_t h) {
    try {
        return dauntless::combat::mirror().get_i(
                   h, dauntless::combat::Field::has_ai) != 0;
    } catch (const std::invalid_argument&) {
        return -1;
    }
}

// The Python roster's frame locals, in its co_varnames order (game_time, the
// parameter, is borrowed; still_installed is a bool and never held), less
// the two imported names (iter_non_rock_ships, defensive_cloak) the native
// roster no longer uses. Each keeps its object until the statement that
// rebinds that name, as a Python local does: rebinding is a move-assign,
// which stores the new object and THEN releases the old one (STORE_FAST's
// order), so a finaliser (SDK conditions tear down in __del__) runs at the
// same point. At a normal return they are released in index order, as
// _PyFrame_Clear does.
struct Frame {
    Ref max_sleep, ship, due, ai, status, get_ai, clear;

    void release() {
        max_sleep = Ref();
        ship = Ref();
        due = Ref();
        ai = Ref();
        status = Ref();
        get_ai = Ref();
        clear = Ref();
    }
    ~Frame() { release(); }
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
    Ref r(PyObject_CallNoArgs(fn.get()));
    return r ? 0 : -1;
}

// The roster: the oracle's `_tick_all_ai_python`, statement for statement,
// except where it reads Python to decide a skip (Stage 3c Task 10, spec 5.2;
// our design). The ships come from the native set index in
// iter_non_rock_ships' order, its lazy per-set snapshot included
// (native_roster.h); `defensive_cloak.is_defensive(ship)` is the row's
// def_hiding (Stage 4d Task 3); a ship whose row says it has no AI is
// skipped as `ai = None` would
// skip it, with no GetAI call (an overridden GetAI is ignored: the Appc
// contract). So in the roster a skipped ship -- a rock, a hiding one, an
// asleep one, one with no AI -- costs no Python call; only an awake ship
// with an AI crosses into Python. A ship with no live row is refused
// (admitted_row; the no_row count; Stage 3e Task 6): not walked.
PyObject* tick_all_impl(PyObject* game_time, PyObject* g) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    if (manager_sync() < 0) return nullptr;
    ++g_roster_runs;
    Frame f;
    // if _AI_BREAKDOWN is not None: _AI_TICKS[0] += 1
    {
        Ref bd(load_global(g, n->ai_breakdown));
        if (!bd) return nullptr;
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
    // max_sleep = AI_MAX_SLEEP_TICKS
    f.max_sleep = Ref(load_global(g, n->max_sleep));
    if (!f.max_sleep) return nullptr;
    // for ship in iter_non_rock_ships():   (the native set index; the
    // cursor holds the set order and the reached set's members, owned, as
    // the generator's frames held their lists)
    native_roster::NonRockShips roster;
    for (;;) {
        std::int64_t handle = -1;  // the ship's row, from the set index
        {
            PyObject* next = roster.next(&handle);
            if (next == nullptr) {
                if (PyErr_Occurred()) return nullptr;
                // A row-less ship that left every set mid-walk was passed
                // over with no object to name: counted as a refused one
                // (no is_defensive test: there is no object to ask).
                if (count_no_row(roster.passed_row_less(),
                                 "ship that left every set") < 0)
                    return nullptr;
                break;
            }
            f.ship = Ref(next);  // the previous ship released here
        }
        // if defensive_cloak.is_defensive(ship): continue  (the row)
        if (is_defensive(handle)) continue;
        // No live row: refused, not walked (Stage 3e Task 6; our design).
        const std::int64_t row = admitted_row(f.ship.get(), handle);
        if (row == -2) return nullptr;
        if (row < 0) continue;
        // if max_sleep:
        //     due = ship._ai_next_walk_due (the row; None when unset)
        //     if due is not None and (
        //             game_time < due <= game_time + max_sleep * _TICK_SECONDS):
        //         continue
        {
            const int ms = PyObject_IsTrue(f.max_sleep.get());
            if (ms < 0) return nullptr;
            if (ms) {
                {
                    Ref d(walk_due_of(row));
                    if (!d) return nullptr;
                    f.due = std::move(d);
                }
                if (f.due.get() != Py_None) {
                    const int lt = compare(game_time, f.due.get(), Py_LT);
                    if (lt < 0) return nullptr;
                    if (lt) {
                        Ref cap(cap_of(game_time, f.max_sleep.get(), g));
                        if (!cap) return nullptr;
                        const int le = compare(f.due.get(), cap.get(), Py_LE);
                        if (le < 0) return nullptr;
                        if (le) continue;
                    }
                }
            }
        }
        // ai = ship.GetAI() if hasattr(ship, "GetAI") else None
        // A row saying "no AI" is that None, with no Python call (the
        // rebinding still releases the last ship's AI here, as Python's).
        if (has_ai(row) == 0) {
            f.ai = Ref(Py_NewRef(Py_None));
            continue;
        }
        {
            PyObject* probe = nullptr;
            const int has = lookup_attr(f.ship.get(), n->get_ai, &probe);
            if (has < 0) return nullptr;
            Py_XDECREF(probe);
            Ref value;
            if (has) {
                value = Ref(PyObject_CallMethodNoArgs(f.ship.get(), n->get_ai));
                if (!value) return nullptr;
            } else {
                value = Ref(Py_NewRef(Py_None));
            }
            f.ai = std::move(value);
        }
        // if ai is not None:
        if (f.ai.get() == Py_None) continue;
        // _walk_min_due[0] = float("inf"); status = tick_ai(ai, game_time)
        // (the native walk, with no lookup of the module global: Stage 5a
        // Task 6a, spec R8 class i)
        aw::min_due_reset();
        {
            Ref value(tick_impl(Ctx{g, n}, f.ai.get(), game_time));
            if (!value) return nullptr;
            f.status = std::move(value);
        }
        // if max_sleep:
        //     ship._ai_next_walk_due = min(
        //         _walk_min_due[0], game_time + max_sleep * _TICK_SECONDS)
        {
            const int ms = PyObject_IsTrue(f.max_sleep.get());
            if (ms < 0) return nullptr;
            if (ms) {
                Ref v;
                {
                    // min's arguments are released when the call returns,
                    // before `ship.__dict__` is read.
                    Ref cur(PyFloat_FromDouble(aw::min_due()));  // P12: a double
                    if (!cur) return nullptr;
                    Ref cap(cap_of(game_time, f.max_sleep.get(), g));
                    if (!cap) return nullptr;
                    // min(a, b): b only when `b < a` (builtin min's own test).
                    const int lt = compare(cap.get(), cur.get(), Py_LT);
                    if (lt < 0) return nullptr;
                    v = Ref(Py_NewRef(lt ? cap.get() : cur.get()));
                }
                if (!set_walk_due(f.ship.get(), v.get(), handle)) return nullptr;
            }
        }
        // if status == US_DONE and not getattr(ai, "_done_event_fired", False):
        {
            Ref us_done(load_global(g, n->us_done));
            if (!us_done) return nullptr;
            const int eq = compare(f.status.get(), us_done.get(), Py_EQ);
            if (eq < 0) return nullptr;
            if (!eq) continue;
            Ref fired(getattr_or(f.ai.get(), n->done_fired, Py_False));
            if (!fired) return nullptr;
            const int t = PyObject_IsTrue(fired.get());
            if (t < 0) return nullptr;
            if (t) continue;
        }
        // ai._done_event_fired = True
        if (PyObject_SetAttr(f.ai.get(), n->done_fired, Py_True) < 0) return nullptr;
        // get_ai = getattr(ship, "GetAI", None)
        // still_installed = (get_ai() is ai) if callable(get_ai) else True
        // if not still_installed: continue
        {
            Ref value(getattr_or(f.ship.get(), n->get_ai, Py_None));
            if (!value) return nullptr;
            f.get_ai = std::move(value);
        }
        if (PyCallable_Check(f.get_ai.get())) {
            bool still_installed;
            {
                Ref now(PyObject_CallNoArgs(f.get_ai.get()));
                if (!now) return nullptr;
                still_installed = now.get() == f.ai.get();
            }  // IS_OP drops the call's result before the jump
            if (!still_installed) continue;
        }
        // clear = getattr(ship, "ClearAI", None)
        // if callable(clear): clear()  else: fire_ai_done(ship, ai)
        {
            Ref value(getattr_or(f.ship.get(), n->clear_ai, Py_None));
            if (!value) return nullptr;
            f.clear = std::move(value);
        }
        if (PyCallable_Check(f.clear.get())) {
            Ref r(PyObject_CallNoArgs(f.clear.get()));
            if (!r) return nullptr;
        } else {
            Ref fn(load_global(g, n->fire_ai_done));
            if (!fn) return nullptr;
            PyObject* a[2] = {f.ship.get(), f.ai.get()};
            Ref r(PyObject_Vectorcall(fn.get(), a, 2, nullptr));
            if (!r) return nullptr;
        }
    }
    // The cursor's exhaustion released the last set's members, then the set
    // order (the generators' lists, as FOR_ITER's exhaustion drops them); the
    // return then clears the frame's locals in index order.
    f.release();
    Py_RETURN_NONE;
}

// ── S2: the condition evaluation ────────────────────────────────────────────
// THE REFERENCE is the oracle's (tests/helpers/ai_walker_oracle.py)
// `_refresh_conditional_status_python`, `_eval_conditional_python`,
// `_condition_statuses_python` and `_any_condition_python`; each step names the statement (and, where the
// order of effects matters, the bytecode) it stands for. Every frame-local
// lifetime follows the rule in aitree.h, comprehensions and generator
// expressions included: their iterator (`.0`) and loop variable are their
// own frame's locals, released in that order when they return (or, for a
// generator `any`/`all` stopped early, when it is dropped right after).

unsigned long long g_s2_runs = 0;         // native S2 entries
unsigned long long g_status_reads = 0;    // TGCondition statuses read from _status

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

// `obj.__dict__.get(key)`: the attribute each time (Python looks it up each
// time; an EvalFunc may even rebind it), then dict.get. Owned.
PyObject* own_dict_get(PyObject* obj, PyObject* key, const Names* n) {
    Ref d(PyObject_GetAttr(obj, n->dict));
    if (!d) return nullptr;
    if (PyDict_CheckExact(d.get())) {
        PyObject* v = PyDict_GetItemWithError(d.get(), key);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return PyObject_CallMethodOneArg(d.get(), n->get, key);
}

// `obj.__dict__[key] = value` (STORE_SUBSCR: the value is already built).
int own_dict_set(PyObject* obj, PyObject* key, PyObject* value, const Names* n) {
    Ref d(PyObject_GetAttr(obj, n->dict));
    if (!d) return -1;
    return PyObject_SetItem(d.get(), key, value);
}

// Is `obj` an instance of the engine.appc.ai class `name` (imported once and
// held for good in `*slot`)? 1 / 0, or -1 with the import's error (tried
// again next time). A type test: a subclass is one, whatever it overrides
// (5a spec R1; our design).
int is_ai_class_instance(PyObject* obj, PyObject** slot, const char* name) {
    if (*slot == nullptr) {
        Ref mod(PyImport_ImportModule("engine.appc.ai"));
        if (!mod) return -1;
        Ref cls(PyObject_GetAttrString(mod.get(), name));
        if (!cls) return -1;
        if (!PyType_Check(cls.get())) {
            PyErr_Format(PyExc_TypeError, "aitree: engine.appc.ai.%s is not a type", name);
            return -1;
        }
        *slot = cls.steal();
    }
    return PyObject_TypeCheck(obj, reinterpret_cast<PyTypeObject*>(*slot)) ? 1 : 0;
}

PyObject* g_condition_type = nullptr;  // TGCondition, held for good

// An engine.appc.ai.TGCondition?
int is_tg_condition(PyObject* obj) {
    return is_ai_class_instance(obj, &g_condition_type, "TGCondition");
}

// `c.GetStatus()` (Stage 5a Task 6c; spec R1; our design, the SDK
// cannot see it). For a TGCondition (is_tg_condition, a type test) the walk
// runs TGCondition.GetStatus's body, `return self._status`
// (PyObject_GetAttr: Python's own attribute lookup of `_status`), and never
// looks the method up, so an override, an instance attribute or a class
// patch of GetStatus on a TGCondition is not seen (the Appc contract). Any
// other object in a condition list (a test double) has its GetStatus()
// called, through Python's own method lookup. Owned.
PyObject* condition_status(PyObject* c, const Names* n) {
    const int tg = is_tg_condition(c);
    if (tg < 0) return nullptr;
    if (tg) {
        ++g_status_reads;
        return PyObject_GetAttr(c, n->status);
    }
    return PyObject_CallMethodNoArgs(c, n->get_status);
}

// `[c.GetStatus() for c in ai._conditions]`. Owned list.
PyObject* statuses_of(PyObject* ai, const Names* n) {
    // LOAD_ATTR _conditions; GET_ITER (the list ref goes, the iterator stays)
    Ref it;
    {
        Ref conds(PyObject_GetAttr(ai, n->conditions));
        if (!conds) return nullptr;
        it = Ref(PyObject_GetIter(conds.get()));
        if (!it) return nullptr;
    }
    // The comprehension's frame: `.0` (it), `c`.
    Ref c;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (;;) {
        {
            Ref next(PyIter_Next(it.get()));
            if (!next) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            c = std::move(next);
        }
        Ref v(condition_status(c.get(), n));
        if (!v) return nullptr;
        if (PyList_Append(out.get(), v.get()) < 0) return nullptr;
    }
    it = Ref();
    c = Ref();
    return out.steal();
}

// `any(c.GetStatus() != 0 for c in ai._conditions)`: 1, 0, or -1 (error).
// Stops at the first non-zero, as `any` does.
int any_condition_of(PyObject* ai, const Names* n) {
    Ref it;
    {
        Ref conds(PyObject_GetAttr(ai, n->conditions));
        if (!conds) return -1;
        it = Ref(PyObject_GetIter(conds.get()));
        if (!it) return -1;
    }
    // The generator's frame: `.0` (it), `c`.
    Ref c;
    int found = 0;
    for (;;) {
        {
            Ref next(PyIter_Next(it.get()));
            if (!next) {
                if (PyErr_Occurred()) return -1;
                break;
            }
            c = std::move(next);
        }
        Ref v(condition_status(c.get(), n));
        if (!v) return -1;
        // COMPARE_OP != 0 (the status released), YIELD; any(): truth, then
        // the yielded value released.
        Ref r(PyObject_RichCompare(v.get(), n->zero, Py_NE));
        v = Ref();
        if (!r) return -1;
        const int t = PyObject_IsTrue(r.get());
        r = Ref();
        if (t < 0) return -1;
        if (t) {
            found = 1;
            break;
        }
    }
    it = Ref();
    c = Ref();
    return found;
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
// Owned status.
PyObject* eval_impl(PyObject* ai, PyObject* eval_fn, PyObject* args, PyObject* g,
                    const Names* n) {
    // The frame's own locals (co_varnames: ai, eval_fn, args, key, cache,
    // raised, status, verdict), released at return in that order.
    struct Frame {
        Ref key, cache, status, verdict;
        void release() {
            key = Ref();
            cache = Ref();
            status = Ref();
            verdict = Ref();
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
    if (row) {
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
            if (callargs) result = Ref(PyObject_Call(eval_fn, callargs.get(), nullptr));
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
    // verdict = ai.__dict__.get("_evalfn_memoisable")
    f.verdict = Ref(own_dict_get(ai, n->evalfn_memoisable, n));
    if (!f.verdict) return nullptr;
    // if verdict is None or verdict[0] is not eval_fn:
    //     verdict = (eval_fn, _memoisable_evalfunc(eval_fn))
    //     ai.__dict__["_evalfn_memoisable"] = verdict
    bool take = f.verdict.get() == Py_None;
    if (!take) {
        Ref v0(subscript(f.verdict.get(), 0, n->zero));
        if (!v0) return nullptr;
        take = v0.get() != eval_fn;
    }
    if (take) {
        Ref fresh;
        {
            Ref fn(load_global(g, n->memoisable));
            if (!fn) return nullptr;
            Ref ok(PyObject_CallOneArg(fn.get(), eval_fn));
            if (!ok) return nullptr;
            fresh = Ref(PyTuple_Pack(2, eval_fn, ok.get()));
            if (!fresh) return nullptr;
        }
        f.verdict = std::move(fresh);
        if (own_dict_set(ai, n->evalfn_memoisable, f.verdict.get(), n) < 0) return nullptr;
    }
    // if verdict[1] and not raised and all(type(a) in _MEMO_KEY_TYPES
    //                                      for a in args):
    //     ai._evalfn_cache = (eval_fn, key, status)
    // (write_memo: into the row by the descriptor's rule, or through the
    // attribute.)
    int memoise;
    {
        Ref v1(subscript(f.verdict.get(), 1, n->one));
        if (!v1) return nullptr;
        memoise = PyObject_IsTrue(v1.get());
    }
    if (memoise < 0) return nullptr;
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

PyObject* eval_conditional_call(const Ctx& c, PyObject* ai, PyObject* eval_fn, PyObject* args,
                                 bool count_entry = true);

// The oracle's `_refresh_conditional_status_python(ai)`, statement for statement.
PyObject* refresh_impl(PyObject* ai, PyObject* g) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    ++g_s2_runs;
    // The frame's locals (co_varnames: ai, eval_fn, args).
    struct Frame {
        Ref eval_fn, args;
        void release() {
            eval_fn = Ref();
            args = Ref();
        }
        ~Frame() { release(); }
    } f;
    // eval_fn = ai._evaluation_function
    f.eval_fn = Ref(PyObject_GetAttr(ai, n->evaluation_function));
    if (!f.eval_fn) return nullptr;
    if (f.eval_fn.get() != Py_None) {
        // args = [c.GetStatus() for c in ai._conditions]
        f.args = Ref(statuses_of(ai, n));
        if (!f.args) return nullptr;
        // ai._status = _eval_conditional(ai, eval_fn, args)
        {
            // `_eval_conditional`'s body, natively, as _tick_conditional's
            // (no lookup of the global: Stage 5a Task 6a). refresh_impl
            // already counted this entry (++g_s2_runs above).
            Ref value(eval_conditional_call(Ctx{g, n}, ai, f.eval_fn.get(), f.args.get(),
                                            /*count_entry=*/false));
            if (!value) return nullptr;
            if (owned_set(ai, n->status, value.get()) < 0) return nullptr;
        }
        // if (ai._status == US_ACTIVE and ai._contained_ai is not None
        //         and ai._contained_ai._status == US_DONE):
        //     ai._status = US_DONE
        {
            Ref st(owned_get(ai, n->status));
            if (!st) return nullptr;
            Ref active(load_global(g, n->us_active));
            if (!active) return nullptr;
            const int is_active = compare_owned(std::move(st), std::move(active), Py_EQ);
            if (is_active < 0) return nullptr;
            if (is_active) {
                bool has_contained;
                {
                    Ref ca(PyObject_GetAttr(ai, n->contained_ai));
                    if (!ca) return nullptr;
                    has_contained = ca.get() != Py_None;
                }
                if (has_contained) {
                    Ref cst;
                    {
                        Ref ca(PyObject_GetAttr(ai, n->contained_ai));
                        if (!ca) return nullptr;
                        cst = Ref(owned_get(ca.get(), n->status));
                        if (!cst) return nullptr;
                    }
                    Ref done(load_global(g, n->us_done));
                    if (!done) return nullptr;
                    const int is_done = compare_owned(std::move(cst), std::move(done), Py_EQ);
                    if (is_done < 0) return nullptr;
                    if (is_done) {
                        Ref d(load_global(g, n->us_done));
                        if (!d) return nullptr;
                        if (owned_set(ai, n->status, d.get()) < 0) return nullptr;
                    }
                }
            }
        }
        f.release();
        Py_RETURN_NONE;
    }
    // if not ai._conditions: return
    {
        Ref conds(PyObject_GetAttr(ai, n->conditions));
        if (!conds) return nullptr;
        const int t = PyObject_IsTrue(conds.get());
        if (t < 0) return nullptr;
        if (!t) {
            conds = Ref();
            f.release();
            Py_RETURN_NONE;
        }
    }
    // ai._status = US_ACTIVE if any(c.GetStatus() != 0 for c in ...) else US_DORMANT
    const int any = any_condition_of(ai, n);
    if (any < 0) return nullptr;
    Ref value(load_global(g, any ? n->us_active : n->us_dormant));
    if (!value) return nullptr;
    if (owned_set(ai, n->status, value.get()) < 0) return nullptr;
    value = Ref();
    f.release();
    Py_RETURN_NONE;
}

// ── S4: the walk ────────────────────────────────────────────────────────────
// THE REFERENCE is the oracle's `_tick_ai_python`, `_dispatch_ai`, the
// stock `_tick_*` handlers and the helpers they call by global name
// (`_dispatch_priority_child`, `_queue_got_focus`, `_focus_instance_of`,
// `_retain_subtree_focus`, `_note_due_ret`); each step names the statement it
// stands for. The rules (aitree.h) in short:
//  - since Stage 5c Task 5 the walk's dispatch and root end run in the
//    Python-free core (native/src/combat/src/ai_walk.cc), which holds AI
//    rows by handle and owns the walk state (the depth, the out-of-action
//    slot, the reached and reached-all lists); every arm that needs Python
//    is one op of `HostBridge` below (THE BRIDGE), which makes that arm's
//    Python calls in the oracle's order;
//  - the per-kind handlers stay here (the transitional `run_kind` op, until
//    Task 7), reached by handle, and use the core's walk-state API;
//  - the driver functions (`tick_ai`, `_dispatch_ai`, the `_tick_*`
//    handlers, the helpers above, the reconcilers, the S2 names) run their
//    native bodies directly, with no lookup of their module globals (Stage
//    5a Task 6a, spec R1 / R8 class i), and a node's handler is its row's
//    kind (Stage 5c P5); glue with a Python body of its own
//    (`_activate_builder`, `_memoisable_evalfunc`, `fire_ai_done`, ...) is
//    still called by its module-global name at the call (R8 class ii);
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

// A transitional handler's run of kind `k` (aitree_walk_counts).
void note_kind_run(int k) { aw::note_kind_run(static_cast<aw::NodeKind>(k)); }

// ── THE BRIDGE (native App layer Stage 5c Task 5; spec R4, R5, R6; plan P2,
// P3, P6, P7, P19, P21; our design) ──────────────────────────────────────────

// Pending GotFocus (`_pending_got_focus`) stays here (P2): an exact Python
// list of (node, inst) tuples, appended only by `_queue_got_focus`'s body;
// the core reads its length (PyList_GET_SIZE, no Python). Created on first
// use, never freed.
PyObject* g_pending = nullptr;

// The pending list, borrowed; nullptr with an error.
PyObject* pending_list() {
    if (g_pending == nullptr) g_pending = PyList_New(0);
    return g_pending;
}

// The TEST-ONLY walk observer (P6; aitree_set_walk_observer), owned.
PyObject* g_walk_observer = nullptr;

// How many bridge ops are running (any HostBridge): the host pins what the
// core holds whenever control comes back to Python-running code inside one
// (THE PINS below).
long g_op_depth = 0;

// R4's lookup: the live object of AiNode / Condition row `h`, owned;
// nullptr with ValueError (stale or unknown) or RuntimeError (the row is
// live, its object gone). Defined with THE ROW TABLE below.
PyObject* live_object(std::int64_t h);

// THE PINS (spec R6, plan P3). Each held handle the core reports
// (ai_walk::unpinned) gets one owned reference here, counted per handle,
// at every bridge op's entry, right after a handler pushes focus, and when
// a walk nested in a bridge op returns to its handler; ai_walk::unpin
// releases them where Python released the item. A dead weak reference (a
// live row whose object is gone) is R4's RuntimeError.
struct Pin {
    PyObject* obj;
    long count;
};
std::unordered_map<std::int64_t, Pin>* g_pins = nullptr;

int capture_visits();

int pin_held() {
    static std::vector<std::int64_t> want;  // no Python runs while it is used
    want.clear();
    aw::unpinned(&want);
    if (want.empty()) return capture_visits();
    if (g_pins == nullptr) g_pins = new std::unordered_map<std::int64_t, Pin>();
    for (std::size_t i = 0; i < want.size(); ++i) {
        auto it = g_pins->find(want[i]);
        if (it != g_pins->end()) {
            ++it->second.count;
            continue;
        }
        PyObject* o = live_object(want[i]);
        if (o == nullptr) {
            // Undo this step's pins (each object had a reference of its own
            // before, so no release here can finalise it).
            for (std::size_t k = i; k-- > 0;) {
                auto p = g_pins->find(want[k]);
                if (--p->second.count == 0) {
                    PyObject* obj = p->second.obj;
                    g_pins->erase(p);
                    Py_DECREF(obj);
                }
            }
            return -1;
        }
        g_pins->emplace(want[i], Pin{o, 1});
    }
    aw::mark_pinned();
    return capture_visits();
}

// Release one pin of each handle, in order: a release that frees the item
// runs its finaliser here, with any pending error kept aside (a frame's
// locals are released while its exception propagates). Never fails.
int unpin_handles(std::span<const std::int64_t> hs) {
    if (g_pins == nullptr || hs.empty()) return 0;
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    for (const std::int64_t h : hs) {
        auto it = g_pins->find(h);
        if (it == g_pins->end()) continue;
        if (--it->second.count > 0) continue;
        PyObject* o = it->second.obj;
        g_pins->erase(it);  // erased first: the release may run a walk
        Py_DECREF(o);
    }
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

// `name` in `o`'s instance dict, owned (None when absent); nullptr with an
// error. No Python runs (an exact dict).
PyObject* own_dict_value(PyObject* o, PyObject* name) {
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) d = k2_dict_of(o);
    PyObject* v = d != nullptr ? PyDict_GetItemWithError(d, name) : nullptr;
    if (v == nullptr && PyErr_Occurred()) return nullptr;
    return Py_NewRef(v != nullptr ? v : Py_None);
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
        rec->f.inst = Ref(own_dict_value(o.get(), n->preprocessing_instance));
        if (!rec->f.inst) return undo();
        rec->f.method = Ref(own_dict_value(o.get(), n->preprocessing_method));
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

// `unpin`'s release: the top `k` (0 or 1) visit record's head locals, then
// the handles (the frame's `contained`), then its tail locals (co_varnames
// order); any pending error kept aside (a frame's locals go while its
// exception propagates). Never fails.
void release_frame(std::size_t k, std::span<const std::int64_t> handles) {
    std::unique_ptr<VisitRecord> rec;
    if (k > 0 && g_visits != nullptr && !g_visits->empty()) {
        rec = std::move(g_visits->back());
        g_visits->pop_back();  // popped first: a release may run a walk
    }
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    if (rec) rec->f.release_head();
    unpin_handles(handles);
    if (rec) rec->f.release_tail();
    rec.reset();
    PyErr_Restore(et, ev, etb);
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
// after forget_rows -- raises TypeError naming its type. 0 / -1.
int handle_of(PyObject* o, std::int64_t* h) {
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
        if (overflow == 0 && dauntless::combat::mirror().ai_node(x) != nullptr) {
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
    PyErr_Format(PyExc_TypeError,
                 "aitree: the AI walk reached a %.200s, which has no AiNode row "
                 "(every node must be an engine.appc.ai.ArtificialIntelligence; "
                 "spec R3)",
                 Py_TYPE(o)->tp_name);
    return -1;
}

// `_reached_this_tick.append(node)` from a handler: the core's list, the
// node pinned at once (the handler goes on running Python). 0 / -1.
int reached_push(PyObject* node) {
    std::int64_t h = -1;
    if (handle_of(node, &h) < 0) return -1;
    aw::reached_push(h);
    return pin_held();
}

// The bridge of one entry into the walk (a host tick, the roster's root
// walk, a handler's rollback, the walk-state release). `c.g` is ai_driver's
// globals (nullptr where no op needs them); `gt` the entry's game time
// object, handed to Python as it came (the core gets it as a double, P12).
// The breakdown flag is read once, at init (R15). Every op starts with the
// pin step (P3) and runs with the GIL held. Defined after the handlers.
class HostBridge final : public aw::Bridge {
public:
    HostBridge(const Ctx& c, PyObject* gt) : c_(c), gt_(gt) {}
    int init();  // reads `_AI_BREAKDOWN`; 0 / -1
    int run_kind(std::int64_t node, aw::NodeKind kind, double gt, std::int64_t* status) override;
    int foreign(std::int64_t node, double gt, std::int64_t* status) override;
    int timed(std::int64_t node, aw::NodeKind kind, double gt, std::int64_t* status) override;
    int lost_focus(std::int64_t node) override;
    int flush_got_focus() override;
    std::size_t pending_len() const override;
    int pending_truncate(std::size_t n) override;
    int activation_hook(std::int64_t node, bool activated) override;
    int root_list(std::int64_t root, aw::RootList which, bool store,
                  std::vector<std::int64_t>* handles) override;
    int observe_root(std::int64_t node) override;
    int unpin(std::span<const std::int64_t> handles, std::size_t visits) override;
    bool breakdown() const override { return breakdown_; }
    bool observing() const override { return g_walk_observer != nullptr; }
    int queue_got_focus(std::int64_t node) override;
    int plain_step(std::int64_t node, double gt) override;
    int preprocess_step(std::int64_t node, double gt, std::int64_t arity,
                        std::int64_t* result) override;
    int select_target_init(std::int64_t node) override;
    int arity_probe(std::int64_t node, std::int64_t* arity) override;
    int activate_builder(std::int64_t node) override;
    int retain_subtree_focus(std::int64_t node) override;
    int bad_ref(std::int64_t node, dauntless::combat::Field field) override;

private:
    const Ctx& c_;
    PyObject* gt_;
    bool breakdown_ = false;
};

// One op's extent (g_op_depth) and its P3 pin step.
struct OpScope {
    OpScope() { ++g_op_depth; }
    ~OpScope() { --g_op_depth; }
    OpScope(const OpScope&) = delete;
    OpScope& operator=(const OpScope&) = delete;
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
    return PyObject_Vectorcall(fn, args, 2, nullptr);
}

PyObject* call3(PyObject* fn, PyObject* a, PyObject* b, PyObject* d) {
    PyObject* args[3] = {a, b, d};
    return PyObject_Vectorcall(fn, args, 3, nullptr);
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

// `obj.attr OP <global>` jumped on: the attribute, the global, COMPARE_OP
// (operands released before the truth test). 1, 0, or -1.
int attr_cmp_global(const Ctx& c, PyObject* obj, PyObject* attr, PyObject* gname, int op) {
    Ref a(owned_get(obj, attr));  // an owned node scalar by handle (Stage 5c)
    if (!a) return -1;
    Ref b(load_global(c.g, gname));
    if (!b) return -1;
    return compare_owned(std::move(a), std::move(b), op);
}

// `local OP <global>` jumped on. 1, 0, or -1.
int local_cmp_global(const Ctx& c, PyObject* local, PyObject* gname, int op) {
    Ref b(load_global(c.g, gname));
    if (!b) return -1;
    return compare_owned(Ref(Py_NewRef(local)), std::move(b), op);
}

// `obj.attr = <global>`.
int set_attr_global(const Ctx& c, PyObject* obj, PyObject* attr, PyObject* gname) {
    Ref v(load_global(c.g, gname));
    if (!v) return -1;
    return owned_set(obj, attr, v.get());  // an owned node scalar by handle (Stage 5c)
}

// `d.get(key)` / `d.get(key, dflt)` (dflt nullptr: the one-argument form).
PyObject* dict_get(PyObject* d, PyObject* key, PyObject* dflt, const Names* n) {
    if (PyDict_CheckExact(d)) {
        PyObject* v = PyDict_GetItemWithError(d, key);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
        return Py_NewRef(dflt != nullptr ? dflt : Py_None);
    }
    if (dflt == nullptr) return PyObject_CallMethodOneArg(d, n->get, key);
    return PyObject_CallMethodObjArgs(d, n->get, key, dflt, nullptr);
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

// `tick_ai(node, game_time)` as a statement (its result popped): the native
// walk itself, with no lookup of the module global (Stage 5a Task 6a, spec
// R1 / R8 class i: a patched `tick_ai` is not seen by the walk). 0 / -1.
int tick_stmt(const Ctx& c, PyObject* node, PyObject* gt) {
    Ref r(tick_impl(c, node, gt));
    return r ? 0 : -1;
}

// `tick_ai(obj.<attr>, game_time)` as a statement: the attribute, then the
// walk; the argument goes with the callee's frame, before the result is
// popped. 0 / -1.
int tick_attr_stmt(const Ctx& c, PyObject* obj, PyObject* attr, PyObject* gt) {
    Ref arg(PyObject_GetAttr(obj, attr));
    if (!arg) return -1;
    Ref r(tick_impl(c, arg.get(), gt));
    if (!r) return -1;
    arg = Ref();
    r = Ref();
    return 0;
}

// `_note_due(obj._next_update_time)` as a statement: the attribute, then the
// native body (note_due_value), with no lookup of the module global. 0 / -1.
int note_due_attr_stmt(const Ctx& c, PyObject* obj) {
    Ref when(owned_get(obj, c.n->next_update_time));
    if (!when) return -1;
    return note_due_value(when.get());
}

// `body()` run with `exc` as the exception being handled, as inside an
// `except` block (PUSH_EXC_INFO ... POP_EXCEPT): `exc` is written into the
// thread's topmost exc_info item and the item's previous value is put back
// exactly afterwards (the report returns with the same item on top: every
// frame and generator pops what it pushes). Not PyErr_Get/
// SetHandledException: inside a generator whose own item is empty the
// getter reads through to the outer item and the setter would then write
// that into the generator's item, which it would carry past the outer
// `except` (Task 4 review). `body` returns an owned result or nullptr.
// Platform: `_PyErr_StackItem` is `{exc_value, previous_item}` and
// `PyThreadState::exc_info` points at the topmost one on 3.11-3.14
// (cpython/pystate.h, checked against the 3.11 and 3.14 headers); any
// other build uses the public pair, exact except inside such a generator.
template <class F>
PyObject* while_handling(PyObject* exc, F&& body) {
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000
    _PyErr_StackItem* item = PyThreadState_Get()->exc_info;
    PyObject* prev = item->exc_value;  // owned by the item; taken over here
    item->exc_value = Py_NewRef(exc);
    PyObject* r = body();
    Py_XSETREF(item->exc_value, prev);
    return r;
#else
    PyObject* prev = PyErr_GetHandledException();
    PyErr_SetHandledException(exc);
    PyObject* r = body();
    PyErr_SetHandledException(prev);
    Py_XDECREF(prev);
    return r;
#endif
}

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
        return PyObject_Vectorcall(fn.get(), args, 4, nullptr);
    }));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

// `_run_script_step(ai, call)`'s statement, made natively: `call()` under
// the script-step policy (script_step_result). Owned.
PyObject* run_script_step(const Ctx& c, PyObject* ai, PyObject* call) {
    return script_step_result(c, ai, PyObject_CallNoArgs(call));
}

// `_focus_instance_of(node)`'s body. Owned.
PyObject* focus_instance_of_impl(const Ctx& c, PyObject* node) {
    const Names* n = c.n;
    struct Frame {
        Ref d, script_inst;
        void release() {
            d = Ref();
            script_inst = Ref();
        }
        ~Frame() { release(); }
    } f;
    // d = getattr(node, "__dict__", {})
    {
        PyObject* r = nullptr;
        const int has = lookup_attr(node, n->dict, &r);
        if (has < 0) return nullptr;
        Ref d(has ? r : PyDict_New());
        if (!d) return nullptr;
        f.d = std::move(d);
    }
    // script_inst = d.get("_script_instance")
    {
        Ref v(dict_get(f.d.get(), n->script_instance, nullptr, n));
        if (!v) return nullptr;
        f.script_inst = std::move(v);
    }
    // if script_inst is not None: return script_inst
    if (f.script_inst.get() != Py_None) {
        Ref ret(Py_NewRef(f.script_inst.get()));
        f.release();
        return ret.steal();
    }
    // return d.get("_preprocessing_instance")
    Ref ret(dict_get(f.d.get(), n->preprocessing_instance, nullptr, n));
    if (!ret) return nullptr;
    f.release();
    return ret.steal();
}

// `_queue_got_focus(node)`'s body after its first statement, the
// `queue_got_focus` op (Stage 5c Task 6: the core read `if
// node._got_focus_called: return` on the row). Owned None.
PyObject* queue_got_focus_impl(const Ctx& c, PyObject* node) {
    struct Frame {
        Ref inst, queued, inst2;  // inst, queued, _inst
        void release() {
            inst = Ref();
            queued = Ref();
            inst2 = Ref();
        }
        ~Frame() { release(); }
    } f;
    // inst = _focus_instance_of(node)   (its body, natively)
    {
        Ref v(focus_instance_of_impl(c, node));
        if (!v) return nullptr;
        f.inst = std::move(v);
    }
    // if inst is None: return
    if (f.inst.get() == Py_None) {
        f.release();
        Py_RETURN_NONE;
    }
    // for queued, _inst in _pending_got_focus:
    //     if queued is node: return
    {
        Ref it;
        {
            PyObject* l = pending_list();
            if (l == nullptr) return nullptr;
            it = Ref(PyObject_GetIter(l));
            if (!it) return nullptr;
        }
        for (;;) {
            Ref item(PyIter_Next(it.get()));
            if (!item) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            Ref a, b;
            if (unpack2(item.get(), &a, &b) < 0) return nullptr;
            item = Ref();
            f.queued = std::move(a);
            f.inst2 = std::move(b);
            if (f.queued.get() == node) {
                it = Ref();
                f.release();
                Py_RETURN_NONE;
            }
        }
    }
    // _pending_got_focus.append((node, inst))   (the list loaded first, as
    // LOAD_GLOBAL precedes BUILD_TUPLE; an exact list: no Python runs)
    {
        PyObject* l = pending_list();
        if (l == nullptr) return nullptr;
        Ref t(PyTuple_Pack(2, node, f.inst.get()));
        if (!t) return nullptr;
        if (PyList_Append(l, t.get()) < 0) return nullptr;
    }
    f.release();
    Py_RETURN_NONE;
}

// `_retain_subtree_focus(ai)`'s body: the `retain_subtree_focus` op, for a
// subtree the core's row walk cannot follow (ai_walk.h THE LEAF KINDS).
// Owned None.
PyObject* retain_subtree_focus_impl(const Ctx& c, PyObject* ai) {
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
            if (t && reached_push(f.nn.get()) < 0) return nullptr;
        }
        // child = n.__dict__.get("_contained_ai")
        {
            Ref v(obj_dict_get(f.nn.get(), n->contained_ai, nullptr, n));
            if (!v) return nullptr;
            f.child = std::move(v);
        }
        // if child is not None: stack.append(child)
        if (f.child.get() != Py_None) f.stack.emplace_back(Py_NewRef(f.child.get()));
        // for c in (n.__dict__.get("_ais") or ()):
        //     stack.append(c[1] if isinstance(c, tuple) else c)
        Ref it;
        {
            Ref v(obj_dict_get(f.nn.get(), n->ais, nullptr, n));
            if (!v) return nullptr;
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

// The S2 names below run their native bodies with no lookup of the module
// global (Stage 5a Task 6a, spec R1 / R8 class i): a patch of
// `_refresh_conditional_status`, `_eval_conditional` (or a swapped
// `__code__`) is not seen by the walk; the forwarders stay the Python entry
// points into the same bodies.

// `_refresh_conditional_status(child)` as a statement. 0 / -1.
int refresh_stmt(const Ctx& c, PyObject* child) {
    Ref v(refresh_impl(child, c.g));
    return v ? 0 : -1;
}

// `_condition_statuses(ai)`'s body. Owned.
PyObject* condition_statuses_call(const Ctx& c, PyObject* ai) {
    ++g_s2_runs;
    return statuses_of(ai, c.n);
}

// `_any_condition(ai)`'s body. Owned (a bool).
PyObject* any_condition_call(const Ctx& c, PyObject* ai) {
    ++g_s2_runs;
    const int any = any_condition_of(ai, c.n);
    if (any < 0) return nullptr;
    return Py_NewRef(any ? Py_True : Py_False);
}

// `_eval_conditional(ai, eval_fn, args)`'s body. Owned.
PyObject* eval_conditional_call(const Ctx& c, PyObject* ai, PyObject* eval_fn, PyObject* args,
                                 bool count_entry) {
    if (count_entry) ++g_s2_runs;
    return eval_impl(ai, eval_fn, args, c.g, c.n);
}

// ── S3: the root end's Python arms ──────────────────────────────────────────
// THE REFERENCE is the oracle's `_dispatch_lost_focus` and
// `_flush_pending_got_focus`. Since Stage 5c Task 5 the reconcilers
// themselves (`_reconcile_focus`, `_reconcile_active`, the SetActive /
// SetInactive edge on the row) run in the core (ai_walk.cc); these two
// bodies are the `lost_focus` and `flush_got_focus` bridge ops (and
// `_dispatch_lost_focus` aitree_run's too, for ships._deactivate_ai_tree).
// LostFocus / GotFocus are called directly under the script-step policy
// (script_step_result), in Python's order.

// `_dispatch_lost_focus(node)`'s body. Owned None.
PyObject* dispatch_lost_focus_impl(const Ctx& c, PyObject* node) {
    const Names* n = c.n;
    struct Frame {
        Ref inst, lost;
        void release() {
            inst = Ref();
            lost = Ref();
        }
        ~Frame() { release(); }
    } f;
    // inst = _focus_instance_of(node)   (its body, natively)
    {
        Ref v(focus_instance_of_impl(c, node));
        if (!v) return nullptr;
        f.inst = std::move(v);
    }
    // lost = getattr(inst, "LostFocus", None) if inst is not None else None
    {
        Ref v(f.inst.get() != Py_None ? getattr_or(f.inst.get(), n->lost_focus, Py_None)
                                      : Py_NewRef(Py_None));
        if (!v) return nullptr;
        f.lost = std::move(v);
    }
    // if callable(lost): _run_script_step(node, lost)
    if (PyCallable_Check(f.lost.get())) {
        Ref r(run_script_step(c, node, f.lost.get()));
        if (!r) return nullptr;
    }
    // node._has_focus = False
    if (owned_set(node, n->has_focus, Py_False) < 0) return nullptr;
    // node._got_focus_called = False
    if (owned_set(node, n->got_focus_called, Py_False) < 0) return nullptr;
    f.release();
    Py_RETURN_NONE;
}

// `_flush_pending_got_focus()`'s body. Owned None.
PyObject* flush_pending_impl(const Ctx& c) {
    const Names* n = c.n;
    struct Frame {
        Ref pending, node, inst, got;
        void release() {
            pending = Ref();
            node = Ref();
            inst = Ref();
            got = Ref();
        }
        ~Frame() { release(); }
    } f;
    // if not _pending_got_focus: return   (an exact list: no Python runs)
    PyObject* l = pending_list();
    if (l == nullptr) return nullptr;
    if (PyList_GET_SIZE(l) == 0) {
        f.release();
        Py_RETURN_NONE;
    }
    // pending = list(_pending_got_focus)
    f.pending = Ref(PyList_GetSlice(l, 0, PyList_GET_SIZE(l)));
    if (!f.pending) return nullptr;
    // del _pending_got_focus[:]
    if (PyList_SetSlice(l, 0, PyList_GET_SIZE(l), nullptr) < 0) return nullptr;
    // for node, inst in pending:
    Ref it(PyObject_GetIter(f.pending.get()));
    if (!it) return nullptr;
    for (;;) {
        Ref item(PyIter_Next(it.get()));
        if (!item) {
            if (PyErr_Occurred()) return nullptr;
            break;
        }
        Ref a, b;
        if (unpack2(item.get(), &a, &b) < 0) return nullptr;
        item = Ref();
        f.node = std::move(a);
        f.inst = std::move(b);
        // if node._got_focus_called: continue
        {
            Ref v(owned_get(f.node.get(), n->got_focus_called));
            if (!v) return nullptr;
            const int t = PyObject_IsTrue(v.get());
            if (t < 0) return nullptr;
            if (t) continue;
        }
        // got = getattr(inst, "GotFocus", None)
        {
            Ref v(getattr_or(f.inst.get(), n->got_focus, Py_None));
            if (!v) return nullptr;
            f.got = std::move(v);
        }
        // if callable(got): _run_script_step(node, got)
        if (PyCallable_Check(f.got.get())) {
            Ref r(run_script_step(c, f.node.get(), f.got.get()));
            if (!r) return nullptr;
        }
        // node._got_focus_called = True
        if (owned_set(f.node.get(), n->got_focus_called, Py_True) < 0) return nullptr;
    }
    it = Ref();
    f.release();
    Py_RETURN_NONE;
}

// ── the stock handlers ──────────────────────────────────────────────────────

// `return ai._status`, the frame released after the value is loaded.
template <typename F>
PyObject* return_status(PyObject* ai, const Names* n, F& frame) {
    Ref r(owned_get(ai, n->status));
    if (!r) return nullptr;
    frame.release();
    return r.steal();
}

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
    {
        Ref v(PyObject_GetAttr(ai, n->script_instance));
        if (!v) return nullptr;
        if (v.get() == Py_None) {
            v = Ref(PyObject_CallMethodNoArgs(ai, n->get_script_instance));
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
        Ref v(PyCallable_Check(f.next_update_fn.get()) ? PyObject_CallNoArgs(f.next_update_fn.get())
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

// _dispatch_priority_child's body. Owned status. The walk-state lists are
// the core's (Stage 5c Task 5): their lengths are C counts, and the
// rollback is ai_walk::reached_truncate (the three `del` statements, the
// cut items' pins released, pending through the bridge).
PyObject* dispatch_priority_child_impl(const Ctx& c, PyObject* child, PyObject* gt) {
    const Names* n = c.n;
    struct Frame {
        Ref had_focus, had_got;
        void release() {
            had_focus = Ref();
            had_got = Ref();
        }
        ~Frame() { release(); }
    } f;
    // focus_n = len(_reached_this_tick)
    // all_n = len(_reached_this_tick_all)
    // pending_n = len(_pending_got_focus)
    const std::size_t focus_n = aw::reached_len();
    const std::size_t all_n = aw::reached_all_len();
    PyObject* pending = pending_list();
    if (pending == nullptr) return nullptr;
    const std::size_t pending_n = static_cast<std::size_t>(PyList_GET_SIZE(pending));
    // had_focus = child._has_focus
    f.had_focus = Ref(owned_get(child, n->has_focus));
    if (!f.had_focus) return nullptr;
    // had_got = child._got_focus_called
    f.had_got = Ref(owned_get(child, n->got_focus_called));
    if (!f.had_got) return nullptr;
    // tick_ai(child, game_time)
    if (tick_stmt(c, child, gt) < 0) return nullptr;
    // if child._status != US_ACTIVE:
    const int ne = attr_cmp_global(c, child, n->status, n->us_active, Py_NE);
    if (ne < 0) return nullptr;
    if (ne) {
        // del _reached_this_tick[focus_n:] (and the other two)
        // _reached_this_tick_all_ids.clear(); .update(...)   (the core's
        // dedup reads the reached-all list itself)
        HostBridge b(c, gt);
        if (aw::reached_truncate(b, focus_n, all_n, pending_n) < 0) return nullptr;
        // child._has_focus = had_focus
        if (owned_set(child, n->has_focus, f.had_focus.get()) < 0) return nullptr;
        // child._got_focus_called = had_got
        if (owned_set(child, n->got_focus_called, f.had_got.get()) < 0) return nullptr;
    }
    // return child._status
    return return_status(child, n, f);
}

// `_dispatch_priority_child(child, game_time)` (its body, natively). Owned
// status.
PyObject* dispatch_priority_child_call(const Ctx& c, PyObject* child, PyObject* gt) {
    return dispatch_priority_child_impl(c, child, gt);
}

// `isinstance(obj, <global class>)`. 1, 0, -1.
int isinstance_global(const Ctx& c, PyObject* obj, PyObject* gname) {
    Ref cls(load_global(c.g, gname));
    if (!cls) return -1;
    return PyObject_IsInstance(obj, cls.get());
}

// `_note_due_ret(child._next_update_time)`'s truth: the attribute, then
// the body (`_note_due(when); return True`) inline, with no lookup of either
// module global (Stage 5a Task 6a, spec R8 class i). 1, or -1.
int note_due_ret_test(const Ctx& c, PyObject* child) {
    Ref when(owned_get(child, c.n->next_update_time));
    if (!when) return -1;
    if (note_due_value(when.get()) < 0) return -1;
    return 1;
}

// _tick_priority_list
PyObject* priority_list_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    const Names* n = c.n;
    note_kind_run(kPriorityList);
    struct Frame {
        Ref prio, child;  // _prio, child
        void release() {
            prio = Ref();
            child = Ref();
        }
        ~Frame() { release(); }
    } f;
    // for _prio, child in ai._ais:
    Ref it;
    {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        it = Ref(PyObject_GetIter(ais.get()));
        if (!it) return nullptr;
    }
    // A `return` inside the loop: the value is loaded, then the iterator
    // popped, then the frame cleared.
    auto return_in_loop = [&](Ref& iter) -> PyObject* {
        Ref r(owned_get(ai, n->status));
        if (!r) return nullptr;
        iter = Ref();
        f.release();
        return r.steal();
    };
    for (;;) {
        {
            Ref item(PyIter_Next(it.get()));
            if (!item) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            Ref a, b;
            if (unpack2(item.get(), &a, &b) < 0) return nullptr;
            item = Ref();
            f.prio = std::move(a);
            f.child = std::move(b);
        }
        // `child` borrows the frame's own slot, which only this loop rebinds.
        PyObject* child = f.child.get();
        // if isinstance(child, ConditionalAI): _refresh_conditional_status(child)
        {
            const int is = isinstance_global(c, child, n->conditional_cls);
            if (is < 0) return nullptr;
            if (is && refresh_stmt(c, child) < 0) return nullptr;
        }
        // if child._status == US_DONE: continue
        {
            const int done = attr_cmp_global(c, f.child.get(), n->status, n->us_done, Py_EQ);
            if (done < 0) return nullptr;
            if (done) continue;
        }
        // if child._status == US_DORMANT:
        {
            const int dormant =
                attr_cmp_global(c, f.child.get(), n->status, n->us_dormant, Py_EQ);
            if (dormant < 0) return nullptr;
            if (dormant) {
                // if not (isinstance(child, PreprocessingAI)
                //         and _note_due_ret(child._next_update_time)
                //         and game_time >= child._next_update_time):
                //     continue
                int probe = isinstance_global(c, f.child.get(), n->preprocessing_cls);
                if (probe < 0) return nullptr;
                if (probe) {
                    probe = note_due_ret_test(c, f.child.get());
                    if (probe < 0) return nullptr;
                }
                if (probe) {
                    Ref due(owned_get(f.child.get(), n->next_update_time));
                    if (!due) return nullptr;
                    probe = compare_owned(Ref(Py_NewRef(gt)), std::move(due), Py_GE);
                    if (probe < 0) return nullptr;
                }
                if (!probe) continue;
                // if _dispatch_priority_child(child, game_time) == US_ACTIVE:
                //     ai._status = US_ACTIVE
                //     return ai._status
                // continue
                Ref st(dispatch_priority_child_call(c, f.child.get(), gt));
                if (!st) return nullptr;
                Ref active(load_global(c.g, n->us_active));
                if (!active) return nullptr;
                const int eq = compare_owned(std::move(st), std::move(active), Py_EQ);
                if (eq < 0) return nullptr;
                if (eq) {
                    if (set_attr_global(c, ai, n->status, n->us_active) < 0) return nullptr;
                    return return_in_loop(it);
                }
                continue;
            }
        }
        // if _dispatch_priority_child(child, game_time) == US_ACTIVE:
        //     ai._status = US_ACTIVE
        // return ai._status
        {
            Ref st(dispatch_priority_child_call(c, f.child.get(), gt));
            if (!st) return nullptr;
            Ref active(load_global(c.g, n->us_active));
            if (!active) return nullptr;
            const int eq = compare_owned(std::move(st), std::move(active), Py_EQ);
            if (eq < 0) return nullptr;
            if (eq && set_attr_global(c, ai, n->status, n->us_active) < 0) return nullptr;
        }
        return return_in_loop(it);
    }
    it = Ref();
    // if ai._ais and all(c._status == US_DONE for _p, c in ai._ais):
    //     ai._status = US_DONE
    int all_done;
    {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        all_done = PyObject_IsTrue(ais.get());
        if (all_done < 0) return nullptr;
    }
    if (all_done) {
        Ref git;
        {
            Ref ais(PyObject_GetAttr(ai, n->ais));
            if (!ais) return nullptr;
            git = Ref(PyObject_GetIter(ais.get()));
            if (!git) return nullptr;
        }
        Ref p, cc;  // the generator's frame: `.0` (git), `_p`, `c`
        for (;;) {
            Ref item(PyIter_Next(git.get()));
            if (!item) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            Ref a, b;
            if (unpack2(item.get(), &a, &b) < 0) return nullptr;
            item = Ref();
            p = std::move(a);
            cc = std::move(b);
            const int done = attr_cmp_global(c, cc.get(), n->status, n->us_done, Py_EQ);
            if (done < 0) return nullptr;
            if (!done) {
                all_done = 0;
                break;
            }
        }
        git = Ref();
        p = Ref();
        cc = Ref();
        if (all_done && set_attr_global(c, ai, n->status, n->us_done) < 0) return nullptr;
    }
    // return ai._status
    return return_status(ai, n, f);
}

// _tick_sequence's `_wrap_or_finish(i)` (a closure over `ai`). Owned: None
// (finished) or the int 0.
PyObject* wrap_or_finish(const Ctx& c, PyObject* ai, PyObject* i) {
    const Names* n = c.n;
    struct Frame {
        Ref remaining, child;
        void release() {
            remaining = Ref();
            child = Ref();
        }
        ~Frame() { release(); }
    } f;
    // remaining = int(getattr(ai, "_loops_remaining", 1))
    {
        Ref v(owned_get_or(ai, n->loops_remaining, n->one));
        if (!v) return nullptr;
        Ref as_int(PyNumber_Long(v.get()));
        if (!as_int) return nullptr;
        v = Ref();
        f.remaining = std::move(as_int);
    }
    // if remaining > 0:
    //     remaining -= 1
    //     ai._loops_remaining = remaining
    {
        const int gt0 = compare_owned(Ref(Py_NewRef(f.remaining.get())), Ref(Py_NewRef(n->zero)),
                                      Py_GT);
        if (gt0 < 0) return nullptr;
        if (gt0) {
            Ref v(PyNumber_InPlaceSubtract(f.remaining.get(), n->one));
            if (!v) return nullptr;
            f.remaining = std::move(v);
            if (owned_set(ai, n->loops_remaining, f.remaining.get()) < 0) return nullptr;
        }
    }
    // if remaining == 0:
    //     ai._current_index = i
    //     ai._status = US_DONE
    //     return None
    {
        const int eq0 = compare_owned(Ref(Py_NewRef(f.remaining.get())), Ref(Py_NewRef(n->zero)),
                                      Py_EQ);
        if (eq0 < 0) return nullptr;
        if (eq0) {
            if (owned_set(ai, n->current_index, i) < 0) return nullptr;
            if (set_attr_global(c, ai, n->status, n->us_done) < 0) return nullptr;
            f.release();
            Py_RETURN_NONE;
        }
    }
    // for child in ai._ais: child._status = US_ACTIVE
    {
        Ref it;
        {
            Ref ais(PyObject_GetAttr(ai, n->ais));
            if (!ais) return nullptr;
            it = Ref(PyObject_GetIter(ais.get()));
            if (!it) return nullptr;
        }
        for (;;) {
            Ref next(PyIter_Next(it.get()));
            if (!next) {
                if (PyErr_Occurred()) return nullptr;
                break;
            }
            f.child = std::move(next);
            if (set_attr_global(c, f.child.get(), n->status, n->us_active) < 0) return nullptr;
        }
    }
    // return 0
    f.release();
    return Py_NewRef(n->zero);
}

// _tick_sequence
PyObject* sequence_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    const Names* n = c.n;
    note_kind_run(kSequence);
    struct Frame {
        Ref nlen, idx, child;  // n, idx, child (`_wrap_or_finish` and `_` hold
                               // nothing observable)
        void release() {
            nlen = Ref();
            idx = Ref();
            child = Ref();
        }
        ~Frame() { release(); }
    } f;
    // if not ai._ais:
    //     ai._status = US_DONE
    //     return ai._status
    {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        const int t = PyObject_IsTrue(ais.get());
        if (t < 0) return nullptr;
        if (!t) {
            ais = Ref();
            if (set_attr_global(c, ai, n->status, n->us_done) < 0) return nullptr;
            return return_status(ai, n, f);
        }
    }
    // n = len(ai._ais)
    Py_ssize_t count;
    {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        const Py_ssize_t k = PyObject_Size(ais.get());
        if (k < 0) return nullptr;
        f.nlen = Ref(PyLong_FromSsize_t(k));
        if (!f.nlen) return nullptr;
        count = k;
    }
    // idx = getattr(ai, "_current_index", 0)
    f.idx = Ref(owned_get_or(ai, n->current_index, n->zero));
    if (!f.idx) return nullptr;
    // `idx >= n` (jumped on)
    auto past_end = [&]() -> int {
        return compare_owned(Ref(Py_NewRef(f.idx.get())), Ref(Py_NewRef(f.nlen.get())), Py_GE);
    };
    // idx = _wrap_or_finish(idx); 1 when it finished (idx is None).
    auto wrap = [&]() -> int {
        Ref v(wrap_or_finish(c, ai, f.idx.get()));
        if (!v) return -1;
        f.idx = std::move(v);
        return f.idx.get() == Py_None ? 1 : 0;
    };
    // idx += 1
    auto step = [&]() -> int {
        Ref v(PyNumber_InPlaceAdd(f.idx.get(), n->one));
        if (!v) return -1;
        f.idx = std::move(v);
        return 0;
    };
    // ai._current_index = idx; ai._status = US_ACTIVE; return ai._status
    auto hold = [&]() -> PyObject* {
        if (owned_set(ai, n->current_index, f.idx.get()) < 0) return nullptr;
        if (set_attr_global(c, ai, n->status, n->us_active) < 0) return nullptr;
        return return_status(ai, n, f);
    };
    // for _ in range(n + 1):   (range of an exact int from len(): n + 1 passes)
    for (Py_ssize_t pass = 0; pass <= count; ++pass) {
        // if idx >= n:
        //     idx = _wrap_or_finish(idx)
        //     if idx is None: return ai._status
        {
            const int past = past_end();
            if (past < 0) return nullptr;
            if (past) {
                const int fin = wrap();
                if (fin < 0) return nullptr;
                if (fin) return return_status(ai, n, f);
            }
        }
        // child = ai._ais[idx]
        {
            Ref ais(PyObject_GetAttr(ai, n->ais));
            if (!ais) return nullptr;
            Ref v(PyObject_GetItem(ais.get(), f.idx.get()));
            if (!v) return nullptr;
            ais = Ref();
            f.child = std::move(v);
        }
        // if isinstance(child, ConditionalAI): _refresh_conditional_status(child)
        {
            const int is = isinstance_global(c, f.child.get(), n->conditional_cls);
            if (is < 0) return nullptr;
            if (is && refresh_stmt(c, f.child.get()) < 0) return nullptr;
        }
        // if child._status == US_DORMANT:
        {
            const int dormant =
                attr_cmp_global(c, f.child.get(), n->status, n->us_dormant, Py_EQ);
            if (dormant < 0) return nullptr;
            if (dormant) {
                // if int(getattr(ai, "_skip_dormant", 0)): idx += 1; continue
                int skip;
                {
                    Ref v(getattr_or(ai, n->skip_dormant, n->zero));
                    if (!v) return nullptr;
                    Ref as_int(PyNumber_Long(v.get()));
                    if (!as_int) return nullptr;
                    v = Ref();
                    skip = PyObject_IsTrue(as_int.get());
                    if (skip < 0) return nullptr;
                }
                if (skip) {
                    if (step() < 0) return nullptr;
                    continue;
                }
                // ai._current_index = idx; ai._status = US_ACTIVE; return ai._status
                return hold();
            }
        }
        // if child._status == US_DONE: idx += 1; continue
        {
            const int done = attr_cmp_global(c, f.child.get(), n->status, n->us_done, Py_EQ);
            if (done < 0) return nullptr;
            if (done) {
                if (step() < 0) return nullptr;
                continue;
            }
        }
        // tick_ai(child, game_time)
        if (tick_stmt(c, f.child.get(), gt) < 0) return nullptr;
        // if child._status == US_DONE:
        //     idx += 1
        //     if idx >= n:
        //         idx = _wrap_or_finish(idx)
        //         if idx is None: return ai._status
        {
            const int done = attr_cmp_global(c, f.child.get(), n->status, n->us_done, Py_EQ);
            if (done < 0) return nullptr;
            if (done) {
                if (step() < 0) return nullptr;
                const int past = past_end();
                if (past < 0) return nullptr;
                if (past) {
                    const int fin = wrap();
                    if (fin < 0) return nullptr;
                    if (fin) return return_status(ai, n, f);
                }
            }
        }
        return hold();
    }
    // ai._current_index = 0
    if (owned_set(ai, n->current_index, n->zero) < 0) return nullptr;
    // ai._status = US_ACTIVE if int(getattr(ai, "_loops_remaining", 1)) != 0 else US_DONE
    {
        int more;
        {
            Ref v(owned_get_or(ai, n->loops_remaining, n->one));
            if (!v) return nullptr;
            Ref as_int(PyNumber_Long(v.get()));
            if (!as_int) return nullptr;
            v = Ref();
            more = compare_owned(std::move(as_int), Ref(Py_NewRef(n->zero)), Py_NE);
            if (more < 0) return nullptr;
        }
        if (set_attr_global(c, ai, n->status, more ? n->us_active : n->us_done) < 0)
            return nullptr;
    }
    return return_status(ai, n, f);
}

// _tick_random
PyObject* random_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    const Names* n = c.n;
    note_kind_run(kRandom);
    struct Frame {
        Ref child;
        void release() { child = Ref(); }
        ~Frame() { release(); }
    } f;
    // if not ai._ais: ai._status = US_DONE; return ai._status
    {
        Ref ais(PyObject_GetAttr(ai, n->ais));
        if (!ais) return nullptr;
        const int t = PyObject_IsTrue(ais.get());
        if (t < 0) return nullptr;
        if (!t) {
            ais = Ref();
            if (set_attr_global(c, ai, n->status, n->us_done) < 0) return nullptr;
            return return_status(ai, n, f);
        }
    }
    // child = ai._current_child
    f.child = Ref(PyObject_GetAttr(ai, n->current_child));
    if (!f.child) return nullptr;
    // if child is None or child._status in (US_DONE, US_DORMANT):
    int redraw = f.child.get() == Py_None;
    if (!redraw) {
        Ref st(owned_get(f.child.get(), n->status));
        if (!st) return nullptr;
        Ref pair;
        {
            Ref done(load_global(c.g, n->us_done));
            if (!done) return nullptr;
            Ref dormant(load_global(c.g, n->us_dormant));
            if (!dormant) return nullptr;
            pair = Ref(PyTuple_Pack(2, done.get(), dormant.get()));
            if (!pair) return nullptr;
        }
        redraw = PySequence_Contains(pair.get(), st.get());
        if (redraw < 0) return nullptr;
    }
    if (redraw) {
        // if not ai._untried: ai._untried = list(ai._ais)
        {
            Ref u(PyObject_GetAttr(ai, n->untried));
            if (!u) return nullptr;
            const int t = PyObject_IsTrue(u.get());
            if (t < 0) return nullptr;
            u = Ref();
            if (!t) {
                Ref ais(PyObject_GetAttr(ai, n->ais));
                if (!ais) return nullptr;
                Ref l(PySequence_List(ais.get()));
                if (!l) return nullptr;
                ais = Ref();
                if (PyObject_SetAttr(ai, n->untried, l.get()) < 0) return nullptr;
            }
        }
        // child = random.choice(ai._untried)
        {
            Ref v;
            {
                Ref rnd(load_global(c.g, n->random));
                if (!rnd) return nullptr;
                Ref choice(PyObject_GetAttr(rnd.get(), n->choice));
                if (!choice) return nullptr;
                Ref u(PyObject_GetAttr(ai, n->untried));
                if (!u) return nullptr;
                v = Ref(PyObject_CallOneArg(choice.get(), u.get()));
                if (!v) return nullptr;
            }
            f.child = std::move(v);
        }
        // ai._untried.remove(child)
        {
            Ref u(PyObject_GetAttr(ai, n->untried));
            if (!u) return nullptr;
            Ref r(PyObject_CallMethodOneArg(u.get(), n->remove, f.child.get()));
            if (!r) return nullptr;
        }
        // child._status = US_ACTIVE
        if (set_attr_global(c, f.child.get(), n->status, n->us_active) < 0) return nullptr;
        // ai._current_child = child
        if (PyObject_SetAttr(ai, n->current_child, f.child.get()) < 0) return nullptr;
    }
    // tick_ai(child, game_time)
    if (tick_stmt(c, f.child.get(), gt) < 0) return nullptr;
    // ai._status = US_ACTIVE; return ai._status
    if (set_attr_global(c, ai, n->status, n->us_active) < 0) return nullptr;
    return return_status(ai, n, f);
}

// `ai._contained_ai is not None` (the attribute released before the jump).
int has_contained(PyObject* ai, const Names* n) {
    Ref ca(PyObject_GetAttr(ai, n->contained_ai));
    if (!ca) return -1;
    return ca.get() != Py_None ? 1 : 0;
}

// `if ai._contained_ai._status == US_DONE: ai._status = US_DONE`. 0 / -1.
int fold_contained_done(const Ctx& c, PyObject* ai) {
    const Names* n = c.n;
    Ref st;
    {
        Ref ca(PyObject_GetAttr(ai, n->contained_ai));
        if (!ca) return -1;
        st = Ref(owned_get(ca.get(), n->status));
        if (!st) return -1;
    }
    Ref done(load_global(c.g, n->us_done));
    if (!done) return -1;
    const int eq = compare_owned(std::move(st), std::move(done), Py_EQ);
    if (eq < 0) return -1;
    if (eq && set_attr_global(c, ai, n->status, n->us_done) < 0) return -1;
    return 0;
}

// _tick_conditional
PyObject* conditional_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    const Names* n = c.n;
    note_kind_run(kConditional);
    struct Frame {
        Ref eval_fn, args, active;
        void release() {
            eval_fn = Ref();
            args = Ref();
            active = Ref();
        }
        ~Frame() { release(); }
    } f;
    // eval_fn = ai._evaluation_function
    f.eval_fn = Ref(PyObject_GetAttr(ai, n->evaluation_function));
    if (!f.eval_fn) return nullptr;
    if (f.eval_fn.get() != Py_None) {
        // args = _condition_statuses(ai)
        f.args = Ref(condition_statuses_call(c, ai));
        if (!f.args) return nullptr;
        // ai._status = _eval_conditional(ai, eval_fn, args)
        {
            Ref v(eval_conditional_call(c, ai, f.eval_fn.get(), f.args.get()));
            if (!v) return nullptr;
            if (owned_set(ai, n->status, v.get()) < 0) return nullptr;
        }
        // if ai._status == US_ACTIVE and ai._contained_ai is not None:
        //     tick_ai(ai._contained_ai, game_time)
        //     if ai._contained_ai._status == US_DONE: ai._status = US_DONE
        int go = attr_cmp_global(c, ai, n->status, n->us_active, Py_EQ);
        if (go < 0) return nullptr;
        if (go) {
            go = has_contained(ai, n);
            if (go < 0) return nullptr;
        }
        if (go) {
            if (tick_attr_stmt(c, ai, n->contained_ai, gt) < 0) return nullptr;
            if (fold_contained_done(c, ai) < 0) return nullptr;
        }
        return return_status(ai, n, f);
    }
    // active = _any_condition(ai) if ai._conditions else False
    {
        int has;
        {
            Ref conds(PyObject_GetAttr(ai, n->conditions));
            if (!conds) return nullptr;
            has = PyObject_IsTrue(conds.get());
            if (has < 0) return nullptr;
        }
        Ref v(has ? any_condition_call(c, ai) : Py_NewRef(Py_False));
        if (!v) return nullptr;
        f.active = std::move(v);
    }
    // if not active: ai._status = US_DORMANT; return ai._status
    {
        const int t = PyObject_IsTrue(f.active.get());
        if (t < 0) return nullptr;
        if (!t) {
            if (set_attr_global(c, ai, n->status, n->us_dormant) < 0) return nullptr;
            return return_status(ai, n, f);
        }
    }
    // ai._status = US_ACTIVE
    if (set_attr_global(c, ai, n->status, n->us_active) < 0) return nullptr;
    // if ai._contained_ai is not None: tick_ai(ai._contained_ai, game_time)
    {
        const int has = has_contained(ai, n);
        if (has < 0) return nullptr;
        if (has && tick_attr_stmt(c, ai, n->contained_ai, gt) < 0) return nullptr;
    }
    return return_status(ai, n, f);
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
        Ref sig(PyObject_CallMethodOneArg(insp.get(), n->signature, f.bound.get()));
        if (!sig) return -1;
        insp = Ref();
        f.sig = std::move(sig);
    }
    Ref it;
    {
        Ref params(PyObject_GetAttr(f.sig.get(), n->parameters));
        if (!params) return -1;
        Ref vals(PyObject_CallMethodNoArgs(params.get(), n->values));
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
// kPsSkipActive, kPsSkipDormant, the stored status for "not normal" (3 or
// 4; else kPsDone), or kPsNormal. 0 / -1.
int ps_decision(const Ctx& c, PyObject* ai, PyObject* value, std::int64_t* out) {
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
    if (!ne) {
        *out = aw::kPsNormal;
        return 0;
    }
    Ref stored(owned_get(ai, n->last_preprocess_status));
    if (!stored) return -1;
    long long v = 0;
    *out = (exact_int64(stored.get(), &v) && (v == aw::kPsDone || v == aw::kPsInvalid))
               ? v
               : aw::kPsDone;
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
            Ref ship(PyObject_CallNoArgs(get_ship.get()));
            if (!ship) {
                if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
                PyErr_Clear();
                ship = Ref(Py_NewRef(Py_None));
            }
            if (ship.get() != Py_None) {
                // try: obj_id = ship.GetObjID() / except Exception: obj_id = None
                Ref obj_id(PyObject_CallMethodNoArgs(ship.get(), n->get_obj_id));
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
        key = Ref(PyObject_CallOneArg(fn.get(), node));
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
    Ref result(PyObject_Vectorcall(upd.get(), args, arg != nullptr ? 2 : 1, nullptr));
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
        cm = Ref(PyObject_CallOneArg(scope.get(), n->ai_avoid));
        if (!cm) return nullptr;
    }
    Ref enter(PyObject_GetAttr(cm.get(), n->enter));
    if (!enter) return nullptr;
    Ref exit(PyObject_GetAttr(cm.get(), n->exit));
    if (!exit) return nullptr;
    {
        Ref r(PyObject_CallNoArgs(enter.get()));
        if (!r) return nullptr;
    }
    enter = Ref();
    Ref result(phased_update_body(n, inst, base, arg));
    if (result) {
        PyObject* args[] = {Py_None, Py_None, Py_None};
        Ref r(PyObject_Vectorcall(exit.get(), args, 3, nullptr));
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
        return PyObject_Vectorcall(exit.get(), args, 3, nullptr);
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
    Ref delay(next_fn != Py_None ? PyObject_CallOneArg(next_fn, inst) : Py_NewRef(n->fzero));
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
        Ref r(PyObject_CallOneArg(fn.get(), inst));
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
        const int current = method_is_current(n, ai, f.method.get());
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
            const int current = r != nullptr ? method_is_current(n, ai, f.method.get()) : 0;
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
                raw = PyObject_CallOneArg(f.bound.get(), arg.get());
            }
        } else if (fast_update) {
            raw = phased_update(n, f.inst.get(), avoid_base.get(), nullptr);
        } else {
            raw = PyObject_CallNoArgs(f.bound.get());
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
            Ref r(PyObject_CallOneArg(fn.get(), f.inst.get()));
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
                  ? PyObject_CallNoArgs(f.next_update_fn.get())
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
    return ps_decision(c, ai, f.result.get(), decision);
}

// A container kind's handler (the transitional `run_kind` op; Task 7 moves
// them into the core). The leaf kinds are the core's since Task 6.
PyObject* run_handler(int kind, const Ctx& c, PyObject* ai, PyObject* gt) {
    switch (kind) {
        case kPriorityList: return priority_list_impl(c, ai, gt);
        case kSequence: return sequence_impl(c, ai, gt);
        case kRandom: return random_impl(c, ai, gt);
        case kConditional: return conditional_impl(c, ai, gt);
        default: break;
    }
    PyErr_SetString(PyExc_SystemError, "aitree: unknown handler kind");
    return nullptr;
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
// the bridge code only (later tasks): per kind, a vector indexed by the
// row's index of (handle, weak reference), filled by `aitree_bind_row` at
// registration (native_combat.register). Weak, not the row's py_id: a row
// whose object died waits for the drain (spec R3), and the mirror cannot
// tell. A live row whose referent is gone is a bug (RuntimeError); a stale
// handle, or a live row this table was never told of, is a ValueError. An
// entry is overwritten when its index is bound again;
// `aitree_rows_clear()` (native_combat.forget_rows) drops them all.
struct RowEntry {
    std::int64_t handle = -1;
    PyObject* ref = nullptr;  // owned weak reference, or nullptr
};
std::vector<RowEntry>* g_rows[2] = {nullptr, nullptr};  // AiNode, Condition

// The table of `h`'s kind, or nullptr when `h` is not a live AiNode or
// Condition row.
std::vector<RowEntry>* row_table_of(std::int64_t h) {
    namespace cb = dauntless::combat;
    int which;
    if (cb::mirror().ai_node(h) != nullptr) which = 0;
    else if (cb::mirror().condition(h) != nullptr) which = 1;
    else return nullptr;
    if (g_rows[which] == nullptr) g_rows[which] = new std::vector<RowEntry>();
    return g_rows[which];
}

constexpr std::int64_t kRowIndexMask = 0xFFFFFFFFLL;

// Every entry dropped (each table emptied first: a release may run Python).
void rows_clear() {
    for (auto*& table : g_rows) {
        if (table == nullptr || table->empty()) continue;
        std::vector<RowEntry> old;
        old.swap(*table);
        for (RowEntry& e : old) Py_XDECREF(e.ref);
    }
}

PyObject* live_object(std::int64_t h) {
    std::vector<RowEntry>* table = row_table_of(h);
    const auto index = static_cast<std::size_t>(h & kRowIndexMask);
    if (table == nullptr || table->size() <= index || (*table)[index].handle != h ||
        (*table)[index].ref == nullptr) {
        PyErr_Format(PyExc_ValueError, "aitree: stale or unknown AI row handle %lld",
                     static_cast<long long>(h));
        return nullptr;
    }
    // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
    PyObject* o = PyWeakref_GetObject((*table)[index].ref);  // borrowed
    if (o == nullptr) return nullptr;
    if (o == Py_None) {
        PyErr_Format(PyExc_RuntimeError, "aitree: row %lld is live but its object is gone",
                     static_cast<long long>(h));
        return nullptr;
    }
    return Py_NewRef(o);
}

// P13 (plan, pre-flight PF7; spec R3; our design): an entry into the walk
// makes the mirror live first, as a weapon kernel's does
// (native_combat._require_live), so the walk never reads a row that was
// never pushed. `native_combat.__dict__["_enabled"]` is read with no Python
// run; `_require_live()` is called only when it is not exactly True (the
// getters_owned `enabled_exact` precedent). The module is combat_module()'s,
// held for good (its test-only staleness is documented there; Task 1
// review g2). 0, or -1 with an error.
int require_live() {
    const Names* n = names();
    if (n == nullptr) return -1;
    const int live = mirror_live(n);
    if (live != 0) return live > 0 ? 0 : -1;
    Ref r(PyObject_CallMethod(combat_module(), "_require_live", nullptr));
    return r ? 0 : -1;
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

int HostBridge::init() {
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

int HostBridge::run_kind(std::int64_t node, aw::NodeKind kind, double, std::int64_t* status) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // return handler(ai, game_time)   (a stock kind's body, natively)
    Ref r(run_handler(static_cast<int>(kind), c_, ai.get(), gt_));
    if (!r) return -1;
    return status_of(r.get(), tick_name_of(c_.n, static_cast<int>(kind)), status);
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
                v = Ref(PyObject_CallOneArg(fn.get(), f.node_type.get()));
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

int HostBridge::lost_focus(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref r(dispatch_lost_focus_impl(c_, ai.get()));
    return r ? 0 : -1;
}

int HostBridge::flush_got_focus() {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref r(flush_pending_impl(c_));
    return r ? 0 : -1;
}

std::size_t HostBridge::pending_len() const {
    return g_pending == nullptr ? 0 : static_cast<std::size_t>(PyList_GET_SIZE(g_pending));
}

int HostBridge::pending_truncate(std::size_t n) {
    OpScope op;
    if (pin_held() < 0) return -1;
    PyObject* l = pending_list();
    if (l == nullptr) return -1;
    // del _pending_got_focus[n:]
    return PyList_SetSlice(l, static_cast<Py_ssize_t>(n), PY_SSIZE_T_MAX, nullptr);
}

int HostBridge::activation_hook(std::int64_t node, bool activated) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // self._on_activated() / self._on_deactivated()   (Python's own method
    // lookup: a subclass's hook is called; ConditionalAI's is the
    // conditions' SetActive / Activate)
    Ref r(PyObject_CallMethodNoArgs(ai.get(), activated ? c_.n->on_activated
                                                       : c_.n->on_deactivated));
    return r ? 0 : -1;
}

int HostBridge::root_list(std::int64_t root, aw::RootList which, bool store,
                          std::vector<std::int64_t>* handles) {
    OpScope op;
    if (pin_held() < 0) return -1;
    const Names* n = c_.n;
    PyObject* name = which == aw::RootList::Focused ? n->focused_preprocessors : n->active_nodes;
    Ref ai(live_object(root));
    if (!ai) return -1;
    if (store) {
        // root_ai.<name> = list(reached)   (the objects taken before any
        // Python runs)
        const std::vector<std::int64_t> hs(*handles);
        Ref l(PyList_New(static_cast<Py_ssize_t>(hs.size())));
        if (!l) return -1;
        for (std::size_t i = 0; i < hs.size(); ++i) {
            PyObject* o = live_object(hs[i]);
            if (o == nullptr) return -1;
            PyList_SET_ITEM(l.get(), static_cast<Py_ssize_t>(i), o);
        }
        return PyObject_SetAttr(ai.get(), name, l.get());
    }
    // getattr(root_ai, <name>, ()), each member by its handle (R3)
    Ref empty(PyTuple_New(0));
    if (!empty) return -1;
    Ref seq(getattr_or(ai.get(), name, empty.get()));
    if (!seq) return -1;
    Ref it(PyObject_GetIter(seq.get()));
    if (!it) return -1;
    handles->clear();
    for (;;) {
        Ref x(PyIter_Next(it.get()));
        if (!x) {
            if (PyErr_Occurred()) return -1;
            break;
        }
        std::int64_t h = -1;
        if (handle_of(x.get(), &h) < 0) return -1;
        handles->push_back(h);
    }
    return 0;
}

int HostBridge::observe_root(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    if (g_walk_observer == nullptr) return 0;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref fn(Py_NewRef(g_walk_observer));  // the call may clear the hook
    Ref r(PyObject_CallOneArg(fn.get(), ai.get()));
    return r ? 0 : -1;
}

int HostBridge::unpin(std::span<const std::int64_t> handles, std::size_t visits) {
    OpScope op;
    release_frame(visits, handles);
    return 0;
}

// ── Task 6: the leaf kinds' ops (plan P11). Each starts with the pin step
// (which captures the live visits' locals), then makes its arm's Python
// calls in the oracle's order. ──

int HostBridge::queue_got_focus(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref r(queue_got_focus_impl(c_, ai.get()));
    return r ? 0 : -1;
}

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
    // _activate_builder(ai)   (the ai_driver global, by name)
    Ref fn(load_global(c_.g, c_.n->activate_builder));
    if (!fn) return -1;
    Ref r(PyObject_CallOneArg(fn.get(), ai.get()));
    return r ? 0 : -1;
}

int HostBridge::retain_subtree_focus(std::int64_t node) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    Ref r(retain_subtree_focus_impl(c_, ai.get()));
    return r ? 0 : -1;
}

int HostBridge::bad_ref(std::int64_t node, dauntless::combat::Field field) {
    OpScope op;
    if (pin_held() < 0) return -1;
    Ref ai(live_object(node));
    if (!ai) return -1;
    // `node.<field>` through Python, then the error Python's next read of
    // it raises: None's `_status` (AttributeError), or R3's TypeError
    // naming a row-less object's type (handle_of).
    PyObject* name = nullptr;
    if (field == dauntless::combat::Field::ain_contained) name = c_.n->contained_ai;
    if (name == nullptr) {
        PyErr_Format(PyExc_SystemError, "aitree: bad_ref for an unexpected field %s",
                     dauntless::combat::field_name(field));
        return -1;
    }
    Ref v(PyObject_GetAttr(ai.get(), name));
    if (!v) return -1;
    if (v.get() == Py_None) {
        Ref st(PyObject_GetAttr(v.get(), c_.n->status));
        if (!st) return -1;
    } else {
        std::int64_t h = -1;
        if (handle_of(v.get(), &h) < 0) return -1;
    }
    PyErr_Format(PyExc_RuntimeError,
                 "aitree: the AI walk's row for %.200s.%s disagrees with Python",
                 Py_TYPE(ai.get())->tp_name, dauntless::combat::field_name(field));
    return -1;
}

// The oracle's `tick_ai(ai, game_time)` from the host: the node's handle
// (R3: a row-less object raises TypeError naming its type, before any
// walk), then the core's walk. Python would raise RecursionError on a
// cyclic tree; Py_EnterRecursiveCall keeps the C stack from overflowing on
// one (one level per tick_ai, not Python's). A walk nested inside a bridge
// op returns to Python-running code: what it left in the walk state is
// pinned (P3). Owned status (an int), or nullptr with an error.
// One host entry into the core (`body`, given the bridge and the game time
// as a double): Python would raise RecursionError on a cyclic tree;
// Py_EnterRecursiveCall keeps the C stack from overflowing on one through
// host entries (one level per entry, not Python's) and the core's own
// depth limit through core-to-core recursion (kDepthError, raised here as
// RecursionError). A walk nested inside a bridge op returns to
// Python-running code: what it left in the walk state is pinned (P3).
// Owned status (an int), or nullptr with an error.
template <typename F>
PyObject* run_core(const Ctx& c, PyObject* gt, F&& body) {
    // P12: the game time as a double for the core (an int is exact below
    // 2**53); the bridge hands Python the object itself.
    const double g = PyFloat_AsDouble(gt);
    if (g == -1.0 && PyErr_Occurred()) return nullptr;
    HostBridge b(c, gt);
    if (b.init() < 0) return nullptr;
    if (Py_EnterRecursiveCall(" in the AI tree walk")) return nullptr;
    std::int64_t status = 0;
    int r;
    try {
        r = body(b, g, &status);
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
        return nullptr;
    }
    if (g_op_depth > 0 && pin_held() < 0) return nullptr;
    return PyLong_FromLongLong(status);
}

// The oracle's `tick_ai(ai, game_time)` from the host: the node's handle
// (R3: a row-less object raises TypeError naming its type, before any
// walk), then the core's walk (run_core).
PyObject* tick_impl(const Ctx& c, PyObject* ai, PyObject* gt) {
    std::int64_t h = -1;
    if (ai != Py_None && handle_of(ai, &h) < 0) return nullptr;
    return run_core(c, gt, [&](HostBridge& b, double g, std::int64_t* status) {
        return aw::tick(dauntless::combat::mirror(), b, h, g, status);
    });
}

// A leaf kind's handler called by name (aitree_run: ai_driver's
// `_tick_plain` / `_tick_preprocessing` / `_tick_builder` forwarders, which
// the breakdown's `_timed_dispatch` calls): the core's body on the node
// (Stage 5c Task 6; R3: a row-less object raises TypeError naming its
// type). Owned status.
PyObject* run_leaf_impl(const Ctx& c, int kind, PyObject* ai, PyObject* gt) {
    std::int64_t h = -1;
    if (handle_of(ai, &h) < 0) return nullptr;
    return run_core(c, gt, [&](HostBridge& b, double g, std::int64_t* status) {
        return aw::run_leaf(dauntless::combat::mirror(), b, h, static_cast<aw::NodeKind>(kind),
                            g, status);
    });
}

PyObject* tick(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyDict_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError, "aitree_tick(ai, game_time, globals: dict)");
        return nullptr;
    }
    if (require_live() < 0) return nullptr;  // P13
    try {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        const Ctx c{args[2], n};
        return tick_impl(c, args[0], args[1]);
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
    if (require_live() < 0) return nullptr;  // P13
    return guarded([&] { return refresh_impl(args[0], args[1]); });
}

PyObject* eval_conditional(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4 || !PyDict_Check(args[3])) {
        PyErr_SetString(PyExc_TypeError,
                        "aitree_eval_conditional(ai, eval_fn, args, globals: dict)");
        return nullptr;
    }
    if (require_live() < 0) return nullptr;  // P13
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        ++g_s2_runs;
        return eval_impl(args[0], args[1], args[2], args[3], n);
    });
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
    return Py_BuildValue("(KK)", g_s2_runs, g_status_reads);
}

// The walk state dropped (the oracle's `release_root_scratch()`, now the
// core's release through a bridge with no globals: only its unpin and
// pending ops run). 1 dropped, 0 not, -1 with an error.
int release_walk_state() {
    const Names* n = names();
    if (n == nullptr) return -1;
    const Ctx c{nullptr, n};
    HostBridge b(c, nullptr);
    return aw::release_walk_state(b);
}

PyObject* tick_all(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "aitree_tick_all(game_time, globals: dict)");
        return nullptr;
    }
    // P13: before the roster, which has touched no walk state yet.
    if (require_live() < 0) return nullptr;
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
    if (require_live() < 0) return nullptr;  // P13
    return guarded([&]() -> PyObject* {
        const Names* n = names();
        if (n == nullptr) return nullptr;
        const Ctx c{args[1], n};
        PyObject* const* a = args + 2;
        if (e->kind == kPlain || e->kind == kPreprocessing || e->kind == kBuilder)
            return run_leaf_impl(c, e->kind, a[0], a[1]);
        if (e->kind != 0) return run_handler(e->kind, c, a[0], a[1]);
        return dispatch_lost_focus_impl(c, a[0]);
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

// aitree_bind_row(handle, obj): THE ROW TABLE's entry for live AiNode or
// Condition row `handle` is a weak reference to `obj` (Stage 5c, spec R4).
PyObject* bind_row(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "aitree_bind_row(handle, obj)");
        return nullptr;
    }
    const long long h = PyLong_AsLongLong(args[0]);
    if (h == -1 && PyErr_Occurred()) return nullptr;
    return guarded([&]() -> PyObject* {
        std::vector<RowEntry>* table = row_table_of(h);
        if (table == nullptr) {
            PyErr_Format(PyExc_ValueError,
                         "aitree: %lld is not a live AiNode or Condition row", h);
            return nullptr;
        }
        // Grown BEFORE the weak reference is made: a bad_alloc here
        // (guarded's MemoryError) then leaks nothing (Task 1 review g1).
        const auto index = static_cast<std::size_t>(h & kRowIndexMask);
        if (table->size() <= index) table->resize(index + 1);
        PyObject* ref = PyWeakref_NewRef(args[1], nullptr);
        if (ref == nullptr) return nullptr;
        RowEntry& e = (*table)[index];
        PyObject* old = e.ref;
        e.handle = h;
        e.ref = ref;
        Py_XDECREF(old);  // stored first: a release may run Python
        Py_RETURN_NONE;
    });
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

// aitree_rows_clear(): THE ROW TABLE emptied (native_combat.forget_rows).
PyObject* rows_clear_py(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "aitree_rows_clear()");
        return nullptr;
    }
    rows_clear();
    Py_RETURN_NONE;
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

// aitree_bridge_counts() -> dict: the core's walks, the walks during
// which no bridge op ran, and how many times each op ran (Stage 5c Task 5;
// process lifetime; tests).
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
    {"aitree_bridge_counts", fast<bridge_counts>(), METH_FASTCALL,
     "aitree_bridge_counts() -> {walks, bridge_free_walks, <op>: count}: the "
     "AI walk core's bridge ops (Stage 5c)."},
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
    {"aitree_bind_row", fast<bind_row>(), METH_FASTCALL,
     "aitree_bind_row(handle, obj): map live AiNode / Condition row handle "
     "to obj, weakly (native_combat.register)"},
    {"aitree_object_of", fast<object_of>(), METH_FASTCALL,
     "aitree_object_of(handle) -> the live object of an AiNode / Condition "
     "row; ValueError stale or unknown, RuntimeError object gone"},
    {"aitree_owned_counts", fast<owned_counts>(), METH_FASTCALL,
     "aitree_owned_counts() -> (row reads, row writes, descriptor reads, "
     "descriptor writes) of the walk's owned node scalars (Stage 5c)."},
    {"aitree_rows_clear", fast<rows_clear_py>(), METH_FASTCALL,
     "aitree_rows_clear(): drop every handle -> object entry "
     "(native_combat.forget_rows)"},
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

int sets_manager_sync() { return manager_sync(); }

}  // namespace dauntless::host::aitree
