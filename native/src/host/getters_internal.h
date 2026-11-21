// native/src/host/getters_internal.h -- NOT a public header.
//
// What method_getters.cc and the getters_*.cc translation units share (the
// native App layer's C getters, split out of method_getters.cc in Stage 4d
// Task 6; method_getters.h is the public surface). event_bus.cc includes it
// too, for the helpers it had copied byte for byte (interned, builtins_for,
// the __getattribute__ name and object's). Everything here is in
// namespace method_getters::detail with EXTERNAL linkage: every
// single-instance object (defs(), the verdict caches, g_vec, the held facts,
// the interned names) is DEFINED IN EXACTLY ONE .cc and only declared here.
// Our design: a copy of one of them per translation unit (a definition in
// an anonymous namespace or a `static` here) would still compile and every
// answer would stay exact, but a fast path whose verdict, registration or
// descriptor list lives in another unit's copy would silently go generic
// (tests/unit/test_getter_fast_paths.py catches that). So this header holds
// no anonymous namespace and no `static` object: types, inline functions
// (one entity across units), templates, and declarations only.
//
// Each .cc that includes this builds with -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES in CMakeLists.txt): float maths in any of
// them rounds as Python's does.
#pragma once

#include <Python.h>

#include "app_rows.h"  // the row helpers and make_matrix (Stage 4b getters)
#include "instance_dict.h"
#include "method_getters.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <memory>
#include <string>
#include <vector>

namespace dauntless::host::method_getters::detail {

// ── Shared mechanism (method_getters.cc) ───────────────────────────────────

// ── Test-only fast-path counters (_test_getter_fast_path) ──────────────────
// How many calls took each stock fast path; read only by the test hook in
// method_getters.cc, never by a getter (no answer depends on them). Our
// design: the proof that the split units share their verdict caches, held
// facts and descriptor list (tests/unit/test_getter_fast_paths.py). The
// names, in this order, are kFastSiteNames there.
enum FastSite : int {
    kFastSlotDict,       // a slot getter read the instance dict (from_dict)
    kFastXformDict,      // `self._xform` read from the instance dict
    kFastStoreRead,      // the transform store read directly (a valid handle)
    kFastOwnedFast,      // an owned field's replica applied (owned_fast)
    kFastDictField,      // a NativeField read from the instance dict
    kFastShipDict,       // `self.__dict__` is the instance dict
    kFastBagRead,        // the property's max read from its data bag
    kFastOwnBody,        // `self.GetMaxCondition()` ran this getter's body
    kFastReachesFixed,   // `self.<name>()` reached a fixed getter's body
    kFastPointDoubles,   // a stock TGPoint3's coordinates read as doubles
    kFastRelposDoubles,  // GetRelativePositionInfo's all-doubles branch
    kFastHiddenBody,     // IsHidden's `return self._hidden` read inline
    kFastChildrenRow,    // a child getter answered from the `_children` row
    kFastSiteCount
};
extern std::uint64_t g_fast_hits[kFastSiteCount];  // method_getters.cc
inline void fast_hit(FastSite s) { ++g_fast_hits[s]; }

// A descriptor keeps a pointer to its PyMethodDef and the names in it, so
// they live as long as the process (a few bytes per install; never freed).
struct Def {
    std::string name;
    std::string doc;
    bool has_doc = true;  // false: the descriptor's __doc__ is None
    PyMethodDef def{};
    // A fixed getter's id (a static string: the method table entry's
    // "Class.Name" or a test entry's), else nullptr. The
    // descriptor's d_method is &def, so a fixed getter is identified by its
    // own PyMethodDef, never by its function address: an identical-code-
    // folding linker (MSVC Release /OPT:ICF) may give two getters with alike
    // bodies one address (platform).
    const char* fixed_id = nullptr;
};
std::vector<std::unique_ptr<Def>>& defs();  // method_getters.cc

// ── Interned names ─────────────────────────────────────────────────────────
// Every static interned name in this file is retry-safe: `slot` is filled
// on first use and stays nullptr (MemoryError set) if that fails, so the next
// call tries again; a caller that can report an error checks it. The names
// read inside a type verdict (which cannot report one) are interned at
// module init by init_names(), which fails the import instead (our design;
// final review M-4).
inline PyObject* interned(PyObject*& slot, const char* s) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot;
}

