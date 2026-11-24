// native/src/host/debris_chunks.cc -- the debris chunks' table, tick and
// C getters (debris_chunks.h). Built with -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): the integration, the rotation's
// MakeRotation / MultMatrix, the mesh origin, the frame shift, the matrix
// and the mask release's distance compare are the deleted Python's float
// arithmetic, bit for bit.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "debris_chunks.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <array>
#include <cmath>
#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include <pybind11/stl.h>

#include "app_rows.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/step_scan.h"
#include "frames_rows.h"
#include "instance_ops.h"
#include "method_table.h"
#include "scenegraph/instance.h"
#include "store_offmain.h"
#include "sys_module.h"
#include "walk_support.h"

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace ws = dauntless::host::walk_support;

namespace dauntless::host::debris_chunks {

namespace {

using Mat3 = std::array<double, 9>;
using V3 = std::array<double, 3>;

// key -> the DebrisChunk (an owned reference). Never destroyed (no teardown
// order); emptied by chunks_clear.
std::unordered_map<std::int64_t, PyObject*>& objects() {
    static auto* m = new std::unordered_map<std::int64_t, PyObject*>();
    return *m;
}

PyObject* g_observer = nullptr;  // TEST ONLY; owned
std::int64_t g_frames = 0;       // chunks_counts()["frames"]

struct Names {
    PyObject* cset;
    PyObject* origin_ref;
    PyObject* iid;
};
Names g_n{};

constexpr const char* kPush = "debris chunk transform push";

PyObject* intern(const char* s) {
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) throw py::error_already_set();
    return o;
}

// `self`'s instance dict (a new reference), or nullptr with the error set.
PyObject* dict_of(PyObject* self) { return PyObject_GenericGetDict(self, nullptr); }

// ── THE NATIVE OBJECT (C runtime phase 2 Task 12) ───────────────────────────
// _dauntless_host.DebrisChunkBase: the chunk's native part. Its struct holds
// the record's key while the chunk is live and, once released, the
// record's last values (owned: freed with the object). The shadow class
// (debris_chunk.DebrisChunk) derives it and gets CPython's own __dict__
// (the Python-object slots: `iid`, `_origin_ref`, `_cset`) and
// __weakref__. GC-aware with nothing of its own to visit (the subclass's
// dict is visited by subtype_traverse), as NativeBase is.
struct Chunk {
    PyObject_HEAD
    std::int64_t key;       // the live record's key, -1: released / unspawned
    cb::ChunkRow* parked;   // the released copy, owned; nullptr while live
};

PyTypeObject g_type{};

Chunk* as_chunk(PyObject* o) {
    return (o != nullptr && PyObject_TypeCheck(o, &g_type))
               ? reinterpret_cast<Chunk*>(o)
               : nullptr;
}

// `self`'s record: the live row its key names, else its released copy.
// nullptr with TypeError set for neither.
cb::ChunkRow* row_of(PyObject* self) {
    if (Chunk* c = as_chunk(self)) {
        if (c->key >= 0) {
            if (cb::ChunkRow* r = cb::collision_store().chunk_mut(c->key)) return r;
        }
        if (c->parked != nullptr) return c->parked;
    }
    PyErr_Format(PyExc_TypeError, "%.100s has no debris chunk record",
                 Py_TYPE(self)->tp_name);
    return nullptr;
}

cb::ChunkRow& row_or_throw(PyObject* self) {
    cb::ChunkRow* r = row_of(self);
    if (r == nullptr) throw py::error_already_set();
    return *r;
}

// `d[name]` (borrowed) or nullptr (absent; an error is thrown).
PyObject* dict_item(PyObject* obj, PyObject* name) {
    PyObject* d = dict_of(obj);
    if (d == nullptr) throw py::error_already_set();
    PyObject* v = PyDict_GetItemWithError(d, name);
    Py_DECREF(d);  // the object keeps its dict, so `v` stays borrowed-valid
    if (v == nullptr && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

void dict_set(PyObject* obj, PyObject* name, PyObject* v) {
    PyObject* d = dict_of(obj);
    if (d == nullptr) throw py::error_already_set();
    const int rc = PyDict_SetItem(d, name, v);
    Py_DECREF(d);
    if (rc < 0) throw py::error_already_set();
}

// The render instance of `r`, if it has one.
bool instance_of(const cb::ChunkRow& r, scenegraph::InstanceId* id) {
    if (!r.has_iid) return false;
    id->index = r.iid_index;
    id->generation = r.iid_gen;
    return true;
}

// The TEST-ONLY observer's report of one renderer call.
void observe(PyObject* obj, const char* name, const py::object& value) {
    if (g_observer == nullptr) return;
    const py::object fn = py::reinterpret_borrow<py::object>(g_observer);
    const py::object iid = py::reinterpret_steal<py::object>(
        PyObject_GetAttr(obj, g_n.iid));
    if (!iid) throw py::error_already_set();
    fn(py::str(name), iid, value);
}

// THE ROW AND PYTHON (checkpoint A sweep A9c). A live chunk's row is a node
// of the collision store's map: it does not move when other chunks come
// and go, but RELEASING the chunk frees it (the chunk keeps a copy). The
// observer is Python, and may release the chunk: both calls below read the
// instance from `r` BEFORE the observer runs and do not touch `r` after.
void render_visible(PyObject* obj, const cb::ChunkRow& r, bool v) {
    scenegraph::InstanceId id;
    const bool drawn = instance_of(r, &id);
    observe(obj, "set_visible", py::bool_(v));
    if (drawn) instance_ops::set_visible(id, v);
}

void render_transform(PyObject* obj, const cb::ChunkRow& r, const double m[16]) {
    scenegraph::InstanceId id;
    const bool drawn = instance_of(r, &id);
    if (g_observer != nullptr) {
        py::list l(16);
        for (int i = 0; i < 16; ++i) l[i] = py::float_(m[i]);
        observe(obj, "set_world_transform", l);
    }
    if (drawn) instance_ops::set_world_transform(id, m);
}

// The pending error under `except Exception as _e:
// dev_mode.log_swallowed(context, _e)` (walk_support.h THE SWALLOW), the C
// log (dev_log.h; Ruling OVR-1 slice 4f: no lookup, so a patch of the
// Python name is not called).
void swallow(const char* context) {
    if (ws::swallow_logged(context) < 0) throw py::error_already_set();
}

// ── The arithmetic (math.py's, bit for bit) ───────────────────────────────

// TGMatrix3.MakeRotation(angle, axis): Rodrigues. math.cos raises
// ValueError on an infinity (before math.sin is called).
Mat3 make_rotation(double angle, const V3& axis) {
    if (std::isinf(angle)) {
        PyErr_SetString(PyExc_ValueError, "math domain error");
        throw py::error_already_set();
    }
    const double c = cb::py_cos(angle);
    const double s = cb::py_sin(angle);
    const double t = 1.0 - c;
    const double x = axis[0], y = axis[1], z = axis[2];
    return {t * x * x + c,     t * x * y - s * z, t * x * z + s * y,
            t * x * y + s * z, t * y * y + c,     t * y * z - s * x,
            t * x * z - s * y, t * y * z + s * x, t * z * z + c};
}

// TGMatrix3.MultMatrix: a . b, each element 0.0 + p0 + p1 + p2 (the leading
// 0.0 is load-bearing: tests/unit/test_matrix_multiply_exact.py).
Mat3 mult(const Mat3& a, const Mat3& b) {
    Mat3 r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            r[3 * i + j] = 0.0 + a[3 * i] * b[j] + a[3 * i + 1] * b[3 + j] +
                           a[3 * i + 2] * b[6 + j];
    return r;
}

// The deleted _integrate_rotation(chunk, dt): `cav.x` of None raises.
void integrate_rotation(cb::ChunkRow& r, double dt) {
    if (!r.ang_set) {
        PyErr_SetString(PyExc_AttributeError,
                        "'NoneType' object has no attribute 'x'");
        throw py::error_already_set();
    }
    const V3 cav = r.ang;
    if (!(cav[0] != 0.0 || cav[1] != 0.0 || cav[2] != 0.0)) return;
    const Mat3 rp = make_rotation(cav[0] * dt, {1.0, 0.0, 0.0});
    const Mat3 ry = make_rotation(cav[2] * dt, {0.0, 0.0, 1.0});
    const Mat3 rr = make_rotation(cav[1] * dt, {0.0, 1.0, 0.0});
    const Mat3 delta = mult(mult(rp, ry), rr);
    Mat3 rot;
    for (int i = 0; i < 9; ++i) rot[i] = r.rot[i];
    const Mat3 out = mult(rot, delta);
    for (int i = 0; i < 9; ++i) r.rot[i] = out[i];
}

// ── Release ────────────────────────────────────────────────────────────────

// The deleted _destroy / release_chunk: the record, its state and its place
// forgotten, the key dropped, the last values kept in the object's struct;
// then, with `destroy`, the render instance destroyed.
void release(std::int64_t key, bool destroy) {
    auto& objs = objects();
    auto it = objs.find(key);
    auto& st = cb::collision_store();
    const cb::ChunkRow* live = st.chunk(key);
    if (it == objs.end()) {   // a record with no object: forget it only
        st.forget(cb::kCollChunk, key);
        return;
    }
    const py::object obj = py::reinterpret_steal<py::object>(it->second);
    objs.erase(it);
    const cb::ChunkRow copy = live ? *live : cb::ChunkRow{};
    st.forget(cb::kCollChunk, key);
    if (Chunk* c = as_chunk(obj.ptr())) {
        if (c->parked == nullptr) c->parked = new cb::ChunkRow(copy);
        else *c->parked = copy;
        if (c->key == key) c->key = -1;
    }
    if (destroy) {
        observe(obj.ptr(), "destroy_instance", py::none());
        scenegraph::InstanceId id;
        if (instance_of(copy, &id)) instance_ops::destroy(id);
    }
}

// ── The tick's steps ───────────────────────────────────────────────────────

// The deleted _release_parent_mask_if_clear.
void release_parent_mask_if_clear(std::int64_t key, PyObject* obj) {
    auto& st = cb::collision_store();
    const cb::CollisionState* s = st.find(cb::kCollChunk, key);
    if (s == nullptr || s->disabled.empty()) return;
    PyObject* ref = dict_item(obj, g_n.origin_ref);
    PyObject* parent_b = Py_None;
    if (ref != nullptr && PyWeakref_Check(ref)) {
        // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
        parent_b = PyWeakref_GetObject(ref);  // borrowed
        if (parent_b == nullptr) throw py::error_already_set();
    }
    if (parent_b == Py_None) {
        st.state(cb::kCollChunk, key).disabled.clear();
        return;
    }
    const py::object parent = py::reinterpret_borrow<py::object>(parent_b);
    // from engine.appc.collisions import COLLISION_RADIUS_SCALE, contact_radius
    const py::object coll = sys_module("engine.appc.collisions");
    const py::object scale_o = coll.attr("COLLISION_RADIUS_SCALE");
    const py::object contact_radius = coll.attr("contact_radius");
    // parent.GetWorldLocation() as native code calls it (call_native;
    // checkpoint A sweep A8c-4, M16): an ObjectClass parent's C getter, the
    // attribute only for a parent no App class declares it on.
    static PyObject* const get_loc = PyUnicode_InternFromString("GetWorldLocation");
    if (get_loc == nullptr) throw py::error_already_set();
    PyObject* pl = dauntless::host::method_table::call_native(parent.ptr(), "GetWorldLocation",
                                                              get_loc, nullptr, 0);
    if (pl == nullptr) throw py::error_already_set();
    const py::object p = py::reinterpret_steal<py::object>(pl);
    const double px = ws::as_float(p.attr("x"));
    const double py_ = ws::as_float(p.attr("y"));
    const double pz = ws::as_float(p.attr("z"));
    const cb::ChunkRow& r = row_or_throw(obj);
    const double dx = r.loc[0] - px, dy = r.loc[1] - py_, dz = r.loc[2] - pz;
    const double radius = r.radius;
    // Clear of the parent's CONTACT boundary, exactly as _respond_pair
    // tests it: the parent's radius follows its GetScale().
    const double reach = radius * ws::as_float(scale_o) +
                         ws::as_float(contact_radius(parent));
    if (dx * dx + dy * dy + dz * dz >= reach * reach) {
        if (st.chunk(key) != nullptr)
            st.state(cb::kCollChunk, key).disabled.clear();
    }
}

// The deleted push_transform(c, renderer, view), for a live chunk.
void push_transform(std::int64_t key, PyObject* obj, std::int64_t view) {
    auto& st = cb::collision_store();
    cb::ChunkRow* r = st.chunk_mut(key);
    if (r == nullptr) return;
    // The deleted push_chunk's read of the set's handle (the collision
    // step reads the row's).
    PyObject* cset = dict_item(obj, g_n.cset);
    r->set = frames_rows::handle_of(cset ? py::handle(cset) : py::none());
    if (!r->centroid_set) {
        PyErr_SetString(PyExc_AttributeError,
                        "'NoneType' object has no attribute 'x'");
        swallow(kPush);
        return;
    }
    // _mesh_origin: loc - R . centroid (TGPoint3.MultMatrixLeft).
    const V3& c = r->centroid;
    const double* m = r->rot;   // re-read after any callout below
    const double ox = m[0] * c[0] + m[1] * c[1] + m[2] * c[2];
    const double oy = m[3] * c[0] + m[4] * c[1] + m[5] * c[2];
    const double oz = m[6] * c[0] + m[7] * c[1] + m[8] * c[2];
    V3 pos{r->loc[0] - ox, r->loc[1] - oy, r->loc[2] - oz};
    // frames.in_view(view, set, *o): None outside the viewed frame; the
    // point untouched for an offset == (0, 0, 0). frames.py answers for ANY
    // set (frame_of reads its mapped flag and name), so the row offset is
    // the K3/K4 one, with no set-manager filter: a set never AddSet-ed, or
    // DeleteSet-ed while its chunk lives (the chunk holds it in `_cset`, so
    // its row lives on), is framed from its row as frames.py frames it
    // (Stage 11+12 Task C2 fix round; NOT the render feeds' refusal, which
    // copied their deleted per-frame tables' manager filter).
    static const cb::StepScan kNoScan{};
    cb::Vec3 off{0.0, 0.0, 0.0};
    switch (cb::offset_between(cb::mirror(), kNoScan, view, r->set, off)) {
        case cb::OffsetStatus::ok:
            break;
        case cb::OffsetStatus::none:
            if (!r->frame_hidden) {
                render_visible(obj, *r, false);
                if ((r = st.chunk_mut(key)) == nullptr) return;
                r->frame_hidden = true;
            }
            return;
        default:
            // An unresolved frame (frame_of raised at the set's door: a
            // broken map; ruling A3-2) or a handle naming no live row
            // (unreachable while the chunk holds its set): frames.py
            // raises there, and the deleted body swallowed it. Counted.
            ++g_frames;
            PyErr_SetString(PyExc_ValueError,
                            "debris chunk: the chunk's frame is unresolved "
                            "(or its set has no live row)");
            swallow(kPush);
            return;
    }
    if (r->frame_hidden) {
        render_visible(obj, *r, true);
        if ((r = st.chunk_mut(key)) == nullptr) return;
        r->frame_hidden = false;
    }
    if (!(off[0] == 0.0 && off[1] == 0.0 && off[2] == 0.0))
        pos = {pos[0] + off[0], pos[1] + off[1], pos[2] + off[2]};
    // host_loop._world_matrix_from(TGPoint3(*pos), rot, render_scale).
    m = r->rot;
    const double s = r->render_scale;
    const double tm[16] = {m[0] * s, m[1] * s, m[2] * s, pos[0],
                           m[3] * s, m[4] * s, m[5] * s, pos[1],
                           m[6] * s, m[7] * s, m[8] * s, pos[2],
                           0.0,      0.0,      0.0,      1.0};
    render_transform(obj, *r, tm);
}

void tick(double dt) {
    store_offmain::require_main("chunks_tick");  // AB-2: before the compute check
    cb::refuse_during_compute("chunks_tick");
    auto& st = cb::collision_store();
    // 1. while len(_live) > kMaxLiveChunks: evict the oldest.
    const py::object cap =
        sys_module("engine.appc.debris_chunk").attr("kMaxLiveChunks");
    for (;;) {
        const py::int_ n(st.chunk_order().size());
        const int gt = PyObject_RichCompareBool(n.ptr(), cap.ptr(), Py_GT);
        if (gt < 0) throw py::error_already_set();
        if (gt == 0) break;
        release(st.chunk_order().front(), true);
    }
    // No set-manager sync: the offsets below read no membership.
    const std::int64_t view = frames_rows::view_handle();
    // 2. Integrate every chunk.
    const std::vector<std::int64_t> order = st.chunk_order();
    for (const std::int64_t key : order) {
        cb::ChunkRow* r = st.chunk_mut(key);
        if (r == nullptr) continue;
        const V3 v = r->vel;
        r->loc = {r->loc[0] + v[0] * dt, r->loc[1] + v[1] * dt,
                  r->loc[2] + v[2] * dt};
        integrate_rotation(*r, dt);
    }
    // 3. Masks are released after EVERY chunk has moved, so both sides of a
    // chunk-chunk pair judge separation on the same positions.
    for (const std::int64_t key : order) {
        const auto it = objects().find(key);
        if (it == objects().end() || st.chunk(key) == nullptr) continue;
        const py::object obj = py::reinterpret_borrow<py::object>(it->second);
        release_parent_mask_if_clear(key, obj.ptr());
        push_transform(key, obj.ptr(), view);
    }
}

void clear(bool destroy) {
    auto& st = cb::collision_store();
    const std::vector<std::int64_t> order = st.chunk_order();
    for (const std::int64_t key : order) release(key, destroy);
    // Objects whose record a direct forget dropped (never the engine's way).
    auto& objs = objects();
    while (!objs.empty()) {
        auto it = objs.begin();
        PyObject* o = it->second;
        objs.erase(it);
        Py_DECREF(o);
    }
    st.clear_chunks();
    g_frames = 0;
}

V3 xyz(const py::handle& v) {
    const py::sequence s = py::reinterpret_borrow<py::sequence>(v);
    if (s.size() != 3) throw py::value_error("debris chunk: need (x, y, z)");
    return {ws::as_float(s[0]), ws::as_float(s[1]), ws::as_float(s[2])};
}

std::int64_t spawn(py::handle chunk, py::handle iid, py::handle origin_ship,
                   std::int64_t cells, double mass, double radius, double scale,
                   py::handle centroid, py::handle loc,
                   const std::array<double, 9>& rot9, py::handle vel,
                   py::handle angular, std::int64_t obj_id, py::handle set,
                   double render_scale) {
    store_offmain::require_main("chunk_spawn");  // AB-2: before the compute check
    cb::refuse_during_compute("chunk_spawn");
    Chunk* c = as_chunk(chunk.ptr());
    if (c == nullptr) throw py::type_error("chunk_spawn: not a DebrisChunk");
    if (c->key >= 0) throw py::value_error("chunk_spawn: the chunk is already live");
    // weakref.ref(origin_ship): a chunk outlives its parent by design.
    PyObject* ref = PyWeakref_NewRef(origin_ship.ptr(), nullptr);
    if (ref == nullptr) throw py::error_already_set();
    const py::object refo = py::reinterpret_steal<py::object>(ref);
    cb::ChunkRow r;
    r.loc = xyz(loc);
    for (int i = 0; i < 9; ++i) r.rot[i] = rot9[i];
    r.vel = xyz(vel);
    r.ang_set = !angular.is_none();
    if (r.ang_set) r.ang = xyz(angular);
    r.mass = mass;
    r.radius = radius;
    r.scale = scale;
    r.obj_id = obj_id;
    r.set = frames_rows::handle_of(set);
    r.centroid_set = !centroid.is_none();
    if (r.centroid_set) r.centroid = xyz(centroid);
    r.render_scale = render_scale;
    if (py::isinstance<scenegraph::InstanceId>(iid)) {
        const auto id = iid.cast<scenegraph::InstanceId>();
        r.has_iid = true;
        r.iid_index = id.index;
        r.iid_gen = id.generation;
    }
    r.cells = cells;
    auto& st = cb::collision_store();
    const std::int64_t key = st.add_chunk();
    dict_set(chunk.ptr(), g_n.origin_ref, ref);
    dict_set(chunk.ptr(), g_n.cset, set.ptr());
    c->key = key;
    delete c->parked;
    c->parked = nullptr;
    st.set_chunk(key, r);
    // register_chunk + set_disabled_ids(self, frozenset()): its state.
    st.state(cb::kCollChunk, key).disabled.clear();
    objects()[key] = py::reinterpret_borrow<py::object>(chunk).release().ptr();
    return key;
}

py::object v3(const V3& v) { return py::make_tuple(v[0], v[1], v[2]); }

}  // namespace

// ── For the rock ghost pairs ───────────────────────────────────────────────

bool is_live(PyObject* chunk) {
    const Chunk* c = as_chunk(chunk);
    if (c == nullptr || c->key < 0) return false;
    const auto it = objects().find(c->key);
    return it != objects().end() && it->second == chunk &&
           cb::collision_store().chunk(c->key) != nullptr;
}

bool is_chunk(PyObject* o) { return as_chunk(o) != nullptr; }

int set_containing_set(PyObject* chunk, PyObject* s) {
    try {
        store_offmain::require_main("DebrisChunk containing set");  // AB-2
        cb::refuse_during_compute("DebrisChunk containing set");
        row_or_throw(chunk);  // no record: refused before anything is stored
        const std::int64_t h = frames_rows::handle_of(py::handle(s));
        // The store drops the old `_cset` value: its dealloc may run Python
        // that releases the chunk (its live row is freed, the chunk keeps a
        // copy). The record is fetched AFTER the store (checkpoint A sweep
        // A9c).
        dict_set(chunk, g_n.cset, s);
        row_or_throw(chunk).set = h;
        return 0;
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
}

const cb::ChunkRow* record_of(PyObject* chunk) { return row_of(chunk); }

// ── For the collision step's roster (Stage 11+12 Task C1) ──────────────────

std::vector<std::pair<std::int64_t, PyObject*>> live_entries() {
    std::vector<std::pair<std::int64_t, PyObject*>> out;
    for (const std::int64_t key : cb::collision_store().chunk_order()) {
        const auto it = objects().find(key);
        if (it != objects().end()) out.emplace_back(key, it->second);
    }
    return out;
}

// ── The C method descriptors ───────────────────────────────────────────────

PyObject* get_world_location(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? make_point_nothrow(r->loc[0], r->loc[1], r->loc[2]) : nullptr;
}

PyObject* get_translate(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? make_point_nothrow(r->loc[0], r->loc[1], r->loc[2]) : nullptr;
}

// SetTranslateXYZ(x, y, z): `_loc = TGPoint3(float(x), float(y), float(z))`.
PyObject* set_translate_xyz(PyObject* self, PyObject* const* args,
                            Py_ssize_t nargs, PyObject* kwnames) {
    // AB-2 (checkpoint A sweep A10): the thread FIRST, before the
    // arguments are bound or converted and before the compute check.
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "DebrisChunk.SetTranslateXYZ: off the main thread "
                        "(native_combat._MAIN_IDENT); nothing was written");
        return nullptr;
    }
    static const char* const names[3] = {"x", "y", "z"};
    PyObject* v[3] = {nullptr, nullptr, nullptr};
    if (nargs > 3) {
        PyErr_Format(PyExc_TypeError,
                     "SetTranslateXYZ() takes 3 positional arguments but %zd "
                     "were given", nargs);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) v[i] = args[i];
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* name = PyTuple_GET_ITEM(kwnames, k);
        int which = -1;
        for (int j = 0; j < 3; ++j)
            if (PyUnicode_CompareWithASCIIString(name, names[j]) == 0) which = j;
        if (which < 0 || v[which] != nullptr) {
            PyErr_Format(PyExc_TypeError,
                         "SetTranslateXYZ() got an unexpected or repeated "
                         "keyword argument %R", name);
            return nullptr;
        }
        v[which] = args[nargs + k];
    }
    for (int j = 0; j < 3; ++j)
        if (v[j] == nullptr) {
            PyErr_Format(PyExc_TypeError,
                         "SetTranslateXYZ() missing required argument '%s'",
                         names[j]);
            return nullptr;
        }
    double d[3];
    for (int j = 0; j < 3; ++j) {
        d[j] = PyFloat_AsDouble(v[j]);
        if (d[j] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    try {
        cb::refuse_during_compute("DebrisChunk.SetTranslateXYZ");
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return nullptr;
    }
    cb::ChunkRow* r = row_of(self);
    if (r == nullptr) return nullptr;
    r->loc = {d[0], d[1], d[2]};
    Py_RETURN_NONE;
}

PyObject* get_world_rotation(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? make_matrix(r->rot) : nullptr;
}

PyObject* get_velocity(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? make_point_nothrow(r->vel[0], r->vel[1], r->vel[2]) : nullptr;
}

PyObject* get_radius(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? PyFloat_FromDouble(r->radius) : nullptr;
}

PyObject* get_mass(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? PyFloat_FromDouble(r->mass) : nullptr;
}

PyObject* get_scale(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? PyFloat_FromDouble(r->scale) : nullptr;
}

PyObject* get_obj_id(PyObject* self, PyObject*) {
    const cb::ChunkRow* r = row_of(self);
    return r ? PyLong_FromLongLong(r->obj_id) : nullptr;
}

PyObject* get_containing_set(PyObject* self, PyObject*) {
    PyObject* d = dict_of(self);
    if (d == nullptr) return nullptr;
    PyObject* v = PyDict_GetItemWithError(d, g_n.cset);
    Py_DECREF(d);
    if (v == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return Py_NewRef(v);
}

// ── The native type ────────────────────────────────────────────────────────

namespace {

PyObject* is_immobile(PyObject*, PyObject*) { Py_RETURN_FALSE; }

// No hull: a hit on a chunk damages nothing (the native damage entry).
PyObject* get_hull(PyObject*, PyObject*) { Py_RETURN_NONE; }

PyMethodDef g_methods[] = {
    {"GetWorldLocation", cxx_errors::meth<&get_world_location>(), METH_NOARGS,
     "The PIECE's centre (world, its set's coordinates), a fresh TGPoint3."},
    {"GetTranslate", cxx_errors::meth<&get_translate>(), METH_NOARGS,
     "The PIECE's centre, a fresh TGPoint3 (the same record read as "
     "GetWorldLocation)."},
    {"SetTranslateXYZ", cxx_errors::meth<&set_translate_xyz>(),
     METH_FASTCALL | METH_KEYWORDS,
     "SetTranslateXYZ(x, y, z): move the piece's centre (the record)."},
    {"GetWorldRotation", cxx_errors::meth<&get_world_rotation>(), METH_NOARGS,
     "The chunk's world rotation, a fresh TGMatrix3 (row-major, "
     "column-vector convention)."},
    {"GetVelocity", cxx_errors::meth<&get_velocity>(), METH_NOARGS,
     "The chunk's velocity (GU/s), a fresh TGPoint3."},
    {"GetRadius", cxx_errors::meth<&get_radius>(), METH_NOARGS,
     "The chunk's collision radius, already its world size in GU "
     "(collisions.world_radius does not scale it)."},
    {"GetMass", cxx_errors::meth<&get_mass>(), METH_NOARGS,
     "The chunk's mass: the parent's, by its share of the parent's cells."},
    {"GetScale", cxx_errors::meth<&get_scale>(), METH_NOARGS,
     "The RENDER scale of the parent's shared model (not a size factor)."},
    {"GetObjID", cxx_errors::meth<&get_obj_id>(), METH_NOARGS,
     "The chunk's own id (far above any SDK ObjID band)."},
    {"GetContainingSet", cxx_errors::meth<&get_containing_set>(), METH_NOARGS,
     "The set the piece's coordinates are expressed in: its parent's at "
     "severance, or None."},
    {"IsImmobile", cxx_errors::meth<&is_immobile>(), METH_NOARGS, "False: a chunk moves."},
    {"GetHull", cxx_errors::meth<&get_hull>(), METH_NOARGS,
     "None: a chunk has no hull, so a hit on it damages nothing."},
    {nullptr, nullptr, 0, nullptr},
};

PyObject* chunk_new(PyTypeObject* t, PyObject*, PyObject*) {
    // object.__new__ with no arguments, as NativeBase's (native_base.cc
    // nb_new): it initialises a managed-dict subclass's inline values.
    static PyObject* no_args = PyTuple_New(0);
    if (no_args == nullptr) return nullptr;
    PyObject* o = PyBaseObject_Type.tp_new(t, no_args, nullptr);
    if (o == nullptr) return nullptr;
    Chunk* c = reinterpret_cast<Chunk*>(o);
    c->key = -1;
    c->parked = nullptr;
    return o;
}

void chunk_dealloc(PyObject* o) {
    // Only a released chunk dies: the live table holds every live one.
    PyObject_GC_UnTrack(o);
    Chunk* c = reinterpret_cast<Chunk*>(o);
    delete c->parked;
    c->parked = nullptr;
    Py_TYPE(o)->tp_free(o);
}

int chunk_traverse(PyObject*, visitproc, void*) noexcept { return 0; }
int chunk_clear_slots(PyObject*) { return 0; }

bool ready_type() {
    static bool ready = false;
    if (ready) return true;
    Py_SET_REFCNT(reinterpret_cast<PyObject*>(&g_type), 1);
    g_type.tp_name = "_dauntless_host.DebrisChunkBase";
    g_type.tp_basicsize = sizeof(Chunk);
    g_type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC;
    g_type.tp_doc =
        "A debris chunk's native part (debris_chunks.h): its record's key "
        "while live, its released copy after; the record's getters.";
    g_type.tp_new = cxx_errors::guarded<&chunk_new>;
    g_type.tp_dealloc = cxx_errors::guarded<&chunk_dealloc>;
    g_type.tp_traverse = cxx_errors::nothrow<&chunk_traverse>;
    g_type.tp_clear = cxx_errors::guarded<&chunk_clear_slots>;
    g_type.tp_methods = g_methods;
    if (PyType_Ready(&g_type) < 0) return false;
    ready = true;
    return true;
}

}  // namespace

void install(py::module_& m) {
    if (!ready_type()) throw py::error_already_set();
    Py_INCREF(&g_type);
    if (PyModule_AddObject(m.ptr(), "DebrisChunkBase",
                           reinterpret_cast<PyObject*>(&g_type)) < 0) {
        Py_DECREF(&g_type);
        throw py::error_already_set();
    }
    g_n.cset = intern("_cset");
    g_n.origin_ref = intern("_origin_ref");
    g_n.iid = intern("iid");

    m.def("chunk_spawn", &spawn, py::arg("chunk"), py::arg("iid"),
          py::arg("origin_ship"), py::arg("cells"), py::arg("mass"),
          py::arg("radius"), py::arg("scale"), py::arg("centroid"),
          py::arg("loc"), py::arg("rot9"), py::arg("vel"), py::arg("angular"),
          py::arg("obj_id"), py::arg("set"), py::arg("render_scale"),
          "Register a debris chunk's record (debris_chunks.h) and make it "
          "live, the newest: its key. `centroid` / `angular` may be None; "
          "an `iid` that is no InstanceId draws nothing.");
    m.def("chunk_key",
          [](py::handle chunk) -> py::object {
              const Chunk* c = as_chunk(chunk.ptr());
              if (c == nullptr || c->key < 0) return py::none();
              return py::int_(c->key);
          },
          py::arg("obj"),
          "The live record's key of a DebrisChunk (its collision-store "
          "key), None for a released chunk or any other object.");
    m.def("chunks_tick", &tick, py::arg("dt"),
          "The debris chunks' frame (debris_chunks.h THE TICK): the cap's "
          "eviction, the integration, the mask release, the transform push "
          "in the viewed set (frame_view_set, pushed just before).");
    m.def("chunks_live",
          [] {
              py::list out;
              for (const std::int64_t key : cb::collision_store().chunk_order()) {
                  const auto it = objects().find(key);
                  if (it != objects().end()) out.append(py::handle(it->second));
              }
              return out;
          },
          "The live chunks, oldest first (debris_chunk.live()).");
    m.def("chunks_clear",
          [](bool destroy) {
              // Host-only, main thread (final review W-5, ruling AB-2): the
              // released collision walk reads the chunk records it drops.
              store_offmain::require_main("chunks_clear");
              clear(destroy);
          },
          py::arg("destroy") = false,
          "Release every chunk (oldest first); with `destroy`, destroy its "
          "render instance too (the mission swap). No argument: the "
          "per-test reset (nothing drawn). Main thread only (RuntimeError "
          "off it).");
    m.def("chunk_row",
          [](py::handle chunk) {
              const cb::ChunkRow& r = row_or_throw(chunk.ptr());
              py::tuple rot(9);
              for (int i = 0; i < 9; ++i) rot[i] = py::float_(r.rot[i]);
              // Live: the record is a store row (not the released copy).
              const bool live = as_chunk(chunk.ptr())->key >= 0;
              return py::make_tuple(
                  v3(r.loc), rot, v3(r.vel),
                  r.ang_set ? v3(r.ang) : py::object(py::none()),
                  r.frame_hidden, r.mass, r.radius, r.scale, r.obj_id, r.set,
                  r.centroid_set ? v3(r.centroid) : py::object(py::none()),
                  r.cells, live);
          },
          py::arg("chunk"),
          "The chunk's record (live, or its released copy): (loc, rot9, "
          "vel, ang|None, frame_hidden, mass, radius, scale, obj_id, "
          "set_handle, centroid|None, cells, live).");
    m.def("chunk_set",
          [](py::handle chunk, const std::string& what, py::handle value) {
              store_offmain::require_main("chunk_set");  // AB-2: before the compute check
              cb::refuse_during_compute("chunk_set");
              row_or_throw(chunk.ptr());  // no record: refused first
              // Each value is converted BEFORE the record is taken: the
              // conversion runs Python (a component's __float__, a
              // __bool__) that may release the chunk and free its live row
              // (checkpoint A sweep A9c).
              if (what == "loc") {
                  const V3 v = xyz(value);
                  row_or_throw(chunk.ptr()).loc = v;
              } else if (what == "vel") {
                  const V3 v = xyz(value);
                  row_or_throw(chunk.ptr()).vel = v;
              } else if (what == "ang") {
                  const bool set = !value.is_none();
                  const V3 v = set ? xyz(value) : V3{0.0, 0.0, 0.0};
                  cb::ChunkRow& r = row_or_throw(chunk.ptr());
                  r.ang_set = set;
                  if (set) r.ang = v;
              } else if (what == "frame_hidden") {
                  const int t = PyObject_IsTrue(value.ptr());
                  if (t < 0) throw py::error_already_set();
                  row_or_throw(chunk.ptr()).frame_hidden = t == 1;
              } else if (what == "set") {
                  if (set_containing_set(chunk.ptr(), value.ptr()) < 0)
                      throw py::error_already_set();
              } else {
                  throw py::value_error("chunk_set: unknown field " + what);
              }
          },
          py::arg("chunk"), py::arg("what"), py::arg("value"),
          "Write one field of the chunk's record: loc / vel / ang ((x, y, z); "
          "ang may be None), frame_hidden, set (the containing set object).");
    m.def("chunks_set_render_observer",
          [](py::object fn) {
              PyObject* old = g_observer;
              g_observer = fn.is_none() ? nullptr : fn.release().ptr();
              Py_XDECREF(old);
          },
          py::arg("fn") = py::none(),
          "TEST ONLY: fn(name, iid, value) for each renderer call the chunk "
          "tick and chunks_clear make (debris_chunks.h); no argument: off.");
    m.def("chunks_counts",
          [] {
              py::dict d;
              d["frames"] = g_frames;
              return d;
          },
          "{'frames': n}: transform pushes skipped for an unresolved "
          "frame (frames.py raises there), since the last chunks_clear.");
}

}  // namespace dauntless::host::debris_chunks
