// native/src/host/ai_row_init.cc -- see ai_row_init.h.
#include "ai_row_init.h"

#include <cstdint>
#include <exception>
#include <memory>
#include <stdexcept>
#include <unordered_map>
#include <utility>
#include <vector>

#include "ai_ids.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "host_bindings.h"
#include "instance_dict.h"

namespace dauntless::host::ai_row_init {
namespace {

namespace cb = dauntless::combat;

// native_combat.INIT_* (a template op's code), in order.
enum OpCode : int { kInt = 0, kFloat, kRef, kIds, kChildren, kShip, kOpCount };

// A new reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_;
};

struct Op {
    int code = kInt;
    cb::Field field = cb::Field::kCount;
    std::int64_t i = 0;
    double f = 0.0;
    std::vector<std::int64_t> ids;
    PyObject* keep = nullptr;  // kShip: the keep's name (owned)
};

struct Plan {
    std::vector<Op> ops;
    std::vector<std::pair<PyObject*, PyObject*>> keeps;  // owned
    Plan() = default;
    Plan(const Plan&) = delete;
    Plan& operator=(const Plan&) = delete;
    ~Plan() {  // GIL held: a plan is dropped by a clear or an init call
        for (Op& op : ops) Py_XDECREF(op.keep);
        for (auto& kv : keeps) {
            Py_DECREF(kv.first);
            Py_DECREF(kv.second);
        }
    }
};

using PlanMap = std::unordered_map<PyObject*, std::shared_ptr<const Plan>>;

// THE C PLAN CACHE: [0] AiNode, [1] Condition; type (a strong reference)
// -> plan. Heap-held, never destroyed (it owns Python references).
PlanMap* g_plans[2] = {nullptr, nullptr};
// native_combat's module dict (ai_row_init_install), a strong reference.
PyObject* g_nc = nullptr;
// Interned names.
PyObject* s_enabled = nullptr;
PyObject* s_main_ident = nullptr;
PyObject* s_row_plan = nullptr;
PyObject* s_by_assignment = nullptr;
PyObject* s_template = nullptr;
PyObject* s_nslot = nullptr;
PyObject* s_row_token = nullptr;  // native_combat.ROW_TOKEN
PyObject* s_kind_names[2] = {nullptr, nullptr};

int intern_names() {
    if (s_enabled != nullptr) return 0;
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {{&s_enabled, "_enabled"},
                 {&s_main_ident, "_MAIN_IDENT"},
                 {&s_row_plan, "row_plan"},
                 {&s_by_assignment, "_init_by_assignment"},
                 {&s_template, "template"},
                 {&s_nslot, "_nslot"},
                 {&s_row_token, "_nrow"},
                 {&s_kind_names[0], "AiNode"},
                 {&s_kind_names[1], "Condition"}};
    for (auto& n : names) {
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    return 0;
}

// A mirror store's exception as the bindings raise it.
void set_store_error(const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) != nullptr)
        PyErr_SetString(PyExc_ValueError, e.what());
    else
        PyErr_SetString(PyExc_RuntimeError, e.what());
}

int as_field(PyObject* o, cb::Field* out) {
    const long f = PyLong_AsLong(o);
    if (f == -1 && PyErr_Occurred()) return -1;
    if (f < 0 || f >= static_cast<long>(cb::Field::kCount)) {
        PyErr_Format(PyExc_ValueError, "row plan: unknown field id %ld", f);
        return -1;
    }
    *out = static_cast<cb::Field>(f);
    return 0;
}

int as_ints(PyObject* seq, std::vector<std::int64_t>* out) {
    Ref fast(PySequence_Fast(seq, "row plan: ids must be a sequence"));
    if (!fast) return -1;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(fast.get());
    for (Py_ssize_t k = 0; k < n; ++k) {
        const long long v = PyLong_AsLongLong(PySequence_Fast_GET_ITEM(fast.get(), k));
        if (v == -1 && PyErr_Occurred()) return -1;
        out->push_back(v);
    }
    return 0;
}

