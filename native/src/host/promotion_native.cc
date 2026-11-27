// native/src/host/promotion_native.cc -- rock promotion in C (C runtime
// phase 2 T19b S6). The rules are in promotion_native.h; the comments name
// the deleted engine/rocks/promotion.py function each body replaces.
#include "promotion_native.h"

#include "countdown_walks.h"
#include "cxx_errors.h"
#include "death_walk.h"
#include "dev_log.h"
#include "method_table.h"
#include "subsystems_native.h"
#include "walk_support.h"

#include "dauntless/combat/py_math.h"

#include <cstdint>
#include <cstdio>
#include <initializer_list>
#include <set>
#include <unordered_map>
#include <utility>
#include <vector>

namespace dauntless::host::promotion_native {
namespace {

namespace mt = dauntless::host::method_table;
namespace sh = dauntless::host::subsystems::shared;
namespace ws = dauntless::host::walk_support;

// An owned reference, released at scope end.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p); }
    void reset(PyObject* o) {
        PyObject* old = p;
        p = o;
        Py_XDECREF(old);
    }
    explicit operator bool() const { return p != nullptr; }
    PyObject* get() const { return p; }
};

// ── the state (the deleted module globals) ───────────────────────────────

using Key = std::uint64_t;
// `_promoted`: key -> rock, insertion order, each a STRONG reference.
std::vector<std::pair<Key, PyObject*>> g_promoted;
// `_damaged`: key -> hull fraction (0, 1).
std::unordered_map<Key, double> g_damaged;
// `_destroyed`: keys whose promoted rock died.
std::set<Key> g_destroyed;
// `_last`: the game time of the last acting tick (none: g_has_last false).
bool g_has_last = false;
double g_last = 0.0;
// `_view_set`: the SetClass the player was last promoted into (STRONG).
PyObject* g_view_set = nullptr;

struct Names {
    PyObject *GetWorldLocation, *GetContainingSet, *GetTarget, *GetHull, *GetCondition,
        *GetMaxCondition, *SetCondition, *RemoveObjectFromSet, *GetObject, *GetName,
        *SetTranslateXYZ, *SetMatrixRotation, *MakeRotation, *SetAngularVelocity,
        *publish_velocity, *SetTargetable, *SetScannable, *SetHailable, *AddObjectToSet, *x, *y,
        *z, *far_enabled, *rockfield_query_large, *rockfield_set_promoted, *field_key, *key, *pos,
        *radius, *rock, *axis, *rate, *phase, *name, *kind, *major, *catalogue_index,
        *exact_radius, *seed, *promote_range_gu, *demote_range_mult, *near_large_billboard_gu,
        *near_fade_gu, *promote_min_radius_gu, *promote_max, *near_tumble_scale, *promote_hz;
} n{};

// obj.<name>(*args) as native code calls it (THE RULE). NEW, or nullptr.
PyObject* call(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args) {
    const char* nm = PyUnicode_AsUTF8(name);
    if (nm == nullptr) return nullptr;
    return mt::call_native(obj, nm, name, args.begin(), static_cast<Py_ssize_t>(args.size()));
}

// obj.<name>(*args) by attribute (the renderer `r`). NEW, or nullptr.
PyObject* call_attr(PyObject* obj, PyObject* name, std::initializer_list<PyObject*> args) {
    Ref f(PyObject_GetAttr(obj, name));
    if (!f) return nullptr;
    return PyObject_Vectorcall(f.get(), args.begin(), args.size(), nullptr);
}

// float(x) into *out: 0, or -1.
int as_double(PyObject* x, double* out) {
    *out = PyFloat_AsDouble(x);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// A dict / set key as the C containers hold it: 0, or -1 (TypeError for a
// non-int, OverflowError outside [0, 2**64)).
int key_of(PyObject* k, Key* out) {
    *out = PyLong_AsUnsignedLongLong(k);
    return (*out == static_cast<Key>(-1) && PyErr_Occurred()) ? -1 : 0;
}

// Drop `o` with any pending error kept (a dealloc may run Python).
void drop_keeping_error(PyObject* o) {
    if (o == nullptr) return;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    Py_DECREF(o);
    PyErr_Restore(t, v, tb);
}

// The fetched exception (t, v, tb) becomes the context of the one now
// raised (a `finally` that raises). Takes the three references.
void chain_exceptions(PyObject* t, PyObject* v, PyObject* tb) {
#if PY_VERSION_HEX < 0x030C0000
    _PyErr_ChainExceptions(t, v, tb);
#else
    PyErr_NormalizeException(&t, &v, &tb);
    if (v != nullptr && tb != nullptr) PyException_SetTraceback(v, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    _PyErr_ChainExceptions1(v);
#endif
}

// ── _promoted's dict operations ─────────────────────────────────────────

std::ptrdiff_t find(Key key) {
    for (std::size_t i = 0; i < g_promoted.size(); ++i)
        if (g_promoted[i].first == key) return static_cast<std::ptrdiff_t>(i);
    return -1;
}

// `_promoted.pop(key)`: the rock (the container's reference, now the
// caller's), or nullptr with KeyError.
PyObject* pop_promoted(Key key) {
    const std::ptrdiff_t i = find(key);
    if (i < 0) {
        Ref k(PyLong_FromUnsignedLongLong(key));
        if (k) PyErr_SetObject(PyExc_KeyError, k.get());
        return nullptr;
    }
    PyObject* rock = g_promoted[i].second;
    g_promoted.erase(g_promoted.begin() + i);
    return rock;
}

// Room for one more tracked rock, made BEFORE the rock joins its set: the
// only allocation tracking needs, so set_promoted after it cannot throw and
// no rock is left in a set untracked (no half state after a C++ error;
// checkpoint A sweep A9a item 12). Throws std::bad_alloc; TEST-ONLY fault
// point "promotion.track". reserve(size + 1) gives up the vector's
// geometric growth (an exact-fit reallocation per new rock at capacity):
// accepted, g_promoted never holds more than the promote_max dial.
void reserve_promoted() {
    cxx_errors::fault_point("promotion.track");
    g_promoted.reserve(g_promoted.size() + 1);
}

// `_promoted[key] = rock` (an existing key keeps its place). The reference
// is taken only once the entry exists (a throwing append takes nothing).
void set_promoted(Key key, PyObject* rock) {
    const std::ptrdiff_t i = find(key);
    if (i >= 0) {
        Py_INCREF(rock);
        PyObject* old = g_promoted[i].second;
        g_promoted[i].second = rock;
        Py_DECREF(old);
        return;
    }
    g_promoted.emplace_back(key, rock);
    Py_INCREF(rock);
}

// `list(_promoted.items())`: a snapshot holding its own references.
struct Snapshot {
    std::vector<std::pair<Key, PyObject*>> items;
    Snapshot() : items(g_promoted) {
        for (auto& e : items) Py_INCREF(e.second);
    }
    Snapshot(const Snapshot&) = delete;
    Snapshot& operator=(const Snapshot&) = delete;
    ~Snapshot() {
        for (auto& e : items) drop_keeping_error(e.second);
    }
};

// ── the helpers ──────────────────────────────────────────────────────────

// _dial(name): far_dials.get(name), looked up at each call. NEW.
PyObject* dial(PyObject* name) { return sh::call_mod("engine.rocks.far_dials", "get", {name}); }

int dial_double(PyObject* name, double* out) {
    Ref v(dial(name));
    if (!v) return -1;
    return as_double(v.get(), out);
}

// _demote_cap(): min(range * mult, billboard - fade - 1.0), first wins.
int demote_cap(double* out) {
    double a, b, c, d;
    if (dial_double(n.promote_range_gu, &a) < 0 || dial_double(n.demote_range_mult, &b) < 0 ||
        dial_double(n.near_large_billboard_gu, &c) < 0 || dial_double(n.near_fade_gu, &d) < 0)
        return -1;
    const double first = a * b;
    const double second = c - d - 1.0;
    *out = second < first ? second : first;
    return 0;
}

// _loc(obj): (p.x, p.y, p.z) of obj.GetWorldLocation(). 0, or -1.
int loc(PyObject* obj, double out[3]) {
    Ref p(call(obj, n.GetWorldLocation, {}));
    if (!p) return -1;
    PyObject* const axes[3] = {n.x, n.y, n.z};
    for (int i = 0; i < 3; ++i) {
        Ref v(PyObject_GetAttr(p.get(), axes[i]));
        if (!v || as_double(v.get(), &out[i]) < 0) return -1;
    }
    return 0;
}

// _dist(rock, player): math.dist(_loc(rock), _loc(player)).
int dist(PyObject* rock, PyObject* player, double* out) {
    double a[3], b[3];
    if (loc(rock, a) < 0 || loc(player, b) < 0) return -1;
    *out = dauntless::combat::dist3(a, b);
    return 0;
}

// A 3-sequence of numbers (an anchor, a hit's pos) as doubles: 0, or -1.
int read3(PyObject* seq_obj, double out[3]) {
    Ref seq(PySequence_Fast(seq_obj, "rock promotion: a point must be a sequence"));
    if (!seq) return -1;
    if (PySequence_Fast_GET_SIZE(seq.get()) != 3) {
        PyErr_SetString(PyExc_ValueError, "rock promotion: a point must have 3 coordinates");
        return -1;
    }
    for (Py_ssize_t i = 0; i < 3; ++i)
        if (as_double(PySequence_Fast_GET_ITEM(seq.get(), i), &out[i]) < 0) return -1;
    return 0;
}

// A tuple of three floats (NEW).
PyObject* tuple3(const double v[3]) { return Py_BuildValue("(ddd)", v[0], v[1], v[2]); }

// _hull_fraction(rock): 0, or -1.
int hull_fraction(PyObject* rock, double* out) {
    Ref hull(call(rock, n.GetHull, {}));
    if (!hull) return -1;
    if (hull.get() == Py_None) {
        *out = 1.0;
        return 0;
    }
    double max0;
    Ref m0(call(hull.get(), n.GetMaxCondition, {}));
    if (!m0 || as_double(m0.get(), &max0) < 0) return -1;
    if (max0 <= 0.0) {
        *out = 1.0;
        return 0;
    }
    double cond, max1;
    Ref c(call(hull.get(), n.GetCondition, {}));
    if (!c || as_double(c.get(), &cond) < 0) return -1;
    Ref m1(call(hull.get(), n.GetMaxCondition, {}));
    if (!m1 || as_double(m1.get(), &max1) < 0) return -1;
    if (max1 == 0.0) {
        PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
        return -1;
    }
    *out = cond / max1;
    return 0;
}

// _far_enabled(r): 1 / 0 (a raising renderer reads as off, logged), or -1
// (a BaseException, a failing log).
int far_enabled(PyObject* r) {
    Ref v(call_attr(r, n.far_enabled, {}));
    const int t = v ? PyObject_IsTrue(v.get()) : -1;
    if (t >= 0) return t;
    return ws::swallow_logged("rock promotion far_enabled") < 0 ? -1 : 0;
}

// minor_contact._muted(player) by name, as a truth value: 1 / 0 / -1.
int minor_muted(PyObject* player) {
    Ref v(sh::call_mod("engine.rocks.minor_contact", "_muted", {player}));
    if (!v) return -1;
    return PyObject_IsTrue(v.get());
}

// _muted(player, view_set, r): 1 / 0 / -1.
int muted(PyObject* player, PyObject* view_set, PyObject* r) {
    if (player == Py_None) return 1;
    Ref cs(call(player, n.GetContainingSet, {}));
    if (!cs) return -1;
    if (cs.get() != view_set) return 1;
    const int fe = far_enabled(r);
    if (fe < 0) return -1;
    if (!fe) return 1;
    return minor_muted(player);
}

// _candidates(player, anchor, r): the hit list (NEW), or nullptr.
PyObject* candidates(PyObject* player, const double anchor[3], PyObject* r) {
    double p[3];
    if (loc(player, p) < 0) return nullptr;
    const double p_sys[3] = {anchor[0] + p[0], anchor[1] + p[1], anchor[2] + p[2]};
    Ref hits;
    {
        Ref fn(PyObject_GetAttr(r, n.rockfield_query_large));
        Ref c(fn ? tuple3(p_sys) : nullptr);
        Ref range(c ? dial(n.promote_range_gu) : nullptr);
        Ref min_r(range ? dial(n.promote_min_radius_gu) : nullptr);
        if (min_r) {
            PyObject* const args[3] = {c.get(), range.get(), min_r.get()};
            hits.reset(PyObject_Vectorcall(fn.get(), args, 3, nullptr));
        }
    }
    if (!hits) {
        if (ws::swallow_logged("rock promotion rockfield_query_large") < 0) return nullptr;
        return PyList_New(0);
    }
    Ref kept(PyList_New(0));
    Ref it(kept ? PyObject_GetIter(hits.get()) : nullptr);
    if (!it) return nullptr;
    while (PyObject* raw = PyIter_Next(it.get())) {
        Ref h(raw);
        Ref k(PyObject_GetItem(h.get(), n.key));
        Key key;
        if (!k || key_of(k.get(), &key) < 0) return nullptr;
        if (g_destroyed.count(key) != 0) continue;
        if (PyList_Append(kept.get(), h.get()) < 0) return nullptr;
    }
    if (PyErr_Occurred()) return nullptr;
    Ref cap_v(dial(n.promote_max));
    Ref cap(cap_v ? PyNumber_Long(cap_v.get()) : nullptr);
    Ref slice(cap ? PySlice_New(nullptr, cap.get(), nullptr) : nullptr);
    if (!slice) return nullptr;
    return PyObject_GetItem(kept.get(), slice.get());
}

// _reap(): a dying or already-removed promoted rock belongs to the death
// path now; its key never regrows. 0, or -1.
int reap() {
    Snapshot snap;
    for (const auto& [key, rock] : snap.items) {
        bool gone = countdown_walks::rock_is_dying(rock);
        if (!gone) {
            Ref cs(call(rock, n.GetContainingSet, {}));
            if (!cs) return -1;
            gone = cs.get() == Py_None;
        }
        if (gone) {
            // The key recorded FIRST (the one step that can throw: an
            // allocation), then the rock let go: a failure leaves it
            // tracked, to be reaped by the next tick (no half state;
            // checkpoint A sweep A9a item 12). A key already gone is
            // pop's KeyError, nothing recorded. TEST-ONLY fault point
            // "promotion.reap".
            if (find(key) < 0) {
                pop_promoted(key);   // its KeyError
                return -1;
            }
            cxx_errors::fault_point("promotion.reap");
            g_destroyed.insert(key);
            PyObject* old = pop_promoted(key);
            if (old == nullptr) return -1;
            drop_keeping_error(old);
        }
    }
    return 0;
}

// _held(rock, player): 1 / 0 / -1.
int held(PyObject* rock, PyObject* player) {
    if (player == Py_None) return 0;
    Ref t(call(player, n.GetTarget, {}));
    if (!t) return -1;
    return t.get() == rock ? 1 : 0;
}

// _demote(key): 0, or -1.
int demote(Key key) {
    Ref rock(pop_promoted(key));
    if (!rock) return -1;
    double fraction;
    if (hull_fraction(rock.get(), &fraction) < 0) return -1;
    if (fraction < 1.0) g_damaged[key] = fraction;
    // Final review I2: removal clears no locks -- a targeted rock would
    // stay the player's (or an NPC's) target while in no set.
    if (death_walk::clear_ship_locks(rock.get()) < 0) return -1;
    Ref pset(call(rock.get(), n.GetContainingSet, {}));
    if (!pset) return -1;
    if (pset.get() != Py_None) {
        Ref name(call(rock.get(), n.GetName, {}));
        if (!name) return -1;
        Ref done(call(pset.get(), n.RemoveObjectFromSet, {name.get()}));
        if (!done) return -1;
    }
    return 0;
}

// _demote_far(player, keep): 0, or -1.
int demote_far(PyObject* player, const std::set<Key>& keep) {
    double cap;
    if (demote_cap(&cap) < 0) return -1;
    Snapshot snap;
    for (const auto& [key, rock] : snap.items) {
        if (keep.count(key) != 0) continue;
        const int h = held(rock, player);
        if (h < 0) return -1;
        if (h) continue;
        bool far = player == Py_None;
        if (!far) {
            double d;
            if (dist(rock, player, &d) < 0) return -1;
            far = d > cap;
        }
        if (far && demote(key) < 0) return -1;
    }
    return 0;
}

// field_name / _names' text for `key` (`int(key) & mask`, any int).
PyObject* name_for(PyObject* key, const char* fmt, unsigned long long mask) {
    Ref k(PyNumber_Long(key));
    if (!k) return nullptr;
    const unsigned long long v = PyLong_AsUnsignedLongLongMask(k.get());
    if (v == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
    char buf[48];
    std::snprintf(buf, sizeof buf, fmt, v & mask);
    return PyUnicode_FromString(buf);
}

PyObject* field_name(PyObject* key) { return name_for(key, "Field Rock %04llX", 0xFFFFull); }

// _names(key): field_name first; on a collision with a DIFFERENT key's
// rock, the 32-bit then the full 64-bit key (final review M3). NEW tuple.
PyObject* names(PyObject* key) {
    Ref a(field_name(key));
    Ref b(a ? name_for(key, "Field Rock %08llX", 0xFFFFFFFFull) : nullptr);
    Ref c(b ? name_for(key, "Field Rock %016llX", ~0ull) : nullptr);
    if (!c) return nullptr;
    return PyTuple_Pack(3, a.get(), b.get(), c.get());
}

// _free_name(view_set, key): the first free name (NEW), None (NEW), or
// nullptr.
PyObject* free_name(PyObject* view_set, PyObject* key) {
    Ref all(names(key));
    if (!all) return nullptr;
    for (Py_ssize_t i = 0; i < 3; ++i) {
        PyObject* name = PyTuple_GET_ITEM(all.get(), i);
        Ref other(call(view_set, n.GetObject, {name}));
        if (!other) return nullptr;
        if (other.get() == Py_None) return Py_NewRef(name);
    }
    return Py_NewRef(Py_None);
}

// TGPoint3(*items) by name (NEW).
PyObject* tg_point(std::initializer_list<PyObject*> items) {
    Ref cls(sh::mod_attr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    return PyObject_Vectorcall(cls.get(), items.begin(), items.size(), nullptr);
}

// _promote(view_set, anchor, key, hit, now): 0, or -1.
int promote(PyObject* view_set, const double anchor[3], Key key, PyObject* key_obj, PyObject* hit,
            double now) {
    Ref name(free_name(view_set, key_obj));
    if (!name) return -1;
    if (name.get() == Py_None) {
        Ref fname(field_name(key_obj));
        Ref exc(fname ? PyObject_CallOneArg(PyExc_RuntimeError, fname.get()) : nullptr);
        Ref ctx(exc ? PyUnicode_FromString("rock promotion name taken") : nullptr);
        if (!ctx) return -1;
        return dev_log::log_swallowed(ctx.get(), exc.get());
    }
    Ref rock;
    {
        Ref create(sh::mod_attr("engine.rocks.rock", "RockClass_Create"));
        Ref radius(create ? PyObject_GetItem(hit, n.radius) : nullptr);
        Ref index(radius ? PyObject_GetItem(hit, n.rock) : nullptr);
        Ref args(index ? PyTuple_Pack(1, radius.get()) : nullptr);
        Ref kw(args ? PyDict_New() : nullptr);
        if (!kw || PyDict_SetItem(kw.get(), n.name, name.get()) < 0 ||
            PyDict_SetItem(kw.get(), n.kind, n.major) < 0 ||
            PyDict_SetItem(kw.get(), n.catalogue_index, index.get()) < 0 ||
            PyDict_SetItem(kw.get(), n.exact_radius, Py_True) < 0 ||
            PyDict_SetItem(kw.get(), n.seed, name.get()) < 0)
            return -1;
        rock.reset(PyObject_Call(create.get(), args.get(), kw.get()));
        if (!rock) return -1;
    }
    if (PyObject_SetAttr(rock.get(), n.field_key, key_obj) < 0) return -1;
    {
        Ref pos(PyObject_GetItem(hit, n.pos));
        double p[3];
        if (!pos || read3(pos.get(), p) < 0) return -1;
        Ref x(PyFloat_FromDouble(p[0] - anchor[0]));
        Ref y(x ? PyFloat_FromDouble(p[1] - anchor[1]) : nullptr);
        Ref z(y ? PyFloat_FromDouble(p[2] - anchor[2]) : nullptr);
        if (!z) return -1;
        Ref done(call(rock.get(), n.SetTranslateXYZ, {x.get(), y.get(), z.get()}));
        if (!done) return -1;
    }
    double rate, tumble;
    Ref rate_v(PyObject_GetItem(hit, n.rate));
    if (!rate_v || as_double(rate_v.get(), &rate) < 0) return -1;
    if (dial_double(n.near_tumble_scale, &tumble) < 0) return -1;
    const double spin = rate * tumble;
    Ref axis_v(PyObject_GetItem(hit, n.axis));
    Ref axis(axis_v ? PySequence_Tuple(axis_v.get()) : nullptr);
    if (!axis) return -1;
    const Py_ssize_t na = PyTuple_GET_SIZE(axis.get());
    {
        Ref mcls(sh::mod_attr("engine.appc.math", "TGMatrix3"));
        Ref mat(mcls ? PyObject_CallNoArgs(mcls.get()) : nullptr);
        if (!mat) return -1;
        double phase;
        Ref phase_v(PyObject_GetItem(hit, n.phase));
        if (!phase_v || as_double(phase_v.get(), &phase) < 0) return -1;
        Ref angle(PyFloat_FromDouble(phase + spin * now));
        Ref pcls(angle ? sh::mod_attr("engine.appc.math", "TGPoint3") : nullptr);
        Ref ax(pcls ? PyObject_Vectorcall(pcls.get(), &PyTuple_GET_ITEM(axis.get(), 0),
                                          static_cast<std::size_t>(na), nullptr)
                    : nullptr);
        if (!ax) return -1;
        Ref m(call(mat.get(), n.MakeRotation, {angle.get(), ax.get()}));
        if (!m) return -1;
        Ref done(call(rock.get(), n.SetMatrixRotation, {m.get()}));
        if (!done) return -1;
    }
    {
        Ref spun(PyTuple_New(na));
        if (!spun) return -1;
        for (Py_ssize_t i = 0; i < na; ++i) {
            double a;
            if (as_double(PyTuple_GET_ITEM(axis.get(), i), &a) < 0) return -1;
            PyObject* v = PyFloat_FromDouble(a * spin);
            if (v == nullptr) return -1;
            PyTuple_SET_ITEM(spun.get(), i, v);
        }
        Ref pcls(sh::mod_attr("engine.appc.math", "TGPoint3"));
        Ref w(pcls ? PyObject_Vectorcall(pcls.get(), &PyTuple_GET_ITEM(spun.get(), 0),
                                         static_cast<std::size_t>(na), nullptr)
                   : nullptr);
        Ref space(w ? sh::mod_attr("App", "DIRECTION_WORLD_SPACE") : nullptr);
        if (!space) return -1;
        Ref done(call(rock.get(), n.SetAngularVelocity, {w.get(), space.get()}));
        if (!done) return -1;
    }
    {
        Ref zero(PyFloat_FromDouble(0.0));
        Ref v(zero ? tg_point({zero.get(), zero.get(), zero.get()}) : nullptr);
        if (!v) return -1;
        Ref done(call(rock.get(), n.publish_velocity, {v.get()}));
        if (!done) return -1;
    }
    {
        Ref one(PyLong_FromLong(1)), off(PyLong_FromLong(0));
        if (!one || !off) return -1;
        Ref a(call(rock.get(), n.SetTargetable, {one.get()}));
        if (!a) return -1;
        Ref b(call(rock.get(), n.SetScannable, {one.get()}));
        if (!b) return -1;
        Ref c(call(rock.get(), n.SetHailable, {off.get()}));
        if (!c) return -1;
    }
    // The tracking slot BEFORE the remembered damage is consumed and before
    // the add: a throw here loses nothing (the key keeps its fraction, no
    // rock is in the set), and tracking the rock cannot fail after.
    // From here to set_promoted below nothing may promote a rock
    // re-entrantly: a second append to g_promoted would spend the slot.
    reserve_promoted();
    if (g_damaged.count(key) != 0) {
        Ref hull(call(rock.get(), n.GetHull, {}));
        if (!hull) return -1;
        double mx;
        Ref m(call(hull.get(), n.GetMaxCondition, {}));
        if (!m || as_double(m.get(), &mx) < 0) return -1;
        // Those calls can run Python, which may have forgotten the record
        // (promotion_reset): the key is looked up again, and a rock with
        // nothing remembered is promoted undamaged. No iterator is held
        // across SetCondition, and the fraction is forgotten only once the
        // rock is tracked (below): a raising SetCondition, or an add that
        // raises and leaves no rock in the set, loses nothing.
        const auto it = g_damaged.find(key);
        if (it != g_damaged.end()) {
            Ref v(PyFloat_FromDouble(mx * it->second));
            if (!v) return -1;
            Ref done(call(hull.get(), n.SetCondition, {v.get()}));
            if (!done) return -1;
        }
    }
    // try: view_set.AddObjectToSet(rock, name) finally: track it if it is
    // in the set -- a raising add (e.g. a set handler) may still have
    // inserted the rock: never orphan it.
    Ref added(call(view_set, n.AddObjectToSet, {rock.get(), name.get()}));
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    if (!added) PyErr_Fetch(&t, &v, &tb);
    Ref got(call(view_set, n.GetObject, {name.get()}));
    if (!got) {
        if (t != nullptr) chain_exceptions(t, v, tb);
        return -1;
    }
    if (got.get() == rock.get()) {
        set_promoted(key, rock.get());
        // Tracked: its remembered damage is the hull's now (by key: Python
        // ran since the lookup; nothing to erase for an undamaged rock).
        g_damaged.erase(key);
    }
    if (t != nullptr) {
        PyErr_Restore(t, v, tb);
        return -1;
    }
    return 0;
}

// _make_room(player, d_new): 1 (room), 0, or -1.
int make_room(PyObject* player, double d_new) {
    Ref cap_v(dial(n.promote_max));
    Ref cap(cap_v ? PyNumber_Long(cap_v.get()) : nullptr);
    Ref count(cap ? PyLong_FromSize_t(g_promoted.size()) : nullptr);
    if (!count) return -1;
    const int room = PyObject_RichCompareBool(count.get(), cap.get(), Py_LT);
    if (room != 0) return room;
    std::vector<std::pair<double, Key>> spare;
    {
        Snapshot snap;
        for (const auto& [key, rock] : snap.items) {
            const int h = held(rock, player);
            if (h < 0) return -1;
            if (h) continue;
            double d;
            if (dist(rock, player, &d) < 0) return -1;
            spare.emplace_back(d, key);
        }
    }
    if (spare.empty()) return 0;
    // max(spare) over (dist, key): dist first, key breaks ties, the first
    // maximal wins (a tuple compare with Python's == then >).
    std::pair<double, Key> far = spare[0];
    for (std::size_t i = 1; i < spare.size(); ++i) {
        const auto& e = spare[i];
        const bool greater = e.first == far.first ? e.second > far.second : e.first > far.first;
        if (greater) far = e;
    }
    if (far.first <= d_new) return 0;
    if (demote(far.second) < 0) return -1;
    return 1;
}

// _push(r): r.rockfield_set_promoted(sorted(set(_promoted) | _destroyed)),
// a raise logged. 0, or -1 (a BaseException, a failing log).
int push(PyObject* r) {
    std::set<Key> all(g_destroyed);
    for (const auto& e : g_promoted) all.insert(e.first);
    Ref fn(PyObject_GetAttr(r, n.rockfield_set_promoted));
    Ref keys(fn ? PyList_New(static_cast<Py_ssize_t>(all.size())) : nullptr);
    bool ok = static_cast<bool>(keys);
    if (ok) {
        Py_ssize_t i = 0;
        for (Key k : all) {
            PyObject* o = PyLong_FromUnsignedLongLong(k);
            if (o == nullptr) {
                ok = false;
                break;
            }
            PyList_SET_ITEM(keys.get(), i++, o);
        }
    }
    if (ok) {
        Ref done(PyObject_CallOneArg(fn.get(), keys.get()));
        if (done) return 0;
    }
    return ws::swallow_logged("rock promotion rockfield_set_promoted") < 0 ? -1 : 0;
}

// _due(now): rate limit to promote_hz. Game time running backwards
// without a reset() (now < _last) acts and restarts the clock. 1 / 0 / -1.
int due(PyObject* now_obj, double* now) {
    if (as_double(now_obj, now) < 0) return -1;
    if (g_has_last && g_last <= *now) {
        double hz;
        if (dial_double(n.promote_hz, &hz) < 0) return -1;
        if (hz == 0.0) {
            PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
            return -1;
        }
        if (*now < g_last + 1.0 / hz) return 0;
    }
    g_last = *now;
    g_has_last = true;
    return 1;
}

// demote_all(r): every promoted rock back to scenery (hull fractions
// recorded). 0, or -1.
int demote_all(PyObject* r) {
    if (reap() < 0) return -1;
    std::vector<Key> keys;
    keys.reserve(g_promoted.size());
    for (const auto& e : g_promoted) keys.push_back(e.first);
    for (Key key : keys) {
        if (demote(key) == 0) continue;
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        // except Exception: _promoted.pop(key, None); log_swallowed(...)
        PyObject* dropped = nullptr;
        const std::ptrdiff_t i = find(key);
        if (i >= 0) {
            dropped = g_promoted[i].second;
            g_promoted.erase(g_promoted.begin() + i);
        }
        const int rc = ws::swallow_logged("rock promotion demote");
        drop_keeping_error(dropped);
        if (rc < 0) return -1;
    }
    if (r != Py_None) return push(r);
    return 0;
}

// reset(r=None): demote_all, then forget the session record. 0, or -1.
int reset(PyObject* r) {
    if (demote_all(Py_None) < 0) return -1;
    g_damaged.clear();
    g_destroyed.clear();
    g_has_last = false;
    g_last = 0.0;
    PyObject* old = g_view_set;
    g_view_set = nullptr;
    Py_XDECREF(old);
    if (r != Py_None) return push(r);
    return 0;
}

// tick's first block (the lifecycle): 1 (tick returns), 0, or -1.
int lifecycle(PyObject* player, PyObject* view_set, PyObject* r) {
    if (g_view_set != nullptr && view_set != g_view_set && demote_all(r) < 0) return -1;
    PyObject* old = g_view_set;
    g_view_set = Py_NewRef(view_set);
    Py_XDECREF(old);
    if (g_promoted.empty()) return 0;
    int m = minor_muted(player);
    if (m < 0) return -1;
    if (!m) {
        const int fe = far_enabled(r);
        if (fe < 0) return -1;
        m = !fe;
    }
    if (!m) return 0;
    return demote_all(r) < 0 ? -1 : 1;
}

// tick's third block (the acting tick's body): 0, or -1. TEST-ONLY fault
// point "promotion.tick" first.
int body(PyObject* player, PyObject* view_set, double now, PyObject* r) {
    cxx_errors::fault_point("promotion.tick");
    if (reap() < 0) return -1;
    Ref hits(PyList_New(0));
    if (!hits) return -1;
    double anchor[3] = {0.0, 0.0, 0.0};
    const int m = muted(player, view_set, r);
    if (m < 0) return -1;
    if (!m) {
        Ref frame(sh::call_mod("engine.rocks.far_tier", "frame_for", {view_set}));
        Ref a(frame ? PySequence_GetItem(frame.get(), 1) : nullptr);
        if (!a || read3(a.get(), anchor) < 0) return -1;
        hits.reset(candidates(player, anchor, r));
        if (!hits) return -1;
    }
    Ref seq(PySequence_Fast(hits.get(), "rock promotion: the hits must be a sequence"));
    if (!seq) return -1;
    const Py_ssize_t count = PySequence_Fast_GET_SIZE(seq.get());
    std::set<Key> keep;
    for (Py_ssize_t i = 0; i < count; ++i) {
        Ref k(PyObject_GetItem(PySequence_Fast_GET_ITEM(seq.get(), i), n.key));
        Key key;
        if (!k || key_of(k.get(), &key) < 0) return -1;
        keep.insert(key);
    }
    if (demote_far(player, keep) < 0) return -1;
    double p_sys[3] = {0.0, 0.0, 0.0};
    if (count > 0) {
        double p[3];
        if (loc(player, p) < 0) return -1;
        for (int i = 0; i < 3; ++i) p_sys[i] = anchor[i] + p[i];
    }
    for (Py_ssize_t i = 0; i < count; ++i) {
        PyObject* h = PySequence_Fast_GET_ITEM(seq.get(), i);
        Ref k(PyObject_GetItem(h, n.key));
        Key key;
        if (!k || key_of(k.get(), &key) < 0) return -1;
        if (find(key) >= 0) continue;
        Ref pos_v(PyObject_GetItem(h, n.pos));
        double pos[3];
        if (!pos_v || read3(pos_v.get(), pos) < 0) return -1;
        const int room = make_room(player, dauntless::combat::dist3(p_sys, pos));
        if (room < 0) return -1;
        if (!room) break;
        if (promote(view_set, anchor, key, k.get(), h, now) < 0 &&
            ws::swallow_logged("rock promotion promote") < 0)
            return -1;
    }
    return 0;
}

// ── the bindings ─────────────────────────────────────────────────────────

PyObject* py_tick(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "promotion_tick(player, view_set, now, r): 4 arguments, %zd given", nargs);
        return nullptr;
    }
    PyObject *player = args[0], *view_set = args[1], *now_obj = args[2], *r = args[3];
    const int life = lifecycle(player, view_set, r);
    if (life > 0) Py_RETURN_NONE;
    if (life < 0 && ws::swallow_logged("rock promotion lifecycle") < 0) return nullptr;
    double now;
    const int d = due(now_obj, &now);
    if (d < 0) {
        if (ws::swallow_logged("rock promotion rate limit") < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (d == 0) Py_RETURN_NONE;
    // The `try` body: a C++ error (bad_alloc) is converted to its Python
    // error here, so it takes the swallow and the push as the Python did.
    int rc;
    try {
        rc = body(player, view_set, now, r);
    } catch (...) {
        cxx_errors::set_from_current();
        rc = -1;
    }
    if (rc < 0 && ws::swallow_logged("rock promotion tick") == 0) rc = 0;
    // finally: _push(r) -- ruling R-A: every acting tick.
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    if (rc < 0) PyErr_Fetch(&t, &v, &tb);
    if (push(r) < 0) {
        if (t != nullptr) chain_exceptions(t, v, tb);
        return nullptr;
    }
    if (t != nullptr) {
        PyErr_Restore(t, v, tb);
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_promoted(PyObject*, PyObject*) {
    Ref out(PyDict_New());
    if (!out) return nullptr;
    for (const auto& [key, rock] : g_promoted) {
        Ref k(PyLong_FromUnsignedLongLong(key));
        if (!k || PyDict_SetItem(out.get(), k.get(), rock) < 0) return nullptr;
    }
    return Py_NewRef(out.get());
}

PyObject* py_demote_all(PyObject*, PyObject* r) {
    if (demote_all(r) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_reset(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_Format(PyExc_TypeError, "promotion_reset(r=None): at most 1 argument, %zd given",
                     nargs);
        return nullptr;
    }
    if (reset(nargs == 1 ? args[0] : Py_None) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_field_name(PyObject*, PyObject* key) { return field_name(key); }
PyObject* py_names(PyObject*, PyObject* key) { return names(key); }

PyMethodDef g_defs[] = {
    {"promotion_tick", cxx_errors::meth<&py_tick>(),
     METH_FASTCALL,
     "promotion_tick(player, view_set, now, r): one rock promotion step, rate-limited to "
     "promote_hz of game time `now` (native/src/host/promotion_native.h)."},
    {"promotion_promoted", cxx_errors::meth<&py_promoted>(), METH_NOARGS,
     "promotion_promoted() -> {key: rock}: the promoted rocks (a copy, insertion order)."},
    {"promotion_demote_all", cxx_errors::meth<&py_demote_all>(), METH_O,
     "promotion_demote_all(r): every promoted rock back to scenery (hull fractions "
     "recorded); pushes the exclusion to `r` unless None."},
    {"promotion_reset", cxx_errors::meth<&py_reset>(),
     METH_FASTCALL,
     "promotion_reset(r=None): demote_all, then forget the session record (mission swap)."},
    {"promotion_field_name", cxx_errors::meth<&py_field_name>(), METH_O,
     "promotion_field_name(key) -> 'Field Rock %04X' of int(key) & 0xFFFF."},
    {"promotion_names", cxx_errors::meth<&py_names>(), METH_O,
     "promotion_names(key) -> the 16-, 32- and 64-bit field names, in that order."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } const names_[] = {
        {&n.GetWorldLocation, "GetWorldLocation"},
        {&n.GetContainingSet, "GetContainingSet"},
        {&n.GetTarget, "GetTarget"},
        {&n.GetHull, "GetHull"},
        {&n.GetCondition, "GetCondition"},
        {&n.GetMaxCondition, "GetMaxCondition"},
        {&n.SetCondition, "SetCondition"},
        {&n.RemoveObjectFromSet, "RemoveObjectFromSet"},
        {&n.GetObject, "GetObject"},
        {&n.GetName, "GetName"},
        {&n.SetTranslateXYZ, "SetTranslateXYZ"},
        {&n.SetMatrixRotation, "SetMatrixRotation"},
        {&n.MakeRotation, "MakeRotation"},
        {&n.SetAngularVelocity, "SetAngularVelocity"},
        {&n.publish_velocity, "_publish_velocity"},
        {&n.SetTargetable, "SetTargetable"},
        {&n.SetScannable, "SetScannable"},
        {&n.SetHailable, "SetHailable"},
        {&n.AddObjectToSet, "AddObjectToSet"},
        {&n.x, "x"},
        {&n.y, "y"},
        {&n.z, "z"},
        {&n.far_enabled, "far_enabled"},
        {&n.rockfield_query_large, "rockfield_query_large"},
        {&n.rockfield_set_promoted, "rockfield_set_promoted"},
        {&n.field_key, "_field_key"},
        {&n.key, "key"},
        {&n.pos, "pos"},
        {&n.radius, "radius"},
        {&n.rock, "rock"},
        {&n.axis, "axis"},
        {&n.rate, "rate"},
        {&n.phase, "phase"},
        {&n.name, "name"},
        {&n.kind, "kind"},
        {&n.major, "major"},
        {&n.catalogue_index, "catalogue_index"},
        {&n.exact_radius, "exact_radius"},
        {&n.seed, "seed"},
        {&n.promote_range_gu, "promote_range_gu"},
        {&n.demote_range_mult, "demote_range_mult"},
        {&n.near_large_billboard_gu, "near_large_billboard_gu"},
        {&n.near_fade_gu, "near_fade_gu"},
        {&n.promote_min_radius_gu, "promote_min_radius_gu"},
        {&n.promote_max, "promote_max"},
        {&n.near_tumble_scale, "near_tumble_scale"},
        {&n.promote_hz, "promote_hz"},
    };
    for (const auto& e : names_)
        if ((*e.slot = PyUnicode_InternFromString(e.text)) == nullptr) return -1;
    return PyModule_AddFunctions(module, g_defs);
}

}  // namespace dauntless::host::promotion_native
