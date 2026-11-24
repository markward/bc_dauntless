// native/src/host/ai_native_objects.cc -- see ai_native_objects.h.
#include "ai_native_objects.h"
#include "refusals.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "ai_ids.h"
#include "ai_mutators.h"
#include "aitree.h"
#include "combat_write_apply.h"
#include "dev_log.h"
#include "game_rng.h"
#include "method_table.h"
#include "native_base.h"
#include "store_offmain.h"
#include "tick_queues.h"

namespace dauntless::host::ai_objects {
namespace {

namespace cb = dauntless::combat;

// A new reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p_(o.p_) { o.p_ = nullptr; }
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            PyObject* old = p_;
            p_ = o.p_;
            o.p_ = nullptr;
            Py_XDECREF(old);
        }
        return *this;
    }
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* steal() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_;
};

constexpr std::int64_t kUsActive = 0;
constexpr std::int64_t kMethodNone = 0;

// ── Interned names ──────────────────────────────────────────────────────────
struct Names {
    PyObject *status, *active, *has_focus, *got_focus_called, *next_update_time,
        *is_active_in_tree, *interruptable, *paused, *name, *ship, *ship_keep, *focused,
        *focused_keep, *active_nodes, *active_nodes_keep, *done_event_fired, *ais, *ais_keep,
        *ais_unnamed, *current_index, *loops_remaining, *skip_dormant, *loop_count,
        *reset_if_interrupted, *double_check_all_done, *current_child, *current_child_keep,
        *untried, *last_preprocess_status, *contained_ai, *contained_ai_keep, *arity_cache,
        *arity_cache_keep, *conditions, *conditions_keep, *conditions_unnamed, *evalfn_cache,
        *evalfn_cache_keep, *activated, *activation_failed, *script_instance, *pre_instance,
        *pre_method, *eval_fn, *instance, *external_functions, *last_script_error, *handlers,
        *script_module, *module_name, *class_name, *args_, *init_error, *blocks,
        *dependencies, *dep_objects, *activation_error, *event, *obj_id, *id, *function_name,
        *name_key, *code_id, *get, *reset, *register_external_functions, *add_handler,
        *remove_handler, *condition_changed,
        *get_all_ais_in_tree, *has_focus_m, *set_active_m, *pcodeai, *code_ai_set,
        *optimized_version_of, *tgint_create, *set_event_type, *set_int,
        *set_source, *set_destination, *event_manager, *et_condition_changed,
        *et_ai_done, *get_id, *import_, *dunder_name, *damage_event, *codeaiset_done,
        *p_event_handler, *set_py_wrapper, *tg_wrapper, *d_damage_received,
        *add_broadcast_method, *et_weapon_hit, *target_group, *target_entered_set,
        *set_event_flag, *object_group, *entered_set_flag, *et_group_entered_set,
        *our_ship_entered_set, *et_entered_set, *object_decloaked, *et_decloak_beginning,
        *set_ship_target, *current_target, *set_target, *get_ship, *dict_, *append, *getstate;
};
Names* g_n = nullptr;

const Names* names() {
    if (g_n != nullptr) return g_n;
    auto* n = new Names();
    struct {
        PyObject** slot;
        const char* text;
    } table[] = {{&n->status, "_status"},
                 {&n->active, "_active"},
                 {&n->has_focus, "_has_focus"},
                 {&n->got_focus_called, "_got_focus_called"},
                 {&n->next_update_time, "_next_update_time"},
                 {&n->is_active_in_tree, "_is_active_in_tree"},
                 {&n->interruptable, "_interruptable"},
                 {&n->paused, "_paused"},
                 {&n->name, "_name"},
                 {&n->ship, "_ship"},
                 {&n->ship_keep, "_ship_keep"},
                 {&n->focused, "_focused_preprocessors"},
                 {&n->focused_keep, "_focused_preprocessors_keep"},
                 {&n->active_nodes, "_active_nodes"},
                 {&n->active_nodes_keep, "_active_nodes_keep"},
                 {&n->done_event_fired, "_done_event_fired"},
                 {&n->ais, "_ais"},
                 {&n->ais_keep, "_ais_keep"},
                 {&n->ais_unnamed, "_ais_unnamed"},
                 {&n->current_index, "_current_index"},
                 {&n->loops_remaining, "_loops_remaining"},
                 {&n->skip_dormant, "_skip_dormant"},
                 {&n->loop_count, "_loop_count"},
                 {&n->reset_if_interrupted, "_reset_if_interrupted"},
                 {&n->double_check_all_done, "_double_check_all_done"},
                 {&n->current_child, "_current_child"},
                 {&n->current_child_keep, "_current_child_keep"},
                 {&n->untried, "_untried"},
                 {&n->last_preprocess_status, "_last_preprocess_status"},
                 {&n->contained_ai, "_contained_ai"},
                 {&n->contained_ai_keep, "_contained_ai_keep"},
                 {&n->arity_cache, "_preprocess_arity_cache"},
                 {&n->arity_cache_keep, "_preprocess_arity_cache_keep"},
                 {&n->conditions, "_conditions"},
                 {&n->conditions_keep, "_conditions_keep"},
                 {&n->conditions_unnamed, "_conditions_unnamed"},
                 {&n->evalfn_cache, "_evalfn_cache"},
                 {&n->evalfn_cache_keep, "_evalfn_cache_keep"},
                 {&n->activated, "_activated"},
                 {&n->activation_failed, "_activation_failed"},
                 {&n->script_instance, "_script_instance"},
                 {&n->pre_instance, "_preprocessing_instance"},
                 {&n->pre_method, "_preprocessing_method"},
                 {&n->eval_fn, "_evaluation_function"},
                 {&n->instance, "_instance"},
                 {&n->external_functions, "_external_functions"},
                 {&n->last_script_error, "_last_script_error"},
                 {&n->handlers, "_handlers"},
                 {&n->script_module, "_script_module"},
                 {&n->module_name, "_module_name"},
                 {&n->class_name, "_class_name"},
                 {&n->args_, "_args"},
                 {&n->init_error, "_init_error"},
                 {&n->blocks, "_blocks"},
                 {&n->dependencies, "_dependencies"},
                 {&n->dep_objects, "_dep_objects"},
                 {&n->activation_error, "_activation_error"},
                 {&n->event, "_event"},
                 {&n->obj_id, "_obj_id"},
                 {&n->id, "_id"},
                 {&n->function_name, "FunctionName"},
                 {&n->name_key, "Name"},
                 {&n->code_id, "CodeID"},
                 {&n->get, "get"},
                 {&n->reset, "Reset"},
                 {&n->register_external_functions, "RegisterExternalFunctions"},
                 {&n->add_handler, "AddHandler"},
                 {&n->remove_handler, "RemoveHandler"},
                 {&n->condition_changed, "ConditionChanged"},
                 {&n->get_all_ais_in_tree, "GetAllAIsInTree"},
                 {&n->has_focus_m, "HasFocus"},
                 {&n->set_active_m, "SetActive"},
                 {&n->pcodeai, "pCodeAI"},
                 {&n->code_ai_set, "CodeAISet"},
                 {&n->optimized_version_of, "optimized_version_of"},
                 {&n->tgint_create, "TGIntEvent_Create"},
                 {&n->set_event_type, "SetEventType"},
                 {&n->set_int, "SetInt"},
                 {&n->set_source, "SetSource"},
                 {&n->set_destination, "SetDestination"},
                 {&n->event_manager, "g_kEventManager"},
                 {&n->et_condition_changed, "ET_AI_CONDITION_CHANGED"},
                 {&n->et_ai_done, "ET_AI_DONE"},
                 {&n->get_id, "GetID"},
                 {&n->import_, "__import__"},
                 {&n->dunder_name, "__name__"},
                 {&n->damage_event, "DamageEvent"},
                 {&n->codeaiset_done, "_dauntless_codeaiset_done"},
                 {&n->p_event_handler, "pEventHandler"},
                 {&n->set_py_wrapper, "SetPyWrapper"},
                 {&n->tg_wrapper, "TGPythonInstanceWrapper"},
                 {&n->d_damage_received, "dDamageReceived"},
                 {&n->add_broadcast_method, "AddBroadcastPythonMethodHandler"},
                 {&n->et_weapon_hit, "ET_WEAPON_HIT"},
                 {&n->target_group, "pTargetGroup"},
                 {&n->target_entered_set, "TargetEnteredSet"},
                 {&n->set_event_flag, "SetEventFlag"},
                 {&n->object_group, "ObjectGroup"},
                 {&n->entered_set_flag, "ENTERED_SET"},
                 {&n->et_group_entered_set, "ET_OBJECT_GROUP_OBJECT_ENTERED_SET"},
                 {&n->our_ship_entered_set, "OurShipEnteredSet"},
                 {&n->et_entered_set, "ET_ENTERED_SET"},
                 {&n->object_decloaked, "ObjectDecloaked"},
                 {&n->et_decloak_beginning, "ET_DECLOAK_BEGINNING"},
                 {&n->set_ship_target, "bSetShipTarget"},
                 {&n->current_target, "sCurrentTarget"},
                 {&n->set_target, "SetTarget"},
                 {&n->get_ship, "GetShip"},
                 {&n->dict_, "__dict__"},
                 {&n->append, "append"},
                 {&n->getstate, "__getstate__"}};
    for (auto& t : table) {
        *t.slot = PyUnicode_InternFromString(t.text);
        if (*t.slot == nullptr) return nullptr;  // leaked: interpreter init only
    }
    g_n = n;
    return g_n;
}

// ── Held classes (ai_objects_install) ───────────────────────────────────────
// engine.appc.ai's classes, strong, for the isa bits, the factories and the
// data bag: [0] TGCondition, [1] ConditionScript, [2] ArtificialIntelligence,
// [3..9] the stock node classes in isa bit order (Plain, PriorityList,
// Sequence, Random, Conditional, Preprocessing, Builder), [10] the data bag
// (_AIScriptInstance).
enum Held : int {
    kTGCondition = 0,
    kConditionScript,
    kAI,
    kPlain,
    kPriorityList,
    kSequence,
    kRandom,
    kConditional,
    kPreprocessing,
    kBuilder,
    kBag,
    kHeldCount
};
PyObject* g_held[kHeldCount] = {};

int require_installed() {
    if (g_held[kBag] != nullptr) return 0;
    PyErr_SetString(PyExc_RuntimeError,
                    "ai_objects_install has not run (engine.appc.ai does it)");
    return -1;
}

// A module imported now (sys.modules first: PyImport_ImportModule), new ref.
PyObject* import(const char* name) { return PyImport_ImportModule(name); }

// `dev_mode.log_swallowed(what, e)` for the handled Exception `e`, the C
// log (dev_log.h; Ruling OVR-1 slice 4f: no lookup): 0, or -1 with the
// log's own error.
int log_swallowed(const char* what, PyObject* e) {
    Ref w(PyUnicode_FromString(what));
    if (!w) return -1;
    return dauntless::host::dev_log::log_swallowed(w.get(), e);
}

// `try: <done> except Exception as e: dev_mode.log_swallowed(what, e)`: the
// pending error, when an Exception, is logged and cleared (0); anything
// else propagates (-1).
int swallow_exception(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    Ref et(t), ev(v), etb(tb);
    // The handled exception is current while the log runs (an error in the
    // log chains to it, as an `except` block's would).
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    const int r = log_swallowed(what, ev.get());
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return r;
}

// The main-thread check FIRST (Stage 11+12 A2-1 / AB-2; Task 7's pattern):
// 0 on the main thread, -1 with RuntimeError naming `method` (nothing
// written) off it.
int main_only(PyObject* self, const char* method) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%.200s.%s: an AI node or condition is written on the main thread "
                 "only (native_combat._MAIN_IDENT); nothing was written",
                 Py_TYPE(self)->tp_name, method);
    return -1;
}

// `o.__dict__` (built if need be), a new reference.
PyObject* dict_of(PyObject* o) { return PyObject_GenericGetDict(o, nullptr); }

// d.get(key) borrowed, or nullptr (no error) / nullptr with an error.
PyObject* dict_item(PyObject* d, PyObject* key) { return PyDict_GetItemWithError(d, key); }

int dict_pop(PyObject* d, PyObject* key) {
    if (PyDict_DelItem(d, key) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return -1;
        PyErr_Clear();
    }
    return 0;
}

// `o.<slot>` from the instance dict: a new reference (None when absent).
PyObject* slot(PyObject* o, PyObject* name) {
    Ref d(dict_of(o));
    if (!d) return nullptr;
    PyObject* v = dict_item(d.get(), name);
    if (v == nullptr) return PyErr_Occurred() ? nullptr : Py_NewRef(Py_None);
    return Py_NewRef(v);
}

int set_slot(PyObject* o, PyObject* name, PyObject* value) {
    Ref d(dict_of(o));
    if (!d) return -1;
    return PyDict_SetItem(d.get(), name, value);
}

void set_store_error(const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) != nullptr)
        PyErr_SetString(PyExc_ValueError, e.what());
    else
        PyErr_SetString(PyExc_RuntimeError, e.what());
}

// ── Records ─────────────────────────────────────────────────────────────────

cb::AiNodeRow* row_of(std::int64_t h) { return cb::mirror().ai_node_mut(h); }

cb::AiNodeRow* checked_node(PyObject* o, std::int64_t* hout = nullptr) {
    const std::int64_t h = native_base::handle_of(o, cb::Kind::AiNode);
    if (h < 0) {
        PyErr_Format(PyExc_TypeError, "a %.200s has no AI node record (its __init__ did not run)",
                     Py_TYPE(o)->tp_name);
        return nullptr;
    }
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_Format(PyExc_ValueError, "%.200s: its AI node record is gone", Py_TYPE(o)->tp_name);
        return nullptr;
    }
    if (hout != nullptr) *hout = h;
    return r;
}

cb::ConditionRow* checked_condition(PyObject* o, std::int64_t* hout = nullptr) {
    const std::int64_t h = native_base::handle_of(o, cb::Kind::Condition);
    if (h < 0) {
        PyErr_Format(PyExc_TypeError,
                     "a %.200s has no condition record (its __init__ did not run)",
                     Py_TYPE(o)->tp_name);
        return nullptr;
    }
    cb::ConditionRow* r = cb::mirror().condition_mut(h);
    if (r == nullptr) {
        PyErr_Format(PyExc_ValueError, "%.200s: its condition record is gone",
                     Py_TYPE(o)->tp_name);
        return nullptr;
    }
    if (hout != nullptr) *hout = h;
    return r;
}

void bump() { cb::mirror().bump_epoch(); }

// The live object under handle `t` (a new reference; None when gone).
PyObject* object_of(std::int64_t t) {
    PyObject* o = rowobj::borrowed(t);
    return Py_NewRef(o != nullptr ? o : Py_None);
}

// native_combat._handle_of(value, kind): -1 None, the handle `value` carries
// when it names a record of `kind`, else -2.
std::int64_t handle_for(PyObject* value, cb::Kind kind) {
    if (value == Py_None) return -1;
    const std::int64_t t = native_base::handle_of(value, kind);
    return t >= 0 ? t : cb::kRefUnrepresentable;
}

// ── Coercions (the deleted OwnedScalar kinds) ───────────────────────────────

// TypeError "cannot hold" (native_combat._cannot_hold's text), counted in
// setter_refusals() under the member's name: refusals.h's (the one copy).
using refusals::cannot_hold;

// OwnedScalar(int): an int, a bool or an integral float within int64.
int to_int64(PyObject* name, PyObject* value, std::int64_t* out) {
    if (PyFloat_Check(value)) {
        const double d = PyFloat_AsDouble(value);
        if (d != d || d == static_cast<double>(INFINITY) || d == -static_cast<double>(INFINITY) ||
            d != static_cast<double>(static_cast<long long>(d)))
            return cannot_hold(name, value, "not integral");
        Ref i(PyNumber_Long(value));
        if (!i) return -1;
        int overflow = 0;
        *out = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
        if (overflow != 0) return cannot_hold(name, value, "does not fit the int64 row");
        return 0;
    }
    if (!PyLong_Check(value)) return cannot_hold(name, value, "not an int");
    int overflow = 0;
    *out = PyLong_AsLongLongAndOverflow(value, &overflow);
    if (*out == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) return cannot_hold(name, value, "does not fit the int64 row");
    return 0;
}

// OwnedScalar(float): what float() takes but a str / bytes.
int to_double(PyObject* name, PyObject* value, double* out) {
    if (PyUnicode_Check(value) || PyBytes_Check(value))
        return cannot_hold(name, value, "not a number");
    const double d = PyFloat_AsDouble(value);
    if (d == -1.0 && PyErr_Occurred()) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError) && !PyErr_ExceptionMatches(PyExc_ValueError))
            return -1;
        PyErr_Clear();
        return cannot_hold(name, value, "not a number");
    }
    *out = d;
    return 0;
}

// OwnedScalar(bool): a truth value.
int to_truth(PyObject* name, PyObject* value, std::int64_t* out) {
    const int t = PyObject_IsTrue(value);
    if (t < 0) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError) && !PyErr_ExceptionMatches(PyExc_ValueError))
            return -1;
        PyErr_Clear();
        return cannot_hold(name, value, "no truth value");
    }
    *out = t;
    return 0;
}

// The coercions to_ps made (a value the record cannot hold as given: the
// old PreprocessStatusField's count; ai_member_counts, tests).
unsigned long long g_ps_coerced = 0;

// PreprocessStatusField's R9 mapping (an exact int 0-4 as given; any other
// value counted).
int to_ps_mapped(PyObject* value, std::int64_t* out);
int to_ps(PyObject* value, std::int64_t* out) {
    if (PyLong_CheckExact(value)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(value, &overflow);
        if (overflow == 0 && v >= 0 && v <= 4) {
            *out = v;
            return 0;
        }
        if (v == -1 && PyErr_Occurred()) return -1;
    }
    if (to_ps_mapped(value, out) < 0) return -1;
    ++g_ps_coerced;
    return 0;
}

int to_ps_mapped(PyObject* value, std::int64_t* out) {
    if (PyLong_CheckExact(value)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(value, &overflow);
        if (overflow == 0 && v >= 0 && v <= 4) {
            *out = v;
            return 0;
        }
        if (v == -1 && PyErr_Occurred()) return -1;
    }
    auto eq = [&](long k) -> int {
        Ref kk(PyLong_FromLong(k));
        if (!kk) return -1;
        return PyObject_RichCompareBool(value, kk.get(), Py_EQ);
    };
    int r = eq(1);
    if (r < 0) return -1;
    if (r) { *out = 1; return 0; }
    r = eq(2);
    if (r < 0) return -1;
    if (r) { *out = 2; return 0; }
    {
        Ref zero(PyLong_FromLong(0));
        if (!zero) return -1;
        r = PyObject_RichCompareBool(value, zero.get(), Py_NE);
        if (r < 0) return -1;
        if (!r) { *out = 0; return 0; }
    }
    r = eq(3);
    if (r < 0) return -1;
    *out = r ? 3 : 4;
    return 0;
}

// ── The child list (`_ais`) ─────────────────────────────────────────────────