// Defined in method_getters.cc (set by init_names()).
extern PyObject* g_getattribute_name;
extern PyObject* g_object_getattribute;

// "__getattribute__": never nullptr once init_names() has run (module init).
inline PyObject* getattribute_name() { return interned(g_getattribute_name, "__getattribute__"); }

// object.__getattribute__ (borrowed; object's dict keeps it alive), set by
// init_names() at module init.
inline PyObject* object_getattribute() { return g_object_getattribute; }

// The type's version tag, assigned if it has none; 0 when it has no valid
// one: instance_dict.h's type_tag, the one version-aware reader (Stage 4c).
inline unsigned int valid_tag(PyTypeObject* t) { return type_tag(t); }

// One verdict per type version. Direct-mapped on the version tag, which
// CPython assigns from a global counter and never reuses, and invalidates
// when the type or any base changes (instance_dict.h's type_tag).
struct Verdict {
    unsigned int tag = 0;  // 0: empty
    bool ok = false;
};

// `decide(t)` for type `t`, cached per valid version tag in N direct-mapped
// slots: a hit is the slot holding t's tag; a miss decides, re-reads the
// tag after the decision's lookups (they run no Python) and stores the
// verdict under it. With no valid tag (0) nothing is cached and every call
// decides afresh: exact. One shape for every verdict cache (the slot
// getters', the store's, the owned fields', the per-type facts').
template <std::size_t N>
struct TagCache {
    std::array<Verdict, N> slots{};

    template <class Decide>
    bool get(PyTypeObject* t, Decide&& decide) {
        unsigned int tag = valid_tag(t);
        if (tag != 0) {
            const Verdict& v = slots[tag % N];
            if (v.tag == tag) return v.ok;
        }
        const bool ok = decide(t);
        tag = valid_tag(t);  // re-read after the lookups (they run no Python)
        if (tag != 0) slots[tag % N] = Verdict{tag, ok};
        return ok;
    }
};

// The slot getters', the store's and each owned field's cache: a handful of
// classes each.
constexpr std::size_t kVerdicts = 8;
using Verdicts = TagCache<kVerdicts>;

// A larger cache: about fifteen property classes and twenty subsystem
// classes reach the condition getters.
constexpr std::size_t kTypeVerdicts = 64;
using TypeVerdicts = TagCache<kTypeVerdicts>;

// Is a direct read of the instance dict the same answer as
// PyObject_GetAttr(obj, attr) for every instance of `t`? Generic attribute
// lookup (object.__getattribute__) consults, in order: a DATA descriptor on
// the type's MRO, then the instance dict, then a non-data descriptor or
// plain class attribute, then __getattr__ (slot_tp_getattr_hook, only after
// a miss). So with object's __getattribute__ and NOTHING of that name on the
// MRO, an instance-dict hit is exactly what Python returns. Nothing at all,
// not merely no data descriptor: a class attribute can turn into a data
// descriptor without `t`'s version changing (its type gains __set__, or its
// __class__ is swapped), so a found name answers no -- CPython's own rule
// for LOAD_ATTR_INSTANCE_VALUE. A property, a __slots__ member and an
// overridden __getattribute__ answer no as well. _PyType_Lookup sets no
// error and runs no Python code.
inline bool decide(PyTypeObject* t, PyObject* attr) {
    if (_PyType_Lookup(t, getattribute_name()) != object_getattribute())
        return false;
    return _PyType_Lookup(t, attr) == nullptr;
}

// decide(t, attr), per type version in `verdicts`.
inline bool dict_ok(Verdicts& verdicts, PyObject* attr, PyTypeObject* t) {
    return verdicts.get(t, [attr](PyTypeObject* x) { return decide(x, attr); });
}

