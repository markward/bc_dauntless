// native/src/host/particle_records.cc -- see particle_records.h.
//
// The bodies replace engine/appc/particles.py's AnimTSParticleController
// setters, its registry (register / deregister / advance / reset / active)
// and its descriptor (`_descriptor_for`, `_controller_set`,
// `snapshot_descriptors`), with host_loop's `_build_particle_render_data`
// and `_emit_from_instance_id`: deleted, recorded as the R10 vectors
// (tests/fixtures/presentation_feed_vectors.json.gz) and the stock golden
// (tests/fixtures/stock_particle_descriptors.json). The descriptor reads the
// mirror only: an emitter attaches through its row's render instance
// (`obj_iid`, the session map's) with the row's velocity, and an
// unattached one is anchored at its object's store position (the Appc
// contract: no Python GetWorldLocation / GetVelocity is called) and placed
// through the Set rows' frames (vfx_tables.h place()).
//
// On the exact-FP list (DAUNTLESS_HOST_EXACT_FP_SOURCES): the age's `+= dt`,
// the stop rules and the keys' products are Python's (particle_core.h).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "particle_records.h"

#include "render_feeds.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <cstdint>
#include <cstring>
#include <limits>
#include <new>
#include <optional>
#include <string>
#include <utility>

#include <pybind11/stl.h>

#include "app_rows.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "particle_core.h"
#include "presentation_rng.h"
#include "store_offmain.h"
#include "scenegraph/instance.h"
#include "vfx_bindings.h"
#include "vfx_tables.h"

namespace py = pybind11;
namespace cb = dauntless::combat;

namespace dauntless::host::particles {

namespace {

// THE MAIN-THREAD RULE, FIRST (AB-2; checkpoint A sweep A10): 0 on
// the main thread; off it -1 with RuntimeError naming
// `entry`, before the record is looked up, an argument converted or the
// delete check made (OD-T6). Every writer below calls it first.
int main_first(const char* entry) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (the main thread); nothing was written",
                 entry);
    return -1;
}

// A record setter's: "ParticleRecord.<field>" first (the getset closure or
// the literal name).
int setter_first(const char* field) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "ParticleRecord.%s: off the main thread (the main thread); nothing "
                 "was written",
                 field);
    return -1;
}

// ── Interned names (made by install(), held for the process) ───────────────
PyObject* n_prec = nullptr;          // the controller's record
PyObject* n_emit_from = nullptr;     // the controller's emit-from object
PyObject* n_attach_node = nullptr;   // the controller's attach node
PyObject* n_get_world_location = nullptr;
PyObject* n_x = nullptr;
PyObject* n_y = nullptr;
PyObject* n_z = nullptr;
PyObject* n_set = nullptr;           // SetEffectRoot's slot
PyObject* n_owner = nullptr;         // _ObjectNodeRef's weak reference

void intern_names() {
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {
        {&n_prec, "_prec"},
        {&n_emit_from, "_emit_from"},
        {&n_attach_node, "_attach_node"},
        {&n_get_world_location, "GetWorldLocation"},
        {&n_x, "x"},
        {&n_y, "y"},
        {&n_z, "z"},
        {&n_set, "_set"},
        {&n_owner, "_owner"},
    };
    for (auto& n : names) {
        if (*n.slot != nullptr) continue;
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) throw py::error_already_set();
    }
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

// hasattr(o, name): 1, 0, or -1 with an error (an error other than
// AttributeError propagates, as hasattr's).
int has_attr(PyObject* o, PyObject* name) {
    PyObject* r = nullptr;
    const int rc = lookup_attr(o, name, &r);
    Py_XDECREF(r);
    return rc;
}