// The members of `ids`: each handle's live object (None when gone), each -2
// the next of `side` (None when it runs out). New reference (a list).
PyObject* members_of(const std::vector<std::int64_t>& ids, PyObject* side) {
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    Py_ssize_t k = 0;
    for (const std::int64_t t : ids) {
        Ref m;
        if (t == cb::kRefUnrepresentable) {
            if (side != nullptr && PyList_Check(side) && k < PyList_GET_SIZE(side))
                m = Ref(Py_NewRef(PyList_GET_ITEM(side, k)));
            else
                m = Ref(Py_NewRef(Py_None));
            ++k;
        } else {
            m = Ref(object_of(t));
        }
        if (PyList_Append(out.get(), m.get()) < 0) return nullptr;
    }
    return out.steal();
}

PyObject* ais_tuple_of(PyObject* ai, const cb::AiNodeRow* r) {
    const Names* n = names();
    Ref d(dict_of(ai));
    if (!d) return nullptr;
    PyObject* side = dict_item(d.get(), n->ais_unnamed);
    if (side == nullptr && PyErr_Occurred()) return nullptr;
    const std::vector<std::int64_t> ids = r->ain_ais;
    const std::vector<std::int64_t> prios = r->ain_ais_priority;
    const bool priority = (r->ain_isa & kIsaPriorityList) != 0;
    Ref members(members_of(ids, side));
    if (!members) return nullptr;
    if (!priority) return PyList_AsTuple(members.get());
    const Py_ssize_t len = std::min<Py_ssize_t>(PyList_GET_SIZE(members.get()),
                                                static_cast<Py_ssize_t>(prios.size()));
    Ref out(PyTuple_New(len));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < len; ++i) {
        Ref p(PyLong_FromLongLong(prios[static_cast<std::size_t>(i)]));
        if (!p) return nullptr;
        PyObject* pair = PyTuple_Pack(2, p.get(), PyList_GET_ITEM(members.get(), i));
        if (pair == nullptr) return nullptr;
        PyTuple_SET_ITEM(out.get(), i, pair);
    }
    return out.steal();
}

// OwnedChildList._set: `entries` (a tuple; priority pairs validated by the
// caller) as the row's ids (a REBIND takes a fresh version), the side list
// of unnamed members, the keep (the entries as written).
int ais_set(PyObject* ai, std::int64_t h, PyObject* entries, bool priority, bool rebind) {
    const Names* n = names();
    const Py_ssize_t len = PyTuple_GET_SIZE(entries);
    std::vector<std::int64_t> ids, prios;
    ids.reserve(static_cast<std::size_t>(len));
    Ref unnamed(PyList_New(0));
    if (!unnamed) return -1;
    for (Py_ssize_t i = 0; i < len; ++i) {
        PyObject* e = PyTuple_GET_ITEM(entries, i);
        PyObject* member = e;
        if (priority) {
            const long long p = PyLong_AsLongLong(PyTuple_GET_ITEM(e, 0));
            if (p == -1 && PyErr_Occurred()) return -1;
            prios.push_back(p);
            member = PyTuple_GET_ITEM(e, 1);
        }
        const std::int64_t t = handle_for(member, cb::Kind::AiNode);
        ids.push_back(t == -1 ? cb::kRefUnrepresentable : t);
        if (ids.back() == cb::kRefUnrepresentable && PyList_Append(unnamed.get(), member) < 0)
            return -1;
    }
    Ref d(dict_of(ai));
    if (!d) return -1;
    // The old keep and side list go to the walk first: a rebind of a
    // version a loop holds stashes them (aitree.cc, Stage 7c spec §5.4).
    PyObject* old_keep = dict_item(d.get(), n->ais_keep);
    if (old_keep == nullptr && PyErr_Occurred()) return -1;
    PyObject* old_side = dict_item(d.get(), n->ais_unnamed);
    if (old_side == nullptr && PyErr_Occurred()) return -1;
    if (aitree::set_children(h, std::move(ids), std::move(prios), rebind, old_keep, old_side) < 0)
        return -1;
    if (PyList_GET_SIZE(unnamed.get()) != 0) {
        if (PyDict_SetItem(d.get(), n->ais_unnamed, unnamed.get()) < 0) return -1;
    } else if (dict_pop(d.get(), n->ais_unnamed) < 0) {
        return -1;
    }
    if (len != 0) return PyDict_SetItem(d.get(), n->ais_keep, entries);
    return dict_pop(d.get(), n->ais_keep);
}

// OwnedChildList._validate: `value` as a tuple; a PriorityList entry is an
// exact (int, node) pair whose int fits int64. New reference.
PyObject* ais_validate(PyObject* value, bool priority) {
    const Names* n = names();
    Ref t(PySequence_Tuple(value));
    if (!t) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError)) return nullptr;
        PyErr_Clear();
        cannot_hold(n->ais, value, "not iterable");
        return nullptr;
    }
    if (!priority) return t.steal();
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(t.get()); ++i) {
        PyObject* e = PyTuple_GET_ITEM(t.get(), i);
        if (!PyTuple_CheckExact(e) || PyTuple_GET_SIZE(e) != 2 ||
            !PyLong_CheckExact(PyTuple_GET_ITEM(e, 0))) {
            cannot_hold(n->ais, e, "a PriorityList entry is an exact (int, node) pair");
            return nullptr;
        }
        int overflow = 0;
        PyLong_AsLongLongAndOverflow(PyTuple_GET_ITEM(e, 0), &overflow);
        if (overflow != 0) {
            cannot_hold(n->ais, e, "does not fit the int64 row");
            return nullptr;
        }
    }
    return t.steal();
}

// ── References ──────────────────────────────────────────────────────────────

// A reference member's read: a handle's live object, -1 None, -2 the keep.
// A handle whose row is gone while the record lives (only a test's mirror
// reset frees an Object row under a live node: the record outlives it, C
// runtime phase 2 Task 17) reads the keep, the referent as written (the old
// descriptor read a stale handle's dict copy).
PyObject* ref_read(PyObject* o, std::int64_t t, PyObject* keep) {
    if (t >= 0) {
        PyObject* live = rowobj::borrowed(t);
        if (live != nullptr) return Py_NewRef(live);
        return slot(o, keep);
    }
    if (t == -1) return Py_NewRef(Py_None);
    return slot(o, keep);
}

// OwnedRef._write: the handle (-2 for a referent with no record of `kind`),
// then the keep (liveness; the -2 referent's read).
int ref_write(PyObject* o, std::int64_t h, cb::Field f, cb::Kind kind, PyObject* keep,
              PyObject* value) {
    const std::int64_t t = handle_for(value, kind);
    try {
        cb::mirror().set_ref(h, f, t);
    } catch (const std::exception& e) {
        set_store_error(e);
        return -1;
    }
    Ref d(dict_of(o));
    if (!d) return -1;
    if (value == Py_None) return dict_pop(d.get(), keep);
    return PyDict_SetItem(d.get(), keep, value);
}

// OwnedRefList("Condition")'s read, `_conditions`: a tuple of the members.
PyObject* conditions_tuple(PyObject* ai, const cb::AiNodeRow* r) {
    const Names* n = names();
    Ref d(dict_of(ai));
    if (!d) return nullptr;
    PyObject* side = dict_item(d.get(), n->conditions_unnamed);
    if (side == nullptr && PyErr_Occurred()) return nullptr;
    const std::vector<std::int64_t> ids = r->ain_conditions;
    Ref m(members_of(ids, side));
    if (!m) return nullptr;
    return PyList_AsTuple(m.get());
}

// OwnedRefList._write over `values` (a tuple).
int conditions_write(PyObject* ai, std::int64_t h, PyObject* values) {
    const Names* n = names();
    const Py_ssize_t len = PyTuple_GET_SIZE(values);
    std::vector<std::int64_t> ids;
    Ref unnamed(PyList_New(0));
    if (!unnamed) return -1;
    for (Py_ssize_t i = 0; i < len; ++i) {
        PyObject* v = PyTuple_GET_ITEM(values, i);
        std::int64_t t = handle_for(v, cb::Kind::Condition);
        if (t == -1) t = cb::kRefUnrepresentable;
        ids.push_back(t);
        if (t == cb::kRefUnrepresentable && PyList_Append(unnamed.get(), v) < 0) return -1;
    }
    try {
        cb::mirror().set_ids(h, cb::Field::ain_conditions, ids);
    } catch (const std::exception& e) {
        set_store_error(e);
        return -1;
    }
    Ref d(dict_of(ai));
    if (!d) return -1;
    if (PyList_GET_SIZE(unnamed.get()) != 0) {
        if (PyDict_SetItem(d.get(), n->conditions_unnamed, unnamed.get()) < 0) return -1;
    } else if (dict_pop(d.get(), n->conditions_unnamed) < 0) {
        return -1;
    }
    if (len != 0) return PyDict_SetItem(d.get(), n->conditions_keep, values);
    return dict_pop(d.get(), n->conditions_keep);
}

// ── The kept slots (the deleted OwnedKept* kinds) ───────────────────────────

// A focus instance's write (PlainAI `_script_instance`, PreprocessingAI
// `_preprocessing_instance`): the row (presence, address; for the
// preprocessing instance the SelectTarget gate and its latch), the slot,
// then the node's GotFocus / LostFocus flags from its FOCUS instance
// (native_combat's deleted `_write_focus_flags`: `_script_instance` when
// its class has it and it is not None, else `_preprocessing_instance` when
// its class has it; a node of both classes, a mod's multiple inheritance,
// reads the other slot).
int kept_instance_write(PyObject* node, std::int64_t h, bool pre, PyObject* value) {
    const Names* n = names();
    Ref held(Py_NewRef(value));
    std::int64_t gate = kMethodNone;
    if (pre && value != Py_None && ai_mutators::damage_event_flag_of(value, &gate) < 0) return -1;
    const cb::AiNodeRow* r0 = row_of(h);
    if (r0 == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    const std::int64_t isa = r0->ain_isa;
    Ref focus;
    if ((isa & kIsaPlain) != 0) {
        focus = Ref(pre ? slot(node, n->script_instance) : Py_NewRef(value));
        if (!focus) return -1;
    }
    if ((!focus || focus.get() == Py_None) && (isa & kIsaPreprocessing) != 0) {
        focus = Ref(pre ? Py_NewRef(value) : slot(node, n->pre_instance));
        if (!focus) return -1;
    }
    PyObject* f = focus ? focus.get() : Py_None;
    std::int64_t got = 0, lost = 0;
    if (ai_mutators::method_flag_of(f, "GotFocus", &got) < 0 ||
        ai_mutators::method_flag_of(f, "LostFocus", &lost) < 0)
        return -1;
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    const bool none = value == Py_None;
    const std::int64_t addr =
        none ? 0 : static_cast<std::int64_t>(reinterpret_cast<std::uintptr_t>(value));
    if (pre) {
        r->ain_pre_inst_set = none ? 0 : 1;
        r->ain_pre_inst_addr = addr;
        r->ain_pre_inst_damage_event = gate;
        r->ain_select_latched = 0;
    } else {
        r->ain_script_inst_set = none ? 0 : 1;
        r->ain_script_inst_addr = addr;
    }
    r->ain_focus_got = got;
    r->ain_focus_lost = lost;
    bump();
    return set_slot(node, pre ? n->pre_instance : n->script_instance, value);
}

// OwnedKeptMethod: the truth test first (a raise writes nothing), then the
// row (presence, truth, an exact str's id in the method-name table), the
// slot.
int kept_method_write(PyObject* node, std::int64_t h, PyObject* value) {
    const Names* n = names();
    Ref held(Py_NewRef(value));
    const int truth = PyObject_IsTrue(value);
    if (truth < 0) return -1;
    std::int64_t id = -1;
    if (ai_mutators::method_id_of(value, &id) < 0) return -1;
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    r->ain_pre_method_set = value == Py_None ? 0 : 1;
    r->ain_pre_method_truth = truth;
    r->ain_pre_method_id = id;
    bump();
    return set_slot(node, n->pre_method, value);
}

// OwnedKeptCallable: presence and address, the slot.
int kept_callable_write(PyObject* node, std::int64_t h, PyObject* value) {
    const Names* n = names();
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    r->ain_eval_fn_set = value == Py_None ? 0 : 1;
    const std::int64_t addr =
        value == Py_None ? 0 : static_cast<std::int64_t>(reinterpret_cast<std::uintptr_t>(value));
    r->ain_eval_fn_addr = addr;
    // The EvalFunc memo verdict is the kept EvalFunc's (Stage 9+10 Task B3;
    // Mirror::set_i's rule): rebound to another address, the old function
    // may die and its address be reused, so the verdict goes with it.
    if (r->ain_memo_verdict_fn_addr != addr) {
        r->ain_memo_verdict_fn_addr = 0;
        r->ain_memo_verdict = 0;
    }
    bump();
    return set_slot(node, n->eval_fn, value);
}

// ConditionScript `_instance`: presence, address, its Activate / Deactivate
// flags, the slot.
int cond_instance_write(PyObject* cond, std::int64_t h, PyObject* value) {
    const Names* n = names();
    Ref held(Py_NewRef(value));
    std::int64_t on = 0, off = 0;
    if (ai_mutators::method_flag_of(value, "Activate", &on) < 0 ||
        ai_mutators::method_flag_of(value, "Deactivate", &off) < 0)
        return -1;
    cb::ConditionRow* r = cb::mirror().condition_mut(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "a condition's record is gone");
        return -1;
    }
    r->cond_inst_set = value == Py_None ? 0 : 1;
    r->cond_inst_addr =
        value == Py_None ? 0 : static_cast<std::int64_t>(reinterpret_cast<std::uintptr_t>(value));
    r->cond_inst_activate = on;
    r->cond_inst_deactivate = off;
    bump();
    return set_slot(cond, n->instance, value);
}

// The engine's data bag for `node` (ai._AIScriptInstance(node)), new ref.
PyObject* new_bag(PyObject* node) {
    if (require_installed() < 0) return nullptr;
    return PyObject_CallOneArg(g_held[kBag], node);
}

// ── The root lists, the done flag, the memos (views) ────────────────────────

PyObject* root_list_read(const cb::AiNodeRow* r, bool focused, PyObject* name) {
    if ((focused ? r->ain_focused_set : r->ain_active_set) == 0) {
        PyErr_SetObject(PyExc_AttributeError, name);
        return nullptr;
    }
    const std::vector<std::int64_t> ids = focused ? r->ain_focused : r->ain_active;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (const std::int64_t t : ids) {
        PyObject* o = rowobj::borrowed(t);
        if (o == nullptr) {
            PyErr_Format(PyExc_RuntimeError, "%U: a member's record is gone", name);
            return nullptr;
        }
        if (PyList_Append(out.get(), o) < 0) return nullptr;
    }
    return out.steal();
}

int root_list_write(PyObject* node, std::int64_t h, bool focused, PyObject* value) {
    const Names* n = names();
    PyObject* name = focused ? n->focused : n->active_nodes;
    Ref list(PySequence_List(value));
    if (!list) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError)) return -1;
        PyErr_Clear();
        return cannot_hold(name, value, "not iterable");
    }
    std::vector<std::int64_t> ids;
    Ref keep(PyList_New(0));
    if (!keep) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(list.get()); ++i) {
        PyObject* v = PyList_GET_ITEM(list.get(), i);
        const std::int64_t t = native_base::handle_of(v, cb::Kind::AiNode);
        if (t < 0)
            return cannot_hold(name, v,
                               "a member with no AI node record (every member must be an "
                               "engine.appc.ai.ArtificialIntelligence; spec R3)");
        ids.push_back(t);
        if (v != node && PyList_Append(keep.get(), v) < 0) return -1;
    }
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    if (focused) {
        r->ain_focused = std::move(ids);
        r->ain_focused_set = 1;
    } else {
        r->ain_active = std::move(ids);
        r->ain_active_set = 1;
    }
    bump();
    Ref t(PyList_AsTuple(keep.get()));
    if (!t) return -1;
    return set_slot(node, focused ? n->focused_keep : n->active_nodes_keep, t.get());
}

bool exact_int64(PyObject* o, long long* v) {
    if (!PyLong_CheckExact(o)) return false;
    int overflow = 0;
    *v = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (*v == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return false;
    }
    return overflow == 0;
}

PyObject* method_name_of(std::int64_t id);

PyObject* memo_read(PyObject* node, const cb::AiNodeRow* r, bool eval, PyObject* name) {
    const Names* n = names();
    if ((eval ? r->ain_memo_set : r->ain_arity_set) == 0) {
        PyErr_SetObject(PyExc_AttributeError, name);
        return nullptr;
    }
    Ref held(slot(node, eval ? n->evalfn_cache_keep : n->arity_cache_keep));
    if (!held) return nullptr;
    if (eval) {
        const std::vector<std::int64_t> key = r->ain_memo_key;
        Ref k(PyTuple_New(static_cast<Py_ssize_t>(key.size())));
        if (!k) return nullptr;
        for (std::size_t i = 0; i < key.size(); ++i) {
            PyObject* v = PyLong_FromLongLong(key[i]);
            if (v == nullptr) return nullptr;
            PyTuple_SET_ITEM(k.get(), static_cast<Py_ssize_t>(i), v);
        }
        Ref st(PyLong_FromLongLong(r->ain_memo_status));
        if (!st) return nullptr;
        return PyTuple_Pack(3, held.get(), k.get(), st.get());
    }
    Ref m(method_name_of(r->ain_arity_method_id));
    if (!m) return nullptr;
    Ref a(PyLong_FromLongLong(r->ain_arity));
    if (!a) return nullptr;
    return PyTuple_Pack(3, held.get(), m.get(), a.get());
}

// _OwnedMemo._write: a 3-tuple; an entry only for parts the row can hold,
// else the entry (and its keep) cleared.
int memo_write(PyObject* node, std::int64_t h, bool eval, PyObject* value, PyObject* name) {
    const Names* n = names();
    if (!PyTuple_CheckExact(value) || PyTuple_GET_SIZE(value) != 3)
        return cannot_hold(name, value, "takes a 3-tuple");
    PyObject* obj = PyTuple_GET_ITEM(value, 0);
    PyObject* a = PyTuple_GET_ITEM(value, 1);
    PyObject* b = PyTuple_GET_ITEM(value, 2);
    bool entry = true;
    std::vector<std::int64_t> key;
    long long st = 0, method = -1;
    if (eval) {
        entry = PyTuple_CheckExact(a) && exact_int64(b, &st);
        for (Py_ssize_t i = 0; entry && i < PyTuple_GET_SIZE(a); ++i) {
            long long v = 0;
            entry = exact_int64(PyTuple_GET_ITEM(a, i), &v);
            key.push_back(v);
        }
    } else {
        const int is_str = PyObject_IsInstance(a, reinterpret_cast<PyObject*>(&PyUnicode_Type));
        if (is_str < 0) return -1;
        entry = is_str && exact_int64(b, &st);
        if (entry) {
            Ref exact(PyUnicode_CheckExact(a) ? Py_NewRef(a) : PyObject_Str(a));
            if (!exact) return -1;
            std::int64_t id = -1;
            if (ai_mutators::method_id_of(exact.get(), &id) < 0) return -1;
            method = id;
        }
    }
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    Ref d(dict_of(node));
    if (!d) return -1;
    PyObject* keep = eval ? n->evalfn_cache_keep : n->arity_cache_keep;
    if (!entry) {
        (eval ? r->ain_memo_set : r->ain_arity_set) = 0;
        bump();
        return dict_pop(d.get(), keep);
    }
    const std::int64_t addr = static_cast<std::int64_t>(reinterpret_cast<std::uintptr_t>(obj));
    if (eval) {
        r->ain_memo_fn_addr = addr;
        r->ain_memo_key = std::move(key);
        r->ain_memo_status = st;
        r->ain_memo_set = 1;
    } else {
        r->ain_arity_inst_addr = addr;
        r->ain_arity_method_id = method;
        r->ain_arity = st;
        r->ain_arity_set = 1;
    }
    bump();
    return PyDict_SetItem(d.get(), keep, obj);
}