// RowPlan.template `(kind id, ops, keeps)` as a Plan, or nullptr with an
// error set.
std::shared_ptr<const Plan> parse(PyObject* tmpl, int kind) {
    if (!PyTuple_Check(tmpl) || PyTuple_GET_SIZE(tmpl) != 3) {
        PyErr_SetString(PyExc_TypeError, "row plan: template is (kind, ops, keeps)");
        return nullptr;
    }
    const long k = PyLong_AsLong(PyTuple_GET_ITEM(tmpl, 0));
    if (k == -1 && PyErr_Occurred()) return nullptr;
    const auto want = kind == 0 ? cb::Kind::AiNode : cb::Kind::Condition;
    if (k != static_cast<long>(want)) {
        PyErr_Format(PyExc_ValueError, "row plan: kind %ld, not %d", k,
                     static_cast<int>(want));
        return nullptr;
    }
    auto plan = std::make_shared<Plan>();
    Ref ops(PySequence_Fast(PyTuple_GET_ITEM(tmpl, 1), "row plan: ops"));
    if (!ops) return nullptr;
    for (Py_ssize_t n = 0; n < PySequence_Fast_GET_SIZE(ops.get()); ++n) {
        PyObject* t = PySequence_Fast_GET_ITEM(ops.get(), n);
        if (!PyTuple_Check(t) || PyTuple_GET_SIZE(t) != 3) {
            PyErr_SetString(PyExc_TypeError, "row plan: an op is (code, field, value)");
            return nullptr;
        }
        Op op;
        op.code = static_cast<int>(PyLong_AsLong(PyTuple_GET_ITEM(t, 0)));
        if (op.code == -1 && PyErr_Occurred()) return nullptr;
        if (as_field(PyTuple_GET_ITEM(t, 1), &op.field) < 0) return nullptr;
        PyObject* v = PyTuple_GET_ITEM(t, 2);
        switch (op.code) {
            case kInt:
            case kRef:
                op.i = PyLong_AsLongLong(v);
                if (op.i == -1 && PyErr_Occurred()) return nullptr;
                break;
            case kFloat:
                op.f = PyFloat_AsDouble(v);
                if (op.f == -1.0 && PyErr_Occurred()) return nullptr;
                break;
            case kIds:
            case kChildren:
                if (as_ints(v, &op.ids) < 0) return nullptr;
                break;
            case kShip:
                if (!PyUnicode_Check(v)) {
                    PyErr_SetString(PyExc_TypeError, "row plan: a ship op names its keep");
                    return nullptr;
                }
                op.keep = Py_NewRef(v);
                break;
            default:
                PyErr_Format(PyExc_ValueError, "row plan: unknown op code %d", op.code);
                return nullptr;
        }
        plan->ops.push_back(std::move(op));
    }
    Ref keeps(PySequence_Fast(PyTuple_GET_ITEM(tmpl, 2), "row plan: keeps"));
    if (!keeps) return nullptr;
    for (Py_ssize_t n = 0; n < PySequence_Fast_GET_SIZE(keeps.get()); ++n) {
        PyObject* t = PySequence_Fast_GET_ITEM(keeps.get(), n);
        if (!PyTuple_Check(t) || PyTuple_GET_SIZE(t) != 2) {
            PyErr_SetString(PyExc_TypeError, "row plan: a keep is (key, value)");
            return nullptr;
        }
        plan->keeps.emplace_back(Py_NewRef(PyTuple_GET_ITEM(t, 0)),
                                 Py_NewRef(PyTuple_GET_ITEM(t, 1)));
    }
    return plan;
}

