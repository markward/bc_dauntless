// native/src/host/getters_owned.cc -- the owned and dict field reads (Stage
// 4b Task 3); see method_getters.h. Split out of method_getters.cc (Stage 4d
// Task 6).
#include "getters_internal.h"

#include "combat_write_apply.h"  // rowobj: kRef resolves a handle
#include "owned_descr.h"         // read-your-writes: pending_off_main

#include <array>
#include <cstdint>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <vector>

namespace dauntless::host::method_getters::detail {

// ── Owned and dict field reads (Stage 4b Task 3; Tasks 4-5 reuse) ─────────
// `self.<field>` for the engine's mirrored fields, read in C exactly as the
// field's descriptor reads it (spec 4b §2.2; recon §0):
//
// * kDict: a NativeField-family field (NativeField, NativeRefField,
//   NativeMountRefField, PresenceField, ...): no __get__, the instance dict
//   is the truth; a dict miss is the descriptor object itself (generic
//   attribute lookup).
// * kRef: OwnedRef, or OwnedMountRef which reads as it does (Stage 7b
//   Task 1; built while the Q5 rule read B, kept under the A ruling as a
//   kind available to the C getters: spec 2026-11-18 §3.2 Outcome), its
//   `_get_slow` replicated: `_nslot` ->
//   the row's ref -> a handle's object (THE ROW OBJECT TABLE, rowobj; None
//   for a collected one) or None for -1; a -2 (the referent the row cannot
//   name, held in `<name>_keep`) is the descriptor's own read
//   (PyObject_GetAttr); a stale handle falls through to the dict, then
//   `_off_row` (PyObject_GetAttr), as the descriptor does.
// * kScalar / kPoint / kOptTuple: OwnedScalar, OwnedPoint, OwnedOptTuple,
//   whose __get__ (native_combat.OwnedField.__get__ / _off_row,
//   _OwnedAggregate.__get__, OwnedPoint._off_row / _read,
//   OwnedOptTuple._read) is replicated in order: `_nslot` in the dict -> the
//   row (a stale handle, the mirror's ValueError, falls through) -> the dict
//   -> `_off_row`: AttributeError(name), or None for an optional point never
//   set. No mirror flag is read: an object has `_nslot` only while its row
//   is pushed (Stage 7a D1, spec §2.2), so the descriptor tests none.
// * kGetSet: a getset descriptor (an object's `__dict__`); only the class
//   fact is used.
// * kRefList (Stage 7b): an OwnedRefList; owned_ref_list_row gives its
//   row handle where the fast replica applies (the child getters read the
//   ids themselves and leave every case the descriptor's read decides --
//   a -2 member, its side list, a tidy -- to the Python body).
// * kPresence (Stage 7c Task 2): an OwnedKeptPresence (OwnedKept._get_slow),
//   read as `is not None`: the row's presence int while the object keeps
//   exactly what it implies (presence 1 with `<name>_keep` in the dict,
//   presence 0 without); a stale handle falls through to the dict; every
//   other case (the keep missing or left over: the descriptor raises or
//   drops it) is the descriptor's own read.
//
// THE FAST PATH (our design) is taken only where it is provably the same
// answer and runs no Python code at all: the receiver's type resolves
// __getattribute__ to object's and the field's name to EXACTLY the
// descriptor resolved from its owner class (identity; decided per type
// version, the 4a mechanism, never per call), the descriptor is of the kind
// replicated (checked once, at resolve), the instance dict is built and
// holds only exact-str keys, and `_nslot` is absent or an exact int within
// int64. Anything else is
// PyObject_GetAttr(self, name), which runs the descriptor itself. A type
// whose MRO puts another object under the name (Torpedo's `_radius`
// property, a test's shadowing class) therefore takes the generic read; an
// override of a METHOD is never checked here (the getter is the method).
//
// Every outcome of the fast replica that is not a value -- the
// descriptor's AttributeError (a field never set, an unset row point), its
// TypeError for a state-2 point, a mirror failure -- is handed to
// PyObject_GetAttr instead, which runs the descriptor itself: the fast
// replica ran no Python, so the re-read is unobservable, and the error is
// then exactly Python's (its __context__, and what follows it: a class with
// a __getattr__ of its own, TGModelProperty's, runs it; an engine object has
// none since Stage 4d, so its AttributeError stands).
//
// Each read returns what the descriptor returned, in the form that avoids an
// allocation on the row path: 1 = the row's value (in *row / xyz / *vals);
// 0 = a Python object (*obj, a new reference); -1 = an error is set.

// A new reference to `obj.<attr>` (attr a C string), or nullptr.
PyObject* attr_of(PyObject* obj, const char* attr) { return PyObject_GetAttrString(obj, attr); }

// Resolve `f` once: its name, the owner's descriptor, and whether the kind
// matches what the replica copies (else state 2: every read is generic).
// 0 ok, -1 with an error (an import or lookup failed; tried again next time).
int resolve_field(FieldRef& f) {
    if (f.state != 0) return 0;
    PyObject* name = PyUnicode_InternFromString(f.name);
    if (name == nullptr) return -1;
    PyObject* mod = PyImport_ImportModule(f.module);
    PyObject* owner = mod ? attr_of(mod, f.owner) : nullptr;
    Py_XDECREF(mod);
    PyObject* nc = owner ? PyImport_ImportModule("engine.appc.native_combat") : nullptr;
    if (nc == nullptr) {
        Py_XDECREF(owner);
        Py_DECREF(name);
        return -1;
    }
    int ok = -1;
    int usable = 0;
    PyObject* descr = nullptr;
    cb::Field fid{};
    ScalarType scalar = ScalarType::kFloat;
    bool optional = false;
    PyObject* keep = nullptr;  // kPresence (strong)
    do {
        if (!PyType_Check(owner)) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s is not a class", f.module,
                         f.owner);
            break;
        }
        // The owner's MRO (no Python runs; no error set).
        descr = _PyType_Lookup(reinterpret_cast<PyTypeObject*>(owner), name);
        if (descr == nullptr) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s has no %s", f.module,
                         f.owner, f.name);
            break;
        }
        Py_INCREF(descr);
        if (f.kind == FieldKind::kGetSet) {
            usable = Py_IS_TYPE(descr, &PyGetSetDescr_Type);
            ok = 0;
            break;
        }
        if (f.kind == FieldKind::kDict) {
            PyObject* base = attr_of(nc, "NativeField");
            if (base == nullptr) break;
            const int is = PyObject_IsInstance(descr, base);
            Py_DECREF(base);
            if (is < 0) break;
            usable = is && Py_TYPE(descr)->tp_descr_get == nullptr;
            ok = 0;
            break;
        }
        const char* cls_name = f.kind == FieldKind::kScalar     ? "OwnedScalar"
                               : f.kind == FieldKind::kPoint    ? "OwnedPoint"
                               : f.kind == FieldKind::kRef      ? "OwnedRef"
                               : f.kind == FieldKind::kRefList  ? "OwnedRefList"
                               : f.kind == FieldKind::kPresence ? "OwnedKeptPresence"
                                                                : "OwnedOptTuple";
        PyObject* cls = attr_of(nc, cls_name);
        if (cls == nullptr) break;
        // Exactly that class: a subclass (TurnGoalSetpoint) may read
        // differently, so it is read by Python. One subclass reads exactly
        // as its base and is taken (Stage 7b Task 3): OwnedMountRef (a
        // ship's slot), whose only difference is its write's side effects.
        usable = Py_TYPE(descr) == reinterpret_cast<PyTypeObject*>(cls);
        if (!usable && f.kind == FieldKind::kRef) {
            PyObject* mount = attr_of(nc, "OwnedMountRef");
            if (mount == nullptr) {
                Py_DECREF(cls);
                break;
            }
            usable = Py_TYPE(descr) == reinterpret_cast<PyTypeObject*>(mount);
            Py_DECREF(mount);
        }
        Py_DECREF(cls);
        if (!usable) {
            ok = 0;
            break;
        }
        // The field id, as the descriptor's own read takes it:
        // native_combat._fid(descr._key).
        PyObject* key = attr_of(descr, "_key");
        PyObject* fid_fn = key ? attr_of(nc, "_fid") : nullptr;
        PyObject* id = fid_fn ? PyObject_CallOneArg(fid_fn, key) : nullptr;
        Py_XDECREF(fid_fn);
        Py_XDECREF(key);
        if (id == nullptr) break;
        const long v = PyLong_AsLong(id);
        Py_DECREF(id);
        if (v == -1 && PyErr_Occurred()) break;
        if (v < 0 || v >= static_cast<long>(cb::Field::kCount)) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s: field id %ld", f.name, v);
            break;
        }
        fid = static_cast<cb::Field>(v);
        if (f.kind == FieldKind::kScalar) {
            // The push code names the type combat_get_scalar returns.
            PyObject* code = attr_of(descr, "_scalar");
            if (code == nullptr) break;
            const char* c = PyUnicode_Check(code) ? PyUnicode_AsUTF8(code) : nullptr;
            if (c == nullptr) {
                Py_DECREF(code);
                if (!PyErr_Occurred())
                    PyErr_Format(PyExc_SystemError, "resolve_field: %s: no push code", f.name);
                break;
            }
            if (std::strcmp(c, "PUSH_FLOAT") == 0) scalar = ScalarType::kFloat;
            else if (std::strcmp(c, "PUSH_INT") == 0 || std::strcmp(c, "PUSH_OPT_INT") == 0)
                scalar = ScalarType::kInt;
            else if (std::strcmp(c, "PUSH_BOOL") == 0 || std::strcmp(c, "PUSH_IS_TRUE") == 0)
                scalar = ScalarType::kBool;
            else usable = 0;
            Py_DECREF(code);
        } else if (f.kind == FieldKind::kPoint) {
            PyObject* opt = attr_of(descr, "_optional");
            if (opt == nullptr) break;
            const int t = PyObject_IsTrue(opt);
            Py_DECREF(opt);
            if (t < 0) break;
            optional = t != 0;
        } else if (f.kind == FieldKind::kPresence) {
            // OwnedKept's `_keep` (an exact str), interned for the dict read.
            PyObject* k = attr_of(descr, "_keep");
            if (k == nullptr) break;
            if (!PyUnicode_CheckExact(k)) {
                Py_DECREF(k);
                PyErr_Format(PyExc_SystemError, "resolve_field: %s: _keep is not a str", f.name);
                break;
            }
            PyUnicode_InternInPlace(&k);
            keep = k;
        }
        ok = 0;
    } while (false);
    Py_DECREF(nc);
    Py_DECREF(owner);
    if (ok < 0) {
        Py_XDECREF(keep);
        Py_XDECREF(descr);
        Py_DECREF(name);
        return -1;
    }
    // The imports ran Python, which may have resolved `f` already: keep
    // that and let this one go.
    if (f.state != 0) {
        Py_XDECREF(keep);
        Py_DECREF(descr);
        Py_DECREF(name);
        return 0;
    }
    f.name_str = name;
    f.descr = descr;
    f.fid = fid;
    f.scalar = scalar;
    f.optional = optional;
    f.keep_str = keep;
    f.state = usable ? 1 : 2;
    return 0;
}