// native_combat._method_names[id] (the interned exact str), new ref.
PyObject* method_name_of(std::int64_t id) {
    Ref nc(import("engine.appc.native_combat"));
    if (!nc) return nullptr;
    Ref names_list(PyObject_GetAttrString(nc.get(), "_method_names"));
    if (!names_list) return nullptr;
    return PySequence_GetItem(names_list.get(), static_cast<Py_ssize_t>(id));
}

// ── THE MEMBER TABLE (member_get / member_set) ──────────────────────────────

enum class MKind {
    kInt, kBool, kFloat, kPs, kStr, kShip, kRootFocused, kRootActive, kDone, kAis, kChild,
    kUntried, kContained, kArity, kConditions, kEval, kScriptInst, kPreInst, kPreMethod,
    kEvalFn, kCondInstance, kCondStatus, kCondActive
};

struct Member {
    PyObject* Names::*name;
    std::int64_t isa;  // 0: every node; -1: a condition; -2: a ConditionScript
    MKind kind;
    std::int64_t cb::AiNodeRow::*i = nullptr;
};

const Member kMembers[] = {
    {&Names::status, 0, MKind::kInt, &cb::AiNodeRow::ain_status},
    {&Names::has_focus, 0, MKind::kBool, &cb::AiNodeRow::ain_has_focus},
    {&Names::got_focus_called, 0, MKind::kBool, &cb::AiNodeRow::ain_got_focus_called},
    {&Names::next_update_time, 0, MKind::kFloat},
    {&Names::is_active_in_tree, 0, MKind::kBool, &cb::AiNodeRow::ain_is_active_in_tree},
    {&Names::interruptable, 0, MKind::kBool, &cb::AiNodeRow::ain_interruptable},
    {&Names::paused, 0, MKind::kBool, &cb::AiNodeRow::ain_paused},
    {&Names::name, 0, MKind::kStr},
    {&Names::ship, 0, MKind::kShip},
    {&Names::focused, 0, MKind::kRootFocused},
    {&Names::active_nodes, 0, MKind::kRootActive},
    {&Names::done_event_fired, 0, MKind::kDone},
    {&Names::ais, kIsaAis, MKind::kAis},
    {&Names::current_index, kIsaSequence, MKind::kInt, &cb::AiNodeRow::ain_current_index},
    {&Names::loops_remaining, kIsaSequence, MKind::kInt, &cb::AiNodeRow::ain_loops_remaining},
    {&Names::skip_dormant, kIsaSequence, MKind::kBool, &cb::AiNodeRow::ain_skip_dormant},
    {&Names::loop_count, kIsaSequence, MKind::kInt, &cb::AiNodeRow::ain_loop_count},
    {&Names::reset_if_interrupted, kIsaSequence, MKind::kBool,
     &cb::AiNodeRow::ain_reset_if_interrupted},
    {&Names::double_check_all_done, kIsaSequence, MKind::kBool,
     &cb::AiNodeRow::ain_double_check_all_done},
    {&Names::current_child, kIsaRandom, MKind::kChild},
    {&Names::untried, kIsaRandom, MKind::kUntried},
    {&Names::last_preprocess_status, kIsaPreprocessing, MKind::kPs,
     &cb::AiNodeRow::ain_last_preprocess_status},
    {&Names::contained_ai, kIsaContained, MKind::kContained},
    {&Names::arity_cache, kIsaPreprocessing, MKind::kArity},
    {&Names::conditions, kIsaConditional, MKind::kConditions},
    {&Names::evalfn_cache, kIsaConditional, MKind::kEval},
    {&Names::activated, kIsaBuilder, MKind::kBool, &cb::AiNodeRow::ain_activated},
    {&Names::activation_failed, kIsaBuilder, MKind::kBool, &cb::AiNodeRow::ain_activation_failed},
    {&Names::script_instance, kIsaPlain, MKind::kScriptInst},
    {&Names::pre_instance, kIsaPreprocessing, MKind::kPreInst},
    {&Names::pre_method, kIsaPreprocessing, MKind::kPreMethod},
    {&Names::eval_fn, kIsaConditional, MKind::kEvalFn},
    {&Names::status, -1, MKind::kCondStatus},
    {&Names::active, -1, MKind::kCondActive},
    {&Names::instance, -2, MKind::kCondInstance},
};

bool is_condition_script(PyObject* o) {
    return g_held[kConditionScript] != nullptr &&
           PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_held[kConditionScript]));
}

// The member of `o` named `name`, or nullptr (no such member: a plain
// attribute). `*h` the record's handle.
const Member* find_member(PyObject* o, PyObject* name, std::int64_t* h) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    const std::int64_t nh = native_base::handle_of(o, cb::Kind::AiNode);
    if (nh >= 0) {
        const cb::AiNodeRow* r = row_of(nh);
        if (r == nullptr) return nullptr;
        for (const Member& m : kMembers) {
            if (m.isa < 0 || n->*m.name != name) continue;
            if (m.isa != 0 && (r->ain_isa & m.isa) == 0) continue;
            *h = nh;
            return &m;
        }
        return nullptr;
    }
    const std::int64_t ch = native_base::handle_of(o, cb::Kind::Condition);
    if (ch < 0 || cb::mirror().condition(ch) == nullptr) return nullptr;
    for (const Member& m : kMembers) {
        if (m.isa >= 0 || n->*m.name != name) continue;
        if (m.isa == -2 && !is_condition_script(o)) continue;
        *h = ch;
        return &m;
    }
    return nullptr;
}

PyObject* member_read(PyObject* o, const Member& m, std::int64_t h) {
    const Names* n = names();
    PyObject* name = n->*m.name;
    if (m.isa < 0) {
        const cb::ConditionRow* c = cb::mirror().condition(h);
        if (c == nullptr) {
            PyErr_SetString(PyExc_ValueError, "a condition's record is gone");
            return nullptr;
        }
        switch (m.kind) {
            case MKind::kCondStatus: return PyLong_FromLongLong(c->cond_status);
            case MKind::kCondActive: return PyBool_FromLong(c->cond_active != 0);
            default: return slot(o, n->instance);
        }
    }
    const cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return nullptr;
    }
    switch (m.kind) {
        case MKind::kInt:
        case MKind::kPs: return PyLong_FromLongLong(r->*m.i);
        case MKind::kBool: return PyBool_FromLong(r->*m.i != 0);
        case MKind::kFloat: return PyFloat_FromDouble(r->ain_next_update_time);
        case MKind::kStr:
            return PyUnicode_FromStringAndSize(r->ain_name.data(),
                                               static_cast<Py_ssize_t>(r->ain_name.size()));
        case MKind::kShip: return ref_read(o, r->ain_ship, n->ship_keep);
        case MKind::kRootFocused: return root_list_read(r, true, name);
        case MKind::kRootActive: return root_list_read(r, false, name);
        case MKind::kDone:
            if (r->ain_done_fired_set == 0) {
                PyErr_SetObject(PyExc_AttributeError, name);
                return nullptr;
            }
            return PyBool_FromLong(r->ain_done_fired != 0);
        case MKind::kAis: return ais_tuple_of(o, r);
        case MKind::kChild: return ref_read(o, r->ain_current_child, n->current_child_keep);
        case MKind::kUntried: {
            // A copy: members_of may run Python (a weakref's lookup) that
            // could reallocate the record table.
            const std::vector<std::int64_t> ids = r->ain_untried;
            return members_of(ids, nullptr);
        }
        case MKind::kContained: return ref_read(o, r->ain_contained, n->contained_ai_keep);
        case MKind::kArity: return memo_read(o, r, false, name);
        case MKind::kConditions: return conditions_tuple(o, r);
        case MKind::kEval: return memo_read(o, r, true, name);
        case MKind::kScriptInst: return slot(o, n->script_instance);
        case MKind::kPreInst: return slot(o, n->pre_instance);
        case MKind::kPreMethod: return slot(o, n->pre_method);
        case MKind::kEvalFn: return slot(o, n->eval_fn);
        default: break;
    }
    PyErr_SetString(PyExc_SystemError, "ai_objects: an unknown member kind");
    return nullptr;
}

int member_write(PyObject* o, const Member& m, std::int64_t h, PyObject* v) {
    const Names* n = names();
    PyObject* name = n->*m.name;
    if (m.isa < 0) {
        auto cond_row = [](std::int64_t ch) {
            cb::ConditionRow* r = cb::mirror().condition_mut(ch);
            if (r == nullptr) PyErr_SetString(PyExc_ValueError, "a condition's record is gone");
            return r;
        };
        cb::ConditionRow* c = cond_row(h);
        if (c == nullptr) return -1;
        // The value is converted first; the conversion may run Python (an
        // __int__, a __bool__) that grows the table and moves the row, so
        // the row is fetched again for the write (OD-R7).
        std::int64_t x = 0;
        switch (m.kind) {
            case MKind::kCondStatus:
                if (to_int64(name, v, &x) < 0) return -1;
                if ((c = cond_row(h)) == nullptr) return -1;
                c->cond_status = x;
                bump();
                return 0;
            case MKind::kCondActive:
                if (to_truth(name, v, &x) < 0) return -1;
                if ((c = cond_row(h)) == nullptr) return -1;
                c->cond_active = x;
                bump();
                return 0;
            default: return cond_instance_write(o, h, v);
        }
    }
    std::int64_t x = 0;
    switch (m.kind) {
        case MKind::kInt:
            if (to_int64(name, v, &x) < 0) return -1;
            break;
        case MKind::kBool:
            if (to_truth(name, v, &x) < 0) return -1;
            break;
        case MKind::kPs:
            if (to_ps(v, &x) < 0) return -1;
            break;
        case MKind::kFloat: {
            double d = 0.0;
            if (to_double(name, v, &d) < 0) return -1;
            cb::AiNodeRow* r = row_of(h);
            if (r == nullptr) break;
            r->ain_next_update_time = d;
            bump();
            return 0;
        }
        case MKind::kStr: {
            Ref s(PyObject_Str(v));
            if (!s) return -1;
            Py_ssize_t len = 0;
            const char* utf8 = PyUnicode_AsUTF8AndSize(s.get(), &len);
            if (utf8 == nullptr) return -1;
            cb::AiNodeRow* r = row_of(h);
            if (r == nullptr) break;
            r->ain_name.assign(utf8, static_cast<std::size_t>(len));
            return 0;
        }
        case MKind::kShip:
            return ref_write(o, h, cb::Field::ain_ship, cb::Kind::Object, n->ship_keep, v);
        case MKind::kRootFocused: return root_list_write(o, h, true, v);
        case MKind::kRootActive: return root_list_write(o, h, false, v);
        case MKind::kDone: {
            if (to_truth(name, v, &x) < 0) return -1;
            cb::AiNodeRow* r = row_of(h);
            if (r == nullptr) break;
            r->ain_done_fired = x;
            r->ain_done_fired_set = 1;
            bump();
            return 0;
        }
        case MKind::kAis: {
            const cb::AiNodeRow* r = row_of(h);
            if (r == nullptr) break;
            const bool prio = (r->ain_isa & kIsaPriorityList) != 0;
            Ref t(ais_validate(v, prio));
            if (!t) return -1;
            return ais_set(o, h, t.get(), prio, /*rebind=*/true);
        }
        case MKind::kChild:
            return ref_write(o, h, cb::Field::ain_current_child, cb::Kind::AiNode,
                             n->current_child_keep, v);
        case MKind::kUntried: {
            Ref list(PySequence_List(v));
            if (!list) return -1;
            std::vector<std::int64_t> ids;
            for (Py_ssize_t i = 0; i < PyList_GET_SIZE(list.get()); ++i) {
                const std::int64_t t = handle_for(PyList_GET_ITEM(list.get(), i), cb::Kind::AiNode);
                ids.push_back(t == -1 ? cb::kRefUnrepresentable : t);
            }
            cb::AiNodeRow* r = row_of(h);
            if (r == nullptr) break;
            r->ain_untried = std::move(ids);
            bump();
            return 0;
        }
        case MKind::kContained:
            return ref_write(o, h, cb::Field::ain_contained, cb::Kind::AiNode,
                             n->contained_ai_keep, v);
        case MKind::kArity: return memo_write(o, h, false, v, name);
        case MKind::kConditions: {
            Ref t(PySequence_Tuple(v));
            if (!t) return -1;
            return conditions_write(o, h, t.get());
        }
        case MKind::kEval: return memo_write(o, h, true, v, name);
        case MKind::kScriptInst: return kept_instance_write(o, h, false, v);
        case MKind::kPreInst: return kept_instance_write(o, h, true, v);
        case MKind::kPreMethod: return kept_method_write(o, h, v);
        case MKind::kEvalFn: return kept_callable_write(o, h, v);
        default: break;
    }
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    r->*m.i = x;
    bump();
    return 0;
}

}  // namespace

// ── The header's C API ──────────────────────────────────────────────────────

std::int64_t node_handle(PyObject* o) { return native_base::handle_of(o, cb::Kind::AiNode); }
cb::AiNodeRow* node_record(PyObject* o) { return checked_node(o); }
std::int64_t condition_handle(PyObject* o) {
    return native_base::handle_of(o, cb::Kind::Condition);
}
cb::ConditionRow* condition_record(PyObject* o) { return checked_condition(o); }

int member_get(PyObject* o, PyObject* name, PyObject** out) {
    *out = nullptr;
    std::int64_t h = -1;
    const Member* m = find_member(o, name, &h);
    if (m == nullptr) return 0;
    *out = member_read(o, *m, h);
    return *out != nullptr ? 1 : -1;
}

int member_set(PyObject* o, PyObject* name, PyObject* value) {
    std::int64_t h = -1;
    const Member* m = find_member(o, name, &h);
    if (m == nullptr) return 0;
    if (main_only(o, PyUnicode_AsUTF8(name)) < 0) return -1;
    return member_write(o, *m, h, value) < 0 ? -1 : 1;
}

PyObject* ais_tuple(PyObject* ai) {
    cb::AiNodeRow* r = checked_node(ai);
    if (r == nullptr) return nullptr;
    return ais_tuple_of(ai, r);
}

int random_draw(PyObject* ai, std::int64_t* child) {
    std::int64_t h = -1;
    cb::AiNodeRow* r = checked_node(ai, &h);
    if (r == nullptr) return -1;
    // if not ai._untried: ai._untried = list(ai._ais)
    if (r->ain_untried.empty()) r->ain_untried = r->ain_ais;
    const std::size_t len = r->ain_untried.size();
    if (len == 0) {
        PyErr_SetString(PyExc_IndexError, "Cannot choose from an empty sequence");
        return -1;
    }
    // child = random.choice(ai._untried): CPython's choice, an index
    // randbelow(len), from the ONE game stream (game_rng.h; Task 4).
    const auto k = static_cast<std::size_t>(
        dauntless::rng::game_stream().randbelow(static_cast<std::uint64_t>(len)));
    const std::int64_t t = r->ain_untried[k];
    // ai._untried.remove(child): the first equal entry.
    auto it = std::find(r->ain_untried.begin(), r->ain_untried.end(), t);
    r->ain_untried.erase(it);
    bump();
    if (t == cb::kRefUnrepresentable) {
        PyErr_Format(PyExc_TypeError,
                     "%.200s drew a child with no AI node record (every child the walk "
                     "reaches must be an engine.appc.ai.ArtificialIntelligence; spec R3)",
                     Py_TYPE(ai)->tp_name);
        return -1;
    }
    // child._status = US_ACTIVE
    cb::AiNodeRow* c = row_of(t);
    if (c == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "aitree: RandomAI drew a child whose record is gone");
        return -1;
    }
    c->ain_status = kUsActive;
    // ai._current_child = child
    Ref o(object_of(t));
    if (o.get() == Py_None) {
        PyErr_SetString(PyExc_RuntimeError, "aitree: RandomAI drew a child that is gone");
        return -1;
    }
    if (ref_write(ai, h, cb::Field::ain_current_child, cb::Kind::AiNode,
                  names()->current_child_keep, o.get()) < 0)
        return -1;
    *child = t;
    return 0;
}

int class_facts(PyTypeObject* type, std::int64_t* kind, std::int64_t* isa, std::int64_t* hook) {
    *isa = 0;
    for (int bit = 0; bit < 7; ++bit) {
        PyObject* cls = g_held[kPlain + bit];
        if (cls == nullptr) continue;
        const int sub = PyObject_IsSubclass(reinterpret_cast<PyObject*>(type), cls);
        if (sub < 0) return -1;
        if (sub) *isa |= std::int64_t{1} << bit;
    }
    const int k = aitree::node_kind_of(reinterpret_cast<PyObject*>(type));
    if (k < 0) return -1;
    *kind = k;
    // The C `_on_activated` / `_on_deactivated` of the kind (Ruling OVR-1: a
    // class's own is never called): ConditionalAI's 1, the base's 0.
    *hook = (*isa & kIsaConditional) != 0 ? 1 : 0;
    return 0;
}

// ── fire_ai_done / _ensure_select_target_initialized (ai_driver's glue) ─────