// Can a lookup of an exact str in `d` run no Python code? Yes when every
// key is an exact str: the dict's keys object is then of the unicode or
// split kind (a non-exact-str insert converts it to DICT_KEYS_GENERAL, 0),
// whose lookups compare by identity, then hash and unicode_eq, in C. Any
// other key (an int, a str subclass) can run a key's __eq__, which may
// replace the instance dict or the class mid-lookup; such a dict is left to
// PyObject_GetAttr, so a miss here never runs a second, observable lookup.
// A dict that ever held such a key keeps the GENERAL kind for its life (and
// so does a dict() copy of it), even once the key is deleted: that instance
// takes PyObject_GetAttr from then on. Exact; perf only (CPython never
// converts a keys object back; our design accepts it, as no engine code puts
// a non-str key in an instance dict that we know of).
// Platform: dk_kind is read from CPython's keys object, after dk_refcnt and
// two uint8_t fields on GIL builds of 3.11-3.14 (pycore_dict.h struct
// _dictkeysobject, checked against the 3.11 and 3.14 headers); any other
// build answers no.
inline bool str_keys_only(PyObject* d) {
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000 && \
    !defined(Py_GIL_DISABLED)
    const auto* keys = reinterpret_cast<const unsigned char*>(
        reinterpret_cast<PyDictObject*>(d)->ma_keys);
    return keys[sizeof(Py_ssize_t) + 2] != 0;  // dk_kind != DICT_KEYS_GENERAL
#else
    (void)d;
    return false;
#endif
}

// The 4a shortcut, one body for the slot getters (from_dict) and the store
// getters' `self._xform` (read_xform): a NEW reference to the instance-dict
// value of `attr` where that is provably what PyObject_GetAttr(self, attr)
// returns (decide() per type version in `verdicts`; the dict built and
// str-keyed only), else nullptr; `*err` when the dict lookup raised. A miss
// ran no Python code, so a PyObject_GetAttr after it sees what it would have
// seen.
inline PyObject* dict_shortcut(Verdicts& verdicts, PyObject* attr, PyObject* self,
                               bool* err) {
    *err = false;
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked; free-threaded builds always
    // take PyObject_GetAttr (and the dict helper cannot read their managed
    // dicts anyway).
    (void)verdicts;
    (void)attr;
    (void)self;
    return nullptr;
#else
    // The dict first (our design, perf only): an instance whose managed
    // dict was never built (an event, a timer, a fresh AI node) skips the
    // verdict lookup.
    PyObject* d = k1_built_dict(self);
    if (d == nullptr) return nullptr;
    if (!dict_ok(verdicts, attr, Py_TYPE(self)) || !str_keys_only(d)) return nullptr;
    // Held across the lookup, and the value taken before it is let go, as
    // _PyObject_GenericGetAttrWithDict does (str_keys_only means no Python
    // runs here; this keeps the read safe without relying on it).
    Py_INCREF(d);
    PyObject* v = PyDict_GetItemWithError(d, attr);
    Py_XINCREF(v);
    if (v == nullptr && PyErr_Occurred()) *err = true;
    Py_DECREF(d);
    return v;
#endif
}

// A holder of held references built on first use and kept for good
// (intentionally never released); a failed build is tried again on the next
// call. T provides ready() (built), build() (0, or -1 with an error; may run
// Python, imports included) and drop() (releases a partial or unwanted
// build). The build's Python may reach the same holder and fill it first:
// that one is kept and this build let go (no leak, no swap). One shape for
// StoreCallees, RowCallees, ObjectsGlobals, CondConsts, RelposConsts,
// PropertyFacts and HiddenFacts.
template <class T>
struct LazyHolder {
    T held{};

    T* get() {
        if (held.ready()) return &held;
        T n{};
        if (n.build() < 0) {
            n.drop();
            return nullptr;
        }
        if (held.ready()) {
            n.drop();
            return &held;
        }
        held = n;
        return &held;
    }
};