// float(v): 0 with *out, or -1 with the error (PyNumber_Float's rules: a
// str is parsed, as float() parses it).
int as_float(PyObject* v, double* out) {
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

// int(v), within int64: 0 with *out, or -1 with the error.
int as_int(PyObject* v, std::int64_t* out) {
    PyObject* i = PyNumber_Long(v);
    if (i == nullptr) return -1;
    const long long n = PyLong_AsLongLong(i);
    Py_DECREF(i);
    if (n == -1 && PyErr_Occurred()) return -1;
    *out = n;
    return 0;
}

// particles._vec3's read of a point (`hasattr(p, "x")`: p.x, p.y, p.z; else
// p[0], p[1], p[2]), each through float(): 0 with *out, -1 with the error.
int read_point(PyObject* p, V3* out) {
    const int hx = has_attr(p, n_x);
    if (hx < 0) return -1;
    if (hx == 1) {
        PyObject* names[3] = {n_x, n_y, n_z};
        for (int k = 0; k < 3; ++k) {
            PyObject* c = PyObject_GetAttr(p, names[k]);
            if (c == nullptr) return -1;
            const int rc = as_float(c, &(*out)[k]);
            Py_DECREF(c);
            if (rc < 0) return -1;
        }
        return 0;
    }
    for (int k = 0; k < 3; ++k) {
        PyObject* c = PySequence_GetItem(p, k);
        if (c == nullptr) return -1;
        const int rc = as_float(c, &(*out)[k]);
        Py_DECREF(c);
        if (rc < 0) return -1;
    }
    return 0;
}

// `o`'s mirror handle of `kind`: -1 None, -2 an object the mirror cannot
// name (vfx_bindings' rule).
std::int64_t handle_of(PyObject* o, cb::Kind kind) {
    std::int64_t h = -1;
    if (dmg_fast_handle(o, kind, &h) == 1) return h;
    return -2;
}

// engine.appc.sets.SetEffectRoot / engine.appc.objects._ObjectNodeRef,
// borrowed (held for the process once found), or nullptr with the import's
// error set. Imported at first use: both modules load long before an SDK
// script builds an effect.
PyObject* class_from(const char* module, const char* name, PyObject** slot) {
    if (*slot != nullptr) return *slot;
    PyObject* mod = PyImport_ImportModule(module);
    if (mod == nullptr) return nullptr;
    *slot = PyObject_GetAttrString(mod, name);
    Py_DECREF(mod);
    return *slot;
}
PyObject* g_set_effect_root = nullptr;
PyObject* g_object_node_ref = nullptr;
PyObject* set_effect_root_cls() {
    return class_from("engine.appc.sets", "SetEffectRoot", &g_set_effect_root);
}
PyObject* object_node_ref_cls() {
    return class_from("engine.appc.objects", "_ObjectNodeRef", &g_object_node_ref);
}

// `node._owner()`, a NEW reference (None for a collected owner), or nullptr
// with the error.
PyObject* node_owner(PyObject* node) {
    PyObject* ref = PyObject_GetAttr(node, n_owner);
    if (ref == nullptr) return nullptr;
    PyObject* o = PyObject_CallNoArgs(ref);
    Py_DECREF(ref);
    return o;
}

// ── ParticleRecord ─────────────────────────────────────────────────────────

struct Record {
    PyObject_HEAD
    ParticleState s;
};

Record* as_rec(PyObject* o) { return reinterpret_cast<Record*>(o); }

void record_dealloc(PyObject* o) {
    as_rec(o)->s.~ParticleState();
    Py_TYPE(o)->tp_free(o);
}

int no_delete(PyObject* v, const char* name) {
    if (v != nullptr) return 0;
    PyErr_Format(PyExc_TypeError, "ParticleRecord.%s cannot be deleted", name);
    return -1;
}

template <double ParticleState::*F>
PyObject* get_d(PyObject* o, void*) {
    return PyFloat_FromDouble(as_rec(o)->s.*F);
}
template <double ParticleState::*F>
int set_d(PyObject* o, PyObject* v, void* name) {
    if (setter_first(static_cast<const char*>(name)) < 0) return -1;
    if (no_delete(v, static_cast<const char*>(name)) < 0) return -1;
    double d = 0.0;
    if (as_float(v, &d) < 0) return -1;
    as_rec(o)->s.*F = d;
    return 0;
}
template <std::int64_t ParticleState::*F>
PyObject* get_i(PyObject* o, void*) {
    return PyLong_FromLongLong(as_rec(o)->s.*F);
}
template <std::int64_t ParticleState::*F>
int set_i(PyObject* o, PyObject* v, void* name) {
    if (setter_first(static_cast<const char*>(name)) < 0) return -1;
    if (no_delete(v, static_cast<const char*>(name)) < 0) return -1;
    std::int64_t n = 0;
    if (as_int(v, &n) < 0) return -1;
    as_rec(o)->s.*F = n;
    return 0;
}
// An optional double: None, or a float.
template <bool ParticleState::*H, double ParticleState::*F>
PyObject* get_od(PyObject* o, void*) {
    const ParticleState& s = as_rec(o)->s;
    if (!(s.*H)) Py_RETURN_NONE;
    return PyFloat_FromDouble(s.*F);
}
template <bool ParticleState::*H, double ParticleState::*F>
int set_od(PyObject* o, PyObject* v, void* name) {
    if (setter_first(static_cast<const char*>(name)) < 0) return -1;
    if (no_delete(v, static_cast<const char*>(name)) < 0) return -1;
    ParticleState& s = as_rec(o)->s;
    if (v == Py_None) {
        s.*H = false;
        s.*F = 0.0;
        return 0;
    }
    double d = 0.0;
    if (as_float(v, &d) < 0) return -1;
    s.*H = true;
    s.*F = d;
    return 0;
}
// An optional point: None, or (x, y, z); set from None, a point or a
// 3-sequence (read_point).
template <bool ParticleState::*H, V3 ParticleState::*F>
PyObject* get_op(PyObject* o, void*) {
    const ParticleState& s = as_rec(o)->s;
    if (!(s.*H)) Py_RETURN_NONE;
    const V3& p = s.*F;
    return Py_BuildValue("(ddd)", p[0], p[1], p[2]);
}
template <bool ParticleState::*H, V3 ParticleState::*F>
int set_op(PyObject* o, PyObject* v, void* name) {
    if (setter_first(static_cast<const char*>(name)) < 0) return -1;
    if (no_delete(v, static_cast<const char*>(name)) < 0) return -1;
    ParticleState& s = as_rec(o)->s;
    if (v == Py_None) {
        s.*H = false;
        s.*F = V3{0, 0, 0};
        return 0;
    }
    V3 p{0, 0, 0};
    if (read_point(v, &p) < 0) return -1;
    s.*H = true;
    s.*F = p;
    return 0;
}

PyObject* key4_list(const std::vector<Key4>& keys) {
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(keys.size()));
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < keys.size(); ++i) {
        const Key4& k = keys[i];
        PyObject* t = Py_BuildValue("(dddd)", k.t, k.r, k.g, k.b);
        if (t == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyList_SET_ITEM(out, static_cast<Py_ssize_t>(i), t);
    }
    return out;
}
PyObject* key2_list(const std::vector<Key2>& keys) {
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(keys.size()));
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < keys.size(); ++i) {
        PyObject* t = Py_BuildValue("(dd)", keys[i].t, keys[i].v);
        if (t == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyList_SET_ITEM(out, static_cast<Py_ssize_t>(i), t);
    }
    return out;
}
// A key list from an iterable of `n`-sequences of numbers (float() each).
template <class K, int N>
int keys_from(PyObject* v, std::vector<K>* out) {
    PyObject* seq = PySequence_Fast(v, "a key list must be iterable");
    if (seq == nullptr) return -1;
    std::vector<K> keys;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* item = PySequence_Fast_GET_ITEM(seq, i);
        double vals[4] = {0, 0, 0, 0};
        for (int k = 0; k < N; ++k) {
            PyObject* c = PySequence_GetItem(item, k);
            if (c == nullptr || as_float(c, &vals[k]) < 0) {
                Py_XDECREF(c);
                Py_DECREF(seq);
                return -1;
            }
            Py_DECREF(c);
        }
        K key;
        if constexpr (N == 4) {
            key = K{vals[0], vals[1], vals[2], vals[3]};
        } else {
            key = K{vals[0], vals[1]};
        }
        keys.push_back(key);
    }
    Py_DECREF(seq);
    *out = std::move(keys);
    return 0;
}

PyObject* get_color_keys(PyObject* o, void*) { return key4_list(as_rec(o)->s.color_keys); }
int set_color_keys(PyObject* o, PyObject* v, void*) {
    if (setter_first("color_keys") < 0) return -1;
    if (no_delete(v, "color_keys") < 0) return -1;
    return keys_from<Key4, 4>(v, &as_rec(o)->s.color_keys);
}
PyObject* get_alpha_keys(PyObject* o, void*) { return key2_list(as_rec(o)->s.alpha_keys); }
int set_alpha_keys(PyObject* o, PyObject* v, void*) {
    if (setter_first("alpha_keys") < 0) return -1;
    if (no_delete(v, "alpha_keys") < 0) return -1;
    return keys_from<Key2, 2>(v, &as_rec(o)->s.alpha_keys);
}
PyObject* get_size_keys(PyObject* o, void*) { return key2_list(as_rec(o)->s.size_keys); }
int set_size_keys(PyObject* o, PyObject* v, void*) {
    if (setter_first("size_keys") < 0) return -1;
    if (no_delete(v, "size_keys") < 0) return -1;
    return keys_from<Key2, 2>(v, &as_rec(o)->s.size_keys);
}
PyObject* get_texture_path(PyObject* o, void*) {
    const std::string& p = as_rec(o)->s.texture_path;
    return PyUnicode_FromStringAndSize(p.data(), static_cast<Py_ssize_t>(p.size()));
}
int set_texture_path(PyObject* o, PyObject* v, void*) {
    if (setter_first("texture_path") < 0) return -1;
    if (no_delete(v, "texture_path") < 0) return -1;
    if (!PyUnicode_Check(v)) {
        PyErr_Format(PyExc_TypeError, "ParticleRecord.texture_path must be str, not %.100s",
                     Py_TYPE(v)->tp_name);
        return -1;
    }
    Py_ssize_t n = 0;
    const char* s = PyUnicode_AsUTF8AndSize(v, &n);
    if (s == nullptr) return -1;
    as_rec(o)->s.texture_path.assign(s, static_cast<std::size_t>(n));
    return 0;
}
PyObject* get_pivot(PyObject* o, void*) {
    const auto& p = as_rec(o)->s.pivot;
    return Py_BuildValue("(dd)", p[0], p[1]);
}
int set_pivot(PyObject* o, PyObject* v, void*) {
    if (setter_first("pivot") < 0) return -1;
    if (no_delete(v, "pivot") < 0) return -1;
    double a = 0.0, b = 0.0;
    PyObject* c0 = PySequence_GetItem(v, 0);
    if (c0 == nullptr) return -1;
    const int r0 = as_float(c0, &a);
    Py_DECREF(c0);
    if (r0 < 0) return -1;
    PyObject* c1 = PySequence_GetItem(v, 1);
    if (c1 == nullptr) return -1;
    const int r1 = as_float(c1, &b);
    Py_DECREF(c1);
    if (r1 < 0) return -1;
    as_rec(o)->s.pivot = {a, b};
    return 0;
}

