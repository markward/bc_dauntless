// native/src/host/ai_ids.cc -- see ai_ids.h.
#include "ai_ids.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "object_ids.h"

#include <cmath>
#include <cstdint>
#include <new>
#include <unordered_map>

#include "combat_write_apply.h"
#include "instance_dict.h"
#include "native_base.h"

namespace dauntless::host::ai_ids {
namespace {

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

using IdMap = std::unordered_map<std::int64_t, std::int64_t>;  // id -> handle

enum Which : int { kAi = 0, kScript, kObjId, kMaps };

// A row's entries, for its forget: the id it was entered under, per map.
struct Rev {
    std::int64_t id[kMaps] = {0, 0, 0};
    bool has[kMaps] = {false, false, false};
};

// Heap-held, never destroyed (a lookup at interpreter teardown never meets
// a destroyed static). No Python object in them.
struct Maps {
    IdMap by_id[kMaps];
    std::unordered_map<std::int64_t, Rev> rev;  // handle -> its entries
};

Maps& maps() {
    static Maps* m = new Maps;
    return *m;
}

// ai_ids_install's arguments (strong references) and the interned names.
PyObject* g_ai_class = nullptr;
PyObject* s_next_id = nullptr;
PyObject* s_id = nullptr;
PyObject* s_obj_id = nullptr;

int intern_names() {
    if (s_next_id != nullptr) return 0;
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {{&s_next_id, "_next_id"}, {&s_id, "_id"}, {&s_obj_id, "_obj_id"}};
    for (auto& n : names) {
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    return 0;
}

// An id as a map key, as a dict compares keys: an int (a bool included)
// or an integral float in int64. 1 with *out set; 0 no such key (another
// hashable value, an int beyond int64: nothing is entered under it, our
// design: the ids are counter-made ints); -1 with an error (unhashable:
// TypeError, as the dict's).
int key_of(PyObject* o, std::int64_t* out) {
    if (PyLong_Check(o)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(o, &overflow);
        if (overflow != 0) return 0;
        if (v == -1 && PyErr_Occurred()) return -1;
        *out = v;
        return 1;
    }
    if (PyFloat_Check(o)) {
        const double d = PyFloat_AS_DOUBLE(o);
        if (std::isfinite(d) && d == std::floor(d) && d >= -9223372036854775808.0 &&
            d < 9223372036854775808.0) {
            *out = static_cast<std::int64_t>(d);
            return 1;
        }
        return 0;
    }
    return PyObject_Hash(o) == -1 ? -1 : 0;
}

// `obj`'s row handle (the one its native base carries, native_base.h), or
// -1 (no row). Never -2 (an error) since Task 5; callers keep the branch.
std::int64_t handle_of(PyObject* obj) { return native_base::handle_of(obj); }

// `obj`'s entry in map `w` under `key` (a value of the object's id field),
// naming its record. Every caller runs after the C __init__ made the record
// (C runtime phase 2 Task 17), so a record-less object is an engine bug:
// RuntimeError (the deferred entry of A+B review M-2 is gone with the
// deferred rows). 0, or -1 with an error set.
int bind(int w, PyObject* obj, PyObject* key) {
    std::int64_t k = 0;
    const int r = key_of(key, &k);
    if (r <= 0) return r;
    const std::int64_t h = handle_of(obj);
    if (h == -2) return -1;
    if (h < 0) {
        PyErr_Format(PyExc_RuntimeError, "a %.200s has no AI record to enter an id for",
                     Py_TYPE(obj)->tp_name);
        return -1;
    }
    try {
        Maps& m = maps();
        m.by_id[w][k] = h;
        Rev& rev = m.rev[h];
        rev.id[w] = k;
        rev.has[w] = true;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
    return 0;
}

// The object of map `w`'s entry under `key`: a new reference, or None. A
// dead entry is dropped (its handle never names a live row again).
PyObject* lookup(int w, PyObject* key) {
    std::int64_t k = 0;
    const int r = key_of(key, &k);
    if (r < 0) return nullptr;
    if (r == 0) Py_RETURN_NONE;
    IdMap& map = maps().by_id[w];
    auto it = map.find(k);
    if (it == map.end()) Py_RETURN_NONE;
    PyObject* o = rowobj::get(it->second);
    if (o != nullptr) return o;
    map.erase(it);
    Py_RETURN_NONE;
}

PyObject* ai_id_init(PyObject*, PyObject* node) {
    if (g_ai_class == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "ai_ids_install has not run (engine.appc.ai does it)");
        return nullptr;
    }
    // ai._id = ArtificialIntelligence._next_id
    Ref v(PyObject_GetAttr(g_ai_class, s_next_id));
    if (!v || PyObject_SetAttr(node, s_id, v.get()) < 0) return nullptr;
    // ArtificialIntelligence._next_id += 1
    {
        Ref cur(PyObject_GetAttr(g_ai_class, s_next_id));
        if (!cur) return nullptr;
        Ref one(PyLong_FromLong(1));
        if (!one) return nullptr;
        Ref next(PyNumber_InPlaceAdd(cur.get(), one.get()));
        if (!next || PyObject_SetAttr(g_ai_class, s_next_id, next.get()) < 0)
            return nullptr;
    }
    if (bind(kAi, node, v.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

}  // namespace

int condition_id_init(PyObject* cond) {
    if (g_ai_class == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "ai_ids_install has not run (engine.appc.ai does it)");
        return -1;
    }
    // cond._obj_id = the next id from THE COUNTER (object_ids.h; C runtime
    // phase 2 Task 8 fix round 1: it was next(ids._counter), read at call
    // time).
    Ref v(object_ids::next_id());
    if (!v) return -1;
    if (PyObject_SetAttr(cond, s_obj_id, v.get()) < 0) return -1;
    return bind(kObjId, cond, v.get());
}

PyObject* object_id_lookup(PyObject* key) {
    if (intern_names() < 0) return nullptr;
    return lookup(kObjId, key);
}

int forget_obj_id(PyObject* key) {
    std::int64_t k = 0;
    const int r = key_of(key, &k);
    if (r < 0) return -1;
    if (r > 0) maps().by_id[kObjId].erase(k);
    return 0;
}

void clear_obj_ids() { maps().by_id[kObjId].clear(); }

namespace {

PyObject* condition_script_id_bind(PyObject*, PyObject* cond) {
    if (intern_names() < 0) return nullptr;
    Ref v(PyObject_GetAttr(cond, s_obj_id));
    if (!v || bind(kScript, cond, v.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* ai_by_id(PyObject*, PyObject* key) { return lookup(kAi, key); }

PyObject* condition_script_by_id(PyObject*, PyObject* key) {
    return lookup(kScript, key);
}

PyObject* condition_by_obj_id(PyObject*, PyObject* key) {
    return lookup(kObjId, key);
}

PyObject* condition_obj_id_forget(PyObject*, PyObject* key) {
    if (forget_obj_id(key) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* condition_obj_ids_clear(PyObject*, PyObject*) {
    clear_obj_ids();
    Py_RETURN_NONE;
}

PyObject* sizes(PyObject*, PyObject*) {
    const Maps& m = maps();
    return Py_BuildValue("(nnnn)", static_cast<Py_ssize_t>(m.by_id[kAi].size()),
                         static_cast<Py_ssize_t>(m.by_id[kScript].size()),
                         static_cast<Py_ssize_t>(m.by_id[kObjId].size()),
                         static_cast<Py_ssize_t>(m.rev.size()));
}

PyObject* install_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyType_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "ai_ids_install(ai_class)");
        return nullptr;
    }
    if (intern_names() < 0) return nullptr;
    Py_XSETREF(g_ai_class, Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ai_ids_install", cxx_errors::meth<&install_fn>(),
     METH_FASTCALL,
     "ai_ids_install(ai_class): ArtificialIntelligence, whose _next_id is "
     "read at call time (ai_ids.h)."},
    {"ai_id_init", cxx_errors::meth<&ai_id_init>(), METH_O,
     "ai_id_init(node): node._id from ArtificialIntelligence._next_id, the "
     "counter advanced, the id entered (ai_ids.h)."},
    {"condition_script_id_bind", cxx_errors::meth<&condition_script_id_bind>(), METH_O,
     "condition_script_id_bind(cond): cond._obj_id entered for "
     "ConditionScript_GetByID (ai_ids.h)."},
    {"ai_by_id", cxx_errors::meth<&ai_by_id>(), METH_O, "ai_by_id(id): the AI node, or None."},
    {"condition_script_by_id", cxx_errors::meth<&condition_script_by_id>(), METH_O,
     "condition_script_by_id(id): the ConditionScript, or None."},
    {"condition_by_obj_id", cxx_errors::meth<&condition_by_obj_id>(), METH_O,
     "condition_by_obj_id(id): the condition entered under its object id, or "
     "None."},
    {"condition_obj_id_forget", cxx_errors::meth<&condition_obj_id_forget>(), METH_O,
     "condition_obj_id_forget(id): the object-id entry gone (ids.unregister)."},
    {"condition_obj_ids_clear", cxx_errors::meth<&condition_obj_ids_clear>(), METH_NOARGS,
     "condition_obj_ids_clear(): every object-id entry gone (ids.clear_weak)."},
    {"ai_ids_sizes", cxx_errors::meth<&sizes>(), METH_NOARGS,
     "ai_ids_sizes() -> (ai, script, object id, rows): the maps' entry counts "
     "(tests: bounded by the live rows)."},
};

}  // namespace

void forget_row(std::int64_t h) {
    Maps& m = maps();
    auto it = m.rev.find(h);
    if (it == m.rev.end()) return;
    for (int w = 0; w < kMaps; ++w) {
        if (!it->second.has[w]) continue;
        IdMap& map = m.by_id[w];
        auto e = map.find(it->second.id[w]);
        if (e != map.end() && e->second == h) map.erase(e);
    }
    m.rev.erase(it);
}

int node_id_init(PyObject* node) {
    if (intern_names() < 0) return -1;
    Ref r(ai_id_init(nullptr, node));
    return r ? 0 : -1;
}

int script_id_bind(PyObject* cond) {
    Ref r(condition_script_id_bind(nullptr, cond));
    return r ? 0 : -1;
}

PyObject* script_by_id(PyObject* key) {
    if (intern_names() < 0) return nullptr;
    return lookup(kScript, key);
}

void clear_all() {
    Maps& m = maps();
    for (IdMap& map : m.by_id) map.clear();
    m.rev.clear();
}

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

}  // namespace dauntless::host::ai_ids