// The install cores (method_getters.cc): put on `cls` a C method
// descriptor named `method` (a str) -- a slot getter reading `attr`, a
// global call of `<global>.<call>()` in `globals`, or the fixed C function
// `fn` (its `flags`, its fixed id) -- with `doc` as __doc__ (nullptr: none).
// The method table's install_method and the install_* test surface share
// them. 0, or -1 with a Python error.
int install_slot(PyObject* cls, PyObject* method, PyObject* attr, const char* doc);
int install_global(PyObject* cls, PyObject* method, PyObject* globals, PyObject* global,
                   PyObject* call, const char* doc);
int install_fixed(PyObject* cls, PyObject* method, PyCFunction fn, int flags, const char* id,
                  const char* doc);

// The global-call helpers others reuse (method_getters.cc).
PyObject* raise_name_error(PyObject* name);
PyObject* load_global(PyObject* globals, PyObject* builtins, PyObject* global);
PyObject* builtins_for(PyObject* globals);

// Does type `t` call the fixed getter `id` for `self.<name>()`? Its MRO
// resolves the name to a fixed descriptor bound to `id` (found by its
// PyMethodDef) whose class `t` is a subclass of, under object's
// __getattribute__. Per type version, in `cache` (one per (name, id)).
inline bool calls_own_fixed(TypeVerdicts& cache, PyTypeObject* t, PyObject* name, const char* id) {
    return cache.get(t, [name, id](PyTypeObject* x) {
        if (_PyType_Lookup(x, getattribute_name()) != object_getattribute()) return false;
        PyObject* found = _PyType_Lookup(x, name);
        if (found == nullptr || !Py_IS_TYPE(found, &PyMethodDescr_Type)) return false;
        const PyMethodDef* md = reinterpret_cast<PyMethodDescrObject*>(found)->d_method;
        for (const auto& d : defs()) {
            if (&d->def != md) continue;
            return d->fixed_id != nullptr && std::strcmp(d->fixed_id, id) == 0 &&
                   PyType_IsSubtype(x, reinterpret_cast<PyDescrObject*>(found)->d_type);
        }
        return false;
    });
}

// Does `self.<name>()` reach the fixed getter `id`: the type resolves it so
// (per type version) and the instance dict (built, str-keyed) lacks the
// name? Runs no Python.
inline bool reaches_fixed(TypeVerdicts& cache, PyObject* self, PyObject* name, const char* id) {
#if defined(Py_GIL_DISABLED)
    (void)cache, (void)self, (void)name, (void)id;
    return false;  // platform: the verdict cache is unlocked (as from_dict)
#else
    if (!calls_own_fixed(cache, Py_TYPE(self), name, id)) return false;
    PyObject* d = k1_built_dict(self);
    const bool reached = d != nullptr && str_keys_only(d) &&
                         PyDict_GetItemWithError(d, name) == nullptr && !PyErr_Occurred();
    if (reached) fast_hit(kFastReachesFixed);
    return reached;
#endif
}

// An owned reference, released at scope exit. Non-copyable.
struct Own {
    PyObject* p = nullptr;
    Own() = default;
    explicit Own(PyObject* o) : p(o) {}
    Own(const Own&) = delete;
    Own& operator=(const Own&) = delete;
    ~Own() { Py_XDECREF(p); }
    void reset(PyObject* o) {
        Py_XDECREF(p);
        p = o;
    }
    explicit operator bool() const { return p != nullptr; }
};

// ── The store getters (getters_store.cc) ──────────────────────────────────

PyObject* read_xform(PyObject* self);
bool exact_handle(PyObject* x, std::uint32_t* i, std::uint32_t* g);
PyObject* store_failed(const std::exception& e);
PyObject* store_position_x(PyObject* x);
PyObject* store_rotation_x(PyObject* x);
PyObject* get_world_location(PyObject* self, PyObject*);
PyObject* get_translate(PyObject* self, PyObject*);
PyObject* get_world_rotation(PyObject* self, PyObject*);
PyObject* get_rotation(PyObject* self, PyObject*);
// Instantiated in getters_store.cc for methods/object.def's six GetWorld*TG
// entries.
template <int Col, bool Neg>
PyObject* store_column(PyObject* self, PyObject*);