// Does type `t` read `f` with the replicated descriptor? Object's
// __getattribute__ and the name resolving to f.descr (identity), per type
// version (f.verdicts; _PyType_Lookup runs no Python).
bool field_type_fast(FieldRef& f, PyTypeObject* t) {
    return f.verdicts.get(t, [&f](PyTypeObject* x) {
        return _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
               _PyType_Lookup(x, f.name_str) == f.descr;
    });
}

namespace {

// The instance dict (borrowed) when the fast replica applies to `self`,
// else nullptr. `f` resolved.
PyObject* fast_dict(FieldRef& f, PyObject* self) {
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as from_dict).
    (void)f;
    (void)self;
    return nullptr;
#else
    if (f.state != 1) return nullptr;
    PyObject* d = k1_built_dict(self);
    if (d == nullptr || !str_keys_only(d)) return nullptr;
    return field_type_fast(f, Py_TYPE(self)) ? d : nullptr;
#endif
}

// `d.get("_nslot")` for the fast path: 1 with *h (an exact int within
// int64), 0 absent; -1 anything else (None, an int subclass, a big int, a
// str: the descriptor's own read decides what that does). No Python runs
// (str keys only).
int peek_nslot(PyObject* d, long long* h) {
    PyObject* v = PyDict_GetItemWithError(d, nslot_name());
    if (v == nullptr) {
        if (PyErr_Occurred()) {
            PyErr_Clear();
            return -1;
        }
        return 0;
    }
    if (!PyLong_CheckExact(v)) return -1;
    int overflow = 0;
    *h = PyLong_AsLongLongAndOverflow(v, &overflow);
    if (overflow != 0 || (*h == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return -1;
    }
    return 1;
}

// The instance's fast-path state for an owned read: the dict and `_nslot`.
// 1 fast (both set), 0 generic, -1 error. The instance dict is borrowed, so
// it is taken only after the last point where Python can run (resolve_field's
// imports; Stage 4b Task 4, a Task 3 review carry).
int owned_fast(FieldRef& f, PyObject* self, PyObject** d, int* has, long long* h) {
    if (resolve_field(f) < 0) return -1;
    // Read-your-writes (Stage 7b, spec §5.4): an owned write queued off the
    // main thread is seen there only by the descriptor's Python body, so
    // the replica stands aside on that thread until the drain.
    if (owned_descr::pending_off_main()) return 0;
    *d = fast_dict(f, self);
    if (*d == nullptr) return 0;
    *has = peek_nslot(*d, h);
    if (*has < 0) return 0;
    fast_hit(kFastOwnedFast);
    return 1;
}

// The row readers' results: kRowOk the value; kRowNone the field unset and
// read as None (an optional point, an empty float list); kRowStale the
// mirror's invalid_argument, which the descriptor catches as ValueError (a
// stale handle, a field of the other storage type, "not a point field") and
// falls through; kRowAsk anything else (the descriptor raises: a
// non-optional point unset, a state-2 point, another mirror failure), which
// the caller leaves to PyObject_GetAttr.
enum RowRead { kRowOk, kRowNone, kRowStale, kRowAsk };

// combat_get_scalar(h, fid, code) in C.
RowRead row_scalar(const FieldRef& f, long long h, RowScalar* out) {
    try {
        out->type = f.scalar;
        if (f.scalar == ScalarType::kFloat) out->f = cb::mirror().get_f(h, f.fid);
        else out->i = cb::mirror().get_i(h, f.fid);
        return kRowOk;
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
}

// OwnedPoint._read(h) without building the point (combat_get_point's
// cases, in its order).
RowRead row_point(const FieldRef& f, long long h, double xyz[3]) {
    std::vector<double> v;
    try {
        v = cb::mirror().get_fv(h, f.fid);
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
    if (v.empty()) return f.optional ? kRowNone : kRowAsk;  // AttributeError
    if (v.size() == 4) return kRowAsk;                       // state 2: TypeError
    if (v.size() != 3) return kRowStale;                     // "not a point field"
    xyz[0] = v[0];
    xyz[1] = v[1];
    xyz[2] = v[2];
    return kRowOk;
}

// combat_get_ref(h, fid) in C (OwnedRef._get_slow): kRowOk with the handle
// or -1 in *t; kRowAsk for -2 (the keep: the descriptor reads it); kRowStale
// for the mirror's invalid_argument.
RowRead row_ref(const FieldRef& f, long long h, std::int64_t* t) {
    try {
        *t = cb::mirror().get_ref(h, f.fid);
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
    return *t == cb::kRefUnrepresentable ? kRowAsk : kRowOk;
}

// combat_get_floats(h, fid) in C (OwnedOptTuple._read: an empty list is
// None).
RowRead row_floats(const FieldRef& f, long long h, std::vector<double>* out) {
    try {
        *out = cb::mirror().get_floats(h, f.fid);
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
    return out->empty() ? kRowNone : kRowOk;
}

// The dict's value for the field (a new reference in *obj) -> 0; a miss ->
// 1, the caller's `_off_row`. No Python runs (str keys only).
int dict_value(const FieldRef& f, PyObject* d, PyObject** obj) {
    PyObject* v = PyDict_GetItemWithError(d, f.name_str);
    if (v == nullptr) return 1;
    *obj = Py_NewRef(v);
    return 0;
}

// The generic read: PyObject_GetAttr(self, name) -> 0 with *obj, or -1.
int ask_python(const FieldRef& f, PyObject* self, PyObject** obj) {
    *obj = PyObject_GetAttr(self, f.name_str);
    return *obj ? 0 : -1;
}

// A row read's result as the owned read's: 1 the value; 0 None in *obj;
// -1 ask Python (the caller's ask_python); 2 fall through.
int row_result(RowRead r, PyObject** obj) {
    switch (r) {
        case kRowOk: return 1;
        case kRowNone: *obj = Py_NewRef(Py_None); return 0;
        case kRowStale: return 2;
        case kRowAsk: break;
    }
    return -1;
}


}  // namespace

// `self.<f>` for an OwnedScalar (OwnedField.__get__ / _off_row): 1 the
// row's value in *row, 0 *obj, -1 error.
int owned_scalar(FieldRef& f, PyObject* self, RowScalar* row, PyObject** obj) {
    PyObject* d;
    int has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (has) {
        const RowRead r = row_scalar(f, h, row);
        if (r == kRowOk) return 1;
        if (r == kRowAsk) return ask_python(f, self, obj);
    }
    if (dict_value(f, d, obj) == 0) return 0;
    return ask_python(f, self, obj);  // _off_row: AttributeError, then __getattr__
}

// `self.<f>` for an OwnedPoint (_OwnedAggregate.__get__, OwnedPoint._off_row
// / _read): 1 the row's point in xyz, 0 *obj (the dict's value, or None),
// -1 error.
int owned_point(FieldRef& f, PyObject* self, double xyz[3], PyObject** obj) {
    PyObject* d;
    int has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (has) {
        const int r = row_result(row_point(f, h, xyz), obj);
        if (r == -1) return ask_python(f, self, obj);
        if (r != 2) return r;
    }
    if (dict_value(f, d, obj) == 0) return 0;
    if (f.optional && !has) {  // never set, no row: unset reads None
        *obj = Py_NewRef(Py_None);
        return 0;
    }
    return ask_python(f, self, obj);
}

// `self.<f>` for an OwnedOptTuple (_OwnedAggregate.__get__,
// OwnedOptTuple._read): 1 the row's floats in *vals (non-empty: the
// tuple's items), 0 *obj (None, or the dict's value), -1 error.
int owned_opt_tuple(FieldRef& f, PyObject* self, std::vector<double>* vals, PyObject** obj) {
    PyObject* d;
    int has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (has) {
        const int r = row_result(row_floats(f, h, vals), obj);
        if (r == -1) return ask_python(f, self, obj);
        if (r != 2) return r;
    }
    if (dict_value(f, d, obj) == 0) return 0;
    return ask_python(f, self, obj);
}

// `self.<f>` for a NativeField-family field: the dict's value, else the
// descriptor itself (it has no __get__). A new reference, or nullptr.
PyObject* dict_field(FieldRef& f, PyObject* self) {
    if (resolve_field(f) < 0) return nullptr;
    PyObject* d = fast_dict(f, self);
    // The descriptor's class has no __get__ (checked at resolve; and here,
    // as proxnear's fast_radius does, since a class gaining one does not
    // move the receiver type's version).
    if (d == nullptr || Py_TYPE(f.descr)->tp_descr_get != nullptr)
        return PyObject_GetAttr(self, f.name_str);
    fast_hit(kFastDictField);
    PyObject* v = PyDict_GetItemWithError(d, f.name_str);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    return Py_NewRef(f.descr);
}

int owned_ref_list_row(FieldRef& f, PyObject* self, PyObject** d, long long* h) {
    int has = 0;
    const int fast = owned_fast(f, self, d, &has, h);
    if (fast <= 0) return fast;
    return has ? 1 : 0;  // row-less: the descriptor reads the dict
}

// The Python value combat_get_scalar returns for a row value.
PyObject* scalar_object(const RowScalar& r) {
    switch (r.type) {
        case ScalarType::kFloat: return PyFloat_FromDouble(r.f);
        case ScalarType::kBool: return PyBool_FromLong(r.i != 0);
        case ScalarType::kInt: break;
    }
    return PyLong_FromLongLong(r.i);
}

// What the owned reads return, as the descriptor's object (the test
// entries; Tasks 4-5 build their results from the row values directly).
PyObject* owned_scalar_object(FieldRef& f, PyObject* self) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? scalar_object(row) : obj;
}

PyObject* owned_point_object(FieldRef& f, PyObject* self) {
    double xyz[3];
    PyObject* obj = nullptr;
    const int r = owned_point(f, self, xyz, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? make_point_nothrow(xyz[0], xyz[1], xyz[2]) : obj;
}

// tuple(vals) as combat_get_floats builds it.
PyObject* float_tuple(const std::vector<double>& vals) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(vals.size()));
    if (t == nullptr) return nullptr;
    for (std::size_t k = 0; k < vals.size(); ++k) {
        PyObject* x = PyFloat_FromDouble(vals[k]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(k), x);
    }
    return t;
}

PyObject* owned_ref_object(FieldRef& f, PyObject* self) {
    PyObject* d;
    int has = 0;
    long long h = 0;
    PyObject* obj = nullptr;
    const int fast = owned_fast(f, self, &d, &has, &h);
    if (fast < 0) return nullptr;
    if (fast == 0) return ask_python(f, self, &obj) < 0 ? nullptr : obj;
    if (has) {
        std::int64_t t = -1;
        const RowRead r = row_ref(f, h, &t);
        if (r == kRowOk) {
            if (t >= 0) {
                PyObject* o = rowobj::get(t);
                return o != nullptr ? o : Py_NewRef(Py_None);
            }
            return Py_NewRef(Py_None);
        }
        if (r == kRowAsk) return ask_python(f, self, &obj) < 0 ? nullptr : obj;
    }
    if (dict_value(f, d, &obj) == 0) return obj;
    return ask_python(f, self, &obj) < 0 ? nullptr : obj;  // _off_row
}

int owned_presence(FieldRef& f, PyObject* self) {
    PyObject* d;
    int has = 0;
    long long h = 0;
    PyObject* obj = nullptr;
    const int fast = owned_fast(f, self, &d, &has, &h);
    if (fast < 0) return -1;
    if (fast == 1) {
        if (has) {
            std::int64_t present = 0;
            bool stale = false, ask = false;
            try {
                present = cb::mirror().get_i(h, f.fid);
            } catch (const std::invalid_argument&) {
                stale = true;  // the descriptor's ValueError: the dict copy
            } catch (const std::exception&) {
                ask = true;
            }
            if (!stale && !ask) {
                // The keep must be what the presence implies, else the
                // descriptor decides (raises, or drops a left-over keep).
                PyObject* k = PyDict_GetItemWithError(d, f.keep_str);
                if (k == nullptr && PyErr_Occurred()) return -1;
                if ((k != nullptr) == (present != 0)) return present != 0 ? 1 : 0;
                ask = true;
            }
            if (ask) {
                if (ask_python(f, self, &obj) < 0) return -1;
                const int r = obj != Py_None;
                Py_DECREF(obj);
                return r;
            }
        }
        if (dict_value(f, d, &obj) == 0) {
            const int r = obj != Py_None;
            Py_DECREF(obj);
            return r;
        }
    }
    if (ask_python(f, self, &obj) < 0) return -1;  // _off_row; or generic
    const int r = obj != Py_None;
    Py_DECREF(obj);
    return r;
}

PyObject* owned_opt_tuple_object(FieldRef& f, PyObject* self) {
    std::vector<double> vals;
    PyObject* obj = nullptr;
    const int r = owned_opt_tuple(f, self, &vals, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? float_tuple(vals) : obj;
}

}  // namespace dauntless::host::method_getters::detail