#define PR_D(name, field, doc)                                   \
    {name, cxx_errors::guarded<&get_d<&ParticleState::field>>,   \
     cxx_errors::guarded<&set_d<&ParticleState::field>>, doc,    \
     const_cast<char*>(name)}
#define PR_I(name, field, doc)                                   \
    {name, cxx_errors::guarded<&get_i<&ParticleState::field>>,   \
     cxx_errors::guarded<&set_i<&ParticleState::field>>, doc,    \
     const_cast<char*>(name)}

PyGetSetDef record_getset[] = {
    {"color_keys", cxx_errors::guarded<&get_color_keys>, cxx_errors::guarded<&set_color_keys>, "[(t, r, g, b)], as added.", nullptr},
    {"alpha_keys", cxx_errors::guarded<&get_alpha_keys>, cxx_errors::guarded<&set_alpha_keys>, "[(t, a)], as added.", nullptr},
    {"size_keys", cxx_errors::guarded<&get_size_keys>, cxx_errors::guarded<&set_size_keys>, "[(t, s)], as added.", nullptr},
    PR_D("emit_velocity", emit_velocity, "SetEmitVelocity's value."),
    PR_D("angle_variance", angle_variance, "SetAngleVariance's value (degrees)."),
    PR_D("emit_life", emit_life, "SetEmitLife's value."),
    PR_D("emit_life_variance", emit_life_variance, "SetEmitLifeVariance's value."),
    PR_D("emit_frequency", emit_frequency, "SetEmitFrequency's value."),
    PR_D("effect_life_time", effect_life_time, "SetEffectLifeTime's value."),
    PR_D("inherit", inherit, "SetInheritsVelocity: 1.0 or 0.0."),
    PR_I("draw_old_to_new", draw_old_to_new, "SetDrawOldToNew: 1 or 0."),
    {"texture_path", cxx_errors::guarded<&get_texture_path>, cxx_errors::guarded<&set_texture_path>, "CreateTarget's texture.", nullptr},
    {"emit_pos", cxx_errors::guarded<&get_op<&ParticleState::has_emit_pos, &ParticleState::emit_pos>>,
     cxx_errors::guarded<&set_op<&ParticleState::has_emit_pos, &ParticleState::emit_pos>>,
     "SetEmitPositionAndDirection's position, copied: (x, y, z) or None.",
     const_cast<char*>("emit_pos")},
    {"emit_dir", cxx_errors::guarded<&get_op<&ParticleState::has_emit_dir, &ParticleState::emit_dir>>,
     cxx_errors::guarded<&set_op<&ParticleState::has_emit_dir, &ParticleState::emit_dir>>,
     "SetEmitPositionAndDirection's direction, copied: (x, y, z) or None.",
     const_cast<char*>("emit_dir")},
    PR_D("emit_radius", emit_radius, "SetEmitRadius's value."),
    PR_D("rv_cone", rv_cone, "SetUpRandomVelocity's cone (degrees)."),
    PR_D("rv_speed", rv_speed, "SetUpRandomVelocity's speed."),
    PR_I("blend_mode", blend_mode, "0 alpha, 1 additive (SetTargetAlphaBlendModes)."),
    PR_D("brightness", brightness, "The texture's colour boost (CreateTarget)."),
    PR_I("atlas_cols", atlas_cols, "The sprite sheet's columns (frames)."),
    PR_I("atlas_rows", atlas_rows, "The sprite sheet's rows (variants)."),
    PR_I("playback", playback, "The sprite library's playback code."),
    PR_D("fps", fps, "The sprite library's loop rate."),
    PR_D("size_scale", size_scale, "The sprite library's size scale."),
    {"pivot", cxx_errors::guarded<&get_pivot>, cxx_errors::guarded<&set_pivot>, "The sprite library's quad anchor (x, y).", nullptr},
    PR_I("orient", orient, "The sprite library's orientation code."),
    PR_D("roll_rate", roll_rate, "Billboard tumble, radians/sec."),
    PR_D("seed", seed, "The per-emitter hash seed, drawn from P at construction."),
    PR_D("damping", damping, "SparkParticleController.SetDamping's value."),
    PR_D("tail_length", tail_length, "SparkParticleController.SetTailLength's value."),
    {"duration", cxx_errors::guarded<&get_od<&ParticleState::has_duration, &ParticleState::duration>>,
     cxx_errors::guarded<&set_od<&ParticleState::has_duration, &ParticleState::duration>>,
     "A spark's emission window, or None.", const_cast<char*>("duration")},
    PR_D("effect_age", effect_age, "The effect's age (the registry's advance)."),
    {"stop_age", cxx_errors::guarded<&get_od<&ParticleState::has_stop_age, &ParticleState::stop_age>>,
     cxx_errors::guarded<&set_od<&ParticleState::has_stop_age, &ParticleState::stop_age>>,
     "The age emission stopped at, or None while emitting.",
     const_cast<char*>("stop_age")},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

#undef PR_D
#undef PR_I

PyObject* record_repr(PyObject* o) {
    const ParticleState& s = as_rec(o)->s;
    PyObject* nums = Py_BuildValue("(dd)", s.effect_age, effective_stop_age(s));
    if (nums == nullptr) return nullptr;
    PyObject* r = PyUnicode_FromFormat("<ParticleRecord age, stop=%R %s>", nums,
                                       s.texture_path.c_str());
    Py_DECREF(nums);
    return r;
}

PyTypeObject* record_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.ParticleRecord";
        t.tp_basicsize = sizeof(Record);
        t.tp_flags = Py_TPFLAGS_DEFAULT;  // NOT HAVE_GC: it holds no Python object
        t.tp_doc = "A particle controller's numbers, in its __dict__ as _prec "
                   "(particle_records.h). Not picklable.";
        t.tp_dealloc = cxx_errors::guarded<&record_dealloc>;
        t.tp_repr = cxx_errors::guarded<&record_repr>;
        t.tp_getset = record_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

bool is_record(PyObject* o) { return Py_IS_TYPE(o, record_type()); }

// A new record: the defaults, then the seed (particles.py's __init__ drew
// `presentation_rng.random()` after its defaults). nullptr with the error.
PyObject* make_record() {
    PyTypeObject* type = record_type();
    if (type == nullptr) return nullptr;
    Record* r = PyObject_New(Record, type);
    if (r == nullptr) return nullptr;
    new (&r->s) ParticleState();
    double seed = 0.0;
    if (presrng::draw_random(&seed) < 0) {
        Py_DECREF(r);
        return nullptr;
    }
    r->s.seed = seed;
    return reinterpret_cast<PyObject*>(r);
}

// `c._prec`, a NEW reference, checked to be a ParticleRecord; nullptr with
// TypeError (AttributeError's: a controller with no record).
PyObject* record_of(PyObject* c) {
    PyObject* r = nullptr;
    const int rc = lookup_attr(c, n_prec, &r);
    if (rc < 0) return nullptr;
    if (rc == 0 || !is_record(r)) {
        PyErr_Format(PyExc_TypeError, "%.100s has no ParticleRecord (_prec): not a "
                     "particle controller", Py_TYPE(c)->tp_name);
        Py_XDECREF(r);
        return nullptr;
    }
    return r;
}

// The record of a method's `self` for `fn` in its error, and the args.
struct Self {
    PyObject* rec = nullptr;
    explicit Self(PyObject* self) : rec(record_of(self)) {}
    ~Self() { Py_XDECREF(rec); }
    Self(const Self&) = delete;
    Self& operator=(const Self&) = delete;
    ParticleState& s() { return as_rec(rec)->s; }
};

int check_args(const char* name, Py_ssize_t nargs, PyObject* kwnames, Py_ssize_t want) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) {
        PyErr_Format(PyExc_TypeError, "%s() takes no keyword arguments", name);
        return -1;
    }
    if (nargs != want) {
        PyErr_Format(PyExc_TypeError, "%s() takes exactly %zd arguments (%zd given)", name,
                     want, nargs);
        return -1;
    }
    return 0;
}

