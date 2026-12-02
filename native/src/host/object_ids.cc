// THE OBJECT ID REGISTRY: object_ids.h is the authority.

#include "object_ids.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "ai_ids.h"
#include "debris_chunks.h"
#include "method_table.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "store_offmain.h"  // THE main-thread test

#include <stdexcept>

#include "dauntless/combat/mirror.h"

#include <cstdint>
#include <vector>

namespace dauntless::host::object_ids {

namespace {

std::int64_t g_next = 1;        // THE COUNTER: the next id handed out
PyObject* g_strong = nullptr;   // THE STRONG TABLE: dict id -> object
PyObject* g_weak = nullptr;     // THE WEAK TABLE: dict id -> weakref
PyObject* s_obj_id = nullptr;
PyObject* s_dict = nullptr;
PyObject* s_children = nullptr;
PyObject* s_get_obj_id = nullptr;

int ensure() {
    if (g_strong == nullptr && (g_strong = PyDict_New()) == nullptr) return -1;
    if (g_weak == nullptr && (g_weak = PyDict_New()) == nullptr) return -1;
    struct Name {
        PyObject** slot;
        const char* text;
    };
    for (Name n : {Name{&s_obj_id, "_obj_id"}, Name{&s_dict, "__dict__"},
                   Name{&s_children, "_children"}, Name{&s_get_obj_id, "GetObjID"}}) {
        if (*n.slot == nullptr && (*n.slot = PyUnicode_InternFromString(n.text)) == nullptr)
            return -1;
    }
    return 0;
}

// dict.pop(key, None): a NEW reference (None when absent), or nullptr.
PyObject* pop(PyObject* d, PyObject* key) {
    PyObject* v = PyDict_GetItemWithError(d, key);  // borrowed
    if (v == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    Py_INCREF(v);
    if (PyDict_DelItem(d, key) < 0) {
        Py_DECREF(v);
        return nullptr;
    }
    return v;
}

// The weak entry's callback (the deleted `_weak_entry`'s `_gone`): `self` is
// the id; the entry goes only if it is still this weakref.
PyObject* gone(PyObject* key, PyObject* ref) {
    if (g_weak == nullptr) Py_RETURN_NONE;
    PyObject* cur = PyDict_GetItemWithError(g_weak, key);  // borrowed
    if (cur == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    if (cur == ref && PyDict_DelItem(g_weak, key) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_gone_def = {"_gone", cxx_errors::meth<&gone>(), METH_O,
                          "THE WEAK TABLE's entry callback (object_ids.h)."};

// A weak table entry for `obj` under `key` that removes itself when `obj`
// is freed: a NEW reference, or nullptr.
PyObject* weak_entry(PyObject* obj, PyObject* key) {
    PyObject* cb = PyCFunction_New(&g_gone_def, key);
    if (cb == nullptr) return nullptr;
    PyObject* ref = PyWeakref_NewRef(obj, cb);
    Py_DECREF(cb);
    return ref;
}

// THE FINDABLE WRITE (object_ids.h): whether `obj`'s id resolves to it NOW,
// written to its row. Nothing for an object with no row handle; a stale or
// non-Object handle raises the mirror's ValueError, as every row write
// does. 0, or -1 with the error. Main thread.
int write_findable(PyObject* obj) {
    namespace cb = dauntless::combat;
    if (native_base::handle_of(obj) < 0) return 0;
    PyObject* id = obj_id(obj);  // as native code calls it; may run Python
    if (id == nullptr) return -1;
    PyObject* found = get_object_by_id(id);
    Py_DECREF(id);
    if (found == nullptr) return -1;
    const bool findable = found == obj;
    Py_DECREF(found);
    // The handle read AFTER the calls above (they may run Python).
    const std::int64_t h = native_base::handle_of(obj);
    if (h < 0) return 0;
    try {
        cb::mirror().set_obj_id_findable(h, findable);
    } catch (const std::invalid_argument& e) {
        PyErr_SetString(PyExc_ValueError, e.what());
        return -1;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    return 0;
}

// `obj` left (unregister) or rejoined (register) the strong table: its
// Object row's obj_id lookup follows (the deleted native_combat
// `_obj_id_findable`, the hook this file called). The thread FIRST after
// the row test: off the main thread (a finalizer run there) the write is
// recorded for the main thread's drain (offmain_queue.h Findable), which
// re-reads the registry then. 0, or -1 with the error.
int findable_changed(PyObject* obj) {
    namespace cb = dauntless::combat;
    if (native_base::handle_of(obj, cb::Kind::Object) < 0) return 0;
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main == 0) return offmain_queue::push(offmain_queue::Kind::Findable, obj);
    return write_findable(obj);
}

PyObject* dict_values(PyObject* d) {
    // `d.copy().values()`: the copy runs in C with no per-entry allocation,
    // so no collection (whose finalizers register or unregister ids) can
    // change the table mid-copy (tests/unit/test_release_ids_gc.py).
    PyObject* copy = PyDict_Copy(d);
    if (copy == nullptr) return nullptr;
    PyObject* out = PyDict_Values(copy);
    Py_DECREF(copy);
    return out;
}

PyObject* dict_items(PyObject* d) {
    PyObject* copy = PyDict_Copy(d);
    if (copy == nullptr) return nullptr;
    PyObject* out = PyDict_Items(copy);
    Py_DECREF(copy);
    return out;
}

// ── TGObject.__init__ ───────────────────────────────────────────────────────

// `self._obj_id = next(_counter); _registry[self._obj_id] = self`.
PyObject* tgobject_init(PyObject* self, PyObject*) {
    if (ensure() < 0) return nullptr;
    PyObject* v = next_id();
    if (v == nullptr) return nullptr;
    int rc = PyObject_SetAttr(self, s_obj_id, v);
    if (rc == 0) rc = PyDict_SetItem(g_strong, v, self);
    Py_DECREF(v);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_init_def = {
    "__init__", cxx_errors::meth<&tgobject_init>(), METH_NOARGS,
    "TGObject.__init__(self): the next id from THE COUNTER, entered in THE "
    "STRONG TABLE (native/src/host/object_ids.h)."};

// ── The module functions ────────────────────────────────────────────────────

PyObject* py_install_tgobject(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "ids_install_tgobject(TGObject)");
        return nullptr;
    }
    if (ensure() < 0) return nullptr;
    PyObject* d = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &g_init_def);
    if (d == nullptr) return nullptr;
    const int rc = PyObject_SetAttrString(cls, "__init__", d);
    Py_DECREF(d);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_allocate(PyObject*, PyObject*) { return next_id(); }

PyObject* py_get(PyObject*, PyObject* obj_id) {
    if (ensure() < 0) return nullptr;
    return get_object_by_id(obj_id);
}

PyObject* py_unregister(PyObject*, PyObject* obj_id) {
    if (ensure() < 0 || unregister(obj_id) < 0) return nullptr;
    Py_RETURN_NONE;
}

// register(obj): `_registry[obj.GetObjID()] = obj`, then THE FINDABLE WRITE.
PyObject* py_register(PyObject*, PyObject* obj) {
    if (ensure() < 0) return nullptr;
    PyObject* id = obj_id(obj);  // as native code calls it
    if (id == nullptr) return nullptr;
    const int rc = PyDict_SetItem(g_strong, id, obj);
    Py_DECREF(id);
    if (rc < 0 || findable_changed(obj) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ids_clear_weak(): the weak table and the conditions' object-id entries.
PyObject* py_clear_weak(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    PyDict_Clear(g_weak);
    // The conditions' map, its C function (ai_ids.h; Ruling OVR-1 option A:
    // a patch of the binding is seen by Python callers only).
    ai_ids::clear_obj_ids();
    Py_RETURN_NONE;
}

// hold_weakly(obj): its strong entry, if any, becomes a weak one.
PyObject* py_hold_weakly(PyObject*, PyObject* obj) {
    if (ensure() < 0) return nullptr;
    PyObject* id = obj_id(obj);  // as native code calls it
    if (id == nullptr) return nullptr;
    PyObject* was = pop(g_strong, id);
    int rc = was == nullptr ? -1 : 0;
    if (rc == 0 && was != Py_None) {
        PyObject* ref = weak_entry(obj, id);
        rc = ref == nullptr ? -1 : PyDict_SetItem(g_weak, id, ref);
        Py_XDECREF(ref);
    }
    Py_XDECREF(was);
    Py_DECREF(id);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// hold_tree_weakly(roots): each widget of the deleted subtree, and its
// descendants (`_children`), held weakly from now on. `roots` may hold the
// (child, x, y) tuples TGPane keeps. The deleted body's walk: a stack
// popped from the end, `id()`s seen, the instance dict read in place.
PyObject* py_hold_tree_weakly(PyObject*, PyObject* roots) {
    if (ensure() < 0) return nullptr;
    PyObject* stack = PySequence_List(roots);
    if (stack == nullptr) return nullptr;
    PyObject* seen = PySet_New(nullptr);
    if (seen == nullptr) {
        Py_DECREF(stack);
        return nullptr;
    }
    int rc = 0;
    while (rc == 0 && PyList_GET_SIZE(stack) > 0) {
        const Py_ssize_t n = PyList_GET_SIZE(stack);
        PyObject* w = Py_NewRef(PyList_GET_ITEM(stack, n - 1));
        if (PyList_SetSlice(stack, n - 1, n, nullptr) < 0) {
            Py_DECREF(w);
            rc = -1;
            break;
        }
        if (PyTuple_CheckExact(w)) {  // `w[0] if w else None`
            PyObject* first = PyTuple_GET_SIZE(w) ? PyTuple_GET_ITEM(w, 0) : Py_None;
            Py_SETREF(w, Py_NewRef(first));
        }
        // d = getattr(w, "__dict__", None)
        PyObject* d = PyObject_GetAttr(w, s_dict);
        if (d == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
                Py_DECREF(w);
                rc = -1;
                break;
            }
            PyErr_Clear();
        }
        PyObject* addr = d != nullptr && d != Py_None ? PyLong_FromVoidPtr(w) : nullptr;
        int skip = d == nullptr || d == Py_None;
        if (!skip) {
            if (addr == nullptr) rc = -1;
            else {
                skip = PySet_Contains(seen, addr);
                if (skip < 0) rc = -1;
                else if (!skip && PySet_Add(seen, addr) < 0) rc = -1;
            }
        }
        if (rc == 0 && !skip) {
            // obj_id = d.get("_obj_id")
            PyObject* oid = PyObject_CallMethod(d, "get", "O", s_obj_id);
            if (oid == nullptr) rc = -1;
            else if (oid != Py_None) {
                PyObject* cur = PyDict_GetItemWithError(g_strong, oid);  // borrowed
                if (cur == nullptr && PyErr_Occurred()) rc = -1;
                else if (cur == w) {
                    PyObject* ref = weak_entry(w, oid);
                    if (ref == nullptr || PyDict_DelItem(g_strong, oid) < 0 ||
                        PyDict_SetItem(g_weak, oid, ref) < 0)
                        rc = -1;
                    Py_XDECREF(ref);
                }
            }
            Py_XDECREF(oid);
            if (rc == 0) {
                // children = d.get("_children"); if children: stack.extend
                PyObject* ch = PyObject_CallMethod(d, "get", "O", s_children);
                if (ch == nullptr) rc = -1;
                else {
                    const int t = PyObject_IsTrue(ch);
                    if (t < 0) rc = -1;
                    else if (t) {
                        PyObject* r = PyObject_CallMethod(stack, "extend", "O", ch);
                        if (r == nullptr) rc = -1;
                        Py_XDECREF(r);
                    }
                    Py_DECREF(ch);
                }
            }
        }
        Py_XDECREF(addr);
        Py_XDECREF(d);
        Py_DECREF(w);
    }
    Py_DECREF(seen);
    Py_DECREF(stack);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── The table views (the engine's scans; tests) ─────────────────────────────

PyObject* py_strong_get(PyObject*, PyObject* obj_id) {
    if (ensure() < 0) return nullptr;
    PyObject* v = PyDict_GetItemWithError(g_strong, obj_id);
    if (v == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return Py_NewRef(v);
}

PyObject* py_strong_objects(PyObject*, PyObject*) { return strong_objects(); }

PyObject* py_strong_items(PyObject*, PyObject*) { return strong_items(); }

PyObject* py_strong_ids(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    return PyDict_Keys(g_strong);
}

PyObject* py_strong_count(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    return PyLong_FromSsize_t(PyDict_GET_SIZE(g_strong));
}

PyObject* py_strong_pop(PyObject*, PyObject* obj_id) {
    if (ensure() < 0) return nullptr;
    return pop(g_strong, obj_id);
}

PyObject* py_strong_clear(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    PyDict_Clear(g_strong);
    Py_RETURN_NONE;
}

PyObject* py_weak_ids(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    return PyDict_Keys(g_weak);
}

PyObject* py_weak_count(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    return PyLong_FromSsize_t(PyDict_GET_SIZE(g_weak));
}

PyObject* py_weak_ref(PyObject*, PyObject* obj_id) {
    if (ensure() < 0) return nullptr;
    PyObject* v = PyDict_GetItemWithError(g_weak, obj_id);
    if (v == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return Py_NewRef(v);
}

PyObject* py_weak_put(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ids_weak_put(obj_id, ref)");
        return nullptr;
    }
    if (ensure() < 0) return nullptr;
    if (args[1] == Py_None) {
        PyObject* was = pop(g_weak, args[0]);
        if (was == nullptr) return nullptr;
        Py_DECREF(was);
        Py_RETURN_NONE;
    }
    if (PyDict_SetItem(g_weak, args[0], args[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

// The weak table's live referents, in its order (tests' leak scans).
PyObject* py_weak_objects(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    PyObject* refs = dict_values(g_weak);
    if (refs == nullptr) return nullptr;
    PyObject* out = PyList_New(0);
    for (Py_ssize_t i = 0; out != nullptr && i < PyList_GET_SIZE(refs); ++i) {
        PyObject* o = PyObject_CallNoArgs(PyList_GET_ITEM(refs, i));
        if (o == nullptr) {
            Py_CLEAR(out);
            break;
        }
        if (o != Py_None && PyList_Append(out, o) < 0) Py_CLEAR(out);
        Py_DECREF(o);
    }
    Py_DECREF(refs);
    return out;
}

PyObject* py_peek_next(PyObject*, PyObject*) { return PyLong_FromLongLong(g_next); }

PyObject* py_set_next(PyObject*, PyObject* v) {
    const long long n = PyLong_AsLongLong(v);
    if (n == -1 && PyErr_Occurred()) return nullptr;
    g_next = n;
    Py_RETURN_NONE;
}

// ids_snapshot() -> (next, strong copy, weak copy); ids_restore(snapshot):
// a test's whole-registry save and restore.
PyObject* py_snapshot(PyObject*, PyObject*) {
    if (ensure() < 0) return nullptr;
    return Py_BuildValue("(LNN)", static_cast<long long>(g_next), PyDict_Copy(g_strong),
                         PyDict_Copy(g_weak));
}

PyObject* py_restore(PyObject*, PyObject* snap) {
    long long n;
    PyObject *strong, *weak;
    if (!PyArg_ParseTuple(snap, "LO!O!:ids_restore", &n, &PyDict_Type, &strong, &PyDict_Type,
                          &weak))
        return nullptr;
    if (ensure() < 0) return nullptr;
    PyDict_Clear(g_strong);
    PyDict_Clear(g_weak);
    if (PyDict_Update(g_strong, strong) < 0 || PyDict_Update(g_weak, weak) < 0) return nullptr;
    g_next = n;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"ids_install_tgobject", cxx_errors::meth<&py_install_tgobject>(), METH_O,
     "ids_install_tgobject(TGObject): its C __init__ (object_ids.h)."},
    {"ids_allocate", cxx_errors::meth<&py_allocate>(), METH_NOARGS,
     "ids_allocate() -> int: the next id, no TGObject made (no Python name: the deleted "
     "ids.allocate_id)."},
    {"ids_get_object_by_id", cxx_errors::meth<&py_get>(), METH_O,
     "ids_get_object_by_id(id): the object, or None (ids.get_object_by_id)."},
    {"ids_unregister", cxx_errors::meth<&py_unregister>(), METH_O,
     "ids_unregister(id): out of both tables (ids.unregister)."},
    {"ids_register", cxx_errors::meth<&py_register>(), METH_O,
     "ids_register(obj): back in the strong table (ids.register)."},
    {"ids_clear_weak", cxx_errors::meth<&py_clear_weak>(), METH_NOARGS,
     "ids_clear_weak(): every weakly held entry gone, the conditions' object ids too (no "
     "Python name: the deleted ids.clear_weak)."},
    {"ids_hold_weakly", cxx_errors::meth<&py_hold_weakly>(), METH_O,
     "ids_hold_weakly(obj): its strong entry becomes weak (ids.hold_weakly)."},
    {"ids_hold_tree_weakly", cxx_errors::meth<&py_hold_tree_weakly>(), METH_O,
     "ids_hold_tree_weakly(roots): a deleted UI subtree held weakly "
     "(ids.hold_tree_weakly)."},
    {"ids_strong_get", cxx_errors::meth<&py_strong_get>(), METH_O,
     "ids_strong_get(id): the strongly held object, or None."},
    {"ids_strong_objects", cxx_errors::meth<&py_strong_objects>(), METH_NOARGS,
     "ids_strong_objects(): the strong table's objects, in order (a copy)."},
    {"ids_strong_items", cxx_errors::meth<&py_strong_items>(), METH_NOARGS,
     "ids_strong_items(): the strong table's (id, object) pairs, in order."},
    {"ids_strong_ids", cxx_errors::meth<&py_strong_ids>(), METH_NOARGS, "ids_strong_ids(): its ids, in order."},
    {"ids_strong_count", cxx_errors::meth<&py_strong_count>(), METH_NOARGS, "ids_strong_count(): its size."},
    {"ids_strong_pop", cxx_errors::meth<&py_strong_pop>(), METH_O,
     "ids_strong_pop(id): TEST ONLY: the raw pop (no findable write), the object or None."},
    {"ids_strong_clear", cxx_errors::meth<&py_strong_clear>(), METH_NOARGS,
     "ids_strong_clear(): TEST ONLY: the strong table emptied (the per-test reset)."},
    {"ids_weak_ids", cxx_errors::meth<&py_weak_ids>(), METH_NOARGS, "ids_weak_ids(): the weak table's ids."},
    {"ids_weak_count", cxx_errors::meth<&py_weak_count>(), METH_NOARGS, "ids_weak_count(): its size."},
    {"ids_weak_ref", cxx_errors::meth<&py_weak_ref>(), METH_O,
     "ids_weak_ref(id): TEST ONLY: the weak entry (a weakref), or None."},
    {"ids_weak_put", cxx_errors::meth<&py_weak_put>(), METH_FASTCALL,
     "ids_weak_put(id, ref | None): TEST ONLY: a raw weak entry set (None: popped)."},
    {"ids_weak_objects", cxx_errors::meth<&py_weak_objects>(), METH_NOARGS,
     "ids_weak_objects(): the weak table's live objects, in order."},
    {"ids_peek_next", cxx_errors::meth<&py_peek_next>(), METH_NOARGS,
     "ids_peek_next(): TEST ONLY: the id the counter hands out next."},
    {"ids_set_next", cxx_errors::meth<&py_set_next>(), METH_O,
     "ids_set_next(n): TEST ONLY: the counter's next id (the `_counter` seam)."},
    {"ids_snapshot", cxx_errors::meth<&py_snapshot>(), METH_NOARGS,
     "ids_snapshot(): TEST ONLY: (next, strong copy, weak copy)."},
    {"ids_restore", cxx_errors::meth<&py_restore>(), METH_O, "ids_restore(snapshot): TEST ONLY."},
    {nullptr, nullptr, 0, nullptr},
};


}  // namespace

PyObject* next_id() {
    if (g_next == INT64_MAX) {
        PyErr_SetString(PyExc_OverflowError, "object ids: the counter is exhausted");
        return nullptr;
    }
    return PyLong_FromLongLong(g_next++);
}

PyObject* get_object_by_id(PyObject* obj_id) {
    if (ensure() < 0) return nullptr;
    PyObject* obj = PyDict_GetItemWithError(g_strong, obj_id);  // borrowed
    if (obj == nullptr && PyErr_Occurred()) return nullptr;
    if (obj != nullptr && obj != Py_None) return Py_NewRef(obj);
    PyObject* ref = PyDict_GetItemWithError(g_weak, obj_id);  // borrowed
    if (ref == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        // A condition (not a TGObject): the native object-id map's answer.
        return ai_ids::object_id_lookup(obj_id);
    }
    Py_INCREF(ref);
    PyObject* o = PyObject_CallNoArgs(ref);
    Py_DECREF(ref);
    if (o == nullptr) return nullptr;
    if (o == Py_None) {
        // The referent already collected: the dead entry goes.
        PyObject* was = pop(g_weak, obj_id);
        if (was == nullptr) {
            Py_DECREF(o);
            return nullptr;
        }
        Py_DECREF(was);
    }
    return o;
}

int unregister(PyObject* obj_id) {
    if (ensure() < 0) return -1;
    PyObject* obj = pop(g_strong, obj_id);
    if (obj == nullptr) return -1;
    PyObject* weak = pop(g_weak, obj_id);
    if (weak == nullptr) {
        Py_DECREF(obj);
        return -1;
    }
    int rc = 0;
    if (weak == Py_None && obj == Py_None) {
        // Neither table held it: a condition's entry goes from the native
        // id map, through its C function (ai_ids.h; Ruling OVR-1 option A).
        rc = ai_ids::forget_obj_id(obj_id);
    }
    Py_DECREF(weak);
    if (rc == 0 && obj != Py_None) rc = findable_changed(obj);
    Py_DECREF(obj);
    return rc;
}

PyObject* strong_objects() {
    if (ensure() < 0) return nullptr;
    return dict_values(g_strong);
}

PyObject* strong_items() {
    if (ensure() < 0) return nullptr;
    return dict_items(g_strong);
}

namespace {

// object_ids.h AT INTERPRETER EXIT: both tables emptied (the deleted
// `_registry`'s module teardown), the interpreter still alive.
PyObject* release_at_exit(PyObject*, PyObject*) {
    if (g_strong != nullptr) PyDict_Clear(g_strong);
    if (g_weak != nullptr) PyDict_Clear(g_weak);
    Py_RETURN_NONE;
}

PyMethodDef g_release_at_exit = {"_ids_release_at_exit", cxx_errors::meth<&release_at_exit>(), METH_NOARGS,
                                 "Empty the object id tables (atexit; object_ids.h)."};

}  // namespace

int install(PyObject* module) {
    if (ensure() < 0) return -1;
    offmain_queue::set_apply(offmain_queue::Kind::Findable, &write_findable);
    if (PyModule_AddFunctions(module, kDefs) < 0) return -1;
    PyObject* at_exit = PyCFunction_NewEx(&g_release_at_exit, nullptr, nullptr);
    if (at_exit == nullptr) return -1;
    PyObject* atexit = PyImport_ImportModule("atexit");
    PyObject* r = atexit == nullptr ? nullptr
                                    : PyObject_CallMethod(atexit, "register", "O", at_exit);
    Py_XDECREF(atexit);
    Py_DECREF(at_exit);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

PyObject* obj_id(PyObject* o) {
    if (debris_chunks::is_chunk(o)) return debris_chunks::get_obj_id(o, nullptr);
    if (const method_table::Entry* e = method_table::resolve_fixed(o, "GetObjID"))
        return method_table::call_fixed0(*e, o);
    if (ensure() < 0) return nullptr;
    if (native_base::check(o)) return PyObject_GetAttr(o, s_obj_id);  // the SLOT body
    return PyObject_CallMethodNoArgs(o, s_get_obj_id);
}

}  // namespace dauntless::host::object_ids