// ── Owned and dict field reads (getters_owned.cc) ──────────────────────────

namespace cb = dauntless::combat;

// kRefList (Stage 7b Task 2): an OwnedRefList (owned_fast's dict and
// handle; the child getters read its row). kPresence (Stage 7c Task 2): an
// OwnedKeptPresence (owned_presence: the row's presence int beside the
// `<name>_keep` the object is kept in).
enum class FieldKind { kDict, kScalar, kPoint, kOptTuple, kGetSet, kRef, kRefList, kPresence };
enum class ScalarType { kFloat, kInt, kBool };  // combat_get_scalar's result type

struct FieldRef {
    const char* module;  // where the owner class is defined
    const char* owner;   // its qualname (a top-level class)
    const char* name;    // the attribute
    FieldKind kind;
    // Resolved on first use (resolve_field):
    int state = 0;                  // 0 unresolved, 1 fast-capable, 2 always generic
    PyObject* name_str = nullptr;   // interned (strong)
    PyObject* descr = nullptr;      // what the owner's MRO resolves the name to (strong)
    cb::Field fid{};                // kScalar / kPoint / kOptTuple / kRef / kPresence
    ScalarType scalar = ScalarType::kFloat;  // kScalar
    bool optional = false;          // kPoint
    PyObject* keep_str = nullptr;   // kPresence: "<name>_keep", interned (strong)
    Verdicts verdicts{};
};

struct RowScalar {
    ScalarType type = ScalarType::kFloat;
    double f = 0.0;
    std::int64_t i = 0;
};

PyObject* attr_of(PyObject* obj, const char* attr);
int resolve_field(FieldRef& f);
bool field_type_fast(FieldRef& f, PyTypeObject* t);
int owned_scalar(FieldRef& f, PyObject* self, RowScalar* row, PyObject** obj);
int owned_point(FieldRef& f, PyObject* self, double xyz[3], PyObject** obj);
int owned_opt_tuple(FieldRef& f, PyObject* self, std::vector<double>* vals, PyObject** obj);
PyObject* dict_field(FieldRef& f, PyObject* self);
// owned_fast for an OwnedRefList `f`: 1 with the instance dict (*d,
// borrowed) and the row handle in *h when the fast replica applies and the
// object has a row; 0 the descriptor's own read decides; -1 an error.
int owned_ref_list_row(FieldRef& f, PyObject* self, PyObject** d, long long* h);
PyObject* scalar_object(const RowScalar& r);
PyObject* owned_scalar_object(FieldRef& f, PyObject* self);
PyObject* owned_point_object(FieldRef& f, PyObject* self);
PyObject* float_tuple(const std::vector<double>& vals);
PyObject* owned_opt_tuple_object(FieldRef& f, PyObject* self);
// `self.<f>` for an OwnedRef (Stage 7b Task 1's kRef, kept and available to
// the C getters: spec 2026-11-18 §3.2 Outcome): a new
// reference, or nullptr with an error.
PyObject* owned_ref_object(FieldRef& f, PyObject* self);
// `self.<f> is not None` for an OwnedKeptPresence (Stage 7c Task 2): 1 / 0,
// or -1 with an error.
int owned_presence(FieldRef& f, PyObject* self);

// ── The row, death and condition getters (getters_rows.cc) ─────────────────

extern FieldRef g_radius;
extern FieldRef g_scale;
extern FieldRef g_acceleration;
extern FieldRef g_cloak_state;

struct RowCallees {
    PyObject* point_copy = nullptr;  // _dauntless_host.point_copy (objects._point_copy)
    PyObject* tgpoint3 = nullptr;    // engine.appc.math.TGPoint3
    PyObject* isfinite = nullptr;    // math.isfinite
    PyObject* zero = nullptr;        // 0.0, the body's constant
    PyObject* index[3] = {nullptr, nullptr, nullptr};  // 0, 1, 2