namespace {

// The TEST-ONLY fire_ai_done observer (Ruling OVR-5, OVR-1 slice 2b; the
// aitree_set_walk_observer precedent), owned: set and cleared through
// `ai_set_fire_ai_done_observer`, never in production.
PyObject* g_ai_done_observer = nullptr;

// ET_AI_DONE's body (ai_driver.fire_ai_done's): 0, or -1.
int fire_ai_done_body(PyObject* ship, PyObject* ai) {
    const Names* n = names();
    // get_id = getattr(ai, "GetID", None); if not callable(get_id): return
    // Ruling OVR-1: an App object's GetID is its C function (a patch, an
    // override or an instance attribute is not seen); only an object no App
    // class of whose declares it (a test double) is asked by attribute.
    const method_table::Entry* fixed = method_table::resolve_fixed(ai, "GetID");
    Ref gid;
    if (fixed == nullptr) {
        PyObject* get_id = nullptr;
        if (_PyObject_LookupAttr(ai, n->get_id, &get_id) < 0) return -1;
        gid = Ref(get_id);
        if (!gid || !PyCallable_Check(gid.get())) return 0;
    }
    // try: the event, through App, each step as the Python body made it.
    auto body = [&]() -> int {
        Ref app(import("App"));
        if (!app) return -1;
        Ref create(PyObject_GetAttr(app.get(), n->tgint_create));
        if (!create) return -1;
        Ref evt(PyObject_CallNoArgs(create.get()));
        if (!evt) return -1;
        Ref et(PyObject_GetAttr(app.get(), n->et_ai_done));
        if (!et) return -1;
        // The event's setters as native code calls them (method_table.h THE
        // RULE, Ruling OVR-1 slice 3e): the C function where an App class
        // declares one, else by attribute.
        auto set = [&](const char* name, PyObject* pyname, PyObject* v) -> Ref {
            PyObject* a[1] = {v};
            return Ref(method_table::call_native(evt.get(), name, pyname, a, 1));
        };
        Ref r1(set("SetEventType", n->set_event_type, et.get()));
        if (!r1) return -1;
        Ref idv(fixed != nullptr ? method_table::call_fixed0(*fixed, ai)
                                 : PyObject_CallNoArgs(gid.get()));
        if (!idv) return -1;
        Ref idi(PyNumber_Long(idv.get()));
        if (!idi) return -1;
        Ref r2(set("SetInt", n->set_int, idi.get()));
        if (!r2) return -1;
        Ref r3(set("SetSource", n->set_source, ship));
        if (!r3) return -1;
        Ref r4(set("SetDestination", n->set_destination, ship));
        if (!r4) return -1;
        Ref mgr(PyObject_GetAttr(app.get(), n->event_manager));
        if (!mgr) return -1;
        Ref r5(event_bus::post(mgr.get(), evt.get()));
        return r5 ? 0 : -1;
    };
    if (body() == 0) return 0;
    return swallow_exception("fire ET_AI_DONE");
}

// The body as the observer's third argument: body(ship, ai) -> None.
PyObject* py_fire_ai_done_body(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "fire_ai_done body(ship, ai)");
        return nullptr;
    }
    if (fire_ai_done_body(args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_ai_done_body_def = {
    "fire_ai_done_body",
    cxx_errors::meth<&py_fire_ai_done_body>(),
    METH_FASTCALL, "fire_ai_done's C body (the observer's third argument)."};

}  // namespace

// Every caller, native or Python (the `ai_fire_ai_done` binding), comes
// here. With the TEST-ONLY observer set, it is called as
// observer(ship, ai, body) in place of the body, and calls body(ship, ai)
// itself, so a recorder logs the call, the nested events and the return
// exactly as the retired module-attribute wrapper did.
int fire_ai_done(PyObject* ship, PyObject* ai) {
    if (g_ai_done_observer == nullptr) return fire_ai_done_body(ship, ai);
    // Retry-safe (A7-X11): a failed creation leaves the slot empty for the
    // next call, never a null with no error set.
    static PyObject* body = nullptr;
    if (body == nullptr) body = PyCFunction_New(&g_ai_done_body_def, nullptr);
    if (body == nullptr) return -1;
    Ref fn(Py_NewRef(g_ai_done_observer));  // the call may clear the hook
    PyObject* a[3] = {ship, ai, body};
    Ref r(PyObject_Vectorcall(fn.get(), a, 3, nullptr));
    return r ? 0 : -1;
}

namespace {

// getattr(o, name, dflt) as a new reference (nullptr with an error).
PyObject* getattr_or(PyObject* o, PyObject* name, PyObject* dflt) {
    PyObject* v = nullptr;
    const int r = _PyObject_LookupAttr(o, name, &v);
    if (r < 0) return nullptr;
    if (r == 0) return Py_NewRef(dflt);
    return v;
}

int truth_attr(PyObject* o, PyObject* name, PyObject* dflt) {
    Ref v(getattr_or(o, name, dflt));
    if (!v) return -1;
    return PyObject_IsTrue(v.get());
}

int callable_attr(PyObject* o, PyObject* name) {
    Ref v(getattr_or(o, name, Py_None));
    if (!v) return -1;
    return PyCallable_Check(v.get()) ? 1 : 0;
}

// hasattr(o, name) (an Exception other than AttributeError propagates).
int has_attr(PyObject* o, PyObject* name) {
    PyObject* v = nullptr;
    const int r = _PyObject_LookupAttr(o, name, &v);
    Py_XDECREF(v);
    return r;
}

PyObject* call_method(PyObject* o, PyObject* name, std::initializer_list<PyObject*> args) {
    Ref fn(PyObject_GetAttr(o, name));
    if (!fn) return nullptr;
    std::vector<PyObject*> v(args);
    return PyObject_Vectorcall(fn.get(), v.data(), v.size(), nullptr);
}

}  // namespace

namespace {

// The TEST-ONLY _ensure_select_target_initialized observer (Ruling OVR-1
// slice 3; fire_ai_done's seam, Ruling OVR-5), owned: set and cleared
// through `ai_set_ensure_select_observer`, never in production.
PyObject* g_select_observer = nullptr;

int ensure_select_body(PyObject* inst);

// The body as the observer's second argument: body(inst) -> None.
PyObject* py_ensure_select_body(PyObject*, PyObject* inst) {
    if (ensure_select_body(inst) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_select_body_def = {
    "ensure_select_body",
    cxx_errors::meth<&py_ensure_select_body>(),
    METH_O, "_ensure_select_target_initialized's C body (the observer's second argument)."};

}  // namespace

// Every caller, native (the walk's SelectTarget gate) or Python (the
// `ai_ensure_select_target_initialized` binding, ai_driver's name), comes
// here. With the TEST-ONLY observer set, it is called as observer(inst,
// body) in place of the body, and calls body(inst) itself, so a recorder
// logs the call exactly as the retired module-attribute wrapper did.
int ensure_select_target_initialized(PyObject* inst) {
    if (g_select_observer == nullptr) return ensure_select_body(inst);
    static PyObject* body = nullptr;  // retry-safe (A7-X11)
    if (body == nullptr) body = PyCFunction_New(&g_select_body_def, nullptr);
    if (body == nullptr) return -1;
    Ref fn(Py_NewRef(g_select_observer));  // the call may clear the hook
    PyObject* a[2] = {inst, body};
    Ref r(PyObject_Vectorcall(fn.get(), a, 2, nullptr));
    return r ? 0 : -1;
}

namespace {

int ensure_select_body(PyObject* inst) {
    const Names* n = names();
    // if getattr(inst, "_dauntless_codeaiset_done", False): return
    int t = truth_attr(inst, n->codeaiset_done, Py_False);
    if (t < 0) return -1;
    if (t) return 0;
    // if not callable(getattr(inst, "DamageEvent", None)): return
    t = callable_attr(inst, n->damage_event);
    if (t < 0) return -1;
    if (!t) return 0;
    // pCodeAI = getattr(inst, "pCodeAI", None); if pCodeAI is None: return
    Ref code_ai(getattr_or(inst, n->pcodeai, Py_None));
    if (!code_ai) return -1;
    if (code_ai.get() == Py_None) return 0;
    // pShip = pCodeAI.GetShip() if hasattr(pCodeAI, "GetShip") else None
    // Ruling OVR-1 (slice 3e): an App AI node's GetShip is its C function
    // (sdk_get_ship: a patch or an instance attribute is not seen; its
    // TEST-ONLY observer sees the call); only a `pCodeAI` no App class of
    // whose declares it (a test double) is tested with hasattr first.
    Ref ship;
    {
        int has = 1;
        if (method_table::resolve_fixed(code_ai.get(), "GetShip") == nullptr) {
            has = has_attr(code_ai.get(), n->get_ship);
            if (has < 0) return -1;
        }
        ship = Ref(has ? sdk_get_ship(code_ai.get()) : Py_NewRef(Py_None));
        if (!ship) return -1;
    }
    if (ship.get() == Py_None) return 0;
    Ref app(import("App"));
    if (!app) return -1;
    // if not hasattr(inst, "pEventHandler") or inst.pEventHandler is None:
    int need = 0;
    {
        const int has = has_attr(inst, n->p_event_handler);
        if (has < 0) return -1;
        if (!has) {
            need = 1;
        } else {
            Ref h(PyObject_GetAttr(inst, n->p_event_handler));
            if (!h) return -1;
            need = h.get() == Py_None;
        }
    }
    if (need) {
        // wrapper = App.TGPythonInstanceWrapper(); inst.pEventHandler =
        // wrapper; wrapper.SetPyWrapper(inst)  (the SDK's own order)
        Ref cls(PyObject_GetAttr(app.get(), n->tg_wrapper));
        if (!cls) return -1;
        Ref wrapper(PyObject_CallNoArgs(cls.get()));
        if (!wrapper) return -1;
        if (PyObject_SetAttr(inst, n->p_event_handler, wrapper.get()) < 0) return -1;
        Ref r(PyObject_CallMethodOneArg(wrapper.get(), n->set_py_wrapper, inst));
        if (!r) return -1;
    }
    // if not hasattr(inst, "dDamageReceived") or inst.dDamageReceived is None:
    {
        const int has = has_attr(inst, n->d_damage_received);
        if (has < 0) return -1;
        int set = !has;
        if (has) {
            Ref v(PyObject_GetAttr(inst, n->d_damage_received));
            if (!v) return -1;
            set = v.get() == Py_None;
        }
        if (set) {
            Ref d(PyDict_New());
            if (!d || PyObject_SetAttr(inst, n->d_damage_received, d.get()) < 0) return -1;
        }
    }
    Ref mgr(PyObject_GetAttr(app.get(), n->event_manager));
    if (!mgr) return -1;
    auto broadcast = [&](PyObject* et_name, PyObject* method, PyObject* target) -> int {
        Ref et(PyObject_GetAttr(app.get(), et_name));
        if (!et) return -1;
        Ref handler(PyObject_GetAttr(inst, n->p_event_handler));
        if (!handler) return -1;
        Ref m(PyUnicode_FromObject(method));
        if (!m) return -1;
        // The manager's C AddBroadcastPythonMethodHandler (method_table.h
        // call_native; Ruling OVR-1 slice 4g).
        PyObject* a[4] = {et.get(), handler.get(), m.get(), target};
        Ref r(method_table::call_native(mgr.get(), "AddBroadcastPythonMethodHandler",
                                        n->add_broadcast_method, a, 4));
        return r ? 0 : -1;
    };
    static PyObject* const s_damage_event = PyUnicode_InternFromString("DamageEvent");
    static PyObject* const s_target_entered = PyUnicode_InternFromString("TargetEnteredSet");
    static PyObject* const s_our_ship = PyUnicode_InternFromString("OurShipEnteredSet");
    static PyObject* const s_decloaked = PyUnicode_InternFromString("ObjectDecloaked");
    if (!s_damage_event || !s_target_entered || !s_our_ship || !s_decloaked) return -1;
    if (broadcast(n->et_weapon_hit, s_damage_event, ship.get()) < 0) return -1;
    // group = getattr(inst, "pTargetGroup", None)
    Ref group(getattr_or(inst, n->target_group, Py_None));
    if (!group) return -1;
    if (group.get() != Py_None) {
        t = callable_attr(inst, n->target_entered_set);
        if (t < 0) return -1;
        if (t) {
            Ref og(PyObject_GetAttr(app.get(), n->object_group));
            if (!og) return -1;
            Ref flag(PyObject_GetAttr(og.get(), n->entered_set_flag));
            if (!flag) return -1;
            // ObjectGroup's C SetEventFlag (call_native; Ruling OVR-1
            // slice 4g).
            PyObject* a[1] = {flag.get()};
            Ref r(method_table::call_native(group.get(), "SetEventFlag", n->set_event_flag, a, 1));
            if (!r) return -1;
            if (broadcast(n->et_group_entered_set, s_target_entered, group.get()) < 0) return -1;
        }
    }
    t = callable_attr(inst, n->our_ship_entered_set);
    if (t < 0) return -1;
    if (t && broadcast(n->et_entered_set, s_our_ship, ship.get()) < 0) return -1;
    t = callable_attr(inst, n->object_decloaked);
    if (t < 0) return -1;
    if (t && broadcast(n->et_decloak_beginning, s_decloaked, Py_None) < 0) return -1;
    // if getattr(inst, "bSetShipTarget", 0) and getattr(inst, "sCurrentTarget", None):
    //     pShip.SetTarget(inst.sCurrentTarget)
    {
        Ref zero(PyLong_FromLong(0));
        if (!zero) return -1;
        t = truth_attr(inst, n->set_ship_target, zero.get());
        if (t < 0) return -1;
        if (t) {
            t = truth_attr(inst, n->current_target, Py_None);
            if (t < 0) return -1;
            if (t) {
                Ref target(PyObject_GetAttr(inst, n->current_target));
                if (!target) return -1;
                // The ship's C SetTarget (Ruling OVR-1 slice 3e).
                PyObject* a[1] = {target.get()};
                Ref r(method_table::call_native(ship.get(), "SetTarget", n->set_target, a, 1));
                if (!r) return -1;
            }
        }
    }
    // inst._dauntless_codeaiset_done = True
    return PyObject_SetAttr(inst, n->codeaiset_done, Py_True);
}

}  // namespace

namespace {

// The TEST-ONLY observer of the SDK's `self.pCodeAI.GetShip()` as native
// code makes it (OVR-1 slice 3e, Ruling OVR-8; fire_ai_done's seam shape,
// Ruling OVR-6), owned: set and cleared through `ai_set_get_ship_observer`,
// never in production.
PyObject* g_get_ship_observer = nullptr;

// The AI node's C GetShip (method_table.h THE RULE): a patch of the class
// or an instance attribute is never called; by attribute only for a
// `pCodeAI` no App class declares GetShip on (a test double).
PyObject* get_ship_body(PyObject* code_ai) {
    static PyObject* const s_get_ship = PyUnicode_InternFromString("GetShip");
    if (s_get_ship == nullptr) return nullptr;
    return method_table::call_native(code_ai, "GetShip", s_get_ship, nullptr, 0);
}

// The body as the observer's second argument: body(code_ai) -> the ship.
PyObject* py_get_ship_body(PyObject*, PyObject* code_ai) { return get_ship_body(code_ai); }

PyMethodDef g_get_ship_body_def = {
    "get_ship_body",
    cxx_errors::meth<&py_get_ship_body>(), METH_O,
    "The AI node's GetShip as native code calls it (the observer's second argument)."};

}  // namespace

// Every native stand-in of an SDK body's `self.pCodeAI.GetShip()` comes
// here. With the TEST-ONLY observer set, it is called as observer(code_ai,
// body) in place of the body, and calls body(code_ai) itself.
PyObject* sdk_get_ship(PyObject* code_ai) {
    if (g_get_ship_observer == nullptr) return get_ship_body(code_ai);
    static PyObject* body = nullptr;  // retry-safe (A7-X11)
    if (body == nullptr) body = PyCFunction_New(&g_get_ship_body_def, nullptr);
    if (body == nullptr) return nullptr;
    Ref fn(Py_NewRef(g_get_ship_observer));  // the call may clear the hook
    PyObject* a[2] = {code_ai, body};
    return PyObject_Vectorcall(fn.get(), a, 2, nullptr);
}

}  // namespace dauntless::host::ai_objects

// ════════════════════════════════════════════════════════════════════════════
// Construction, the methods, pickling, install
// ════════════════════════════════════════════════════════════════════════════

namespace dauntless::host::ai_objects {
namespace {

// The keeps a (re)initialised record has no use for.
int drop_keeps(PyObject* o) {
    const Names* n = names();
    Ref d(dict_of(o));
    if (!d) return -1;
    for (PyObject* k : {n->ship_keep, n->focused_keep, n->active_nodes_keep, n->ais_keep,
                        n->ais_unnamed, n->current_child_keep, n->contained_ai_keep,
                        n->arity_cache_keep, n->conditions_keep, n->conditions_unnamed,
                        n->evalfn_cache_keep})
        if (dict_pop(d.get(), k) < 0) return -1;
    return 0;
}

// The node's record as its class's constructor chain leaves it (the deleted
// row plans' inits): made and bound if `o` has none, else reset. `ship` the
// reference (`_ship`). 0 / -1.
int make_node(PyObject* o, PyObject* ship) {
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return -1;
    if (main_only(o, "__init__") < 0) return -1;  // first: nothing made yet
    std::int64_t kind = 0, isa = 0, hook = 2;
    if (class_facts(Py_TYPE(o), &kind, &isa, &hook) < 0) return -1;
    std::int64_t h = native_base::handle_of(o, cb::Kind::AiNode);
    if (h >= 0 && row_of(h) == nullptr) {
        PyErr_Format(PyExc_ValueError, "%.200s: its AI node record is gone", Py_TYPE(o)->tp_name);
        return -1;
    }
    if (h < 0) {
        try {
            h = cb::mirror().register_row(cb::Kind::AiNode);
        } catch (const std::exception& e) {
            set_store_error(e);
            return -1;
        }
        if (native_base::bind(o, h) < 0) {
            cb::mirror().unregister_row(h);
            return -1;
        }
    }
    if (drop_keeps(o) < 0) return -1;
    cb::AiNodeRow* r = row_of(h);
    const std::int64_t version = r->ain_ais_version;
    *r = cb::AiNodeRow{};
    r->ain_ais_version = version;
    r->ain_kind = kind;
    r->ain_isa = isa;
    r->ain_hook = hook;
    r->ain_interruptable = 1;
    std::int64_t empty_id = -1;
    if ((isa & kIsaPreprocessing) != 0) {
        Ref e(PyUnicode_FromString(""));
        if (!e || ai_mutators::method_id_of(e.get(), &empty_id) < 0) return -1;
        r = row_of(h);
        r->ain_pre_method_set = 1;
        r->ain_pre_method_truth = 0;
        r->ain_pre_method_id = empty_id;
        if (set_slot(o, n->pre_method, e.get()) < 0) return -1;
        if (set_slot(o, n->pre_instance, Py_None) < 0) return -1;
    }
    if ((isa & kIsaPlain) != 0 && set_slot(o, n->script_instance, Py_None) < 0) return -1;
    if ((isa & kIsaConditional) != 0 && set_slot(o, n->eval_fn, Py_None) < 0) return -1;
    bump();
    if ((isa & kIsaAis) != 0) {
        Ref empty(PyTuple_New(0));
        if (!empty || ais_set(o, h, empty.get(), (isa & kIsaPriorityList) != 0, true) < 0)
            return -1;
    }
    return ref_write(o, h, cb::Field::ain_ship, cb::Kind::Object, n->ship_keep, ship);
}

int make_condition(PyObject* o) {
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return -1;
    if (main_only(o, "__init__") < 0) return -1;
    std::int64_t h = native_base::handle_of(o, cb::Kind::Condition);
    if (h >= 0 && cb::mirror().condition(h) == nullptr) {
        PyErr_Format(PyExc_ValueError, "%.200s: its condition record is gone",
                     Py_TYPE(o)->tp_name);
        return -1;
    }
    if (h < 0) {
        try {
            h = cb::mirror().register_row(cb::Kind::Condition);
        } catch (const std::exception& e) {
            set_store_error(e);
            return -1;
        }
        if (native_base::bind(o, h) < 0) {
            cb::mirror().unregister_row(h);
            return -1;
        }
    }
    cb::ConditionRow* r = cb::mirror().condition_mut(h);
    *r = cb::ConditionRow{};
    // The C SetActive / SetInactive of the kind (Ruling OVR-1: a class's
    // own is never called): ConditionScript's 1, TGCondition's 0.
    r->cond_hook = is_condition_script(o) ? 1 : 0;
    bump();
    if (is_condition_script(o) && set_slot(o, n->instance, Py_None) < 0) return -1;
    return 0;
}

// `[e() if type(e) is weakref.ref else e for e in handlers]` without the dead
// ones (ai.py's `_live_handlers`). New reference (a list).
PyObject* live_handlers(PyObject* cond) {
    const Names* n = names();
    Ref hs(PyObject_GetAttr(cond, n->handlers));
    if (!hs) return nullptr;
    Ref it(PyObject_GetIter(hs.get()));
    if (!it) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref entry(e);
        PyObject* h = PyWeakref_CheckRefExact(e) ? PyWeakref_GetObject(e) : e;
        if (h == nullptr) return nullptr;
        if (h != Py_None || !PyWeakref_CheckRefExact(e))
            if (PyList_Append(out.get(), h) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    return out.steal();
}

PyObject* deref(PyObject* e) {
    if (PyWeakref_CheckRefExact(e)) return PyWeakref_GetObject(e);  // borrowed
    return e;
}

// The weak handler entry's callback: `_handler_freed(me)` (ai.py): the dead
// entries dropped, `cond._handlers` rebound. `self` is the condition's weak
// reference.
PyObject* handler_freed(PyObject* me, PyObject*) {
    const Names* n = names();
    PyObject* cond = PyWeakref_GetObject(me);
    if (cond == nullptr) return nullptr;
    if (cond == Py_None) Py_RETURN_NONE;
    Ref keep(Py_NewRef(cond));
    Ref hs(PyObject_GetAttr(cond, n->handlers));
    if (!hs) return nullptr;
    Ref it(PyObject_GetIter(hs.get()));
    if (!it) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref entry(e);
        PyObject* h = deref(e);
        if (h == nullptr) return nullptr;
        if (h != Py_None || !PyWeakref_CheckRefExact(e))
            if (PyList_Append(out.get(), e) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    if (PyObject_SetAttr(cond, n->handlers, out.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}
PyMethodDef g_freed_def = {"_handler_freed", cxx_errors::meth<&handler_freed>(), METH_O,
                           "A weakly held condition handler was freed: its entry dropped."};

// The data bag or the instance a non-CodeID external-function mapping
// dispatches to (ai.py's `_external_function_instance`): a PlainAI's
// GetScriptInstance(), a PreprocessingAI's preprocessing instance, else
// None. New reference.
PyObject* plain_script_instance(PyObject* self);

PyObject* external_function_instance(PyObject* self) {
    const Names* n = names();
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    if ((r->ain_isa & kIsaPlain) != 0) return plain_script_instance(self);
    if ((r->ain_isa & kIsaPreprocessing) != 0) return slot(self, n->pre_instance);
    return Py_NewRef(Py_None);
}

PyObject* plain_script_instance(PyObject* self) {
    const Names* n = names();
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr) return nullptr;
    Ref inst(slot(self, n->script_instance));
    if (!inst) return nullptr;
    if (inst.get() != Py_None) return inst.steal();
    if (main_only(self, "GetScriptInstance") < 0) return nullptr;
    Ref bag(new_bag(self));
    if (!bag) return nullptr;
    if (kept_instance_write(self, h, false, bag.get()) < 0) return nullptr;
    return bag.steal();
}

// `(mapping.get("CodeID"), mapping.get("FunctionName") or mapping.get("Name"))`.
PyObject* mapping_key(PyObject* mapping) {
    const Names* n = names();
    Ref code(call_method(mapping, n->get, {n->code_id}));
    if (!code) return nullptr;
    Ref fname(call_method(mapping, n->get, {n->function_name}));
    if (!fname) return nullptr;
    const int t = PyObject_IsTrue(fname.get());
    if (t < 0) return nullptr;
    if (!t) {
        fname = Ref(call_method(mapping, n->get, {n->name_key}));
        if (!fname) return nullptr;
    }
    return PyTuple_Pack(2, code.get(), fname.get());
}

// The node's getattr(self, name, None) for a name that is a member of some
// classes (`_ais`, `_contained_ai`): the member where `self`'s class has it,
// else the plain attribute. New reference.
PyObject* member_or_attr(PyObject* self, PyObject* name) {
    PyObject* v = nullptr;
    const int m = member_get(self, name, &v);
    if (m < 0) return nullptr;
    if (m > 0) return v;
    return getattr_or(self, name, Py_None);
}

// GetAllAIsInTree into `out`.
int all_in_tree(PyObject* self, PyObject* out);

int child_tree(PyObject* ai, PyObject* out) {
    const Names* n = names();
    // A stock node's tree is the record's (THE PATCH RULE: a tree-state
    // read, a patch is not seen); a foreign node type (no stock kind: a
    // test's own class) or a duck object answers through its own
    // GetAllAIsInTree, as the rows cannot follow it.
    const std::int64_t h = node_handle(ai);
    const cb::AiNodeRow* r = h >= 0 ? row_of(h) : nullptr;
    if (r != nullptr && (r->ain_kind & 7) != 0) return all_in_tree(ai, out);
    Ref sub(PyObject_CallMethodNoArgs(ai, n->get_all_ais_in_tree));
    if (!sub) return -1;
    Ref done(_PyList_Extend(reinterpret_cast<PyListObject*>(out), sub.get()));
    return done ? 0 : -1;
}

int all_in_tree(PyObject* self, PyObject* out) {
    const Names* n = names();
    if (PyList_Append(out, self) < 0) return -1;
    // children = getattr(self, "_ais", None)
    Ref children(member_or_attr(self, n->ais));
    if (!children) return -1;
    if (PyList_Check(children.get()) || PyTuple_Check(children.get())) {
        Ref it(PyObject_GetIter(children.get()));
        if (!it) return -1;
        while (PyObject* c = PyIter_Next(it.get())) {
            Ref child(c);
            Ref ai(PyTuple_Check(c) ? PySequence_GetItem(c, 1) : Py_NewRef(c));
            if (!ai) return -1;
            if (ai.get() != Py_None && child_tree(ai.get(), out) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    Ref contained(member_or_attr(self, n->contained_ai));
    if (!contained) return -1;
    if (contained.get() != Py_None && child_tree(contained.get(), out) < 0) return -1;
    return 0;
}

// The conditions' SetActive / SetInactive as the native edge runs them (the
// C body of the record's kind; Ruling OVR-1), an object with no Condition
// record (no TGCondition: no C function) by its attribute.
int cond_activate(PyObject* cond, bool on) {
    if (condition_handle(cond) >= 0) return aitree::condition_set_active(cond, on, -1);
    static PyObject* const set_active = PyUnicode_InternFromString("SetActive");
    static PyObject* const set_inactive = PyUnicode_InternFromString("SetInactive");
    Ref r(PyObject_CallMethodNoArgs(cond, on ? set_active : set_inactive));
    return r ? 0 : -1;
}

// `(a, b[, c])` argument counting for a METH_FASTCALL method.
bool arity(const char* method, Py_ssize_t nargs, Py_ssize_t lo, Py_ssize_t hi) {
    if (nargs >= lo && nargs <= hi) return true;
    if (lo == hi)
        PyErr_Format(PyExc_TypeError, "%s() takes exactly %zd argument%s (%zd given)", method, lo,
                     lo == 1 ? "" : "s", nargs);
    else
        PyErr_Format(PyExc_TypeError, "%s() takes from %zd to %zd arguments (%zd given)", method,
                     lo, hi, nargs);
    return false;
}

// A node's child list edit (an EDIT: the version kept): `entries` the new
// content as a tuple.
int ais_edit(PyObject* self, std::int64_t h, PyObject* entries) {
    const cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    return ais_set(self, h, entries, (r->ain_isa & kIsaPriorityList) != 0, false);
}

// `tuple(self._ais) + (ai,)` as an edit.
int ais_append(PyObject* self, std::int64_t h, PyObject* ai) {
    const cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return -1;
    }
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return -1;
    Ref one(PyTuple_Pack(1, ai));
    if (!one) return -1;
    Ref grown(PySequence_Concat(cur.get(), one.get()));
    if (!grown) return -1;
    return ais_edit(self, h, grown.get());
}

PyObject* int_of(std::int64_t v) { return PyLong_FromLongLong(v); }

}  // namespace

// ── The methods ─────────────────────────────────────────────────────────────
namespace methods {

// TGCondition ──────────────────────────────────────────────────────────────
PyObject* cond_get_obj_id(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->obj_id);
}

PyObject* cond_get_status(PyObject* self, PyObject*) {
    const cb::ConditionRow* r = checked_condition(self);
    return r != nullptr ? int_of(r->cond_status) : nullptr;
}

PyObject* cond_is_active(PyObject* self, PyObject*) {
    const cb::ConditionRow* r = checked_condition(self);
    return r != nullptr ? PyLong_FromLong(r->cond_active != 0 ? 1 : 0) : nullptr;
}

PyObject* cond_set_status(PyObject* self, PyObject* status) {
    const Names* n = names();
    std::int64_t h = -1;
    if (checked_condition(self, &h) == nullptr) return nullptr;
    if (main_only(self, "SetStatus") < 0) return nullptr;
    // new_status = int(status)
    Ref ns(PyNumber_Long(status));
    if (!ns) return nullptr;
    std::int64_t v = 0;
    if (to_int64(n->status, ns.get(), &v) < 0) return nullptr;
    cb::ConditionRow* r = cb::mirror().condition_mut(h);
    const bool changed = v != r->cond_status;
    r->cond_status = v;
    bump();
    if (!changed) Py_RETURN_NONE;
    // if self._active: for h in self._live_handlers(): h.ConditionChanged(self)
    if (cb::mirror().condition(h)->cond_active != 0) {
        Ref live(live_handlers(self));
        if (!live) return nullptr;
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(live.get()); ++i) {
            Ref rr(PyObject_CallMethodOneArg(PyList_GET_ITEM(live.get(), i), n->condition_changed,
                                             self));
            if (!rr) return nullptr;
        }
    }
    // The ET_AI_CONDITION_CHANGED post, unconditionally on a change (not
    // swallowed: the event's construction errors propagate).
    Ref app(import("App"));
    if (!app) return nullptr;
    Ref create(PyObject_GetAttr(app.get(), n->tgint_create));
    if (!create) return nullptr;
    Ref evt(PyObject_CallNoArgs(create.get()));
    if (!evt) return nullptr;
    Ref et(PyObject_GetAttr(app.get(), n->et_condition_changed));
    if (!et) return nullptr;
    // The event's setters as native code calls them (method_table.h THE
    // RULE; OVR-1 fix round 1 F4, as fire_ai_done's post since slice 3e):
    // the C function where an App class declares one, else by attribute
    // (TGIntEvent's setters are engine Python today, so the attribute).
    auto set = [&](const char* name, PyObject* pyname, PyObject* v) -> Ref {
        PyObject* a[1] = {v};
        return Ref(method_table::call_native(evt.get(), name, pyname, a, 1));
    };
    Ref r1(set("SetEventType", n->set_event_type, et.get()));
    if (!r1) return nullptr;
    Ref r2(set("SetInt", n->set_int, ns.get()));
    if (!r2) return nullptr;
    Ref r3(set("SetSource", n->set_source, self));
    if (!r3) return nullptr;
    Ref r4(set("SetDestination", n->set_destination, self));
    if (!r4) return nullptr;
    Ref mgr(PyObject_GetAttr(app.get(), n->event_manager));
    if (!mgr) return nullptr;
    Ref r5(event_bus::post(mgr.get(), evt.get()));
    if (!r5) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cond_add_handler(PyObject* self, PyObject* handler) {
    if (main_only(self, "AddHandler") < 0) return nullptr;  // first
    const Names* n = names();
    if (checked_condition(self) == nullptr) return nullptr;
    Ref live(live_handlers(self));
    if (!live) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(live.get()); ++i)
        if (PyList_GET_ITEM(live.get(), i) == handler) Py_RETURN_NONE;
    Ref entry;
    {
        Ref me(PyWeakref_NewRef(self, nullptr));
        if (!me) return nullptr;
        Ref callback(PyCFunction_New(&g_freed_def, me.get()));
        if (!callback) return nullptr;
        entry = Ref(PyWeakref_NewRef(handler, callback.get()));
        if (!entry) {
            if (!PyErr_ExceptionMatches(PyExc_TypeError)) return nullptr;
            PyErr_Clear();
            entry = Ref(Py_NewRef(handler));  // not weakly referenceable: strong
        }
    }
    Ref hs(PyObject_GetAttr(self, n->handlers));
    if (!hs) return nullptr;
    Ref r(PyObject_CallMethodOneArg(hs.get(), n->append, entry.get()));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cond_remove_handler(PyObject* self, PyObject* handler) {
    if (main_only(self, "RemoveHandler") < 0) return nullptr;  // first
    const Names* n = names();
    Ref hs(PyObject_GetAttr(self, n->handlers));
    if (!hs) return nullptr;
    Ref it(PyObject_GetIter(hs.get()));
    if (!it) return nullptr;
    Py_ssize_t i = 0;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref entry(e);
        PyObject* h = deref(e);
        if (h == nullptr) return nullptr;
        if (h == handler) {
            Ref again(PyObject_GetAttr(self, n->handlers));
            if (!again || PySequence_DelItem(again.get(), i) < 0) return nullptr;
            Py_RETURN_NONE;
        }
        ++i;
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cond_set_active(PyObject* self, PyObject* const*, Py_ssize_t) {
    if (aitree::condition_set_active(self, true, 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cond_set_inactive(PyObject* self, PyObject* const*, Py_ssize_t) {
    if (aitree::condition_set_active(self, false, 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* handler_condition_changed(PyObject*, PyObject*) { Py_RETURN_NONE; }

// ConditionScript ──────────────────────────────────────────────────────────
PyObject* cs_register_external_functions(PyObject* self, PyObject* p_ai) {
    const Names* n = names();
    Ref inst(slot(self, n->instance));
    if (!inst) return nullptr;
    if (inst.get() == Py_None) Py_RETURN_NONE;
    Ref reg(getattr_or(inst.get(), n->register_external_functions, Py_None));
    if (!reg) return nullptr;
    if (!PyCallable_Check(reg.get())) Py_RETURN_NONE;
    Ref r(PyObject_CallOneArg(reg.get(), p_ai));
    if (!r && swallow_exception("condition RegisterExternalFunctions") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cs_get_module_name(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->module_name);
}
PyObject* cs_get_class_name(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->class_name);
}
PyObject* cs_get_arguments(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->args_);
}
PyObject* cs_get_condition_script(PyObject* self, PyObject*) {
    if (checked_condition(self) == nullptr) return nullptr;
    return slot(self, names()->instance);
}

PyObject* cs_set_active(PyObject* self, PyObject* const*, Py_ssize_t) {
    if (aitree::condition_set_active(self, true, 1) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cs_set_inactive(PyObject* self, PyObject* const*, Py_ssize_t) {
    if (aitree::condition_set_active(self, false, 1) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ArtificialIntelligence ───────────────────────────────────────────────────
PyObject* ai_get_id(PyObject* self, PyObject*) { return PyObject_GetAttr(self, names()->id); }

PyObject* ai_get_name(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    return PyUnicode_FromStringAndSize(r->ain_name.data(),
                                       static_cast<Py_ssize_t>(r->ain_name.size()));
}

PyObject* ai_get_ship(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    return ref_read(self, r->ain_ship, names()->ship_keep);
}

PyObject* ai_get_all_ais_in_tree(PyObject* self, PyObject*) {
    if (checked_node(self) == nullptr) return nullptr;
    Ref out(PyList_New(0));
    if (!out || all_in_tree(self, out.get()) < 0) return nullptr;
    return out.steal();
}

PyObject* ai_get_focus_ais(PyObject* self, PyObject*) {
    const Names* n = names();
    Ref all(ai_get_all_ais_in_tree(self, nullptr));
    if (!all) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(all.get()); ++i) {
        PyObject* ai = PyList_GET_ITEM(all.get(), i);
        int t;
        const std::int64_t h = node_handle(ai);
        const cb::AiNodeRow* r = h >= 0 ? row_of(h) : nullptr;
        if (r != nullptr) {
            t = r->ain_has_focus != 0;
        } else {
            Ref f(PyObject_CallMethodNoArgs(ai, n->has_focus_m));
            if (!f) return nullptr;
            t = PyObject_IsTrue(f.get());
            if (t < 0) return nullptr;
        }
        if (t && PyList_Append(out.get(), ai) < 0) return nullptr;
    }
    return out.steal();
}

PyObject* ai_is_active(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    return r != nullptr ? PyLong_FromLong(r->ain_status == kUsActive ? 1 : 0) : nullptr;
}

PyObject* ai_pause(PyObject* self, PyObject*) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "Pause") < 0) return nullptr;
    r->ain_paused = 1;
    bump();
    Py_RETURN_NONE;
}

PyObject* ai_unpause(PyObject* self, PyObject*) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "Unpause") < 0) return nullptr;
    r->ain_paused = 0;
    bump();
    Py_RETURN_NONE;
}

PyObject* ai_reset(PyObject* self, PyObject*) {
    const Names* n = names();
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "Reset") < 0) return nullptr;
    r->ain_status = kUsActive;
    r->ain_next_update_time = 0.0;
    bump();
    // inst = getattr(self, "_script_instance", None) or
    //        getattr(self, "_preprocessing_instance", None)
    Ref inst(getattr_or(self, n->script_instance, Py_None));
    if (!inst) return nullptr;
    const int t = PyObject_IsTrue(inst.get());
    if (t < 0) return nullptr;
    if (!t) {
        inst = Ref(getattr_or(self, n->pre_instance, Py_None));
        if (!inst) return nullptr;
    }
    if (inst.get() == Py_None) Py_RETURN_NONE;
    Ref reset(getattr_or(inst.get(), n->reset, Py_None));
    if (!reset) return nullptr;
    if (!PyCallable_Check(reset.get())) Py_RETURN_NONE;
    Ref rr(PyObject_CallNoArgs(reset.get()));
    if (!rr && swallow_exception("AI script Reset") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ai_set_interruptable(PyObject* self, PyObject* v) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "SetInterruptable") < 0) return nullptr;
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    r = checked_node(self);
    if (r == nullptr) return nullptr;
    r->ain_interruptable = t;
    bump();
    Py_RETURN_NONE;
}

PyObject* ai_is_interruptable(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    return r != nullptr ? PyLong_FromLong(r->ain_interruptable != 0 ? 1 : 0) : nullptr;
}

PyObject* ai_has_focus(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    return r != nullptr ? PyLong_FromLong(r->ain_has_focus != 0 ? 1 : 0) : nullptr;
}

PyObject* ai_is_paused(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    return r != nullptr ? PyLong_FromLong(r->ain_paused != 0 ? 1 : 0) : nullptr;
}

PyObject* ai_call_external_function(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    const Names* n = names();
    if (nargs < 1) {
        PyErr_SetString(PyExc_TypeError,
                        "CallExternalFunction() missing 1 required positional argument: 'name'");
        return nullptr;
    }
    Ref fargs(PyTuple_New(nargs - 1));
    if (!fargs) return nullptr;
    for (Py_ssize_t i = 1; i < nargs; ++i)
        PyTuple_SET_ITEM(fargs.get(), i - 1, Py_NewRef(args[i]));
    // for mapping in self._external_functions.get(name, ()):
    Ref fns(PyObject_GetAttr(self, n->external_functions));
    if (!fns) return nullptr;
    Ref empty(PyTuple_New(0));
    if (!empty) return nullptr;
    Ref entries(call_method(fns.get(), n->get, {args[0], empty.get()}));
    if (!entries) return nullptr;
    Ref it(PyObject_GetIter(entries.get()));
    if (!it) return nullptr;
    while (PyObject* m = PyIter_Next(it.get())) {
        Ref mapping(m);
        // fn_name = mapping.get("FunctionName") or mapping.get("Name")
        Ref fname(call_method(m, n->get, {n->function_name}));
        if (!fname) return nullptr;
        int t = PyObject_IsTrue(fname.get());
        if (t < 0) return nullptr;
        if (!t) {
            fname = Ref(call_method(m, n->get, {n->name_key}));
            if (!fname) return nullptr;
            t = PyObject_IsTrue(fname.get());
            if (t < 0) return nullptr;
        }
        if (!t) continue;
        Ref code(call_method(m, n->get, {n->code_id}));
        if (!code) return nullptr;
        Ref inst;
        if (code.get() != Py_None) {
            Ref cond(ai_ids::script_by_id(code.get()));
            if (!cond) return nullptr;
            inst = Ref(cond.get() != Py_None ? getattr_or(cond.get(), n->instance, Py_None)
                                             : Py_NewRef(Py_None));
        } else {
            inst = Ref(external_function_instance(self));
        }
        if (!inst) return nullptr;
        if (inst.get() == Py_None) continue;
        Ref method(getattr_or(inst.get(), fname.get(), Py_None));
        if (!method) return nullptr;
        if (method.get() == Py_None) continue;
        Ref r(PyObject_Call(method.get(), fargs.get(), nullptr));
        if (!r) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ai_register_external_function(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only(self, "RegisterExternalFunction") < 0) return nullptr;  // first
    const Names* n = names();
    if (!arity("RegisterExternalFunction", nargs, 2, 2)) return nullptr;
    // entries = self._external_functions.setdefault(name, [])
    Ref fns(PyObject_GetAttr(self, n->external_functions));
    if (!fns) return nullptr;
    Ref fresh(PyList_New(0));
    if (!fresh) return nullptr;
    static PyObject* const setdefault = PyUnicode_InternFromString("setdefault");
    Ref entries(call_method(fns.get(), setdefault, {args[0], fresh.get()}));
    if (!entries) return nullptr;
    Ref key(mapping_key(args[1]));
    if (!key) return nullptr;
    Ref it(PyObject_GetIter(entries.get()));
    if (!it) return nullptr;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref existing(e);
        Ref k(mapping_key(e));
        if (!k) return nullptr;
        const int eq = PyObject_RichCompareBool(k.get(), key.get(), Py_EQ);
        if (eq < 0) return nullptr;
        if (eq) Py_RETURN_NONE;
    }
    if (PyErr_Occurred()) return nullptr;
    Ref r(PyObject_CallMethodOneArg(entries.get(), n->append, args[1]));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ai_unregister_external_function(PyObject* self, PyObject* const* args,
                                          Py_ssize_t nargs) {
    if (main_only(self, "UnregisterExternalFunction") < 0) return nullptr;  // first
    const Names* n = names();
    if (!arity("UnregisterExternalFunction", nargs, 1, 2)) return nullptr;
    Ref fns(PyObject_GetAttr(self, n->external_functions));
    if (!fns) return nullptr;
    static PyObject* const pop = PyUnicode_InternFromString("pop");
    PyObject* mapping = nargs == 2 ? args[1] : Py_None;
    if (mapping == Py_None) {
        Ref r(call_method(fns.get(), pop, {args[0], Py_None}));
        if (!r) return nullptr;
        Py_RETURN_NONE;
    }
    Ref key(mapping_key(mapping));
    if (!key) return nullptr;
    Ref empty(PyTuple_New(0));
    if (!empty) return nullptr;
    Ref cur(call_method(fns.get(), n->get, {args[0], empty.get()}));
    if (!cur) return nullptr;
    Ref kept(PyList_New(0));
    if (!kept) return nullptr;
    Ref it(PyObject_GetIter(cur.get()));
    if (!it) return nullptr;
    while (PyObject* e = PyIter_Next(it.get())) {
        Ref entry(e);
        Ref k(mapping_key(e));
        if (!k) return nullptr;
        const int ne = PyObject_RichCompareBool(k.get(), key.get(), Py_NE);
        if (ne < 0) return nullptr;
        if (ne && PyList_Append(kept.get(), e) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    if (PyList_GET_SIZE(kept.get()) != 0) {
        if (PyObject_SetItem(fns.get(), args[0], kept.get()) < 0) return nullptr;
    } else {
        Ref r(call_method(fns.get(), pop, {args[0], Py_None}));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* ai_get_external_functions(PyObject* self, PyObject*) {
    const Names* n = names();
    Ref fns(PyObject_GetAttr(self, n->external_functions));
    if (!fns) return nullptr;
    Ref out(PyDict_New());
    if (!out) return nullptr;
    static PyObject* const items = PyUnicode_InternFromString("items");
    Ref its(PyObject_CallMethodNoArgs(fns.get(), items));
    if (!its) return nullptr;
    Ref it(PyObject_GetIter(its.get()));
    if (!it) return nullptr;
    while (PyObject* kv = PyIter_Next(it.get())) {
        Ref pair(kv);
        Ref k(PySequence_GetItem(kv, 0)), v(PySequence_GetItem(kv, 1));
        if (!k || !v) return nullptr;
        Ref l(PySequence_List(v.get()));
        if (!l || PyDict_SetItem(out.get(), k.get(), l.get()) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    return out.steal();
}

namespace {
PyObject* conditions_edge(PyObject* self, bool on);  // ConditionalAI's hooks, below
}  // namespace

PyObject* ai_set_inactive(PyObject* self, PyObject*) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    if (r->ain_is_active_in_tree == 0) Py_RETURN_NONE;
    if (main_only(self, "SetInactive") < 0) return nullptr;
    r->ain_is_active_in_tree = 0;
    bump();
    // self._on_deactivated(): the C hook of the node's kind (Ruling OVR-1: a
    // subclass's own, a patch or an instance attribute is never called)
    if ((r->ain_isa & kIsaConditional) == 0) Py_RETURN_NONE;
    return conditions_edge(self, false);
}

PyObject* ai_on_activated(PyObject*, PyObject*) { Py_RETURN_NONE; }
PyObject* ai_on_deactivated(PyObject*, PyObject*) { Py_RETURN_NONE; }

PyObject* ai_force_update(PyObject* self, PyObject*) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "ForceUpdate") < 0) return nullptr;
    r->ain_next_update_time = 0.0;
    bump();
    Py_RETURN_NONE;
}

PyObject* ai_no_op(PyObject*, PyObject* const*, Py_ssize_t) { Py_RETURN_NONE; }

// PlainAI ──────────────────────────────────────────────────────────────────
PyObject* plain_set_script_module(PyObject* self, PyObject* module_name) {
    const Names* n = names();
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr) return nullptr;
    if (main_only(self, "SetScriptModule") < 0) return nullptr;
    if (PyObject_SetAttr(self, n->script_module, module_name) < 0) return nullptr;
    // try: mod = __import__("AI.PlainAI." + module_name, None, None,
    //      [module_name]); cls = getattr(mod, module_name, None); if cls is
    //      not None: <the instance> cls(self); return
    // except (ImportError, AttributeError): pass
    Ref prefix(PyUnicode_FromString("AI.PlainAI."));
    if (!prefix) return nullptr;
    auto body = [&]() -> int {
        Ref qualified(PyNumber_Add(prefix.get(), module_name));
        if (!qualified) return -1;
        PyObject* builtins = PyEval_GetBuiltins();  // borrowed
        PyObject* imp = builtins != nullptr ? PyDict_GetItemWithError(builtins, n->import_) : nullptr;
        if (imp == nullptr) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ImportError, "__import__ not found");
            return -1;
        }
        Ref fromlist(PyList_New(1));
        if (!fromlist) return -1;
        PyList_SET_ITEM(fromlist.get(), 0, Py_NewRef(module_name));
        Ref mod(PyObject_CallFunctionObjArgs(imp, qualified.get(), Py_None, Py_None,
                                             fromlist.get(), nullptr));
        if (!mod) return -1;
        Ref cls(getattr_or(mod.get(), module_name, Py_None));
        if (!cls) return -1;
        if (cls.get() == Py_None) return 0;
        Ref inst(PyObject_CallOneArg(cls.get(), self));
        if (!inst) return -1;
        if (kept_instance_write(self, h, false, inst.get()) < 0) return -1;
        return 1;
    };
    const int done = body();
    if (done == 1) Py_RETURN_NONE;
    if (done < 0) {
        if (!PyErr_ExceptionMatches(PyExc_ImportError) &&
            !PyErr_ExceptionMatches(PyExc_AttributeError))
            return nullptr;
        PyErr_Clear();
    }
    // Fallback: the data bag.
    Ref bag(new_bag(self));
    if (!bag) return nullptr;
    if (kept_instance_write(self, h, false, bag.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* plain_get_script_module(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->script_module);
}

PyObject* plain_get_script_instance(PyObject* self, PyObject*) {
    return plain_script_instance(self);
}

PyObject* plain_set_script_instance(PyObject* self, PyObject* inst) {
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr) return nullptr;
    if (main_only(self, "SetScriptInstance") < 0) return nullptr;
    if (kept_instance_write(self, h, false, inst) < 0) return nullptr;
    Py_RETURN_NONE;
}

// PriorityListAI ───────────────────────────────────────────────────────────
PyObject* pl_add_ai(PyObject* self, PyObject* const* fargs, Py_ssize_t fnargs,
                    PyObject* kwnames) {
    const Names* n = names();
    // AddAI(ai, priority=0), either by keyword too (the Python signature).
    PyObject* args[2] = {nullptr, nullptr};
    const Py_ssize_t npos = PyVectorcall_NARGS(fnargs);
    if (npos > 2) {
        arity("AddAI", npos, 1, 2);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < npos; ++i) args[i] = fargs[i];
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, k);
        const int slot = PyUnicode_CompareWithASCIIString(key, "ai") == 0         ? 0
                         : PyUnicode_CompareWithASCIIString(key, "priority") == 0 ? 1
                                                                                  : -1;
        if (slot < 0 || args[slot] != nullptr) {
            PyErr_Format(PyExc_TypeError, "AddAI() got %s keyword argument '%U'",
                         slot < 0 ? "an unexpected" : "multiple values for", key);
            return nullptr;
        }
        args[slot] = fargs[npos + k];
    }
    if (args[0] == nullptr) {
        PyErr_SetString(PyExc_TypeError, "AddAI() missing 1 required positional argument: 'ai'");
        return nullptr;
    }
    const Py_ssize_t nargs = args[1] != nullptr ? 2 : 1;
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "AddAI") < 0) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    // (int(priority), ai)
    Ref p;
    if (nargs == 2) {
        p = Ref(PyNumber_Long(args[1]));
        if (!p) return nullptr;
    } else {
        p = Ref(PyLong_FromLong(0));
        if (!p) return nullptr;
    }
    int overflow = 0;
    const long long pv = PyLong_AsLongLongAndOverflow(p.get(), &overflow);
    if (pv == -1 && PyErr_Occurred()) return nullptr;
    if (overflow != 0) {
        cannot_hold(n->ais, p.get(), "does not fit the int64 row");
        return nullptr;
    }
    struct E {
        long long prio;
        PyObject* item;
    };
    std::vector<E> entries;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(cur.get()); ++i) {
        PyObject* e = PyTuple_GET_ITEM(cur.get(), i);
        entries.push_back({PyLong_AsLongLong(PyTuple_GET_ITEM(e, 0)), e});
    }
    Ref pair(PyTuple_Pack(2, p.get(), args[0]));
    if (!pair) return nullptr;
    entries.push_back({pv, pair.get()});
    // `entries.sort(key=itemgetter(0))`: stable, by priority.
    std::stable_sort(entries.begin(), entries.end(),
                     [](const E& a, const E& b) { return a.prio < b.prio; });
    Ref t(PyTuple_New(static_cast<Py_ssize_t>(entries.size())));
    if (!t) return nullptr;
    for (std::size_t i = 0; i < entries.size(); ++i)
        PyTuple_SET_ITEM(t.get(), static_cast<Py_ssize_t>(i), Py_NewRef(entries[i].item));
    if (ais_set(self, h, t.get(), true, false) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* pl_remove_ai(PyObject* self, PyObject* ai) {
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "RemoveAI") < 0) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    Ref kept(PyList_New(0));
    if (!kept) return nullptr;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(cur.get()); ++i) {
        PyObject* e = PyTuple_GET_ITEM(cur.get(), i);
        if (PyTuple_GET_ITEM(e, 1) != ai && PyList_Append(kept.get(), e) < 0) return nullptr;
    }
    Ref t(PyList_AsTuple(kept.get()));
    if (!t || ais_set(self, h, t.get(), true, true) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* pl_remove_ai_by_priority(PyObject* self, PyObject* priority) {
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "RemoveAIByPriority") < 0) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    Ref kept(PyList_New(0));
    if (!kept) return nullptr;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(cur.get()); ++i) {
        PyObject* e = PyTuple_GET_ITEM(cur.get(), i);
        // `p != int(priority)`, int() per entry as the comprehension made it
        Ref p(PyNumber_Long(priority));
        if (!p) return nullptr;
        const int ne = PyObject_RichCompareBool(PyTuple_GET_ITEM(e, 0), p.get(), Py_NE);
        if (ne < 0) return nullptr;
        if (ne && PyList_Append(kept.get(), e) < 0) return nullptr;
    }
    Ref t(PyList_AsTuple(kept.get()));
    if (!t || ais_set(self, h, t.get(), true, true) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* pl_get_ais(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    Ref out(PyList_New(0));
    if (!out) return nullptr;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(cur.get()); ++i)
        if (PyList_Append(out.get(), PyTuple_GET_ITEM(PyTuple_GET_ITEM(cur.get(), i), 1)) < 0)
            return nullptr;
    return out.steal();
}

// SequenceAI ───────────────────────────────────────────────────────────────
PyObject* seq_add_ai(PyObject* self, PyObject* ai) {
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr || main_only(self, "AddAI") < 0) return nullptr;
    if (ais_append(self, h, ai) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* seq_remove_ai(PyObject* self, PyObject* ai) {
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "RemoveAI") < 0) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    Ref entries(PySequence_List(cur.get()));
    if (!entries) return nullptr;
    const int in = PySequence_Contains(entries.get(), ai);
    if (in < 0) return nullptr;
    if (!in) Py_RETURN_NONE;
    const Py_ssize_t i = PySequence_Index(entries.get(), ai);  // list.remove: equality
    if (i < 0 || PySequence_DelItem(entries.get(), i) < 0) return nullptr;
    Ref t(PyList_AsTuple(entries.get()));
    if (!t || ais_edit(self, h, t.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* seq_remove_ai_by_index(PyObject* self, PyObject* index) {
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "RemoveAIByIndex") < 0) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    Ref entries(PySequence_List(cur.get()));
    if (!entries) return nullptr;
    Ref i(PyNumber_Long(index));
    if (!i) return nullptr;
    int overflow = 0;
    const long long k = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
    if (k == -1 && PyErr_Occurred()) return nullptr;
    if (overflow != 0 || k < 0 || k >= PyList_GET_SIZE(entries.get())) Py_RETURN_NONE;
    if (PySequence_DelItem(entries.get(), static_cast<Py_ssize_t>(k)) < 0) return nullptr;
    Ref t(PyList_AsTuple(entries.get()));
    if (!t || ais_edit(self, h, t.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* seq_get_ai(PyObject* self, PyObject* index) {
    if (checked_node(self) == nullptr) return nullptr;
    Ref i(PyNumber_Long(index));
    if (!i) return nullptr;
    // The row only AFTER int(index), which may run Python that moves it
    // (OD-R7; checkpoint A sweep A9a item 2).
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    Ref cur(ais_tuple_of(self, r));
    if (!cur) return nullptr;
    int overflow = 0;
    const long long k = PyLong_AsLongLongAndOverflow(i.get(), &overflow);
    if (k == -1 && PyErr_Occurred()) return nullptr;
    if (overflow != 0 || k < 0 || k >= PyTuple_GET_SIZE(cur.get())) Py_RETURN_NONE;
    return Py_NewRef(PyTuple_GET_ITEM(cur.get(), static_cast<Py_ssize_t>(k)));
}

PyObject* seq_set_loop_count(PyObject* self, PyObject* count) {
    const Names* n = names();
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, "SetLoopCount") < 0) return nullptr;
    Ref c(PyNumber_Long(count));
    if (!c) return nullptr;
    std::int64_t v = 0;
    if (to_int64(n->loops_remaining, c.get(), &v) < 0) return nullptr;
    r = checked_node(self);
    if (r == nullptr) return nullptr;
    r->ain_loop_count = v;
    r->ain_loops_remaining = v;
    bump();
    Py_RETURN_NONE;
}

PyObject* seq_get_loop_count(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    return r != nullptr ? int_of(r->ain_loop_count) : nullptr;
}

namespace {
PyObject* set_flag(PyObject* self, PyObject* v, std::int64_t cb::AiNodeRow::*f,
                   const char* method) {
    cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr || main_only(self, method) < 0) return nullptr;
    const int t = PyObject_IsTrue(v);
    if (t < 0) return nullptr;
    r = checked_node(self);
    if (r == nullptr) return nullptr;
    r->*f = t;
    bump();
    Py_RETURN_NONE;
}
}  // namespace

PyObject* seq_set_reset_if_interrupted(PyObject* self, PyObject* v) {
    return set_flag(self, v, &cb::AiNodeRow::ain_reset_if_interrupted, "SetResetIfInterrupted");
}
PyObject* seq_set_double_check_all_done(PyObject* self, PyObject* v) {
    return set_flag(self, v, &cb::AiNodeRow::ain_double_check_all_done, "SetDoubleCheckAllDone");
}
PyObject* seq_set_skip_dormant(PyObject* self, PyObject* v) {
    return set_flag(self, v, &cb::AiNodeRow::ain_skip_dormant, "SetSkipDormant");
}

// RandomAI ─────────────────────────────────────────────────────────────────
PyObject* rnd_add_ai(PyObject* self, PyObject* ai) {
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr || main_only(self, "AddAI") < 0) return nullptr;
    if (ais_append(self, h, ai) < 0) return nullptr;
    cb::AiNodeRow* r = row_of(h);
    if (r == nullptr) {
        PyErr_SetString(PyExc_ValueError, "an AI node's record is gone");
        return nullptr;
    }
    const std::int64_t t = handle_for(ai, cb::Kind::AiNode);
    r->ain_untried.push_back(t == -1 ? cb::kRefUnrepresentable : t);
    bump();
    Py_RETURN_NONE;
}

PyObject* rnd_get_ais(PyObject* self, PyObject*) {
    Ref t(ais_tuple(self));
    if (!t) return nullptr;
    return PySequence_List(t.get());
}

// PreprocessingAI / ConditionalAI ──────────────────────────────────────────
PyObject* node_set_contained_ai(PyObject* self, PyObject* ai) {
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr || main_only(self, "SetContainedAI") < 0)
        return nullptr;
    if (ref_write(self, h, cb::Field::ain_contained, cb::Kind::AiNode,
                  names()->contained_ai_keep, ai) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* node_get_contained_ai(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    return ref_read(self, r->ain_contained, names()->contained_ai_keep);
}

PyObject* pre_set_preprocessing_method(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    const Names* n = names();
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr) return nullptr;
    if (main_only(self, "SetPreprocessingMethod") < 0) return nullptr;
    // A trailing "()" (BC's AI editor export typos) dropped at bind time.
    auto normalise = [](PyObject* name) -> PyObject* {
        if (PyUnicode_Check(name)) {
            const Py_ssize_t len = PyUnicode_GET_LENGTH(name);
            if (len >= 2 && PyUnicode_READ_CHAR(name, len - 1) == ')' &&
                PyUnicode_READ_CHAR(name, len - 2) == '(')
                return PyUnicode_Substring(name, 0, len - 2);
        }
        return Py_NewRef(name);
    };
    if (nargs == 1) {
        Ref method(normalise(args[0]));
        if (!method || kept_method_write(self, h, method.get()) < 0) return nullptr;
        Ref bag(new_bag(self));
        if (!bag || kept_instance_write(self, h, true, bag.get()) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (nargs < 2) Py_RETURN_NONE;
    // instance = optimized_version_of(args[0])  (engine/appc/ai_optimized.py)
    Ref opt_mod(import("engine.appc.ai_optimized"));
    if (!opt_mod) return nullptr;
    Ref ovo(PyObject_GetAttr(opt_mod.get(), n->optimized_version_of));
    if (!ovo) return nullptr;
    Ref instance(PyObject_CallOneArg(ovo.get(), args[0]));
    if (!instance) return nullptr;
    Ref method(normalise(args[1]));
    if (!method) return nullptr;
    if (kept_instance_write(self, h, true, instance.get()) < 0) return nullptr;
    if (kept_method_write(self, h, method.get()) < 0) return nullptr;
    // try: instance.pCodeAI = self  except (AttributeError, TypeError): pass
    if (PyObject_SetAttr(instance.get(), n->pcodeai, self) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError) &&
            !PyErr_ExceptionMatches(PyExc_TypeError))
            return nullptr;
        PyErr_Clear();
    }
    // code_ai_set = getattr(instance, "CodeAISet", None); if callable: call
    // (NOT swallowed: the whole payoff of the CodeAISet wiring).
    Ref cas(getattr_or(instance.get(), n->code_ai_set, Py_None));
    if (!cas) return nullptr;
    if (PyCallable_Check(cas.get())) {
        Ref r(PyObject_CallNoArgs(cas.get()));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* pre_get_preprocessing_instance(PyObject* self, PyObject*) {
    const Names* n = names();
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr) return nullptr;
    Ref inst(slot(self, n->pre_instance));
    if (!inst) return nullptr;
    if (inst.get() != Py_None) return inst.steal();
    if (main_only(self, "GetPreprocessingInstance") < 0) return nullptr;
    Ref bag(new_bag(self));
    if (!bag || kept_instance_write(self, h, true, bag.get()) < 0) return nullptr;
    return bag.steal();
}

PyObject* cnd_set_evaluation_function(PyObject* self, PyObject* fn) {
    std::int64_t h = -1;
    if (checked_node(self, &h) == nullptr || main_only(self, "SetEvaluationFunction") < 0)
        return nullptr;
    if (kept_callable_write(self, h, fn) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cnd_get_evaluation_function(PyObject* self, PyObject*) {
    if (checked_node(self) == nullptr) return nullptr;
    return slot(self, names()->eval_fn);
}

PyObject* cnd_add_condition(PyObject* self, PyObject* cond) {
    const Names* n = names();
    std::int64_t h = -1;
    const cb::AiNodeRow* r = checked_node(self, &h);
    if (r == nullptr || main_only(self, "AddCondition") < 0) return nullptr;
    // self._conditions = tuple(self._conditions) + (cond,)
    {
        Ref cur(conditions_tuple(self, r));
        if (!cur) return nullptr;
        Ref one(PyTuple_Pack(1, cond));
        if (!one) return nullptr;
        Ref grown(PySequence_Concat(cur.get(), one.get()));
        if (!grown || conditions_write(self, h, grown.get()) < 0) return nullptr;
    }
    // cond.AddHandler(self)
    if (condition_handle(cond) >= 0) {
        Ref rr(cond_add_handler(cond, self));
        if (!rr) return nullptr;
    } else {
        Ref rr(PyObject_CallMethodOneArg(cond, n->add_handler, self));
        if (!rr) return nullptr;
    }
    // register = getattr(cond, "RegisterExternalFunctions", None);
    // if callable(register): register(self)
    // A ConditionScript's is its C function (checkpoint A sweep A8c-4,
    // method_table.h THE RULE); only a condition no App class declares it
    // on (a TGCondition, a double) is asked by attribute.
    if (method_table::resolve_fixed(cond, "RegisterExternalFunctions") != nullptr) {
        PyObject* a[1] = {self};
        Ref rr(method_table::call_native(cond, "RegisterExternalFunctions",
                                         n->register_external_functions, a, 1));
        if (!rr) return nullptr;
    } else {
        Ref reg(getattr_or(cond, n->register_external_functions, Py_None));
        if (!reg) return nullptr;
        if (PyCallable_Check(reg.get())) {
            Ref rr(PyObject_CallOneArg(reg.get(), self));
            if (!rr) return nullptr;
        }
    }
    // if self._is_active_in_tree: cond.SetActive()
    r = row_of(h);
    if (r != nullptr && r->ain_is_active_in_tree != 0 && cond_activate(cond, true) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cnd_get_conditions(PyObject* self, PyObject*) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    Ref t(conditions_tuple(self, r));
    if (!t) return nullptr;
    return PySequence_List(t.get());
}

namespace {
PyObject* conditions_edge(PyObject* self, bool on) {
    const cb::AiNodeRow* r = checked_node(self);
    if (r == nullptr) return nullptr;
    Ref t(conditions_tuple(self, r));
    if (!t) return nullptr;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(t.get()); ++i)
        if (aitree::condition_set_active(PyTuple_GET_ITEM(t.get(), i), on, -1) < 0)
            return nullptr;
    Py_RETURN_NONE;
}
}  // namespace

PyObject* cnd_on_activated(PyObject* self, PyObject*) { return conditions_edge(self, true); }
PyObject* cnd_on_deactivated(PyObject* self, PyObject*) { return conditions_edge(self, false); }

// ConditionEventCreator ────────────────────────────────────────────────────
PyObject* cec_add_condition(PyObject* self, PyObject* cond) {
    // First (review I2): the append, the handler and the activation after.
    if (main_only(self, "AddCondition") < 0) return nullptr;
    const Names* n = names();
    Ref conds(PyObject_GetAttr(self, n->conditions));
    if (!conds) return nullptr;
    Ref r(PyObject_CallMethodOneArg(conds.get(), n->append, cond));
    if (!r) return nullptr;
    if (condition_handle(cond) >= 0) {
        Ref rr(cond_add_handler(cond, self));
        if (!rr) return nullptr;
    } else {
        Ref rr(PyObject_CallMethodOneArg(cond, n->add_handler, self));
        if (!rr) return nullptr;
    }
    if (cond_activate(cond, true) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cec_remove_condition(PyObject* self, PyObject* cond) {
    if (main_only(self, "RemoveCondition") < 0) return nullptr;  // first
    const Names* n = names();
    Ref conds(PyObject_GetAttr(self, n->conditions));
    if (!conds) return nullptr;
    static PyObject* const remove = PyUnicode_InternFromString("remove");
    Ref r(PyObject_CallMethodOneArg(conds.get(), remove, cond));
    if (!r) {
        if (!PyErr_ExceptionMatches(PyExc_ValueError)) return nullptr;
        PyErr_Clear();
    }
    Ref rr;
    if (condition_handle(cond) >= 0)
        rr = Ref(cond_remove_handler(cond, self));
    else
        rr = Ref(PyObject_CallMethodOneArg(cond, n->remove_handler, self));
    if (!rr && swallow_exception("RemoveCondition detach") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cec_get_conditions(PyObject* self, PyObject*) {
    Ref conds(PyObject_GetAttr(self, names()->conditions));
    if (!conds) return nullptr;
    return PySequence_List(conds.get());
}

PyObject* cec_set_event(PyObject* self, PyObject* event) {
    if (main_only(self, "SetEvent") < 0) return nullptr;  // first
    if (PyObject_SetAttr(self, names()->event, event) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cec_get_event(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->event);
}

PyObject* cec_condition_changed(PyObject* self, PyObject*) {
    if (main_only(self, "ConditionChanged") < 0) return nullptr;  // first: the post
    Ref event(PyObject_GetAttr(self, names()->event));
    if (!event) return nullptr;
    if (event.get() == Py_None) Py_RETURN_NONE;
    if (tickq::post_condition_event(event.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// BuilderAI ────────────────────────────────────────────────────────────────
PyObject* bld_get_module_name(PyObject* self, PyObject*) {
    return PyObject_GetAttr(self, names()->module_name);
}

PyObject* bld_add_ai_block(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only(self, "AddAIBlock") < 0) return nullptr;  // first
    if (!arity("AddAIBlock", nargs, 2, 2)) return nullptr;
    Ref blocks(PyObject_GetAttr(self, names()->blocks));
    if (!blocks || PyObject_SetItem(blocks.get(), args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* bld_get_ai_block(PyObject* self, PyObject* name) {
    const Names* n = names();
    Ref blocks(PyObject_GetAttr(self, n->blocks));
    if (!blocks) return nullptr;
    return call_method(blocks.get(), n->get, {name});
}

PyObject* bld_add_dependency(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only(self, "AddDependency") < 0) return nullptr;  // first
    const Names* n = names();
    if (!arity("AddDependency", nargs, 2, 2)) return nullptr;
    Ref deps(PyObject_GetAttr(self, n->dependencies));
    if (!deps) return nullptr;
    Ref pair(PyTuple_Pack(2, args[0], args[1]));
    if (!pair) return nullptr;
    Ref r(PyObject_CallMethodOneArg(deps.get(), n->append, pair.get()));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

PyObject* bld_add_dependency_object(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only(self, "AddDependencyObject") < 0) return nullptr;  // first
    const Names* n = names();
    if (!arity("AddDependencyObject", nargs, 3, 3)) return nullptr;
    Ref deps(PyObject_GetAttr(self, n->dep_objects));
    if (!deps) return nullptr;
    Ref triple(PyTuple_Pack(3, args[0], args[1], args[2]));
    if (!triple) return nullptr;
    Ref r(PyObject_CallMethodOneArg(deps.get(), n->append, triple.get()));
    if (!r) return nullptr;
    Py_RETURN_NONE;
}

PyObject* bld_get_dependencies(PyObject* self, PyObject*) {
    Ref d(PyObject_GetAttr(self, names()->dependencies));
    if (!d) return nullptr;
    return PySequence_List(d.get());
}

PyObject* bld_get_dependency_objects(PyObject* self, PyObject*) {
    Ref d(PyObject_GetAttr(self, names()->dep_objects));
    if (!d) return nullptr;
    return PySequence_List(d.get());
}

}  // namespace methods

namespace {

// ── The __init__s ───────────────────────────────────────────────────────────

int init_condition_part(PyObject* self) {
    if (make_condition(self) < 0) return -1;
    // the condition's id (one counter with every TGObject's) and its entry
    // in the object-id map (ai_ids.h), then the handler list.
    if (ai_ids::condition_id_init(self) < 0) return -1;
    Ref hs(PyList_New(0));
    return hs ? set_slot(self, names()->handlers, hs.get()) : -1;
}

PyObject* tgcondition_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    if (!PyArg_ParseTuple(args, ":__init__")) return nullptr;
    if (kwargs != nullptr && PyDict_GET_SIZE(kwargs) != 0) {
        PyErr_SetString(PyExc_TypeError, "__init__() takes no keyword arguments");
        return nullptr;
    }
    if (init_condition_part(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

// `_import_dotted(q)`: __import__(q), then each dotted part by getattr.
PyObject* import_dotted(PyObject* q) {
    const Names* n = names();
    PyObject* builtins = PyEval_GetBuiltins();
    PyObject* imp = builtins != nullptr ? PyDict_GetItemWithError(builtins, n->import_) : nullptr;
    if (imp == nullptr) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ImportError, "__import__ not found");
        return nullptr;
    }
    Ref mod(PyObject_CallOneArg(imp, q));
    if (!mod) return nullptr;
    static PyObject* const dot = PyUnicode_InternFromString(".");
    Ref parts(PyUnicode_Split(q, dot, -1));
    if (!parts) return nullptr;
    for (Py_ssize_t i = 1; i < PyList_GET_SIZE(parts.get()); ++i) {
        Ref next(PyObject_GetAttr(mod.get(), PyList_GET_ITEM(parts.get(), i)));
        if (!next) return nullptr;
        mod = std::move(next);
    }
    return mod.steal();
}

PyObject* conditionscript_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    const Names* n = names();
    static const char* kw[] = {"module_name", "class_name", nullptr};
    // (module_name="", class_name="", *args): the first two by keyword too.
    const Py_ssize_t na = PyTuple_GET_SIZE(args);
    Ref head(PyTuple_GetSlice(args, 0, std::min<Py_ssize_t>(na, 2)));
    Ref rest(PyTuple_GetSlice(args, std::min<Py_ssize_t>(na, 2), na));
    if (!head || !rest) return nullptr;
    Ref empty_str(PyUnicode_FromString(""));
    if (!empty_str) return nullptr;
    PyObject* module_name = empty_str.get();
    PyObject* class_name = empty_str.get();
    if (!PyArg_ParseTupleAndKeywords(head.get(), kwargs, "|OO:__init__", const_cast<char**>(kw),
                                     &module_name, &class_name))
        return nullptr;
    if (init_condition_part(self) < 0) return nullptr;
    // The id entry ConditionScript_GetByID reads.
    if (ai_ids::script_id_bind(self) < 0) return nullptr;
    if (PyObject_SetAttr(self, n->module_name, module_name) < 0 ||
        PyObject_SetAttr(self, n->class_name, class_name) < 0 ||
        PyObject_SetAttr(self, n->args_, rest.get()) < 0 ||
        PyObject_SetAttr(self, n->init_error, Py_None) < 0)
        return nullptr;
    int both = PyObject_IsTrue(module_name);
    if (both < 0) return nullptr;
    if (both) {
        both = PyObject_IsTrue(class_name);
        if (both < 0) return nullptr;
    }
    if (!both) Py_RETURN_NONE;
    const std::int64_t h = condition_handle(self);
    // try: mod = _import_dotted(module_name); cls = getattr(mod, class_name);
    //      self._instance = cls(self, *args)
    // except Exception as e: self._instance = None;
    //      self._init_error = (type(e).__name__, str(e))
    auto body = [&]() -> int {
        Ref mod(import_dotted(module_name));
        if (!mod) return -1;
        Ref cls(PyObject_GetAttr(mod.get(), class_name));
        if (!cls) return -1;
        Ref call_args(PyTuple_New(PyTuple_GET_SIZE(rest.get()) + 1));
        if (!call_args) return -1;
        PyTuple_SET_ITEM(call_args.get(), 0, Py_NewRef(self));
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(rest.get()); ++i)
            PyTuple_SET_ITEM(call_args.get(), i + 1, Py_NewRef(PyTuple_GET_ITEM(rest.get(), i)));
        Ref inst(PyObject_Call(cls.get(), call_args.get(), nullptr));
        if (!inst) return -1;
        return cond_instance_write(self, h, inst.get());
    };
    if (body() == 0) Py_RETURN_NONE;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    Ref et(t), ev(v), etb(tb);
    if (cond_instance_write(self, h, Py_None) < 0) return nullptr;
    Ref tname(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(ev.get())), n->dunder_name));
    if (!tname) return nullptr;
    Ref msg(PyObject_Str(ev.get()));
    if (!msg) return nullptr;
    Ref pair(PyTuple_Pack(2, tname.get(), msg.get()));
    if (!pair || PyObject_SetAttr(self, n->init_error, pair.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ArtificialIntelligence's base part: the record (the ship), the name, not
// paused, the external-function registry, the script error record, then the
// node's AI id (ai_ids.h: the class counter, the AI map's entry). Then the
// stock subclass's slots by isa.
int init_node_part(PyObject* self, PyObject* ship, PyObject* name) {
    const Names* n = names();
    if (make_node(self, ship) < 0) return -1;
    std::int64_t h = node_handle(self);
    {
        Ref s(PyObject_Str(name));
        if (!s) return -1;
        Py_ssize_t len = 0;
        const char* utf8 = PyUnicode_AsUTF8AndSize(s.get(), &len);
        if (utf8 == nullptr) return -1;
        cb::AiNodeRow* r = row_of(h);
        r->ain_name.assign(utf8, static_cast<std::size_t>(len));
        r->ain_paused = 0;
    }
    Ref fns(PyDict_New());
    if (!fns || set_slot(self, n->external_functions, fns.get()) < 0) return -1;
    if (set_slot(self, n->last_script_error, Py_None) < 0) return -1;
    if (ai_ids::node_id_init(self) < 0) return -1;
    const cb::AiNodeRow* r = row_of(h);
    const std::int64_t isa = r != nullptr ? r->ain_isa : 0;
    if ((isa & kIsaPlain) != 0) {
        Ref e(PyUnicode_FromString(""));
        if (!e || set_slot(self, n->script_module, e.get()) < 0) return -1;
    }
    return 0;
}

PyObject* ai_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    static const char* kw[] = {"pShip", "name", nullptr};
    PyObject* ship = Py_None;
    Ref empty(PyUnicode_FromString(""));
    if (!empty) return nullptr;
    PyObject* name = empty.get();
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|OO:__init__", const_cast<char**>(kw), &ship,
                                     &name))
        return nullptr;
    if (init_node_part(self, ship, name) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* builder_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    const Names* n = names();
    static const char* kw[] = {"pShip", "name", "module_name", nullptr};
    PyObject* ship = Py_None;
    Ref empty(PyUnicode_FromString(""));
    if (!empty) return nullptr;
    PyObject* name = empty.get();
    PyObject* module_name = empty.get();
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|OOO:__init__", const_cast<char**>(kw), &ship,
                                     &name, &module_name))
        return nullptr;
    if (init_node_part(self, ship, name) < 0) return nullptr;
    Ref blocks(PyDict_New()), deps(PyList_New(0)), objs(PyList_New(0));
    if (!blocks || !deps || !objs) return nullptr;
    if (set_slot(self, n->module_name, module_name) < 0 ||
        set_slot(self, n->blocks, blocks.get()) < 0 ||
        set_slot(self, n->dependencies, deps.get()) < 0 ||
        set_slot(self, n->dep_objects, objs.get()) < 0 ||
        set_slot(self, n->activation_error, Py_None) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cec_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    if (main_only(self, "__init__") < 0) return nullptr;  // first: nothing made yet
    const Names* n = names();
    if (!PyArg_ParseTuple(args, ":__init__")) return nullptr;
    if (kwargs != nullptr && PyDict_GET_SIZE(kwargs) != 0) {
        PyErr_SetString(PyExc_TypeError, "__init__() takes no keyword arguments");
        return nullptr;
    }
    Ref conds(PyList_New(0));
    if (!conds) return nullptr;
    if (PyObject_SetAttr(self, n->conditions, conds.get()) < 0 ||
        PyObject_SetAttr(self, n->event, Py_None) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// ── Pickling (ai.py's __reduce_ex__ / __setstate__, as before) ──────────────

// `__reduce_ex__`: (ai_rebuild, (type(self), kind), state); the state the
// instance dict without the liveness keeps (`*_keep`, `*_unnamed`), plus
// every member's value (an unset one is left out).
PyObject* node_reduce_ex(PyObject* self, PyObject*) {
    const bool node = node_handle(self) >= 0;
    if (!node && condition_handle(self) < 0) {
        PyErr_Format(PyExc_TypeError, "a %.200s has no record to copy", Py_TYPE(self)->tp_name);
        return nullptr;
    }
    Ref live(dict_of(self));
    if (!live) return nullptr;
    // A PRIVATE snapshot of the instance dict is walked, never the dict
    // itself: storing an entry hashes its key, and a key that is no str can
    // run Python there (its __hash__ / __eq__) that changes or empties the
    // instance dict, freeing the borrowed key / value of the walk. The
    // snapshot holds every entry for the loop and nothing else can change
    // it (checkpoint A sweep A9c).
    Ref d(PyDict_Copy(live.get()));
    if (!d) return nullptr;
    Ref state(PyDict_New());
    if (!state) return nullptr;
    PyObject *k, *v;
    Py_ssize_t pos = 0;
    while (PyDict_Next(d.get(), &pos, &k, &v)) {
        if (PyUnicode_Check(k)) {
            Ref keep_sfx(PyUnicode_FromString("_keep")), side_sfx(PyUnicode_FromString("_unnamed"));
            if (!keep_sfx || !side_sfx) return nullptr;
            const Py_ssize_t a = PyUnicode_Tailmatch(k, keep_sfx.get(), 0, PY_SSIZE_T_MAX, 1);
            const Py_ssize_t b = PyUnicode_Tailmatch(k, side_sfx.get(), 0, PY_SSIZE_T_MAX, 1);
            if (a < 0 || b < 0) return nullptr;
            if (a || b) continue;
        }
        if (PyDict_SetItem(state.get(), k, v) < 0) return nullptr;
    }
    const Names* n = names();
    for (const Member& m : kMembers) {
        PyObject* out = nullptr;
        const int got = member_get(self, n->*m.name, &out);
        if (got < 0) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
            PyErr_Clear();
            continue;
        }
        if (got == 0) continue;
        Ref held(out);
        if (PyDict_SetItem(state.get(), n->*m.name, out) < 0) return nullptr;
    }
    Ref mod(import("_dauntless_host"));
    if (!mod) return nullptr;
    Ref rebuild(PyObject_GetAttrString(mod.get(), "ai_rebuild"));
    if (!rebuild) return nullptr;
    Ref kind(PyUnicode_FromString(node ? "AiNode" : "Condition"));
    if (!kind) return nullptr;
    Ref cargs(PyTuple_Pack(2, reinterpret_cast<PyObject*>(Py_TYPE(self)), kind.get()));
    if (!cargs) return nullptr;
    return PyTuple_Pack(3, rebuild.get(), cargs.get(), state.get());
}

PyObject* node_setstate(PyObject* self, PyObject* state) {
    Ref items(PyMapping_Items(state));
    if (!items) return nullptr;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(items.get()); ++i) {
        PyObject* kv = PyList_GET_ITEM(items.get(), i);
        PyObject* k = PyTuple_GET_ITEM(kv, 0);
        PyObject* v = PyTuple_GET_ITEM(kv, 1);
        int done = 0;
        if (PyUnicode_Check(k)) {
            Ref ik(Py_NewRef(k));
            PyObject* raw = ik.steal();
            PyUnicode_InternInPlace(&raw);
            Ref interned(raw);
            done = member_set(self, interned.get(), v);
            if (done < 0) return nullptr;
        }
        if (!done && PyObject_SetAttr(self, k, v) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyMethodDef g_tgcondition_init = {"__init__", cxx_errors::meth<&tgcondition_init>(),
                                  METH_VARARGS | METH_KEYWORDS,
                                  "The condition's record (status 0, inactive), its object id, "
                                  "an empty handler list."};
PyMethodDef g_cs_init = {"__init__", cxx_errors::meth<&conditionscript_init>(),
                         METH_VARARGS | METH_KEYWORDS,
                         "ConditionScript(module_name='', class_name='', *args): the condition, "
                         "then <module>.<class>(self, *args) as its script instance (None, the "
                         "error kept, when that raises an Exception)."};
PyMethodDef g_ai_init = {"__init__", cxx_errors::meth<&ai_init>(),
                         METH_VARARGS | METH_KEYWORDS,
                         "ArtificialIntelligence(pShip=None, name=''): the node's record at its "
                         "class's defaults, the name, an empty external-function registry, the "
                         "node's AI id."};
PyMethodDef g_builder_init = {"__init__", cxx_errors::meth<&builder_init>(),
                              METH_VARARGS | METH_KEYWORDS,
                              "BuilderAI(pShip=None, name='', module_name=''): the node, then "
                              "its blocks and dependencies (empty)."};
PyMethodDef g_cec_init = {"__init__", cxx_errors::meth<&cec_init>(),
                          METH_VARARGS | METH_KEYWORDS,
                          "No conditions, no event."};
PyMethodDef g_reduce = {"__reduce_ex__", cxx_errors::meth<&node_reduce_ex>(), METH_O,
                        "A copy or pickle: a fresh record, then the state (ai_rebuild)."};
PyMethodDef g_setstate = {"__setstate__", cxx_errors::meth<&node_setstate>(), METH_O,
                          "The state written back: a member through its write, anything "
                          "else as an attribute."};

int put_method(PyObject* cls, PyMethodDef* def) {
    Ref descr(PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), def));
    if (!descr) return -1;
    return PyObject_SetAttrString(cls, def->ml_name, descr.get());
}

// ── Module functions ────────────────────────────────────────────────────────

// ai_objects_install(TGCondition, ConditionScript, ArtificialIntelligence,
// PlainAI, PriorityListAI, SequenceAI, RandomAI, ConditionalAI,
// PreprocessingAI, BuilderAI, _AIScriptInstance, ConditionEventCreator).
PyObject* py_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 12) {
        PyErr_SetString(PyExc_TypeError,
                        "ai_objects_install(TGCondition, ConditionScript, ArtificialIntelligence, "
                        "PlainAI, PriorityListAI, SequenceAI, RandomAI, ConditionalAI, "
                        "PreprocessingAI, BuilderAI, _AIScriptInstance, ConditionEventCreator)");
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i)
        if (!PyType_Check(args[i])) {
            PyErr_SetString(PyExc_TypeError, "ai_objects_install takes the classes");
            return nullptr;
        }
    if (names() == nullptr) return nullptr;
    // args order -> held order (isa bit order for the node classes).
    PyObject* const order[kHeldCount] = {args[0], args[1], args[2], args[3], args[4], args[5],
                                         args[6], args[7], args[8], args[9], args[10]};
    for (int i = 0; i < kHeldCount; ++i) Py_XSETREF(g_held[i], Py_NewRef(order[i]));
    if (put_method(args[0], &g_tgcondition_init) < 0 || put_method(args[1], &g_cs_init) < 0 ||
        put_method(args[2], &g_ai_init) < 0 || put_method(args[9], &g_builder_init) < 0 ||
        put_method(args[11], &g_cec_init) < 0)
        return nullptr;
    for (PyObject* cls : {args[0], args[2]})
        if (put_method(cls, &g_reduce) < 0 || put_method(cls, &g_setstate) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ai_rebuild(cls, kind): an instance whose __init__ never ran, with a fresh
// record at its class's defaults (no id, no ship): the unpickle's first
// step.
PyObject* py_rebuild(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "ai_rebuild(cls, kind)");
        return nullptr;
    }
    static PyObject* const s_new = PyUnicode_InternFromString("__new__");
    Ref obj(PyObject_CallMethodOneArg(args[0], s_new, args[0]));
    if (!obj) return nullptr;
    const int node = PyUnicode_CompareWithASCIIString(args[1], "AiNode") == 0;
    if ((node ? make_node(obj.get(), Py_None) : make_condition(obj.get())) < 0) return nullptr;
    return obj.steal();
}

PyObject* py_field(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "ai_node_field(obj, name)");
        return nullptr;
    }
    Ref name(Py_NewRef(args[1]));
    PyObject* raw = name.steal();
    PyUnicode_InternInPlace(&raw);
    name = Ref(raw);
    PyObject* out = nullptr;
    const int got = member_get(args[0], name.get(), &out);
    if (got < 0) return nullptr;
    if (got == 0) {
        PyErr_Format(PyExc_AttributeError, "a %.200s has no AI member %R",
                     Py_TYPE(args[0])->tp_name, name.get());
        return nullptr;
    }
    return out;
}

PyObject* py_set_field(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "ai_node_set_field(obj, name, value)");
        return nullptr;
    }
    Ref name(Py_NewRef(args[1]));
    PyObject* raw = name.steal();
    PyUnicode_InternInPlace(&raw);
    name = Ref(raw);
    const int done = member_set(args[0], name.get(), args[2]);
    if (done < 0) return nullptr;
    if (done == 0) {
        PyErr_Format(PyExc_AttributeError, "a %.200s has no AI member %R",
                     Py_TYPE(args[0])->tp_name, name.get());
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_fields(PyObject*, PyObject* obj) {
    const Names* n = names();
    if (n == nullptr) return nullptr;
    Ref out(PyDict_New());
    if (!out) return nullptr;
    for (const Member& m : kMembers) {
        PyObject* v = nullptr;
        const int got = member_get(obj, n->*m.name, &v);
        if (got < 0) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
            PyErr_Clear();
            continue;
        }
        if (got == 0) continue;
        Ref held(v);
        if (PyDict_SetItem(out.get(), n->*m.name, v) < 0) return nullptr;
    }
    return out.steal();
}

PyObject* py_fire_ai_done(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "fire_ai_done(ship, ai)");
        return nullptr;
    }
    if (fire_ai_done(args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ai_set_fire_ai_done_observer(fn_or_None): TEST-ONLY (Ruling OVR-5). The
// conftest per-test reset clears it.
PyObject* py_set_ai_done_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "ai_set_fire_ai_done_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_ai_done_observer, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

// ai_set_ensure_select_observer(fn_or_None): TEST-ONLY (Ruling OVR-1 slice
// 3). The conftest per-test reset clears it.
PyObject* py_set_select_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "ai_set_ensure_select_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_select_observer, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

// ai_set_get_ship_observer(fn_or_None): TEST-ONLY (OVR-1 slice 3e). The
// conftest per-test reset clears it.
PyObject* py_set_get_ship_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || (args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "ai_set_get_ship_observer(fn_or_None)");
        return nullptr;
    }
    Py_XSETREF(g_get_ship_observer, args[0] == Py_None ? nullptr : Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

PyObject* py_ensure_select(PyObject*, PyObject* inst) {
    if (ensure_select_target_initialized(inst) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_member_counts(PyObject*, PyObject*) {
    return Py_BuildValue("{s:K}", "last_status_coerced", g_ps_coerced);
}

PyObject* py_random_draw(PyObject*, PyObject* ai) {
    std::int64_t child = -1;
    if (random_draw(ai, &child) < 0) return nullptr;
    return object_of(child);
}

// ai_node_release(node, script, pre): node_release (ai_native_objects.h).
PyObject* py_node_release(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "ai_node_release(node, script, pre)");
        return nullptr;
    }
    // The node and the thread FIRST: the flags' truth tests run caller code
    // (checkpoint A sweep A9a item 13). node_release checks both again and
    // fetches its row after them.
    if (checked_node(args[0]) == nullptr || main_only(args[0], "release") < 0) return nullptr;
    const int script = PyObject_IsTrue(args[1]);
    if (script < 0) return nullptr;
    const int pre = PyObject_IsTrue(args[2]);
    if (pre < 0) return nullptr;
    if (node_release(args[0], script != 0, pre != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_condition_live_handlers(PyObject*, PyObject* obj) {
    return condition_live_handlers(obj);
}

PyObject* py_condition_release(PyObject*, PyObject* cond) {
    if (condition_release(cond) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_objects_install", cxx_errors::meth<&py_install>(), METH_FASTCALL,
     "ai_objects_install(TGCondition, ConditionScript, ArtificialIntelligence, PlainAI, "
     "PriorityListAI, SequenceAI, RandomAI, ConditionalAI, PreprocessingAI, BuilderAI, "
     "_AIScriptInstance, ConditionEventCreator): engine.appc.ai at import "
     "(ai_native_objects.h)."},
    {"ai_rebuild", cxx_errors::meth<&py_rebuild>(), METH_FASTCALL,
     "ai_rebuild(cls, kind): a copy's or unpickle's fresh instance (no __init__)."},
    {"ai_node_field", cxx_errors::meth<&py_field>(), METH_FASTCALL,
     "TEST AND DEV ONLY: ai_node_field(obj, name) -> a member's value (ai_native_objects.h)."},
    {"ai_node_set_field", cxx_errors::meth<&py_set_field>(), METH_FASTCALL,
     "TEST AND DEV ONLY: ai_node_set_field(obj, name, value): a member's write."},
    {"ai_node_fields", cxx_errors::meth<&py_fields>(), METH_O,
     "TEST AND DEV ONLY: ai_node_fields(obj) -> {name: value} of every member obj has."},
    {"ai_fire_ai_done", cxx_errors::meth<&py_fire_ai_done>(), METH_FASTCALL,
     "ai_driver.fire_ai_done's body: ET_AI_DONE for `ai` on `ship`."},
    {"ai_set_fire_ai_done_observer", cxx_errors::meth<&py_set_ai_done_observer>(), METH_FASTCALL,
     "ai_set_fire_ai_done_observer(fn_or_None): TEST-ONLY. With a callable, every "
     "fire_ai_done (native or Python caller) calls fn(ship, ai, body) in place of "
     "its body; fn calls body(ship, ai) (ai_native_objects.h)."},
    {"ai_set_ensure_select_observer", cxx_errors::meth<&py_set_select_observer>(), METH_FASTCALL,
     "ai_set_ensure_select_observer(fn_or_None): TEST-ONLY. With a callable, every "
     "_ensure_select_target_initialized (the walk's gate or a Python caller) calls "
     "fn(inst, body) in place of its body; fn calls body(inst) (ai_native_objects.h)."},
    {"ai_set_get_ship_observer", cxx_errors::meth<&py_set_get_ship_observer>(), METH_FASTCALL,
     "ai_set_get_ship_observer(fn_or_None): TEST-ONLY. With a callable, every native "
     "stand-in of an SDK body's self.pCodeAI.GetShip() calls fn(code_ai, body) in "
     "place of its body; fn calls body(code_ai) (ai_native_objects.h)."},
    {"ai_ensure_select_target_initialized", cxx_errors::meth<&py_ensure_select>(), METH_O,
     "ai_driver._ensure_select_target_initialized's body (the native CodeAISet's "
     "registrations for a SelectTarget instance)."},
    {"ai_node_release", cxx_errors::meth<&py_node_release>(), METH_FASTCALL,
     "ai_node_release(node, script, pre): the AI teardown's release of a node's "
     "script / preprocessing instance and its native memos (ai_teardown.py)."},
    {"condition_live_handlers", cxx_errors::meth<&py_condition_live_handlers>(), METH_O,
     "condition_live_handlers(obj): a condition's live handlers in registration "
     "order (its `_handlers` slot), or None with no handler list (ai_teardown.py)."},
    {"condition_release", cxx_errors::meth<&py_condition_release>(), METH_O,
     "condition_release(cond): the AI teardown's release of a ConditionScript's "
     "script instance (ai_teardown.py)."},
    {"ai_member_counts", cxx_errors::meth<&py_member_counts>(), METH_NOARGS,
     "TEST ONLY: {'last_status_coerced': n}: `_last_preprocess_status` writes of a "
     "value the record holds only by the R9 mapping (process lifetime)."},
    {"ai_random_draw", cxx_errors::meth<&py_random_draw>(), METH_O,
     "TEST ONLY: a RandomAI's draw as the walk makes it; the drawn child."},
};

}  // namespace

// node_release (ai_native_objects.h): the teardown's release of a node
// (as BC deletes it): the script instance (`script`) and the preprocessing
// instance (`pre`) dropped, the two native memos cleared (their keeps let
// go). Main thread only.
int node_release(PyObject* node, bool script, bool pre) {
    std::int64_t h = -1;
    cb::AiNodeRow* r = checked_node(node, &h);
    if (r == nullptr || main_only(node, "release") < 0) return -1;
    const std::int64_t isa = r->ain_isa;
    if (script && (isa & kIsaPlain) != 0 && kept_instance_write(node, h, false, Py_None) < 0)
        return -1;
    if (pre && (isa & kIsaPreprocessing) != 0 && kept_instance_write(node, h, true, Py_None) < 0)
        return -1;
    r = row_of(h);
    if (r == nullptr) return 0;
    r->ain_memo_set = 0;
    r->ain_arity_set = 0;
    bump();
    const Names* n = names();
    Ref d(dict_of(node));
    if (!d || dict_pop(d.get(), n->evalfn_cache_keep) < 0 ||
        dict_pop(d.get(), n->arity_cache_keep) < 0)
        return -1;
    return 0;
}

// condition_live_handlers (ai_native_objects.h): live_handlers' list (the
// native SetStatus's fan-out), or None for an object with no `_handlers`
// (the deleted ai_teardown._live_handlers' getattr default; review Minor 1).
PyObject* condition_live_handlers(PyObject* obj) {
    const Names* n = names();
    PyObject* hs = nullptr;
    const int found = _PyObject_LookupAttr(obj, n->handlers, &hs);
    if (found < 0) return nullptr;
    if (found == 0 || hs == Py_None) {
        Py_XDECREF(hs);
        Py_RETURN_NONE;
    }
    Py_DECREF(hs);
    return live_handlers(obj);
}

// condition_release (ai_native_objects.h): a ConditionScript's script
// instance dropped (the teardown, as BC deletes the condition). Main thread
// only.
int condition_release(PyObject* cond) {
    std::int64_t h = -1;
    if (checked_condition(cond, &h) == nullptr || main_only(cond, "release") < 0) return -1;
    if (!is_condition_script(cond)) return 0;
    return cond_instance_write(cond, h, Py_None) < 0 ? -1 : 0;
}

int install(PyObject* module) {
    if (names() == nullptr) return -1;
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::host::ai_objects