// ── The registry ───────────────────────────────────────────────────────────

struct Entry {
    PyObject* controller = nullptr;  // strong
    PyObject* record = nullptr;      // strong (non-GC: no cycle)
    bool operator==(const Entry& o) const { return controller == o.controller; }
    ParticleState& s() const { return as_rec(record)->s; }
};

Registry<Entry>& reg() {
    static Registry<Entry>* r = new Registry<Entry>();  // never destroyed
    return *r;
}

// Release taken entries last to first (CPython's list clear and slice
// assignment drop their old items in that order). A release may run Python.
void release(std::vector<Entry>& taken) {
    for (std::size_t i = taken.size(); i-- > 0;) {
        Py_DECREF(taken[i].record);
        Py_DECREF(taken[i].controller);
    }
    taken.clear();
}

void reg_register(PyObject* c) {
    PyObject* rec = record_of(c);
    if (rec == nullptr) throw py::error_already_set();
    // controller._effect_age = 0.0; controller._stop_age = None
    restart(as_rec(rec)->s);
    Entry e{c, rec};
    if (reg().add(e)) {
        Py_INCREF(c);  // the record's reference is record_of's
    } else {
        Py_DECREF(rec);
    }
}

void reg_deregister(PyObject* c) {
    Entry out;
    if (!reg().remove(Entry{c, nullptr}, &out)) return;
    std::vector<Entry> taken{out};
    release(taken);
}

void reg_advance(py::handle dt_obj) {
    double dt = 0.0;  // dt = float(dt)
    if (as_float(dt_obj.ptr(), &dt) < 0) throw py::error_already_set();
    std::vector<Entry> dropped =
        reg().prune([dt](const Entry& e) { return age_and_keep(e.s(), dt); });
    release(dropped);
}

void reg_reset() {
    std::vector<Entry> taken = reg().take_all();
    release(taken);
}

// ── The descriptor ─────────────────────────────────────────────────────────

struct Desc {
    bool has_iid = false;
    std::uint32_t iid_index = 0, iid_gen = 0;
    V3 emit_pos{0, 0, 0}, emit_dir{0, -1, 0}, emit_vel{0, 0, 0};
    const ParticleState* s = nullptr;
};

struct Skips {
    std::int64_t iid = 0;
    vfx::FeedSkips place;
};

// A row's live object (the row object table): the owner a node reference
// names may be collected while its row waits for the drain.
bool alive(std::int64_t h) { return h >= 0 && rowobj::borrowed(h) != nullptr; }

// particles._controller_set: the emit-from object's own set (a real object:
// its row's `_containing_set` when not None), else the attach node's: a set
// effect root's set, or an object node's owner's set; -1 None.
std::int64_t controller_set(const cb::Mirror& m, const ParticleState& s) {
    if ((s.emit_from == EmitFrom::Row || s.emit_from == EmitFrom::NodeRef) &&
        alive(s.emit_row)) {
        const cb::ObjectRow* r = m.object(s.emit_row);
        if (r != nullptr && r->_containing_set != -1) return r->_containing_set;
    }
    if (s.attach == AttachTo::SetRoot) return s.attach_row;
    if (s.attach == AttachTo::NodeRef && alive(s.attach_row)) {
        const cb::ObjectRow* r = m.object(s.attach_row);
        if (r != nullptr) return r->_containing_set;
    }
    return -1;
}

// particles._descriptor_for, its resolve_attach the session map's row
// (`obj_iid`) and the row's velocity: false = dropped (an object whose
// session-map value is not an InstanceId, counted: Python handed that
// value to the renderer, whose cast raised for the whole frame).
bool describe(const cb::Mirror& m, const ParticleState& s, Desc* d, Skips& skips) {
    d->s = &s;
    if (s.has_emit_pos) d->emit_pos = s.emit_pos;
    if (s.has_emit_dir) d->emit_dir = s.emit_dir;
    switch (s.emit_from) {
        case EmitFrom::Point:
            // The bare point is the world-frame anchor.
            d->emit_pos = s.emit_point;
            break;
        case EmitFrom::Row: {
            const cb::ObjectRow* r = m.object(s.emit_row);
            if (r != nullptr && r->obj_iid >= 0) {
                // Attached: emit_pos / emit_dir stay body-frame.
                d->has_iid = true;
                d->iid_index = static_cast<std::uint32_t>(r->obj_iid >> 32);
                d->iid_gen = static_cast<std::uint32_t>(r->obj_iid & 0xFFFFFFFFLL);
                d->emit_vel = r->_velocity;
                break;
            }
            if (r != nullptr && r->obj_iid == -2) {
                ++skips.iid;
                return false;
            }
            // No render instance: the object's last world location (the
            // wreck site), else the body-frame point as given.
            vfx::Birth b;
            if (vfx::ship_birth(m, s.emit_row, &b)) d->emit_pos = b.position;
            break;
        }
        case EmitFrom::NodeRef: {
            vfx::Birth b;
            if (alive(s.emit_row) && vfx::ship_birth(m, s.emit_row, &b))
                d->emit_pos = b.position;
            break;
        }
        case EmitFrom::None:
        case EmitFrom::Opaque:
            break;
    }
    return true;
}

