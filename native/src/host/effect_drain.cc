// native/src/host/effect_drain.cc -- see effect_drain.h (the rules:
// effect_drain_core.h). No float arithmetic: a kernel's numbers become
// Python floats as they were queued.
#include "effect_drain.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "objects_native.h"
#include "store_offmain.h"
#include "subsystems_native.h"

#include <cstdint>
#include <utility>
#include <vector>

#include "app_rows.h"            // dmg_fast_handle
#include "combat_write_apply.h"  // rowobj: a row's object
#include "dauntless/combat/mirror.h"
#include "effect_drain_core.h"
#include "instance_dict.h"       // k2_dict_of
#include "native_context.h"
#include "tick_queues.h"

namespace dauntless::host::effect_drain {
namespace {

namespace ed = dauntless::host::effectdrain;
namespace cb = dauntless::combat;

// THREADS (AB-2; checkpoint A sweep A10; Ruling CPA-17 OD-T3; fix round 1
// m1, m2): the flush and the direct delivery are HIT_PRESENT's doors, and
// every delivery's; the scopes, sessions, reset and install write the
// drain's state. 0 on native_combat._MAIN_IDENT's thread; off it -1 with
// RuntimeError naming `entry`, before any state is read, an argument parsed
// or a batch taken.
int main_first(const char* entry = "effect_drain", const char* what = "delivered") {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (native_combat._MAIN_IDENT); nothing was %s", entry,
                 what);
    return -1;
}

// An owned reference (moved, never copied).
class Owned {
public:
    Owned() = default;
    explicit Owned(PyObject* p) : p_(p) {}
    Owned(Owned&& o) noexcept : p_(o.p_) { o.p_ = nullptr; }
    Owned& operator=(Owned&& o) noexcept {
        if (this != &o) {
            PyObject* old = p_;
            p_ = o.p_;
            o.p_ = nullptr;
            Py_XDECREF(old);
        }
        return *this;
    }
    Owned(const Owned&) = delete;
    Owned& operator=(const Owned&) = delete;
    ~Owned() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }

private:
    PyObject* p_ = nullptr;
};

using State = ed::State<Owned, Owned>;
using Item = ed::Item<Owned>;

// The ONE state (never destroyed: no teardown order, and it may hold
// references mid-flush at exit).
State& state() {
    static State* s = new State();
    return *s;
}

PyObject* g_module = nullptr;   // engine.appc.effect_queue (strong)
NativeBody g_bodies[static_cast<int>(EffectKind::kCount)] = {};

struct Names {
    PyObject* deliver;
    PyObject* strict;
    PyObject* logger;
    PyObject* error;
    PyObject* exc_info;
    PyObject* add_note;
    PyObject* name;
    PyObject* owning_ship;
    PyObject* deleted;
    PyObject* log_format;
};
Names g_n{};