// The plan of `type` for row kind `kind` (0 AiNode, 1 Condition): cached,
// else native_combat.row_plan's (which may raise: nothing is cached).
std::shared_ptr<const Plan> plan_of(PyObject* type, int kind) {
    PlanMap*& map = g_plans[kind];
    if (map != nullptr) {
        auto it = map->find(type);
        if (it != map->end()) return it->second;
    }
    PyObject* fn = PyDict_GetItemWithError(g_nc, s_row_plan);  // borrowed
    if (fn == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_RuntimeError, "native_combat.row_plan is missing");
        return nullptr;
    }
    Ref plan_obj(PyObject_CallFunctionObjArgs(fn, type, s_kind_names[kind], nullptr));
    if (!plan_obj) return nullptr;
    Ref tmpl(PyObject_GetAttr(plan_obj.get(), s_template));
    if (!tmpl) return nullptr;
    std::shared_ptr<const Plan> plan = parse(tmpl.get(), kind);
    if (!plan) return nullptr;
    if (map == nullptr) map = new PlanMap();
    // A nested construction (the call above runs Python) may have cached
    // one already: the first stays.
    auto [it, fresh] = map->emplace(type, plan);
    if (fresh) Py_INCREF(type);
    return it->second;
}

// native_combat._handle_of(ship, "Object"): -1 None, the handle of a row of
// kind Object, else -2 (kRefUnrepresentable). -3 with an error set.
std::int64_t ship_handle(PyObject* ship) {
    if (ship == Py_None) return -1;
    PyObject* d = k1_built_dict(ship);  // borrowed; none built: no row
    if (d == nullptr) return -2;
    PyObject* slot = PyDict_GetItemWithError(d, s_nslot);
    if (slot == nullptr) return PyErr_Occurred() ? -3 : -2;
    const long long t = PyLong_AsLongLong(slot);
    if (t == -1 && PyErr_Occurred()) return -3;
    if (t < 0 || ((t >> 60) & 7) != static_cast<long long>(cb::Kind::Object))
        return -2;
    return t;
}

// The template path (the header). 0, or -1 with an error set.
int apply(PyObject* obj, PyObject* d, PyObject* ship, const Plan& plan, int kind,
          std::int64_t* out) {
    std::int64_t h = -1;
    try {
        h = cb::mirror().register_row(kind == 0 ? cb::Kind::AiNode : cb::Kind::Condition);
    } catch (const std::exception& e) {
        set_store_error(e);
        return -1;
    }
    {
        // The token first: a bind that fails releases it, which records the
        // row's free (combat_row_token's order).
        Ref tok(rowtok_api::make_token(h));
        if (!tok) return -1;
        if (rowobj::bind(h, obj) < 0) return -1;
        if (PyDict_SetItem(d, s_row_token, tok.get()) < 0) return -1;
    }
    {
        Ref hv(PyLong_FromLongLong(h));
        if (!hv || PyDict_SetItem(d, s_nslot, hv.get()) < 0) return -1;
    }
    for (const Op& op : plan.ops) {
        try {
            switch (op.code) {
                case kInt: cb::mirror().set_i(h, op.field, op.i); break;
                case kFloat: cb::mirror().set_f(h, op.field, op.f); break;
                case kRef: cb::mirror().set_ref(h, op.field, op.i); break;
                case kIds: cb::mirror().set_ids(h, op.field, op.ids); break;
                case kChildren:
                    cb::mirror().set_ai_children(h, op.ids, {}, true);
                    break;
                case kShip: {
                    const std::int64_t t = ship_handle(ship);
                    if (t == -3) return -1;
                    cb::mirror().set_ref(h, op.field, t);
                    if (ship != Py_None && PyDict_SetItem(d, op.keep, ship) < 0) return -1;
                    break;
                }
                default: break;
            }
        } catch (const std::exception& e) {
            set_store_error(e);
            return -1;
        }
    }
    for (const auto& kv : plan.keeps)
        if (PyDict_SetItem(d, kv.first, kv.second) < 0) return -1;
    *out = h;
    return 0;
}