// The registry's descriptors in order: `ctx` nullptr, each in its own set's
// coordinates (snapshot_descriptors()); else the feed's (no view: none; a
// world-anchored one placed in render space through the Set rows' frames, or
// dropped).
std::vector<Desc> build(const vfx::FeedCtx* ctx, Skips& skips) {
    const cb::Mirror& m = cb::mirror();
    std::vector<Desc> out;
    if (ctx != nullptr && ctx->view == -1) return out;
    out.reserve(reg().live.size());
    for (const Entry& e : reg().live) {
        Desc d;
        if (!describe(m, e.s(), &d, skips)) continue;
        if (ctx != nullptr && !d.has_iid) {
            const std::optional<V3> pos =
                vfx::place(m, *ctx, controller_set(m, e.s()), d.emit_pos, skips.place);
            if (!pos) continue;
            d.emit_pos = *pos;
        }
        out.push_back(d);
    }
    return out;
}

py::tuple tup(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

py::list keys4(const std::vector<Key4>& keys) {
    py::list out;
    for (const Key4& k : keys) out.append(py::make_tuple(k.t, k.r, k.g, k.b));
    return out;
}
py::list keys2(const std::vector<Key2>& keys) {
    py::list out;
    for (const Key2& k : keys) out.append(py::make_tuple(k.t, k.v));
    return out;
}

// One descriptor as the deleted `_descriptor_for` built it.
py::dict desc_dict(const Desc& d) {
    const ParticleState& s = *d.s;
    py::dict o;
    if (d.has_iid) {
        scenegraph::InstanceId id;
        id.index = d.iid_index;
        id.generation = d.iid_gen;
        o["instance_id"] = py::cast(id);
    } else {
        o["instance_id"] = py::none();
    }
    o["emit_pos"] = tup(d.emit_pos);
    o["emit_dir"] = tup(d.emit_dir);
    o["emit_vel_world"] = tup(d.emit_vel);
    o["inherit"] = s.inherit;
    o["emit_velocity"] = s.emit_velocity;
    o["angle_variance"] = s.angle_variance;
    o["emit_life"] = s.emit_life;
    o["emit_life_variance"] = s.emit_life_variance;
    o["emit_frequency"] = s.emit_frequency;
    o["effect_age"] = s.effect_age;
    o["stop_age"] = effective_stop_age(s);
    o["draw_old_to_new"] = s.draw_old_to_new;
    o["blend_mode"] = s.blend_mode;
    o["emit_radius"] = s.emit_radius;
    o["random_velocity_cone"] = s.rv_cone;
    o["random_velocity_speed"] = s.rv_speed;
    o["damping"] = s.damping;
    o["tail_length"] = s.tail_length;
    o["color_keys"] = keys4(scaled_color_keys(s));
    o["alpha_keys"] = keys2(s.alpha_keys);
    o["size_keys"] = keys2(scaled_size_keys(s));
    o["texture_path"] = s.texture_path;
    o["atlas_cols"] = s.atlas_cols;
    o["atlas_rows"] = s.atlas_rows;
    o["seed"] = s.seed;
    o["playback"] = s.playback;
    o["fps"] = s.fps;
    o["pivot"] = py::make_tuple(s.pivot[0], s.pivot[1]);
    o["orient"] = s.orient;
    o["roll_rate"] = s.roll_rate;
    return o;
}

// The descriptors with their states COPIED out of the registry (D3 review
// Nit-1): the readbacks below allocate Python objects, whose collection may
// run a finaliser that changes the registry, so they never read through a
// registry pointer. (The renderer feed makes no Python object: it reads in
// place.)
struct OwnedDescs {
    std::vector<ParticleState> states;
    std::vector<Desc> ds;
};

OwnedDescs owned(std::vector<Desc> ds) {
    OwnedDescs o;
    o.states.reserve(ds.size());   // no reallocation: the pointers hold
    for (Desc& d : ds) {
        o.states.push_back(*d.s);
        d.s = &o.states.back();
    }
    o.ds = std::move(ds);          // the states' buffer moves with them
    return o;
}

py::list desc_list(const OwnedDescs& o) {
    py::list out;
    for (const Desc& d : o.ds) out.append(desc_dict(d));
    return out;
}

glm::vec3 fv(const V3& a) {
    return glm::vec3(static_cast<float>(a[0]), static_cast<float>(a[1]),
                     static_cast<float>(a[2]));
}

// set_particle_emitters' conversion: every double through float, at most 8
// keys of each kind.
renderer::ParticleEmitterDescriptor to_renderer(const Desc& d) {
    const ParticleState& s = *d.s;
    renderer::ParticleEmitterDescriptor e;
    if (d.has_iid) {
        e.instance_id.index = d.iid_index;
        e.instance_id.generation = d.iid_gen;
    }
    e.emit_pos = fv(d.emit_pos);
    e.emit_dir = fv(d.emit_dir);
    e.emit_vel_world = fv(d.emit_vel);
    e.inherit = static_cast<float>(s.inherit);
    e.emit_velocity = static_cast<float>(s.emit_velocity);
    e.angle_variance = static_cast<float>(s.angle_variance);
    e.emit_life = static_cast<float>(s.emit_life);
    e.emit_life_variance = static_cast<float>(s.emit_life_variance);
    e.emit_frequency = static_cast<float>(s.emit_frequency);
    e.effect_age = static_cast<float>(s.effect_age);
    e.stop_age = static_cast<float>(effective_stop_age(s));
    e.draw_old_to_new = static_cast<int>(s.draw_old_to_new);
    e.texture_path = s.texture_path;
    const std::vector<Key4> ck = scaled_color_keys(s);
    e.num_color_keys = 0;
    for (const Key4& k : ck) {
        if (e.num_color_keys >= 8) break;
        renderer::ParticleKey pk;
        pk.t = static_cast<float>(k.t);
        pk.r = static_cast<float>(k.r);
        pk.g = static_cast<float>(k.g);
        pk.b = static_cast<float>(k.b);
        e.color_keys[e.num_color_keys++] = pk;
    }
    auto load2 = [](const std::vector<Key2>& keys, int& count, renderer::ParticleKey* out) {
        count = 0;
        for (const Key2& k : keys) {
            if (count >= 8) break;
            renderer::ParticleKey pk;
            pk.t = static_cast<float>(k.t);
            pk.v = static_cast<float>(k.v);
            out[count++] = pk;
        }
    };
    load2(s.alpha_keys, e.num_alpha_keys, e.alpha_keys);
    load2(scaled_size_keys(s), e.num_size_keys, e.size_keys);
    e.blend_mode = static_cast<int>(s.blend_mode);
    e.emit_radius = static_cast<float>(s.emit_radius);
    e.random_velocity_cone = static_cast<float>(s.rv_cone);
    e.random_velocity_speed = static_cast<float>(s.rv_speed);
    e.damping = static_cast<float>(s.damping);
    e.tail_length = static_cast<float>(s.tail_length);
    e.atlas_cols = static_cast<int>(s.atlas_cols);
    e.atlas_rows = static_cast<int>(s.atlas_rows);
    e.seed = static_cast<float>(s.seed);
    e.playback = static_cast<int>(s.playback);
    e.fps = static_cast<float>(s.fps);
    e.orient = static_cast<int>(s.orient);
    e.roll_rate = static_cast<float>(s.roll_rate);
    e.pivot = glm::vec2(static_cast<float>(s.pivot[0]), static_cast<float>(s.pivot[1]));
    return e;
}

py::dict skips_dict(const Skips& k) {
    py::dict d;
    if (k.place.set_row) d["particles_set_row"] = k.place.set_row;
    if (k.place.frames) d["particles_frames"] = k.place.frames;
    if (k.iid) d["particles_iid"] = k.iid;
    return d;
}

py::dict feed(const py::dict& ctx) {
    // A write (the renderer's emitter list, below): AB-2 first (fix round 1
    // of checkpoint A sweep A10, review I1).
    store_offmain::require_main("particles_feed");
    const vfx::FeedCtx c = vfx::feed_ctx(ctx);
    Skips skips;
    const std::vector<Desc> ds = build(&c, skips);
    std::vector<renderer::ParticleEmitterDescriptor> out;
    out.reserve(ds.size());
    for (const Desc& d : ds) out.push_back(to_renderer(d));
    sink_particle_emitters() = std::move(out);
    return skips_dict(skips);
}

py::tuple v3f(const glm::vec3& a) {
    return py::make_tuple(static_cast<double>(a.x), static_cast<double>(a.y),
                          static_cast<double>(a.z));
}

py::list pushed_keys(const renderer::ParticleKey* keys, int n, bool colour) {
    py::list out;
    for (int i = 0; i < n; ++i) {
        const renderer::ParticleKey& k = keys[i];
        if (colour)
            out.append(py::make_tuple(static_cast<double>(k.t), static_cast<double>(k.r),
                                      static_cast<double>(k.g), static_cast<double>(k.b)));
        else
            out.append(py::make_tuple(static_cast<double>(k.t), static_cast<double>(k.v)));
    }
    return out;
}

py::list emitters_debug() {
    py::list out;
    for (const renderer::ParticleEmitterDescriptor& e : sink_particle_emitters()) {
        py::dict d;
        d["has_instance"] = !(e.instance_id == scenegraph::InstanceId{});
        d["instance_id"] = py::cast(e.instance_id);
        d["emit_pos"] = v3f(e.emit_pos);
        d["emit_dir"] = v3f(e.emit_dir);
        d["emit_vel_world"] = v3f(e.emit_vel_world);
        d["inherit"] = static_cast<double>(e.inherit);
        d["emit_velocity"] = static_cast<double>(e.emit_velocity);
        d["angle_variance"] = static_cast<double>(e.angle_variance);
        d["emit_life"] = static_cast<double>(e.emit_life);
        d["emit_life_variance"] = static_cast<double>(e.emit_life_variance);
        d["emit_frequency"] = static_cast<double>(e.emit_frequency);
        d["effect_age"] = static_cast<double>(e.effect_age);
        d["stop_age"] = static_cast<double>(e.stop_age);
        d["draw_old_to_new"] = e.draw_old_to_new;
        d["color_keys"] = pushed_keys(e.color_keys, e.num_color_keys, true);
        d["alpha_keys"] = pushed_keys(e.alpha_keys, e.num_alpha_keys, false);
        d["size_keys"] = pushed_keys(e.size_keys, e.num_size_keys, false);
        d["texture_path"] = e.texture_path;
        d["blend_mode"] = e.blend_mode;
        d["emit_radius"] = static_cast<double>(e.emit_radius);
        d["random_velocity_cone"] = static_cast<double>(e.random_velocity_cone);
        d["random_velocity_speed"] = static_cast<double>(e.random_velocity_speed);
        d["damping"] = static_cast<double>(e.damping);
        d["tail_length"] = static_cast<double>(e.tail_length);
        d["roll_rate"] = static_cast<double>(e.roll_rate);
        d["atlas_cols"] = e.atlas_cols;
        d["atlas_rows"] = e.atlas_rows;
        d["seed"] = static_cast<double>(e.seed);
        d["playback"] = e.playback;
        d["fps"] = static_cast<double>(e.fps);
        d["pivot"] = py::make_tuple(static_cast<double>(e.pivot.x),
                                    static_cast<double>(e.pivot.y));
        d["orient"] = e.orient;
        out.append(d);
    }
    return out;
}

// A setter's float() into `field`.
template <double ParticleState::*F>
PyObject* set_float(const char* name, PyObject* self, PyObject* v) {
    if (main_first(name) < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    double d = 0.0;
    if (as_float(v, &d) < 0) return nullptr;
    me.s().*F = d;
    Py_RETURN_NONE;
}

// Two float() arguments for a key adder.
int two_floats(const char* name, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
               double* a, double* b) {
    if (check_args(name, nargs, kwnames, 2) < 0) return -1;
    if (as_float(args[0], a) < 0 || as_float(args[1], b) < 0) return -1;
    return 0;
}

}  // namespace

// ── The C method descriptors ───────────────────────────────────────────────

PyObject* add_color_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (main_first("AnimTSParticleController.AddColorKey") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    if (check_args("AddColorKey", nargs, kwnames, 4) < 0) return nullptr;
    double v[4];
    for (int k = 0; k < 4; ++k)
        if (as_float(args[k], &v[k]) < 0) return nullptr;
    me.s().color_keys.push_back(Key4{v[0], v[1], v[2], v[3]});
    Py_RETURN_NONE;
}

PyObject* add_alpha_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (main_first("AnimTSParticleController.AddAlphaKey") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    double t = 0.0, a = 0.0;
    if (two_floats("AddAlphaKey", args, nargs, kwnames, &t, &a) < 0) return nullptr;
    me.s().alpha_keys.push_back(Key2{t, a});
    Py_RETURN_NONE;
}

PyObject* add_size_key(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames) {
    if (main_first("AnimTSParticleController.AddSizeKey") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    double t = 0.0, s = 0.0;
    if (two_floats("AddSizeKey", args, nargs, kwnames, &t, &s) < 0) return nullptr;
    me.s().size_keys.push_back(Key2{t, s});
    Py_RETURN_NONE;
}

PyObject* set_emit_velocity(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::emit_velocity>("AnimTSParticleController.SetEmitVelocity",
                                                    self, v);
}
PyObject* set_angle_variance(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::angle_variance>("AnimTSParticleController.SetAngleVariance",
                                                     self, v);
}
PyObject* set_emit_life(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::emit_life>("AnimTSParticleController.SetEmitLife",
                                                self, v);
}
PyObject* set_emit_life_variance(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::emit_life_variance>(
        "AnimTSParticleController.SetEmitLifeVariance", self, v);
}
PyObject* set_emit_frequency(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::emit_frequency>("AnimTSParticleController.SetEmitFrequency",
                                                     self, v);
}
PyObject* set_effect_life_time(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::effect_life_time>("AnimTSParticleController.SetEffectLifeTime",
                                                       self, v);
}
PyObject* set_emit_radius(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::emit_radius>("AnimTSParticleController.SetEmitRadius",
                                                  self, v);
}
PyObject* set_damping(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::damping>("SparkParticleController.SetDamping",
                                              self, v);
}
PyObject* set_tail_length(PyObject* self, PyObject* v) {
    return set_float<&ParticleState::tail_length>("SparkParticleController.SetTailLength",
                                                  self, v);
}

PyObject* set_inherits_velocity(PyObject* self, PyObject* on) {
    if (main_first("AnimTSParticleController.SetInheritsVelocity") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    const int t = PyObject_IsTrue(on);  // 1.0 if on else 0.0
    if (t < 0) return nullptr;
    me.s().inherit = t ? 1.0 : 0.0;
    Py_RETURN_NONE;
}

PyObject* set_draw_old_to_new(PyObject* self, PyObject* on) {
    if (main_first("AnimTSParticleController.SetDrawOldToNew") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    const int t = PyObject_IsTrue(on);  // 1 if on else 0
    if (t < 0) return nullptr;
    me.s().draw_old_to_new = t ? 1 : 0;
    Py_RETURN_NONE;
}

PyObject* set_texture_cells(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    if (main_first("AnimTSParticleController.SetTextureCells") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    if (check_args("SetTextureCells", nargs, kwnames, 2) < 0) return nullptr;
    std::int64_t cols = 0, rows = 0;
    if (as_int(args[0], &cols) < 0 || as_int(args[1], &rows) < 0) return nullptr;
    // max(1, int(cols)), max(1, int(rows))
    me.s().atlas_cols = cols > 1 ? cols : 1;
    me.s().atlas_rows = rows > 1 ? rows : 1;
    Py_RETURN_NONE;
}

PyObject* set_emit_from_object(PyObject* self, PyObject* obj) {
    if (main_first("AnimTSParticleController.SetEmitFromObject") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    EmitFrom kind = EmitFrom::None;
    std::int64_t row = -1;
    V3 point{0, 0, 0};
    if (obj != Py_None) {
        // The bare-point overload (Effects.CreateDebrisSparks / Explosion
        // with GetRandomPointOnModel()): no GetWorldLocation, and `.x` or a
        // 3-tuple / list.
        const int gwl = has_attr(obj, n_get_world_location);
        if (gwl < 0) return nullptr;
        bool is_point = false;
        if (gwl == 0) {
            const int hx = has_attr(obj, n_x);
            if (hx < 0) return nullptr;
            is_point = hx == 1 ||
                       ((PyTuple_Check(obj) || PyList_Check(obj)) && PySequence_Size(obj) == 3);
        }
        if (is_point) {
            if (read_point(obj, &point) < 0) return nullptr;
            kind = EmitFrom::Point;
        } else {
            std::int64_t h = -1;
            if (dmg_fast_handle(obj, cb::Kind::Object, &h) == 1 && h >= 0) {
                kind = EmitFrom::Row;
                row = h;
            } else {
                PyObject* node_cls = object_node_ref_cls();
                if (node_cls == nullptr) return nullptr;
                const int is_node = PyObject_IsInstance(obj, node_cls);
                if (is_node < 0) return nullptr;
                if (is_node == 1) {
                    kind = EmitFrom::NodeRef;
                    PyObject* owner = node_owner(obj);
                    if (owner == nullptr) return nullptr;
                    std::int64_t oh = -1;
                    if (dmg_fast_handle(owner, cb::Kind::Object, &oh) == 1 && oh >= 0) row = oh;
                    Py_DECREF(owner);
                } else {
                    kind = EmitFrom::Opaque;
                }
            }
        }
    }
    // self._emit_from = obj (the object, GC-visible, in the __dict__)
    if (PyObject_SetAttr(self, n_emit_from, obj) < 0) return nullptr;
    ParticleState& s = me.s();
    s.emit_from = kind;
    s.emit_row = row;
    s.emit_point = point;
    Py_RETURN_NONE;
}

PyObject* attach_effect(PyObject* self, PyObject* node) {
    if (main_first("AnimTSParticleController.AttachEffect") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    AttachTo kind = AttachTo::None;
    std::int64_t row = -1;
    PyObject* root_cls = set_effect_root_cls();
    if (root_cls == nullptr) return nullptr;
    const int is_root = PyObject_IsInstance(node, root_cls);
    if (is_root < 0) return nullptr;
    if (is_root == 1) {
        PyObject* pset = PyObject_GetAttr(node, n_set);  // node.GetSet()
        if (pset == nullptr) return nullptr;
        kind = AttachTo::SetRoot;
        row = pset == Py_None ? -1 : handle_of(pset, cb::Kind::Set);
        Py_DECREF(pset);
    } else {
        PyObject* node_cls = object_node_ref_cls();
        if (node_cls == nullptr) return nullptr;
        const int is_node = PyObject_IsInstance(node, node_cls);
        if (is_node < 0) return nullptr;
        if (is_node == 1) {
            PyObject* owner = node_owner(node);
            if (owner == nullptr) return nullptr;
            std::int64_t oh = -1;
            if (dmg_fast_handle(owner, cb::Kind::Object, &oh) == 1 && oh >= 0) {
                kind = AttachTo::NodeRef;
                row = oh;
            }
            Py_DECREF(owner);
        }
    }
    // self._attach_node = node
    if (PyObject_SetAttr(self, n_attach_node, node) < 0) return nullptr;
    me.s().attach = kind;
    me.s().attach_row = row;
    Py_RETURN_NONE;
}

PyObject* set_emit_position_and_direction(PyObject* self, PyObject* const* args,
                                          Py_ssize_t nargs, PyObject* kwnames) {
    if (main_first("AnimTSParticleController.SetEmitPositionAndDirection") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    if (check_args("SetEmitPositionAndDirection", nargs, kwnames, 2) < 0) return nullptr;
    V3 pos{0, 0, 0}, dir{0, 0, 0};
    const bool has_pos = args[0] != Py_None, has_dir = args[1] != Py_None;
    if (has_pos && read_point(args[0], &pos) < 0) return nullptr;
    if (has_dir && read_point(args[1], &dir) < 0) return nullptr;
    ParticleState& s = me.s();
    s.has_emit_pos = has_pos;
    s.emit_pos = pos;
    s.has_emit_dir = has_dir;
    s.emit_dir = dir;
    Py_RETURN_NONE;
}

PyObject* set_up_random_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (main_first("AnimTSParticleController.SetUpRandomVelocity") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    double cone = 0.0, speed = 0.0;
    if (two_floats("SetUpRandomVelocity", args, nargs, kwnames, &cone, &speed) < 0)
        return nullptr;
    me.s().rv_cone = cone;
    me.s().rv_speed = speed;
    Py_RETURN_NONE;
}

PyObject* set_target_alpha_blend_modes(PyObject* self, PyObject* const* args,
                                       Py_ssize_t nargs, PyObject* kwnames) {
    if (main_first("AnimTSParticleController.SetTargetAlphaBlendModes") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    if (check_args("SetTargetAlphaBlendModes", nargs, kwnames, 2) < 0) return nullptr;
    // The SDK calls this only to request the additive path
    // (SetTargetAlphaBlendModes(0, 7)): any call => additive.
    me.s().blend_mode = 1;
    Py_RETURN_NONE;
}

PyObject* stop_emitting(PyObject* self, PyObject*) {
    if (main_first("AnimTSParticleController.stop_emitting") < 0) return nullptr;
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    particles::stop_emitting(me.s());
    Py_RETURN_NONE;
}

PyObject* is_emitting(PyObject* self, PyObject*) {
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    return PyBool_FromLong(particles::is_emitting(me.s()) ? 1 : 0);
}

PyObject* has_live_particles(PyObject* self, PyObject*) {
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    return PyBool_FromLong(particles::has_live_particles(me.s()) ? 1 : 0);
}

PyObject* effective_stop_age(PyObject* self, PyObject*) {
    Self me(self);
    if (me.rec == nullptr) return nullptr;
    return PyFloat_FromDouble(particles::effective_stop_age(me.s()));
}

// particles_feed(ctx)'s body for a native caller (particle_records.h).
py::dict push_feed(const py::dict& ctx) { return feed(ctx); }

void install(py::module_& m) {
    intern_names();
    PyTypeObject* type = record_type();
    if (type == nullptr) throw py::error_already_set();
    m.attr("ParticleRecord") = py::reinterpret_borrow<py::object>(
        reinterpret_cast<PyObject*>(type));

    m.def("particle_record", [] {
        store_offmain::require_main("particle_record");
        PyObject* r = make_record();
        if (r == nullptr) throw py::error_already_set();
        return py::reinterpret_steal<py::object>(r);
    }, "A new ParticleRecord: the controller defaults, its seed drawn from P.");
    m.def("particles_register",
          [](py::handle c) {
              store_offmain::require_main("particles_register");
              reg_register(c.ptr());
          },
          py::arg("controller"),
          "particles.register: restart the controller (age 0, emitting) and add "
          "it once, by identity, at the end.");
    m.def("particles_deregister",
          [](py::handle c) {
              store_offmain::require_main("particles_deregister");
              reg_deregister(c.ptr());
          },
          py::arg("controller"), "particles.deregister: remove it (absent: nothing).");
    m.def("particles_advance",
          [](py::handle dt) {
              store_offmain::require_main("particles_advance");
              reg_advance(dt);
          },
          py::arg("dt"),
          "particles.advance: age every controller by float(dt); drop those past "
          "their effect life whose particles have all expired, order kept.");
    m.def("particles_reset",
          [] {
              store_offmain::require_main("particles_reset");
              reg_reset();
          },
          "particles.reset: drop every controller.");
    m.def("particles_active", [] {
        // The controllers held first (a reference each, no allocation), then
        // the list built (D3 review Nit-1: no live iterator across it).
        std::vector<py::object> held;
        held.reserve(reg().live.size());
        for (const Entry& e : reg().live)
            held.push_back(py::reinterpret_borrow<py::object>(e.controller));
        py::list out;
        for (const py::object& c : held) out.append(c);
        return out;
    }, "The registered controllers, in order.");
    m.def("particles_active_count",
          [] { return static_cast<std::int64_t>(reg().live.size()); });
    m.def("particles_rows", [] {
        // Copied first (D3 review Nit-1): the numbers and a reference to
        // each controller, then the tuples built.
        struct Row {
            py::object controller;
            double age, stop;
            bool live;
        };
        std::vector<Row> rows;
        rows.reserve(reg().live.size());
        for (const Entry& e : reg().live) {
            const ParticleState& s = e.s();
            rows.push_back({py::reinterpret_borrow<py::object>(e.controller),
                            s.effect_age, effective_stop_age(s),
                            has_live_particles(s)});
        }
        py::list out;
        for (const Row& r : rows)
            out.append(py::make_tuple(r.controller, r.age, r.stop, r.live));
        return out;
    }, "[(controller, effect_age, effective_stop_age, has_live), ...] in order.");
    m.def("particles_snapshot", [] {
        Skips skips;
        return desc_list(owned(build(nullptr, skips)));
    }, "particles.snapshot_descriptors(): every controller's descriptor, in its "
       "own set's coordinates (no view), attached through its row.");
    m.def("particles_feed", &feed, py::arg("ctx"),
          "Push this frame's particle emitters into the renderer (vfx_bindings.h's "
          "ctx); {skip reason: n}.");
    m.def("particles_feed_debug", [](py::object ctx) {
        // No ctx: this frame's view, as the feeds read it (render_feeds.h
        // debug_ctx: configure() first).
        const vfx::FeedCtx c = vfx::feed_ctx(
            ctx.is_none() ? render_feeds::debug_ctx() : ctx.cast<py::dict>());
        Skips skips;
        return desc_list(owned(build(&c, skips)));
    }, py::arg("ctx") = py::none(),
       "TEST-ONLY: the feed's descriptors as host_loop's deleted "
       "_build_particle_render_data returned them, in doubles, for `ctx` "
       "(none: this frame's view).");
    m.def("particles_set_of", [](py::handle c) -> py::object {
        PyObject* rec = record_of(c.ptr());
        if (rec == nullptr) throw py::error_already_set();
        const ParticleState& st = as_rec(rec)->s;
        const std::int64_t h = controller_set(cb::mirror(), st);
        const bool rowless_root = h < -1 && st.attach == AttachTo::SetRoot;
        Py_DECREF(rec);
        // A set effect root whose set has no Set row: the set itself, as
        // the deleted Python's node.GetSet() answered (D3 review Nit-2).
        if (rowless_root)
            return py::getattr(py::getattr(c, n_attach_node), n_set);
        PyObject* o = h >= 0 ? rowobj::get(h) : nullptr;
        if (o == nullptr) return py::none();
        return py::reinterpret_steal<py::object>(o);
    }, py::arg("controller"),
       "The set a controller's world-space emit position is local to "
       "(particles._controller_set), or None.");
    m.def("particle_emitters_debug", &emitters_debug,
          "The pushed particle emitters, as dicts (floats widened; has_instance "
          "False for the unattached sentinel).");
}

// particles.active()'s list for a C caller (OVR-1 fix round 2 F4e: the
// breakup silencer): the registered controllers in order, a NEW list. Raw
// CPython, no C++ escapes (a raw C caller); nullptr with MemoryError.
// The controllers are held FIRST (a reference each, no Python run), then
// the list built from that snapshot: PyList_New can run a collection whose
// Python (a finaliser) registers or deregisters, so the registry's length
// after it is not the list's (checkpoint A sweep A7-X7; the
// particles_active binding's shape).
PyObject* active_list() {
    std::vector<PyObject*> held;
    try {
        held.reserve(reg().live.size());
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    }
    for (const Entry& e : reg().live) held.push_back(Py_NewRef(e.controller));
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(held.size()));
    if (out == nullptr) {
        for (PyObject* c : held) Py_DECREF(c);
        return nullptr;
    }
    for (std::size_t i = 0; i < held.size(); ++i)
        PyList_SET_ITEM(out, static_cast<Py_ssize_t>(i), held[i]);
    return out;
}

}  // namespace dauntless::host::particles