    // LazyHolder's interface (getters_rows.cc).
    bool ready() const;
    void drop();
    int build();
};

// The callees (held for good), or nullptr with the import's error (tried
// again next time).
const RowCallees* row_callees();
PyObject* radius_of(PyObject* r, PyObject* s);
// ObjectClass.GetRadius's reads and body: 1 with *d (both floats, in
// doubles), 0 with *v a new reference, -1 with the error.
int radius_reads(PyObject* self, double* d, PyObject** v);
PyObject* own_function(PyObject* cls, PyObject* module_dict, const char* name,
                       const char* qualname, const char* who);
PyObject* get_radius(PyObject* self, PyObject*);
PyObject* get_velocity_tg(PyObject* self, PyObject*);
PyObject* get_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames);
PyObject* get_acceleration_tg(PyObject* self, PyObject*);
PyObject* is_doing_in_system_warp(PyObject* self, PyObject*);
PyObject* ship_is_cloaked(PyObject* self, PyObject*);
PyObject* cloak_is_cloaked(PyObject* self, PyObject*);
PyObject* is_dead(PyObject* self, PyObject*);
PyObject* is_dying(PyObject* self, PyObject*);
PyObject* get_life_time(PyObject* self, PyObject*);
// Torpedo.GetTargetID (Stage 7b Task 5 review M1).
PyObject* torpedo_get_target_id(PyObject* self, PyObject*);
// The AI node getters (Stage 5a Task 2): `1 if self.<attr> else 0`.
PyObject* ai_is_interruptable(PyObject* self, PyObject*);
PyObject* ai_has_focus(PyObject* self, PyObject*);
PyObject* ai_is_paused(PyObject* self, PyObject*);
PyObject* condition_register_property(PyObject*, PyObject* cls);
PyObject* get_max_condition(PyObject* self, PyObject*);
PyObject* get_condition_percentage(PyObject* self, PyObject*);
PyObject* is_disabled(PyObject* self, PyObject*);
// The child getters (Stage 7b Task 2): GetNumChildSubsystems /
// GetChildSubsystem over the `_children` row, the registered Python bodies
// for every other call.
PyObject* children_register(PyObject*, PyObject* const* args, Py_ssize_t nargs);
PyObject* get_num_child_subsystems(PyObject* self, PyObject*);
PyObject* get_child_subsystem(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames);

// ── GetRelativePositionInfo (getters_relpos.cc) ────────────────────────────

// What registration holds (strong references; intentionally leaked).
struct VecFacts {
    PyTypeObject* point = nullptr;   // TGPoint3
    PyTypeObject* matrix = nullptr;  // TGMatrix3
    initproc point_init = nullptr;   // TGPoint3's tp_init at registration
    PyObject* init = nullptr;        // TGPoint3.__init__
    PyObject* length = nullptr;      // TGPoint3.Length
    PyObject* xyz[3] = {};           // TGPoint3.x / .y / .z (member descriptors)
    Py_ssize_t xyz_off[3] = {};
    PyObject* get_col = nullptr;     // TGMatrix3.GetCol
    PyObject* col1[3] = {};          // TGMatrix3.m01 / .m11 / .m21
    Py_ssize_t col1_off[3] = {};
    // Interned names for the per-type checks.
    PyObject* n_init = nullptr;
    PyObject* n_length = nullptr;
    PyObject* n_xyz[3] = {};
    PyObject* n_get_col = nullptr;
    PyObject* n_col1[3] = {};
};
extern VecFacts g_vec;
extern TypeVerdicts g_loc_verdicts;  // GetWorldLocation reached (relpos, K2 rows)
bool point_stock();
bool point_doubles(PyObject* o, double v[3]);
PyObject* relpos_register_vectors(PyObject*, PyObject* const* args, Py_ssize_t nargs);
PyObject* get_relative_position_info(PyObject* self, PyObject* target);

}  // namespace dauntless::host::method_getters::detail