int intern_all() {
    if (g_n.deliver != nullptr) return 0;
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {{&g_n.deliver, "_DELIVER"},
                 {&g_n.strict, "_strict"},
                 {&g_n.logger, "_logger"},
                 {&g_n.error, "error"},
                 {&g_n.exc_info, "exc_info"},
                 {&g_n.add_note, "add_note"},
                 {&g_n.name, "__name__"},
                 {&g_n.owning_ship, "_owning_ship"},
                 {&g_n.deleted, "_deleted"},
                 {&g_n.log_format, "combat effect queue: %s delivery raised %r"}};
    for (auto& n : names) {
        if (*n.slot != nullptr) continue;
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    return 0;
}

int need_module() {
    if (g_module != nullptr) return 0;
    PyErr_SetString(PyExc_RuntimeError,
                    "combat effect drain: effect_drain_install(effect_queue) was not called");
    return -1;
}

// ── TAKE ────────────────────────────────────────────────────────────────────

// Row `h`'s object if it is still the object `h` names (the deleted
// _resolve's `row_object(v)` and `handle_of(o) != v`): a new reference;
// nullptr with no error for a gone one.
PyObject* resolve(std::int64_t h) {
    PyObject* o = rowobj::get(h);
    if (o == nullptr) return nullptr;
    if (native_base::handle_of(o) != h) {
        Py_DECREF(o);
        return nullptr;
    }
    return o;
}

// One taken entry's operands as a tuple (`objs` its owned objects, in
// operand order, from `*next`): 0 (`*resolved` false for a gone handle), or
// -1 with an error.
int build(const EffectEntry& e, const std::vector<Owned>& objs, std::size_t* next,
          Owned* out, bool* resolved) {
    using T = EffectOperand::Type;
    const char* layout = effect_kind_operands(e.kind);
    Owned tup(PyTuple_New(e.count));
    if (tup.get() == nullptr) return -1;
    *resolved = true;
    for (int i = 0; i < e.count; ++i) {
        const EffectOperand& o = e.ops[i];
        PyObject* v = nullptr;
        switch (o.type) {
        case T::Object: v = Py_NewRef(objs[(*next)++].get()); break;
        case T::Number: v = PyFloat_FromDouble(o.number); break;
        case T::Bool: v = PyBool_FromLong(o.boolean ? 1 : 0); break;
        case T::Handle:
        case T::Int: {
            const std::int64_t x = o.type == T::Handle ? o.handle : o.integer;
            const char slot = layout != nullptr ? layout[i] : '\0';
            // The deleted _resolve: a kernel entry's int operand is a
            // handle where the layout says R or H, or anywhere for a kind
            // with no layout.
            if (e.native && (layout == nullptr || slot == 'R' || slot == 'H')) {
                if (x == -1 || slot == 'H') {
                    v = Py_NewRef(Py_None);
                } else if (*resolved) {
                    v = resolve(x);
                    if (v == nullptr) {
                        if (PyErr_Occurred()) return -1;
                        *resolved = false;   // skipped_gone at delivery
                        v = Py_NewRef(Py_None);
                    }
                } else {
                    v = Py_NewRef(Py_None);   // already gone: not looked up
                }
            } else {
                v = PyLong_FromLongLong(x);
            }
            break;
        }
        }
        if (v == nullptr) return -1;
        PyTuple_SET_ITEM(tup.get(), i, v);
    }
    *out = std::move(tup);
    return 0;
}

// ── The TEST-ONLY delivery log (C runtime phase 2 Task 10) ─────────────────
// effect_drain_set_delivery_log(list) appends (kind name, operands) to
// `list` -- or, given a callable, calls it with them -- for every entry
// about to be delivered, a native body's included
// (the subsystem family's are C: a test can no longer see them by wrapping
// `_DELIVER`); with no argument (or None) it is off and the list released
// (tests/helpers/in_flight.py calls it so, between tests). An untracked C
// root while on.
PyObject* g_delivery_log = nullptr;

// effect_drain_stub_deliveries(fn): while set, EVERY delivery -- a native
// body's included -- is fn(kind, operands) instead (a test that stubs every
// delivery: the deleted `_DELIVER` wrap no longer reaches a native body);
// a fn returning NotImplemented lets that entry be delivered as without
// it; no argument (or None): off. An untracked C root while set.
PyObject* g_stub_all = nullptr;
// Inside the stub's own call: a DIRECT delivery it makes (deliver_now) is
// the real one, never the stub again; a queued entry a nested drain
// delivers is the stub's.
bool g_in_stub = false;

int log_delivery(EffectKind k, PyObject* ops) {
    if (g_delivery_log == nullptr) return 0;
    if (!PyList_Check(g_delivery_log)) {
        // A callable: called (kind name, operands), before the delivery.
        Owned fn(Py_NewRef(g_delivery_log));   // the call may turn it off
        Owned r(PyObject_CallFunction(fn.get(), "sO", effect_kind_name(k), ops));
        return r.get() == nullptr ? -1 : 0;
    }
    Owned row(Py_BuildValue("(sO)", effect_kind_name(k), ops));
    if (row.get() == nullptr) return -1;
    return PyList_Append(g_delivery_log, row.get());
}

// ── THE GONE RULE ───────────────────────────────────────────────────────────

// `getattr(o, name, None)`: a new reference (None on AttributeError), or
// nullptr with the error.
PyObject* getattr_or_none(PyObject* o, PyObject* name) {
    PyObject* v = PyObject_GetAttr(o, name);
    if (v != nullptr) return v;
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
    PyErr_Clear();
    return Py_NewRef(Py_None);
}

// A port of ShipSubsystem._owning_ship's walk (engine/appc/subsystems.py:
// the method lives on and other callers use it; only the gone rule stopped
// calling it): a new reference (None when it finds no ship), or nullptr
// with the error. Tied to the live method by
// tests/unit/test_native_effect_drain_quiet.py's parity test (D4 review
// Info 4): a change to one must change the other.
PyObject* owning_ship(PyObject* sub) {
    Owned obj(Py_NewRef(sub));
    for (int hops = 0; obj.get() != Py_None && hops < 16; ++hops) {
        // A ShipSubsystem's references are its record's (C runtime phase 2
        // Task 9, subsystems_native.h); anything else's, its attribute.
        PyObject* ship = subsystems::parent_ship_of(obj.get());
        if (ship == nullptr) return nullptr;
        if (ship != Py_None) return ship;
        Py_DECREF(ship);
        PyObject* up = subsystems::parent_subsystem_of(obj.get());
        if (up == nullptr) return nullptr;
        obj = Owned(up);
    }
    return Py_NewRef(Py_None);
}

// The object's deletion mark: 1 / 0 / -1 with the error.
int is_deleted(PyObject* subject) {
    if (subject == Py_None) return 0;
    // An ObjectClass's mark is its record's (C runtime phase 2 Task 8:
    // objects_native.h, a row or the parked record); any other subject's,
    // its `__dict__["_deleted"]`.
    if (const cb::ObjectRow* row = objects::record_of(subject)) return row->obj_deleted != 0;
    PyObject* d = k2_dict_of(subject);
    if (d == nullptr) {
        PyErr_Clear();
        return 0;
    }
    PyObject* v = PyDict_GetItemWithError(d, g_n.deleted);   // borrowed
    if (v == nullptr) return PyErr_Occurred() ? -1 : 0;
    return v == Py_True ? 1 : 0;
}

// The kind's delivery body on `ops` (a tuple): its native body, else
// effect_queue._DELIVER[k](*ops). The tail a queued delivery (Hooks::deliver)
// and a direct one (deliver_now) share, after the stub.
int deliver_body(EffectKind k, PyObject* ops) {
    if (NativeBody body = g_bodies[static_cast<int>(k)]) return body(ops);
    if (need_module() < 0) return -1;
    Owned table(PyObject_GetAttr(g_module, g_n.deliver));
    if (table.get() == nullptr) return -1;
    Owned index(PyLong_FromLong(static_cast<long>(k)));
    if (index.get() == nullptr) return -1;
    Owned fn(PyObject_GetItem(table.get(), index.get()));
    if (fn.get() == nullptr) return -1;
    Owned r(PyObject_Call(fn.get(), ops, nullptr));
    return r.get() == nullptr ? -1 : 0;
}

// ── The hooks (effect_drain_core.h) ─────────────────────────────────────────

struct Hooks {
    int take(std::vector<Item>& out) {
        std::vector<EffectEntry> raw = effect_queue().take();
        if (raw.empty()) return 0;
        // Every object reference the batch carries is owned here first, so
        // none leaks however building fails part-way.
        std::vector<Owned> objs;
        for (const EffectEntry& e : raw)
            for (int i = 0; i < e.count; ++i)
                if (e.ops[i].type == EffectOperand::Type::Object)
                    objs.emplace_back(static_cast<PyObject*>(e.ops[i].object));
        std::size_t next = 0;
        out.reserve(raw.size());
        for (const EffectEntry& e : raw) {
            Item it;
            it.kind = e.kind;
            if (build(e, objs, &next, &it.ops, &it.resolved) < 0) return -1;
            if (!it.resolved) it.ops = Owned();
            out.push_back(std::move(it));
        }
        return 0;
    }

    bool queue_empty() const { return effect_queue().empty(); }

    int gone(EffectKind k, const Owned& ops) {
        PyObject* t = ops.get();
        if (PyTuple_GET_SIZE(t) == 0) {
            PyErr_SetString(PyExc_IndexError, "tuple index out of range");
            return -1;
        }
        PyObject* subject = PyTuple_GET_ITEM(t, 0);
        if (ed::is_subsystem_subject(k) && subject != Py_None) {
            if (_PyType_Lookup(Py_TYPE(subject), g_n.owning_ship) == nullptr) return 0;
            Owned ship(owning_ship(subject));
            if (ship.get() == nullptr) return -1;
            return is_deleted(ship.get());
        }
        return is_deleted(subject);
    }

    int deliver(EffectKind k, const Owned& ops) {
        if (log_delivery(k, ops.get()) < 0) return -1;
        const nativectx::Scope scope(nativectx::kDelivery);
        // A queued entry is always the stub's, a nested drain's (a session
        // a stubbed delivery's handler ends) included: only a DIRECT
        // delivery from inside the stub's own call (deliver_now: the stub
        // playing the real body) skips it.
        if (g_stub_all != nullptr) {
            Owned fn(Py_NewRef(g_stub_all));   // the call may unset it
            const bool saved = g_in_stub;
            g_in_stub = true;
            Owned r(PyObject_CallFunction(fn.get(), "iO", static_cast<int>(k), ops.get()));
            g_in_stub = saved;
            if (r.get() == nullptr) return -1;
            // NotImplemented: this kind is delivered as without the stub.
            if (r.get() != Py_NotImplemented) return 0;
        }
        return deliver_body(k, ops.get());
    }

    // `except Exception as x`: the pending error taken (its traceback on
    // it), or false for anything else (it stays pending).
    bool catch_exception(Owned* out) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return false;
        PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
        PyErr_Fetch(&t, &v, &tb);
        PyErr_NormalizeException(&t, &v, &tb);
        if (tb != nullptr) PyException_SetTraceback(v, tb);
        Py_XDECREF(t);
        Py_XDECREF(tb);
        *out = Owned(v);
        return true;
    }

    // A held entry back on the queue as Python's (its objects).
    void repost(EffectKind k, Owned&& ops) {
        PyObject* t = ops.get();
        const Py_ssize_t n = PyTuple_GET_SIZE(t);
        void* ptrs[EffectEntry::kMaxOperands];
        for (Py_ssize_t i = 0; i < n; ++i) ptrs[i] = Py_NewRef(PyTuple_GET_ITEM(t, i));
        effect_queue().append_objects(k, std::span<void* const>(ptrs, static_cast<std::size_t>(n)));
    }

    int report(std::vector<std::pair<EffectKind, Owned>>&& errors) {
        Owned strict_fn(PyObject_GetAttr(g_module, g_n.strict));
        if (strict_fn.get() == nullptr) return -1;
        Owned strict_v(PyObject_CallNoArgs(strict_fn.get()));
        if (strict_v.get() == nullptr) return -1;
        const int strict = PyObject_IsTrue(strict_v.get());
        if (strict < 0) return -1;
        if (!strict) {
            Owned logger(PyObject_GetAttr(g_module, g_n.logger));
            if (logger.get() == nullptr) return -1;
            Owned error(PyObject_GetAttr(logger.get(), g_n.error));
            if (error.get() == nullptr) return -1;
            for (auto& [k, x] : errors) {
                Owned kind(PyUnicode_FromString(effect_kind_name(k)));
                if (kind.get() == nullptr) return -1;
                PyObject* args[] = {g_n.log_format, kind.get(), x.get(), x.get()};
                Owned kw(PyTuple_Pack(1, g_n.exc_info));
                if (kw.get() == nullptr) return -1;
                Owned r(PyObject_Vectorcall(error.get(), args, 3, kw.get()));
                if (r.get() == nullptr) return -1;
            }
            return 0;
        }
        PyObject* first = errors[0].second.get();
        for (std::size_t i = 1; i < errors.size(); ++i) {
            PyObject* x = errors[i].second.get();
            Owned tname(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(x)), g_n.name));
            if (tname.get() == nullptr) return -1;
            Owned note(PyUnicode_FromFormat("combat effect queue: a later %s delivery raised %S: %S",
                                            effect_kind_name(errors[i].first), tname.get(), x));
            if (note.get() == nullptr) return -1;
            Owned r(PyObject_CallMethodOneArg(first, g_n.add_note, note.get()));
            if (r.get() == nullptr) return -1;
        }
        // `raise first`: its traceback kept, chained to what is being
        // handled (PyErr_SetObject does both).
        PyErr_SetObject(reinterpret_cast<PyObject*>(Py_TYPE(first)), first);
        return -1;
    }

    void clear_queue() { effect_queue().clear(); }
};