PyObject* init_row(PyObject* obj, PyObject* ship, int kind) {
    if (g_nc == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "ai_row_init_install has not run (engine.appc.ai does it)");
        return nullptr;
    }
    PyObject* main = PyDict_GetItemWithError(g_nc, s_main_ident);  // borrowed
    if (main == nullptr && PyErr_Occurred()) return nullptr;
    const unsigned long me = PyThread_get_thread_ident();
    if (main == nullptr || PyLong_AsUnsignedLong(main) != me) {
        if (PyErr_Occurred()) return nullptr;
        PyErr_Format(PyExc_RuntimeError,
                     "native_combat.register(%s, '%U') off the main thread: mirror "
                     "objects are built on the main thread",
                     Py_TYPE(obj)->tp_name, s_kind_names[kind]);
        return nullptr;
    }
    Ref d(PyObject_GenericGetDict(obj, nullptr));
    if (!d) return nullptr;
    PyObject* en = PyDict_GetItemWithError(g_nc, s_enabled);  // borrowed
    if (en == nullptr && PyErr_Occurred()) return nullptr;
    if (en != Py_True || !PyDict_CheckExact(d.get()) || PyDict_GET_SIZE(d.get()) != 0) {
        PyObject* fn = PyDict_GetItemWithError(g_nc, s_by_assignment);  // borrowed
        if (fn == nullptr) {
            if (!PyErr_Occurred())
                PyErr_SetString(PyExc_RuntimeError,
                                "native_combat._init_by_assignment is missing");
            return nullptr;
        }
        if (kind == 0)
            return PyObject_CallFunctionObjArgs(fn, obj, s_kind_names[0], ship, nullptr);
        return PyObject_CallFunctionObjArgs(fn, obj, s_kind_names[1], nullptr);
    }
    std::shared_ptr<const Plan> plan =
        plan_of(reinterpret_cast<PyObject*>(Py_TYPE(obj)), kind);
    if (!plan) return nullptr;
    std::int64_t h = -1;
    if (apply(obj, d.get(), ship, *plan, kind, &h) < 0) return nullptr;
    return PyLong_FromLongLong(h);
}

PyObject* ai_node_init(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ai_node_init(obj, ship)");
        return nullptr;
    }
    return init_row(args[0], args[1], 0);
}

PyObject* condition_init(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "condition_init(obj)");
        return nullptr;
    }
    PyObject* h = init_row(args[0], Py_None, 1);
    // Then the condition's id, as `ids.allocate_id()` + `ids.register_weak`
    // were right after the row (Stage 9+10 Task B6, ai_ids.h).
    if (h != nullptr && ai_ids::condition_id_init(args[0]) < 0) Py_CLEAR(h);
    return h;
}

PyObject* plans_clear(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "ai_row_plans_clear()");
        return nullptr;
    }
    // Emptied first, released after: a type's release may run Python.
    for (PlanMap* map : g_plans) {
        if (map == nullptr || map->empty()) continue;
        PlanMap old;
        old.swap(*map);
        for (auto& entry : old) Py_DECREF(entry.first);
    }
    Py_RETURN_NONE;
}

PyObject* row_init_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyDict_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "ai_row_init_install(native_combat_globals)");
        return nullptr;
    }
    if (intern_names() < 0) return nullptr;
    Py_XSETREF(g_nc, Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

template <PyObject* (*F)(PyObject*, PyObject* const*, Py_ssize_t)>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(F));
}

PyMethodDef kDefs[] = {
    {"ai_node_init", fast<ai_node_init>(), METH_FASTCALL,
     "ai_node_init(obj, ship) -> handle: obj's AiNode row from its type's "
     "row plan, in one call (ai_row_init.h)."},
    {"condition_init", fast<condition_init>(), METH_FASTCALL,
     "condition_init(obj) -> handle: obj's Condition row from its type's "
     "row plan, in one call (ai_row_init.h)."},
    {"ai_row_plans_clear", fast<plans_clear>(), METH_FASTCALL,
     "Drop the C row plan cache (native_combat.clear_row_plans)."},
    {"ai_row_init_install", fast<row_init_install>(), METH_FASTCALL,
     "ai_row_init_install(native_combat_globals): the module dict the init "
     "calls read (engine.appc.ai at import)."},
};

}  // namespace

int install(PyObject* module) {
    if (intern_names() < 0) return -1;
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

}  // namespace dauntless::host::ai_row_init