// ── Python ──────────────────────────────────────────────────────────────────

PyObject* py_deferring(PyObject*, PyObject*) { return PyBool_FromLong(deferring() ? 1 : 0); }

PyObject* py_flush(PyObject*, PyObject* args, PyObject* kwargs) {
    if (main_first() < 0) return nullptr;  // before the argument's parse
    static const char* kw[] = {"boundary", nullptr};
    int boundary = 1;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|p:flush", const_cast<char**>(kw),
                                     &boundary))
        return nullptr;
    if (flush(boundary != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_boundary(PyObject*, PyObject*) {
    if (main_first("effect_boundary") < 0) return nullptr;  // before deferring()
    if (deferring()) Py_RETURN_NONE;
    if (flush(true) < 0) return nullptr;
    if (tickq::drain_condition_events() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_session_ended(PyObject*, PyObject*) {
    if (session_ended() < 0) return nullptr;
    Py_RETURN_NONE;
}

int epoch_arg(PyObject* arg, std::uint64_t* out) {
    const unsigned long long v = PyLong_AsUnsignedLongLong(arg);
    if (v == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return -1;
    *out = v;
    return 0;
}

PyObject* py_scope_enter(PyObject*, PyObject*) {
    if (main_first("effect_scope_enter", "written") < 0) return nullptr;
    return PyLong_FromUnsignedLongLong(ed::scope_enter(state()));
}

PyObject* py_scope_exit(PyObject*, PyObject* arg) {
    if (main_first("effect_scope_exit", "written") < 0) return nullptr;
    std::uint64_t epoch = 0;
    if (epoch_arg(arg, &epoch) < 0) return nullptr;
    return PyBool_FromLong(ed::scope_exit(state(), epoch) ? 1 : 0);
}

PyObject* py_session_enter(PyObject*, PyObject*) {
    if (main_first("effect_session_enter", "written") < 0) return nullptr;
    return PyLong_FromUnsignedLongLong(session_enter());
}

PyObject* py_session_exit(PyObject*, PyObject* arg) {
    if (main_first("effect_session_exit", "written") < 0) return nullptr;
    std::uint64_t epoch = 0;
    if (epoch_arg(arg, &epoch) < 0) return nullptr;
    return PyBool_FromLong(session_exit(epoch) ? 1 : 0);
}

PyObject* py_reset(PyObject*, PyObject*) {
    if (main_first("effect_reset", "written") < 0) return nullptr;
    Hooks h;
    ed::reset(state(), h);
    Py_RETURN_NONE;
}

// counts(): a fresh dict, the deleted `_counts` keys in their order.
PyObject* py_counts(PyObject*, PyObject*) {
    const ed::Counts& c = state().counts;
    return Py_BuildValue("{sLsLsLsL}", "delivered", static_cast<long long>(c.delivered),
                         "skipped_gone", static_cast<long long>(c.skipped_gone), "failed",
                         static_cast<long long>(c.failed), "damage",
                         static_cast<long long>(c.damage));
}

PyObject* py_state(PyObject*, PyObject*) {
    const State& s = state();
    return Py_BuildValue("{sisisOsOsKsnsn}", "depth", s.depth, "sessions", s.sessions,
                         "draining", s.draining ? Py_True : Py_False, "boundary",
                         s.boundary ? Py_True : Py_False, "epoch",
                         static_cast<unsigned long long>(s.epoch), "held",
                         static_cast<Py_ssize_t>(s.held.size()), "errors",
                         static_cast<Py_ssize_t>(s.errors.size()));
}

// ── The TEST-ONLY native body (D5's seam, pinned) ───────────────────────────
// effect_drain_set_test_body(kind[, fn]) attaches a body to `kind` that
// records (kind, operand 0, the innermost native context) in a list and,
// with `fn`, then calls fn(*operands) (a test's stand-in for the kind's
// delivery: HIT_PRESENT's production body is native, so a test that stubs
// every delivery stubs it here, D5); with no argument it detaches it and
// drops the list and `fn` (IN_FLIGHT_RESETS calls it so, between tests).
// Untracked C roots while attached: the operands a test delivered and its
// `fn`, released at the detach.
int g_test_kind = -1;
PyObject* g_test_calls = nullptr;   // list, while attached
PyObject* g_test_fn = nullptr;      // the stand-in, while attached (or none)
// The body the test body displaced (a production body, D5's HIT_PRESENT),
// put back at the detach: a test's attach / detach never erases it (D4
// review Minor 1).
NativeBody g_test_saved = nullptr;

int test_body(PyObject* ops) {
    const char* ctx = nativectx::top();
    PyObject* first = PyTuple_GET_SIZE(ops) > 0 ? PyTuple_GET_ITEM(ops, 0) : Py_None;
    Owned row(Py_BuildValue("(iOs)", g_test_kind, first, ctx != nullptr ? ctx : ""));
    if (row.get() == nullptr) return -1;
    if (PyList_Append(g_test_calls, row.get()) < 0) return -1;
    if (g_test_fn == nullptr) return 0;
    Owned fn(Py_NewRef(g_test_fn));   // the call may detach the body
    Owned r(PyObject_Call(fn.get(), ops, nullptr));
    return r.get() == nullptr ? -1 : 0;
}

PyObject* py_set_test_body(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 2) {
        PyErr_SetString(PyExc_TypeError, "effect_drain_set_test_body([kind[, fn]])");
        return nullptr;
    }
    if (g_test_kind >= 0) g_bodies[g_test_kind] = g_test_saved;
    g_test_kind = -1;
    g_test_saved = nullptr;
    Py_CLEAR(g_test_calls);
    Py_CLEAR(g_test_fn);
    if (nargs == 0 || args[0] == Py_None) Py_RETURN_NONE;
    const long k = PyLong_AsLong(args[0]);
    if (k == -1 && PyErr_Occurred()) return nullptr;
    if (k < 0 || k >= static_cast<long>(EffectKind::kCount)) {
        PyErr_SetString(PyExc_ValueError, "effect_drain_set_test_body: unknown kind");
        return nullptr;
    }
    PyObject* fn = nargs == 2 && args[1] != Py_None ? args[1] : nullptr;
    if (fn != nullptr && !PyCallable_Check(fn)) {
        PyErr_SetString(PyExc_TypeError, "effect_drain_set_test_body: fn is not callable");
        return nullptr;
    }
    g_test_calls = PyList_New(0);
    if (g_test_calls == nullptr) return nullptr;
    g_test_fn = fn != nullptr ? Py_NewRef(fn) : nullptr;
    g_test_kind = static_cast<int>(k);
    g_test_saved = g_bodies[g_test_kind];
    g_bodies[g_test_kind] = &test_body;
    Py_RETURN_NONE;
}

PyObject* py_set_delivery_log(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1 || (nargs == 1 && args[0] != Py_None && !PyList_Check(args[0]) &&
                      !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "effect_drain_set_delivery_log([list or fn])");
        return nullptr;
    }
    Py_CLEAR(g_delivery_log);
    if (nargs == 1 && args[0] != Py_None) g_delivery_log = Py_NewRef(args[0]);
    Py_RETURN_NONE;
}

PyObject* py_stub_deliveries(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1 || (nargs == 1 && args[0] != Py_None && !PyCallable_Check(args[0]))) {
        PyErr_SetString(PyExc_TypeError, "effect_drain_stub_deliveries([fn])");
        return nullptr;
    }
    Py_CLEAR(g_stub_all);
    if (nargs == 1 && args[0] != Py_None) g_stub_all = Py_NewRef(args[0]);
    Py_RETURN_NONE;
}

PyObject* py_test_body_calls(PyObject*, PyObject*) {
    if (g_test_calls == nullptr) Py_RETURN_NONE;
    return PySequence_List(g_test_calls);
}

// {family: frozenset of kind numbers}: the C families the drain applies
// (effect_drain_core.h), effect_queue's *_KINDS constants.
PyObject* py_families(PyObject*, PyObject*) {
    struct Family {
        const char* name;
        bool (*in)(EffectKind);
    } const families[] = {{"damage", +[](EffectKind k) { return ed::is_damage(k); }},
                          {"stage", +[](EffectKind k) { return ed::is_stage(k); }},
                          {"nebula", +[](EffectKind k) { return ed::is_nebula(k); }},
                          {"radiation", +[](EffectKind k) { return ed::is_radiation(k); }},
                          {"cloak", +[](EffectKind k) { return ed::is_cloak(k); }},
                          {"subsystem_subject",
                           +[](EffectKind k) { return ed::is_subsystem_subject(k); }}};
    Owned out(PyDict_New());
    if (out.get() == nullptr) return nullptr;
    for (const Family& f : families) {
        Owned members(PyList_New(0));
        if (members.get() == nullptr) return nullptr;
        for (int i = 0; i < static_cast<int>(EffectKind::kCount); ++i) {
            if (!f.in(static_cast<EffectKind>(i))) continue;
            Owned n(PyLong_FromLong(i));
            if (n.get() == nullptr || PyList_Append(members.get(), n.get()) < 0) return nullptr;
        }
        Owned set(PyFrozenSet_New(members.get()));
        if (set.get() == nullptr || PyDict_SetItemString(out.get(), f.name, set.get()) < 0)
            return nullptr;
    }
    return out.release();
}

PyObject* py_install(PyObject*, PyObject* module) {
    if (main_first("effect_drain_install", "written") < 0) return nullptr;
    if (intern_all() < 0) return nullptr;
    Py_XSETREF(g_module, Py_NewRef(module));
    Py_RETURN_NONE;
}

// TEST-ONLY: the gone rule's ship for `sub`, the port above (the parity
// test's handle on it).
PyObject* py_test_owning_ship(PyObject*, PyObject* sub) {
    if (intern_all() < 0) return nullptr;
    return owning_ship(sub);
}

// effect_deliver_now(kind, *operands): the kind's delivery body acting NOW
// on the operands as a delivery receives them (objects; deliver_now).
PyObject* py_deliver_now(PyObject*, PyObject* args) {
    if (main_first("effect_deliver_now") < 0) return nullptr;  // before the parse
    if (PyTuple_GET_SIZE(args) < 1) {
        PyErr_SetString(PyExc_TypeError, "effect_deliver_now(kind, *operands)");
        return nullptr;
    }
    const long k = PyLong_AsLong(PyTuple_GET_ITEM(args, 0));
    if (k == -1 && PyErr_Occurred()) return nullptr;
    if (k < 0 || k >= static_cast<long>(EffectKind::kCount)) {
        PyErr_SetString(PyExc_ValueError, "effect_deliver_now: no such kind");
        return nullptr;
    }
    Owned ops(PyTuple_GetSlice(args, 1, PyTuple_GET_SIZE(args)));
    if (ops.get() == nullptr) return nullptr;
    if (deliver_now(static_cast<EffectKind>(k), ops.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"effect_deliver_now", cxx_errors::meth<&py_deliver_now>(), METH_VARARGS,
     "effect_deliver_now(kind, *operands): the kind's delivery acting now, "
     "outside any flush (a producer that does not defer; effect_drain.h)."},
    {"effect_deferring", cxx_errors::meth<&py_deferring>(), METH_NOARGS,
     "effect_queue.deferring(): a producer must append (post) rather than act."},
    {"effect_drain", cxx_errors::meth<&py_flush>(),
     METH_VARARGS | METH_KEYWORDS,
     "effect_queue.flush(boundary=True): deliver every queued entry (effect_drain.h)."},
    {"effect_boundary", cxx_errors::meth<&py_boundary>(), METH_NOARGS,
     "effect_queue.boundary(): THE TICK BOUNDARY, unless something defers: the flush, "
     "then the condition events (tickq_drain_conditions)."},
    {"effect_session_ended", cxx_errors::meth<&py_session_ended>(), METH_NOARGS,
     "effect_queue.session_ended(): a native session's end delivers what it appended "
     "(a non-boundary flush) unless something still defers."},
    {"effect_scope_enter", cxx_errors::meth<&py_scope_enter>(), METH_NOARGS,
     "effect_queue.scope()'s entry: the epoch it opened at."},
    {"effect_scope_exit", cxx_errors::meth<&py_scope_exit>(), METH_O,
     "effect_queue.scope()'s exit: True when it was the outermost (it flushes)."},
    {"effect_session_enter", cxx_errors::meth<&py_session_enter>(), METH_NOARGS,
     "effect_queue.session()'s entry (nothing defers): the epoch it opened at."},
    {"effect_session_exit", cxx_errors::meth<&py_session_exit>(), METH_O,
     "effect_queue.session()'s exit: False when a reset closed it already."},
    {"effect_reset", cxx_errors::meth<&py_reset>(), METH_NOARGS,
     "effect_queue.reset(): drop every queued and held entry, close every scope and "
     "session, zero the counts."},
    {"effect_counts", cxx_errors::meth<&py_counts>(), METH_NOARGS,
     "effect_queue.counts(): delivered, skipped_gone, failed, damage since the last reset."},
    {"effect_drain_state", cxx_errors::meth<&py_state>(), METH_NOARGS,
     "TEST READBACK: the drain's state (depth, sessions, draining, boundary, epoch, held "
     "and errors counts)."},
    {"effect_kind_families", cxx_errors::meth<&py_families>(), METH_NOARGS,
     "{family: frozenset of kind numbers}: damage, stage, nebula, radiation, cloak and "
     "subsystem_subject, as the drain applies them (effect_drain_core.h)."},
    {"effect_drain_set_test_body",
     cxx_errors::meth<&py_set_test_body>(),
     METH_FASTCALL,
     "TEST-ONLY: effect_drain_set_test_body(kind[, fn]) attaches a recording native "
     "body to `kind` (D5's seam; with fn, it then calls fn(*operands)); with no "
     "argument, detaches it (the production body it displaced comes back)."},
    {"effect_drain_set_delivery_log",
     cxx_errors::meth<&py_set_delivery_log>(),
     METH_FASTCALL,
     "TEST-ONLY: effect_drain_set_delivery_log([list or fn]) appends (kind name, operands) for "
     "every entry about to be delivered, native bodies included; no argument: off."},
    {"effect_drain_stub_deliveries",
     cxx_errors::meth<&py_stub_deliveries>(),
     METH_FASTCALL,
     "TEST-ONLY: effect_drain_stub_deliveries([fn]): every delivery, native bodies "
     "included, is fn(kind, operands) instead; no argument: off."},
    {"effect_drain_test_body_calls", cxx_errors::meth<&py_test_body_calls>(), METH_NOARGS,
     "TEST-ONLY: [(kind, operand 0, native context)] the test body recorded, or None "
     "when none is attached."},
    {"effect_drain_test_owning_ship", cxx_errors::meth<&py_test_owning_ship>(), METH_O,
     "TEST-ONLY: the gone rule's ship for a subsystem subject, the C port of "
     "ShipSubsystem._owning_ship (None: none found)."},
    {"effect_drain_install", cxx_errors::meth<&py_install>(), METH_O,
     "effect_drain_install(effect_queue): the module whose _DELIVER, _strict and _logger "
     "the drain reads at use."},
};

}  // namespace

bool deferring() { return ed::deferring(state()); }

std::uint64_t session_enter() { return ed::session_enter(state()); }

bool session_exit(std::uint64_t epoch) { return ed::session_exit(state(), epoch); }

// session_ended(): `if not deferring(): flush(boundary=False)`
// (effectdrain::session_ended, with flush's early out).
int session_ended() {
    if (main_first("effect_session_ended") < 0) return -1;  // before deferring()
    if (ed::deferring(state())) return 0;
    return flush(false);
}

int flush(bool boundary) {
    if (main_first() < 0) return -1;  // THREADS: before any state is read
    State& s = state();
    if (!s.draining && effect_queue().empty() && s.errors.empty()) return 0;
    if (need_module() < 0) return -1;
    Hooks h;
    return ed::flush(s, h, boundary);
}

int deliver_now(EffectKind k, PyObject* ops) {
    // Any kind, HIT_PRESENT included: a door like the flush (fix round 1 m1).
    if (main_first("effect_deliver_now") < 0) return -1;
    if (k == EffectKind::kCount || static_cast<int>(k) < 0) {
        PyErr_SetString(PyExc_ValueError, "effect_deliver_now: no such kind");
        return -1;
    }
    // The TEST-ONLY stub (effect_drain_stub_deliveries) sees a direct
    // delivery too, as a spy on the deleted direct call did; not again from
    // inside the stub's own call (it may deliver through here).
    if (g_stub_all != nullptr && !g_in_stub) {
        Owned fn(Py_NewRef(g_stub_all));
        const bool saved = g_in_stub;
        g_in_stub = true;
        Owned r(PyObject_CallFunction(fn.get(), "iO", static_cast<int>(k), ops));
        g_in_stub = saved;
        if (r.get() == nullptr) return -1;
        if (r.get() != Py_NotImplemented) return 0;
    }
    return deliver_body(k, ops);
}

void set_native_body(EffectKind kind, NativeBody body) {
    // Under an attached test body: the production body it will put back.
    if (static_cast<int>(kind) == g_test_kind)
        g_test_saved = body;
    else
        g_bodies[static_cast<int>(kind)] = body;
}

int install(PyObject* module) {
    if (intern_all() < 0) return -1;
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

}  // namespace dauntless::host::effect_drain
