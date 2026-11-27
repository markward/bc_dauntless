// native/src/host/subsystems_native.cc -- see subsystems_native.h.
//
// The deleted Python (engine/appc/subsystems.py before C runtime phase 2
// Task 9) is this file's specification, body for body: each conversion is
// the builtin the body called (PyNumber_Float for float(), PyObject_IsTrue
// for bool(), PyNumber_Long for int()), made in the body's order; each value
// lands where the body's read would have found it. Every arithmetic step is
// one IEEE double operation, as Python's on two floats; the file is on the
// exact-FP list (-ffp-contract=off), so nothing is fused.
//
// A record pointer is never held across a call into Python: any Python code
// may register a row (the mirror's tables grow), so every write takes its
// record afresh (wrec) right before it stores.
#include "subsystems_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "method_table.h"
#include "subsystems_native_fns.h"
#include "subsystem_deliveries.h"
#include "weapons_native.h"

#include "callout.h"
#include "combat_write_apply.h"
#include "dev_log.h"
#include "getters_internal.h"
#include "is_type_of.h"
#include "native_base.h"
#include "object_ids.h"
#include "objects_native.h"
#include "part_slots.h"
#include "properties_native.h"
#include "refusals.h"
#include "sensor_contacts_native.h"
#include "sensor_queries.h"
#include "store_offmain.h"
#include "watcher_native.h"

#include "dauntless/combat/impulse.h"
#include "dauntless/combat/py_math.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <limits>
#include <new>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace dauntless::host::subsystems {
namespace {

namespace cb = dauntless::combat;
namespace so = dauntless::host::store_offmain;

// ── Held objects ────────────────────────────────────────────────────────────

PyObject* g_sub_cls = nullptr;   // ShipSubsystem (subsystem_install)
PyObject* g_cloak_cls = nullptr; // CloakingSubsystem (subsystem_install)

// Interned names (install()).
struct Names {
    PyObject *name, *inner_shell_color, *outer_core_color, *texture_name, *power_source,
        *parent_subsystem_keep, *parent_ship_keep, *property_keep, *children_keep,
        *condition_watcher, *combined_watcher, *shield_watchers, *main_battery_watcher,
        *backup_battery_watcher, *queue_keep, *GetName, *GetParentSubsystem, *parent_ship, *parent_subsystem,
        *CLOAK_DECLOAKED, *CLOAK_CLOAKING, *CLOAK_CLOAKED, *CLOAK_DECLOAKING,
        *IsCloaked, *GetConditionPercentage, *GetMaxCondition, *IsDamaged,
        *IsDisabled, *IsDestroyed, *placement_keep;
} n{};

PyObject* intern(const char* s) { return PyUnicode_InternFromString(s); }

// `module.attr` / `module.fn(*args)`, NEW, read at each call (callout.h).
using callout::call_mod;
using callout::mod_attr;

// The deleted `self._fire(<event_attr>)`: the subsystem event post, C
// (subsystem_deliveries.h; a cloak's marks the contact list dirty first).
// 0, or -1.
int fire(PyObject* self, const char* event_attr) {
    return subsystem_deliveries::fire(self, event_attr);
}

// ── The record ──────────────────────────────────────────────────────────────

cb::Mirror& mirror() { return cb::mirror(); }

native_base::Object* base(PyObject* o) { return reinterpret_cast<native_base::Object*>(o); }

bool has_row(PyObject* self) {
    const std::int64_t h = base(self)->h;
    return h >= 0 && cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Subsystem));
}

// The defaults a subclass whose __init__ never reached ShipSubsystem's reads
// (nothing is allocated by a read).
const Row& empty_record() {
    static const Row r{};
    return r;
}

PyObject* stale(PyObject* self) {
    PyErr_Format(PyExc_ValueError, "%.200s's Subsystem row %lld is gone (a stale handle)",
                 Py_TYPE(self)->tp_name, static_cast<long long>(base(self)->h));
    return nullptr;
}

// Off the main thread: RuntimeError naming the method, nothing written.
// 0 on the main thread, -1.
int main_only(PyObject* self, const char* method) {
    const int on = so::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%.200s.%s: a subsystem's record is written on the main thread only "
                     "(the main thread); nothing was written",
                     Py_TYPE(self)->tp_name, method);
        return -1;
    }
    return 0;
}

// The instance dict's `name`, BORROWED, or nullptr (absent; no error unless
// the lookup raised, which a str-keyed dict never does).
PyObject* slot_get(PyObject* self, PyObject* name) {
    PyObject** dp = _PyObject_GetDictPtr(self);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    if (d == nullptr) return nullptr;
    return PyDict_GetItemWithError(d, name);
}

// `self.<name> = v` into the instance dict (a Python-object slot); v nullptr
// deletes it (absent is fine). 0, or -1.
int slot_set(PyObject* self, PyObject* name, PyObject* v) {
    if (v != nullptr) return PyObject_GenericSetAttr(self, name, v);
    PyObject* had = slot_get(self, name);
    if (had == nullptr) return PyErr_Occurred() ? -1 : 0;
    return PyObject_GenericSetAttr(self, name, nullptr);
}

// A slot's value, a NEW reference; AttributeError named after the deleted
// attribute when absent.
PyObject* slot_read(PyObject* self, PyObject* name) {
    PyObject* v = slot_get(self, name);
    if (v != nullptr) return Py_NewRef(v);
    if (!PyErr_Occurred()) PyErr_SetObject(PyExc_AttributeError, name);
    return nullptr;
}

// ── References (the row's handle, the referent kept in `<name>_keep`) ──────

// The field's referent: a handle's live shadow (None for a collected one),
// None for -1, the kept referent for -2 (None when none is kept). NEW.
PyObject* ref_read(PyObject* self, std::int64_t h, PyObject* keep) {
    if (h >= 0) {
        PyObject* o = rowobj::borrowed(h);
        return Py_NewRef(o != nullptr ? o : Py_None);
    }
    if (h == -1) Py_RETURN_NONE;
    PyObject* k = slot_get(self, keep);
    if (k != nullptr) return Py_NewRef(k);
    if (PyErr_Occurred()) return nullptr;
    Py_RETURN_NONE;
}

// The handle a ref field holds for `value`: -1 None, its row of `kind`, -2
// for a referent the mirror cannot name (it is kept).
std::int64_t ref_handle(PyObject* value, cb::Kind kind) {
    if (value == Py_None) return -1;
    const std::int64_t h = native_base::handle_of(value, kind);
    return h >= 0 ? h : cb::kRefUnrepresentable;
}

// A handle of `kind` names a live row (a stale one -- freed behind its
// object's back, tests only -- does not): as the mirror's set_ref checks.
bool ref_live(std::int64_t h, cb::Kind kind) {
    switch (kind) {
        case cb::Kind::Object: return cb::mirror().object(h) != nullptr;
        case cb::Kind::Subsystem: return cb::mirror().subsystem(h) != nullptr;
        case cb::Kind::Property: return cb::mirror().property(h) != nullptr;
        default: return true;
    }
}

// The current record's ref field `field` of `self` (read through rrec).
template <std::int64_t Row::*F>
PyObject* ref_field(PyObject* self, PyObject* keep) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    return ref_read(self, r->*F, keep);
}

// `self.<field> = value` (an OwnedRef's write): the row's handle, then the
// keep (liveness; the -2 read). 0, or -1.
template <std::int64_t Row::*F>
int ref_write(PyObject* self, const char* method, PyObject* keep, cb::Kind kind,
              PyObject* value) {
    const std::int64_t h = ref_handle(value, kind);
    if (h >= 0 && !ref_live(h, kind)) {
        // A stale referent raises, nothing written (the deleted OwnedRef's
        // Stage 3e rule).
        PyErr_Format(PyExc_ValueError, "%.200s.%s: the referent's row %lld is gone",
                     Py_TYPE(self)->tp_name, method, static_cast<long long>(h));
        return -1;
    }
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return -1;
    r->*F = h;
    wrote(row);
    return slot_set(self, keep, value == Py_None ? nullptr : value);
}

// bump_part_gen(): a part-slot input changed (the deleted OwnedRef /
// OwnedPoint part_key's bump): the part state's C body (part_slots.h; T20
// slice 20-I3a). 0, or -1.
int bump_part_gen() { return part_slots::bump_c(); }

// THE CHILDREN GENERATION (C runtime phase 2 Task 20 slice 20-G1, decision
// G1-2; before, native_combat._children_gen, bumped by attribute): one more
// on every write of a `_children` member. native_render_feed's glow item
// checks a controller's regions again when it has moved
// (`_dauntless_host.children_gen()`, handed to render_feed_glow_update). A
// cache key: it only grows, no reset returns it to a value already seen.
// Written on the main thread only (every `_children` writer has passed its
// main-thread check). 0.
std::uint64_t g_children_gen = 0;

int bump_children_gen() {
    ++g_children_gen;
    return 0;
}

// children_gen(): THE CHILDREN GENERATION.
PyObject* py_children_gen(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_children_gen);
}

// ── Children ────────────────────────────────────────────────────────────────

// The live members in row order (the deleted OwnedRefList read): a handle's
// shadow (a collected one left out), a -2 entry the kept member at its
// position. A NEW tuple.
PyObject* children_tuple(PyObject* self) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    std::vector<std::int64_t> ids = r->_children;
    PyObject* keep = slot_get(self, n.children_keep);
    if (keep == nullptr && PyErr_Occurred()) return nullptr;
    PyObject* out = PyList_New(0);
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < ids.size(); ++i) {
        PyObject* o = nullptr;
        if (ids[i] >= 0) {
            o = rowobj::borrowed(ids[i]);
        } else if (keep != nullptr && PyTuple_Check(keep) &&
                   static_cast<Py_ssize_t>(i) < PyTuple_GET_SIZE(keep)) {
            o = PyTuple_GET_ITEM(keep, static_cast<Py_ssize_t>(i));
        }
        if (o == nullptr) continue;
        if (PyList_Append(out, o) < 0) {
            Py_DECREF(out);
            return nullptr;
        }
    }
    PyObject* t = PyList_AsTuple(out);
    Py_DECREF(out);
    return t;
}

// `self._children = members` (a whole write): each member's handle (-2 for
// one with no Subsystem row), the members kept in order. 0, or -1.
int children_write(PyObject* self, const char* method, PyObject* members) {
    std::vector<std::int64_t> ids;
    ids.reserve(static_cast<std::size_t>(PyTuple_GET_SIZE(members)));
    // A member with no Subsystem row -- None included (the deleted
    // OwnedRefList's rule: the entry keeps its place) -- is -2.
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(members); ++i) {
        const std::int64_t h =
            native_base::handle_of(PyTuple_GET_ITEM(members, i), cb::Kind::Subsystem);
        ids.push_back(h >= 0 ? h : cb::kRefUnrepresentable);
    }
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return -1;
    r->_children = std::move(ids);
    wrote(row);
    if (slot_set(self, n.children_keep, PyTuple_GET_SIZE(members) ? members : nullptr) < 0)
        return -1;
    return bump_children_gen();
}

// ── Numbers ─────────────────────────────────────────────────────────────────

// `isinstance(v, (int, float))`.
bool is_number(PyObject* v) { return PyLong_Check(v) || PyFloat_Check(v); }

// `_numbers(value, 4, ...)` (native_combat): a list or tuple (exactly) of
// four ints and floats, never a str: 1 with out; 0 refused (TypeError
// cleared); -1 another error.
int four_numbers(PyObject* v, double out[4]) {
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)) || PySequence_Fast_GET_SIZE(v) != 4)
        return 0;
    for (Py_ssize_t i = 0; i < 4; ++i) {
        PyObject* x = PySequence_Fast_GET_ITEM(v, i);
        if (PyUnicode_Check(x) || PyBytes_Check(x) || !is_number(x)) return 0;
        if (to_double(x, &out[i]) < 0) {
            if (PyErr_ExceptionMatches(PyExc_OverflowError) ||
                PyErr_ExceptionMatches(PyExc_TypeError)) {
                PyErr_Clear();
                return 0;
            }
            return -1;
        }
    }
    return 1;
}

// A face index as `int(face)` indexes a Python sequence of `n`: a negative
// one counts from the end, anything else out of range raises IndexError
// (`what`: "tuple index" for a read, "list assignment index" for a write).
int face_of(PyObject* face, std::size_t n, const char* what, std::size_t* out) {
    PyObject* f = PyNumber_Long(face);
    if (f == nullptr) return -1;
    Py_ssize_t i = PyLong_AsSsize_t(f);
    Py_DECREF(f);
    if (i == -1 && PyErr_Occurred()) {
        if (!PyErr_ExceptionMatches(PyExc_OverflowError)) return -1;
        PyErr_Clear();
        PyErr_Format(PyExc_IndexError, "cannot fit 'int' into an index-sized integer");
        return -1;
    }
    if (i < 0) i += static_cast<Py_ssize_t>(n);
    if (i < 0 || i >= static_cast<Py_ssize_t>(n)) {
        PyErr_Format(PyExc_IndexError, "%s out of range", what);
        return -1;
    }
    *out = static_cast<std::size_t>(i);
    return 0;
}

// ── The property's getters, as native code asks them ────────────────────────

// `prop.<name>()` as native code calls it (programme spec §3.2, THE RULE in
// method_table.h): the C function the method table installed on the first
// App class of prop's MRO that declares `name` (method_table::resolve_fixed,
// keyed by the class object: a patch of that class's attribute -- the
// declaring class's own included --, a subclass's Python override and an
// instance attribute are never called), else -- no App class on the MRO
// declares it (a test double; a template's data bag, its C __getattr__) --
// the attribute. 1 with *out (NEW), 0 no such attribute (`hasattr` false),
// -1 an error.
int prop_call(PyObject* prop, PyObject* name, PyObject** out) {
    *out = nullptr;
    const char* nm = PyUnicode_AsUTF8(name);
    if (nm == nullptr) return -1;
    if (const method_table::Entry* e = method_table::resolve_fixed(prop, nm)) {
        *out = method_table::call_fixed0(*e, prop);
        return *out == nullptr ? -1 : 1;
    }
    PyObject* f = PyObject_GetAttr(prop, name);
    if (f == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
        PyErr_Clear();
        return 0;
    }
    *out = PyObject_CallNoArgs(f);
    Py_DECREF(f);
    return *out == nullptr ? -1 : 1;
}

// `obj.<name>()` as native code calls it (prop_call's rule), the call made:
// a NEW reference, or nullptr (AttributeError for no such attribute).
PyObject* c_call0(PyObject* obj, PyObject* name) {
    PyObject* out = nullptr;
    const int got = prop_call(obj, name, &out);
    if (got == 0) PyErr_SetObject(PyExc_AttributeError, name);
    return got == 1 ? out : nullptr;
}

// `bool(obj.<name>())` (c_call0): 1 / 0, -1.
int c_truth0(PyObject* obj, PyObject* name) {
    PyObject* r = c_call0(obj, name);
    if (r == nullptr) return -1;
    const int t = PyObject_IsTrue(r);
    Py_DECREF(r);
    return t;
}

int prop_call_str(PyObject* prop, const char* name, PyObject** out) {
    PyObject* s = PyUnicode_InternFromString(name);
    if (s == nullptr) return -1;
    const int rc = prop_call(prop, s, out);
    Py_DECREF(s);
    return rc;
}

// ── GetMaxCondition and friends (Stage 4b's bodies, on the record) ─────────

// GetMaxCondition's answer: `float(pm)` when the property's MaxCondition is
// set and float() of it is > 0 (pm itself for an exact float), else
// `_max_condition`. A NEW float, or nullptr.
PyObject* max_condition_obj(PyObject* self) {
    PyObject* prop = ref_field<&Row::_property>(self, n.property_keep);
    if (prop == nullptr) return nullptr;
    if (prop != Py_None) {
        // try: pm = prop.GetMaxCondition() / except Exception: pm = None
        PyObject* pm = nullptr;
        const int got = properties::max_condition_value(prop, &pm);
        if (got == 0) {
            const int c = prop_call(prop, n.GetMaxCondition, &pm);
            if (c == 0) {
                PyErr_SetObject(PyExc_AttributeError, n.GetMaxCondition);
                pm = nullptr;
            }
        }
        Py_DECREF(prop);
        if (pm == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
            PyErr_Clear();
            pm = Py_NewRef(Py_None);
        }
        if (pm != Py_None) {
            if (PyFloat_CheckExact(pm)) {
                if (PyFloat_AS_DOUBLE(pm) > 0.0) return pm;  // float(pm) is pm
            } else {
                // float(pm) twice, as the body calls it twice.
                PyObject* f1 = PyNumber_Float(pm);
                if (f1 == nullptr) {
                    Py_DECREF(pm);
                    return nullptr;
                }
                const bool gt = PyFloat_AS_DOUBLE(f1) > 0.0;
                Py_DECREF(f1);
                if (gt) {
                    PyObject* f2 = PyNumber_Float(pm);
                    Py_DECREF(pm);
                    return f2;
                }
            }
        }
        Py_DECREF(pm);
    } else {
        Py_DECREF(prop);
    }
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyFloat_FromDouble(r->_max_condition);
}

// GetMaxCondition as a double: 0, or -1.
int max_condition(PyObject* self, double* out) {
    PyObject* m = max_condition_obj(self);
    if (m == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(m);
    Py_DECREF(m);
    return 0;
}

// GetConditionPercentage as a double: 0, or -1.
int condition_percentage(PyObject* self, double* out) {
    double mx;
    if (max_condition(self, &mx) < 0) return -1;
    if (mx <= 0.0) {
        *out = 0.0;
        return 0;
    }
    const Row* r = rrec(self);
    if (r == nullptr) return -1;
    const double q = r->_condition / mx;
    const double lo = q < 1.0 ? q : 1.0;  // min(1.0, q)
    *out = lo > 0.0 ? lo : 0.0;           // max(0.0, lo)
    return 0;
}

// The condition chain's write: native_combat.set_condition(self, value,
// killer, ship) -- the native chain under the damage applier context,
// deferred off the main thread (Stage 3d). Its refusal (counted there) does
// what the deleted Python body did up to its first error (T3-1, like for
// like): float(value) -- a value float() refuses raises its error -- and
// the value written floored at zero (the body's max(0.0, float(value))),
// then the percentage the body's watchers read, so a
// max the chain cannot represent (a property's MaxCondition "abc") raises
// that read's error with the value landed. A refusal that raises nothing
// there (no stock case: every subsystem has its row once configure() has
// run) leaves the written value alone. None, or nullptr.
PyObject* chain_set_condition(PyObject* self, PyObject* value, PyObject* killer,
                              PyObject* ship) {
    PyObject* done = call_mod("engine.appc.native_combat", "set_condition",
                              {self, value, killer, ship});
    if (done == nullptr) return nullptr;
    const int t = PyObject_IsTrue(done);
    Py_DECREF(done);
    if (t < 0) return nullptr;
    if (t == 0) {
        double v;
        if (to_double(value, &v) < 0) return nullptr;  // float(value)
        bool row;
        Row* r = wrec(self, "SetCondition", &row);
        if (r == nullptr) return nullptr;
        r->_condition = v > 0.0 ? v : 0.0;  // max(0.0, float(value)): NaN, -0.0 -> 0.0
        wrote(row);
        double pct;
        if (condition_percentage(self, &pct) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

// ── THE WATCHERS (C runtime phase 2 Task 10 fix round 1; T20 slice 20-W) ───
// A subsystem's FloatRangeWatchers are Python-object slots in its instance
// dict (`_condition_watcher`, `_combined_watcher`; a shield generator's
// seven `_shield_watchers`; a plant's `_main_battery_watcher` /
// `_backup_battery_watcher`), handed to SDK conditions. Their STATE the
// native pieces read is the record's: a condition watcher's check count and
// value (SubsystemRow cond_watch_* / comb_watch_*), the generator's and the
// plant's ok flag, values and encoded checks (SubsystemShields
// shield_watch_*, SubsystemPowerPlant power_watch_*). A pulse cannon's
// charge watcher (weapons_native.cc THE PULSE CANNON'S CHARGE WATCHER, its
// `owner`, made by weapon_init) is the same pattern, its state the pulse
// record's `_watch_checks` / `_watch_value` (Task 11, ruling T10-2;
// adopted_of's kind 3). The watcher itself is a native type since T20
// slice 20-W (watcher_native.h): its checks, its own value and its adoption
// are its C struct's, and THE ONE ADOPTION RULE is watcher::adopted_of.
//   ADOPTION  only C makes a subsystem's watchers (its __init__, the lazy
//             GetConditionWatcher / GetCombinedPercentageWatcher) and adopts
//             them (watcher::adopt: `cond_owner` / `cond_which` or
//             `watch_owner` / `watch_index`), then its state into the
//             record, whose value the record OWNS from then on (the
//             watcher's own value is dropped; its value reads and writes
//             are watcher_record_value / watcher_record_write).
//   CHANGES   AddRangeCheck / RemoveRangeCheck call watcher_changed, which
//             re-encodes its owner's state.
//   THREADS   every write of an adopted watcher checks its owner's rule
//             FIRST (watcher::guard), nothing written off the main thread;
//             the record writes refuse too (wrec).
//   PARKING   the state is numbers in the record (no handle), so it moves
//             whole with the parked record and its watchers keep reading it.
// A slot assigned by hand runs no code here: the new watcher is not adopted
// and the record does not follow it (no engine code or SDK setter writes
// one). At the owner's next push, a slot holding what this owner did not
// adopt (or no list of seven) writes not ok (0) for the generator and the
// plant, the rest of their state kept (push_owned_watch), and a condition
// slot holding no watcher raises TypeError (push_cond_watch).

namespace {

// `w.__dict__`, BORROWED (nullptr when it has none).
PyObject* dict_of(PyObject* w) {
    PyObject** dp = _PyObject_GetDictPtr(w);
    return dp != nullptr ? *dp : nullptr;
}

PyObject* dget(PyObject* d, PyObject* name) {
    if (d == nullptr || !PyDict_Check(d)) return nullptr;
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == nullptr) PyErr_Clear();
    return v;
}

// The owner's watchers in index order, each HELD (a strong reference, or
// nullptr for an empty plant slot), or false: a generator's
// `_shield_watchers` (a list of seven), a plant's two slots. Held, not
// borrowed: the push's direction compares run Python (a patched FRW_*
// constant's __eq__) that can replace an entry of the owner's list
// (checkpoint A sweep A9a item 3). Runs no Python.
struct HeldWatchers {
    std::vector<PyObject*> ws;
    HeldWatchers() = default;
    HeldWatchers(const HeldWatchers&) = delete;
    HeldWatchers& operator=(const HeldWatchers&) = delete;
    ~HeldWatchers() {
        for (PyObject* w : ws) Py_XDECREF(w);
    }
    void hold(PyObject* w) {
        ws.push_back(nullptr);   // the slot first: a throw holds nothing
        Py_XINCREF(w);
        ws.back() = w;
    }
};

bool owned_watchers(PyObject* owner, const Row& r, HeldWatchers* held) {
    PyObject* d = dict_of(owner);
    if (r.kind() == cb::SubsystemKind::Shields) {
        PyObject* l = dget(d, n.shield_watchers);
        if (l == nullptr || !PyList_CheckExact(l) || PyList_GET_SIZE(l) != 7) return false;
        held->ws.reserve(7);
        for (Py_ssize_t i = 0; i < 7; ++i) held->hold(PyList_GET_ITEM(l, i));
        return true;
    }
    if (r.kind() == cb::SubsystemKind::PowerPlant) {
        held->ws.reserve(2);
        held->hold(dget(d, n.main_battery_watcher));
        held->hold(dget(d, n.backup_battery_watcher));
        return true;
    }
    return false;
}

}  // namespace

// The generator's or the plant's whole watcher state into its record (the
// deleted push_shield_watch / push_power_watch): ok 1 when every watcher is
// a FloatRangeWatcher (that exact class) this owner adopted at its index
// and nobody else's, its values (its own, else the record's) and its
// encoded checks; else ok 0, the rest kept -- a generator whose
// `_shield_watchers` is no list of seven too (checkpoint A sweep 10f-M2).
// On ok the record owns every value (each own value dropped). Another kind
// writes nothing. 0, or -1.
int push_owned_watch(PyObject* owner) {
    const Row* cr = rrec(owner);
    if (cr == nullptr) return -1;
    const bool shields = cr->kind() == cb::SubsystemKind::Shields;
    if (!shields && cr->kind() != cb::SubsystemKind::PowerPlant) return 0;
    HeldWatchers held;   // released last: after the record's last use
    bool ok = owned_watchers(owner, *cr, &held);
    const std::vector<PyObject*>& ws = held.ws;
    // A copy: the encodes below may run Python (a direction's __eq__) that
    // moves the row (OD-R7).
    const std::vector<double> old =
        shields ? cr->shields().shield_watch_values : cr->plant().power_watch_values;
    cr = nullptr;
    PyObject* cls = watcher::python_class();
    if (cls == nullptr) return -1;
    std::vector<double> values, checks;
    for (std::size_t i = 0; ok && i < ws.size(); ++i) {
        PyObject* w = ws[i];
        PyObject* o = nullptr;
        long idx = -1;
        bool other = false;
        if (w != nullptr && watcher::is_watcher(w)) watcher::owned_fields(w, &o, &idx, &other);
        if (w == nullptr || Py_TYPE(w) != reinterpret_cast<PyTypeObject*>(cls) || o != owner ||
            idx != static_cast<long>(i) || other) {
            ok = false;
            break;
        }
        double v;
        if (watcher::own_value(w, &v) == 1) values.push_back(v);
        else if (i < old.size()) values.push_back(old[i]);
        else {
            ok = false;
            break;
        }
        double count = 0.0;
        if (watcher::encode_checks(w, &count, &checks) < 0) return -1;
    }
    bool row;
    Row* r = wrec(owner, "a watcher's push", &row);
    if (r == nullptr) return -1;
    if (shields) {
        Shields& sh = r->shields_mut();
        sh.shield_watch_ok = ok ? 1 : 0;
        if (ok) {
            sh.shield_watch_values = values;
            sh.shield_watch_checks = checks;
        }
    } else {
        Plant& pl = r->plant_mut();
        pl.power_watch_ok = ok ? 1 : 0;
        if (ok) {
            pl.power_watch_values = values;
            pl.power_watch_checks = checks;
        }
    }
    wrote(row);
    if (ok)
        for (PyObject* w : ws) watcher::drop_own_value(w);
    return 0;
}

// The condition watcher `which` (0 GetConditionWatcher's, 1 the combined
// one) into the record (the deleted push_cond_watch): its check count (-2
// for no watcher) and value; the record owns the value. 0, or -1
// (TypeError for a slot holding no watcher).
int push_cond_watch(PyObject* sub, long which) {
    PyObject* w = dget(dict_of(sub), which == 0 ? n.condition_watcher : n.combined_watcher);
    std::int64_t checks = -2;
    double value = 0.0;
    bool has_value = true;   // none: 0.0
    if (w != nullptr && w != Py_None) {
        if (!watcher::is_watcher(w)) {
            PyErr_Format(PyExc_TypeError,
                         "%.200s: condition watcher state not representable",
                         Py_TYPE(sub)->tp_name);
            return -1;
        }
        checks = watcher::check_count(w);
        has_value = watcher::own_value(w, &value) == 1;
    }
    bool row;
    Row* r = wrec(sub, "a condition watcher's push", &row);
    if (r == nullptr) return -1;
    (which == 0 ? r->cond_watch_checks : r->comb_watch_checks) = checks;
    if (has_value) (which == 0 ? r->cond_watch_value : r->comb_watch_value) = value;
    wrote(row);
    if (w != nullptr && w != Py_None) watcher::drop_own_value(w);
    return 0;
}

namespace {

// `w = self.<attr>; if w is None: w = self.<attr> = FloatRangeWatcher(pct)`,
// adopted, its state the record's.
PyObject* lazy_watcher(PyObject* self, PyObject* attr) {
    PyObject* w = slot_get(self, attr);
    if (w == nullptr && PyErr_Occurred()) return nullptr;
    if (w != nullptr && w != Py_None) return Py_NewRef(w);
    if (main_only(self, "GetConditionWatcher") < 0) return nullptr;
    double pct;
    if (condition_percentage(self, &pct) < 0) return nullptr;
    PyObject* made = watcher::make(pct);
    if (made == nullptr) return nullptr;
    const long which = attr == n.condition_watcher ? 0 : 1;
    if (watcher::adopt(made, self, 1, which) < 0 || slot_set(self, attr, made) < 0 ||
        push_cond_watch(self, which) < 0) {
        Py_DECREF(made);
        return nullptr;
    }
    return made;
}

// A generator's seven or a plant's two, made and adopted (its __init__).
int init_owned_watchers(PyObject* self, bool shields) {
    std::vector<PyObject*> made;
    const int k = shields ? 7 : 2;
    for (int i = 0; i < k; ++i) {
        PyObject* w = watcher::make(0.0);
        if (w == nullptr || watcher::adopt(w, self, 2, i) < 0) {
            Py_XDECREF(w);
            for (PyObject* m : made) Py_DECREF(m);
            return -1;
        }
        made.push_back(w);
    }
    int rc = 0;
    if (shields) {
        PyObject* l = PyList_New(k);
        if (l == nullptr) rc = -1;
        for (int i = 0; i < k; ++i) {
            if (l != nullptr) PyList_SET_ITEM(l, i, made[i]);
            else Py_DECREF(made[i]);
        }
        if (l != nullptr) {
            rc = slot_set(self, n.shield_watchers, l);
            Py_DECREF(l);
        }
    } else {
        rc = slot_set(self, n.main_battery_watcher, made[0]);
        if (rc == 0) rc = slot_set(self, n.backup_battery_watcher, made[1]);
        Py_DECREF(made[0]);
        Py_DECREF(made[1]);
    }
    return rc < 0 ? -1 : push_owned_watch(self);
}

// A pulse cannon's adopted charge watcher added or removed a check: the
// pulse record's `_watch_checks` = its check count (the count K0 reads to
// stand in for the watcher line). Thread first, nothing written off it.
int write_charge_watch_checks(PyObject* cannon, PyObject* w) {
    if (main_only(cannon, "charge watcher") < 0) return -1;
    const std::int64_t count = watcher::check_count(w);
    bool row;
    Row* r = wrec(cannon, "charge watcher", &row);
    if (r == nullptr) return -1;
    Pulse* p = part_mut<Pulse>(*r, "charge watcher");
    if (p == nullptr) return -1;
    p->_watch_checks = count;
    wrote(row);
    return 0;
}

}  // namespace

// ── The watcher's record calls (watcher_native.cc; exported below) ─────────

int record_value(PyObject* w, double* out) {
    PyObject* owner = nullptr;
    long slot = 0;
    const int k = watcher::adopted_of(w, &owner, &slot);
    if (k <= 0) return k;
    if (is_subsystem(owner) != 1) return 0;
    const Row* r = rrec(owner);
    if (r == nullptr) return -1;
    if (k == 1) {
        *out = slot == 0 ? r->cond_watch_value : r->comb_watch_value;
        return 1;
    }
    if (k == 3) {  // the pulse record's committed value (parked too)
        if (r->kind() != cb::SubsystemKind::PulseWeapon) return 0;
        *out = r->pulse()._watch_value;
        return 1;
    }
    const std::vector<double>* v = nullptr;
    if (r->kind() == cb::SubsystemKind::Shields) v = &r->shields().shield_watch_values;
    else if (r->kind() == cb::SubsystemKind::PowerPlant) v = &r->plant().power_watch_values;
    if (v == nullptr || slot < 0 || static_cast<std::size_t>(slot) >= v->size()) return 0;
    *out = (*v)[static_cast<std::size_t>(slot)];
    return 1;
}

static int record_write_held(PyObject* w, PyObject* owner, int k, long slot, double v);

int record_write(PyObject* w, double v) {
    PyObject* owner = nullptr;
    long slot = 0;
    const int k = watcher::adopted_of(w, &owner, &slot);
    if (k < 0) return -1;
    if (k == 0 || is_subsystem(owner) != 1) return 0;
    // The owner HELD across the thread check (on_main_thread's first call
    // imports native_combat: Python) and the record write, as
    // changed_watcher holds it (T20 slice 20-Xb; 20-W review X m3).
    Py_INCREF(owner);
    const int rc = record_write_held(w, owner, k, slot, v);
    Py_DECREF(owner);
    return rc;
}

static int record_write_held(PyObject* w, PyObject* owner, int k, long slot, double v) {
    if (main_only(owner, k == 3 ? "charge watcher" : "FloatRangeWatcher._value") < 0)
        return -1;  // first
    bool row;
    Row* r = wrec(owner, "FloatRangeWatcher._value", &row);
    if (r == nullptr) return -1;
    if (k == 3) {
        Pulse* p = part_mut<Pulse>(*r, "charge watcher");
        if (p == nullptr) return -1;
        p->_watch_value = v;
    } else if (k == 1) {
        (slot == 0 ? r->cond_watch_value : r->comb_watch_value) = v;
    } else {
        std::vector<double>* vals = nullptr;
        if (r->kind() == cb::SubsystemKind::Shields) vals = &r->shields_mut().shield_watch_values;
        else if (r->kind() == cb::SubsystemKind::PowerPlant)
            vals = &r->plant_mut().power_watch_values;
        if (vals == nullptr || slot < 0 || static_cast<std::size_t>(slot) >= vals->size())
            return 0;
        (*vals)[static_cast<std::size_t>(slot)] = v;
    }
    wrote(row);
    watcher::drop_own_value(w);
    return 1;
}

int changed_watcher(PyObject* w) {
    PyObject* owner = nullptr;
    long slot = 0;
    const int k = watcher::adopted_of(w, &owner, &slot);
    if (k < 0) return -1;
    if (k == 0 || is_subsystem(owner) != 1) return 0;
    Py_INCREF(owner);
    const int rc = k == 1   ? push_cond_watch(owner, slot)
                   : k == 3 ? write_charge_watch_checks(owner, w)
                            : push_owned_watch(owner);
    Py_DECREF(owner);
    return rc;
}

// ── Cloak constants (read through the instance, as the bodies) ─────────────

int cloak_const(PyObject* self, PyObject* name, std::int64_t* out) {
    PyObject* v = PyObject_GetAttr(self, name);
    if (v == nullptr) return -1;
    const int rc = to_int64(v, out);
    Py_DECREF(v);
    return rc;
}

// ── The power class defaults (T20 slice 20-NC) ──────────────────────────────
// PoweredSubsystem.POWER_MODE / DRAWS_DIRECT_FROM_MAIN and the cloak's
// CLOAK_RESERVE_DRAIN_PER_SECOND are plain class constants (Ruling T20-1
// D8); each instance's value is its record's member (SubsystemPowered /
// SubsystemCloak), written at init from `type(self)`'s constant (the MRO: a
// subclass's own wins) and read by the native power pump. No instance
// attribute is read (NC-5). The deleted OwnedClassDefault (an OwnedScalar)
// validated what it stored; so do the init and the test-only raw write.

// The deleted OwnedScalar._validate of `v` for `name`, kind 'i'
// (native_combat._integral: an int, a bool or an integral float within
// int64), 'b' (bool()) or 'f' (a number, never a str: float()). The value in
// *i (i, b) or *d (f); a refusal is counted in setter_refusals() under
// `name` with the deleted text ("<name> cannot hold '<type>': <why>"). An
// error the deleted validator did not catch propagates. 0, or -1.
int class_default_value(const char* name, char kind, PyObject* v, std::int64_t* i,
                        double* d) {
    // The caught error's text, as the deleted `except ... as e` passed it on.
    auto refuse_caught = [&]() -> int {
        if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
            !PyErr_ExceptionMatches(PyExc_ValueError) &&
            !PyErr_ExceptionMatches(PyExc_OverflowError))
            return -1;
        PyObject *t, *e, *tb;
        PyErr_Fetch(&t, &e, &tb);
        PyObject* why = e != nullptr ? PyObject_Str(e) : nullptr;
        Py_XDECREF(t);
        Py_XDECREF(e);
        Py_XDECREF(tb);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    };
    auto refuse_fmt = [&](PyObject* why) -> int {
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    };
    if (kind == 'b') {
        const int t = PyObject_IsTrue(v);
        if (t < 0) return refuse_caught();
        *i = t;
        return 0;
    }
    if (kind == 'i') {
        if (PyFloat_Check(v)) {
            const double x = PyFloat_AS_DOUBLE(v);
            if (!std::isfinite(x) || x != std::trunc(x))
                return refuse_fmt(PyUnicode_FromFormat("not integral: %R", v));
        } else if (!PyLong_Check(v)) {
            PyObject* tn = PyType_GetName(Py_TYPE(v));
            if (tn == nullptr) return -1;
            PyObject* why = PyUnicode_FromFormat("not an int: %R", tn);
            Py_DECREF(tn);
            return refuse_fmt(why);
        }
        PyObject* n = PyNumber_Long(v);
        if (n == nullptr) return -1;
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(n, &overflow);
        Py_DECREF(n);
        if (x == -1 && PyErr_Occurred()) return -1;
        if (overflow != 0)
            return refuse_fmt(PyUnicode_FromString("does not fit the int64 row"));
        *i = x;
        return 0;
    }
    if (PyUnicode_Check(v) || PyBytes_Check(v)) {
        PyObject* tn = PyType_GetName(Py_TYPE(v));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("not a number: %R", tn);
        Py_DECREF(tn);
        return refuse_fmt(why);
    }
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return refuse_caught();
    *d = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

// `type(self).<name>` (the class's constant, through the MRO), validated
// as class_default_value. 0, or -1.
int class_default(PyObject* self, const char* name, char kind, std::int64_t* i, double* d) {
    PyObject* v = PyObject_GetAttrString(reinterpret_cast<PyObject*>(Py_TYPE(self)), name);
    if (v == nullptr) return -1;
    const int rc = class_default_value(name, kind, v, i, d);
    Py_DECREF(v);
    return rc;
}

// ── Defaults (each class's __init__, its own level) ─────────────────────────

enum InitKind : long {
    kInitBase = 0, kInitHull, kInitPowered, kInitSensor, kInitImpulse, kInitWarp,
    kInitShield, kInitPower, kInitRepair, kInitCloak
};

constexpr double kPi = 3.141592653589793;

int init_base(PyObject* self, PyObject* name) {
    if (main_only(self, "__init__") < 0) return -1;
    // The name and the Python-object slots first (the deleted body wrote
    // `_name` first; the rest are values, not order-sensitive).
    if (slot_set(self, n.name, name) < 0) return -1;
    {
        bool row;
        Row* r = wrec(self, "__init__", &row);
        if (r == nullptr) return -1;
        r->_property = -1;
        r->_parent_ship = -1;
        r->_parent_subsystem = -1;
        r->_children.clear();
        r->_condition = 1.0;
        r->_max_condition = 1.0;
        r->_radius = 0.0;
        r->_position = {0.0, 0.0, 0.0};
        r->_direction = {0.0, 1.0, 0.0};
        r->_right = {1.0, 0.0, 0.0};
        r->_up = {0.0, 0.0, 1.0};
        r->_arc_width_lo = -kPi;
        r->_arc_width_hi = kPi;
        r->_arc_height_lo = -kPi / 2;
        r->_arc_height_hi = kPi / 2;
        r->_max_damage = 0.0;
        r->_max_damage_distance = 0.0;
        r->_damage_radius_factor = 0.0;
        r->_length = 0.0;
        r->_length_texture_tile_per_unit = 0.0;
        r->_phaser_width = 0.0;
        r->_main_radius = 0.0;
        r->_core_scale = 0.0;
        r->_outer_shell_color = {1.0, 1.0, 1.0, 1.0};
        r->outer_shell_color_set = true;
        r->_inner_core_color = {1.0, 1.0, 1.0, 1.0};
        r->inner_core_color_set = true;
        r->_num_sides = 6;
        r->_taper_radius = 0.01;
        r->_taper_ratio = 0.25;
        r->_taper_min_length = 5.0;
        r->_taper_max_length = 30.0;
        r->_perimeter_tile = 1.0;
        r->_texture_speed = 0.0;
        r->_arc_set = 0;
        r->_critical = 0;
        r->_disabled_percentage = 0.25;
        r->_threshold_state = 0;  // _THRESHOLD_OPERATIONAL
        r->_repair_complexity = 1.0;
        r->_destroyed = 0;
        r->_invincible = 0;
        r->members.base = cb::SubsystemBase{};
        wrote(row);
    }
    PyObject* white = Py_BuildValue("(dddd)", 1.0, 1.0, 1.0, 1.0);
    if (white == nullptr) return -1;
    int rc = slot_set(self, n.inner_shell_color, white);
    if (rc == 0) rc = slot_set(self, n.outer_core_color, white);
    Py_DECREF(white);
    if (rc < 0) return -1;
    PyObject* empty = PyUnicode_FromString("");
    if (empty == nullptr) return -1;
    rc = slot_set(self, n.texture_name, empty);
    Py_DECREF(empty);
    if (rc < 0) return -1;
    if (slot_set(self, n.property_keep, nullptr) < 0 ||
        slot_set(self, n.parent_ship_keep, nullptr) < 0 ||
        slot_set(self, n.parent_subsystem_keep, nullptr) < 0 ||
        slot_set(self, n.children_keep, nullptr) < 0)
        return -1;
    // The lazily made condition watchers (GetConditionWatcher /
    // GetCombinedPercentageWatcher): none yet, the record's -2 (wrec's
    // defaults; the deleted CondWatcherField's `= None` pushes).
    if (slot_set(self, n.combined_watcher, Py_None) < 0 ||
        slot_set(self, n.condition_watcher, Py_None) < 0)
        return -1;
    {
        bool row;
        Row* r = wrec(self, "__init__", &row);
        if (r == nullptr) return -1;
        r->cond_watch_checks = -2;
        r->comb_watch_checks = -2;
        r->cond_watch_value = 0.0;
        r->comb_watch_value = 0.0;
        wrote(row);
    }
    // `self._property = None` and `self._position = TGPoint3(...)` each
    // bumped the part-slot generation (part_key); `self._children = []`
    // bumped the children generation.
    if (bump_part_gen() < 0 || bump_part_gen() < 0) return -1;
    return bump_children_gen();
}

int init_kind(PyObject* self, long kind) {
    if (main_only(self, "__init__") < 0) return -1;
    if (kind == kInitCloak) {
        // `self._transition_duration = CLOAK_TRANSITION_DURATION` (the
        // module constant, read at construction).
        PyObject* d = mod_attr("engine.appc.subsystems", "CLOAK_TRANSITION_DURATION");
        double dur;
        const int rc = d == nullptr ? -1 : to_double(d, &dur);
        Py_XDECREF(d);
        if (rc < 0) return -1;
        // The class's reserve drain (T20 slice 20-NC: the deleted
        // OwnedClassDefault's registration push).
        std::int64_t unused = 0;
        double drain = 0.0;
        if (class_default(self, "CLOAK_RESERVE_DRAIN_PER_SECOND", 'f', &unused, &drain) < 0)
            return -1;
        bool row;
        Row* r = wrec(self, "__init__", &row);
        if (r == nullptr) return -1;
        Cloak* c = part_mut<Cloak>(*r, "__init__");
        if (c == nullptr) return -1;
        c->_cloak_state = 0;
        c->_transition_elapsed = 0.0;
        c->_transition_duration = dur;
        c->_backup_reserve = std::numeric_limits<double>::infinity();
        c->CLOAK_RESERVE_DRAIN_PER_SECOND = drain;
        wrote(row);
        return 0;
    }
    // The power class defaults (T20 slice 20-NC), read from the class before
    // the record is fetched (a class attribute read may run Python).
    std::int64_t power_mode = 0, draws_direct = 0;
    if (kind == kInitPowered) {
        double unused = 0.0;
        if (class_default(self, "POWER_MODE", 'i', &power_mode, &unused) < 0 ||
            class_default(self, "DRAWS_DIRECT_FROM_MAIN", 'b', &draws_direct, &unused) < 0)
            return -1;
    }
    bool row;
    Row* r = wrec(self, "__init__", &row);
    if (r == nullptr) return -1;
    // The kind's own record (subsystem_members.h), made here: a row is one
    // kind (TypeError when the row is already another).
    switch (kind) {
        case kInitSensor:
            if (part_mut<Sensors>(*r, "__init__") == nullptr) return -1;
            break;
        case kInitImpulse:
            if (part_mut<Impulse>(*r, "__init__") == nullptr) return -1;
            break;
        case kInitWarp:
            if (part_mut<Warp>(*r, "__init__") == nullptr) return -1;
            break;
        case kInitRepair:
            if (part_mut<Repair>(*r, "__init__") == nullptr) return -1;
            break;
        case kInitShield:
            if (part_mut<Shields>(*r, "__init__") == nullptr) return -1;
            break;
        case kInitPower:
            if (part_mut<Plant>(*r, "__init__") == nullptr) return -1;
            break;
        default:
            break;
    }
    switch (kind) {
        case kInitHull:
            r->_critical = 1;
            break;
        case kInitPowered: {
            Powered& p = r->powered_mut();
            p._normal_power = 0.0;
            p.current_power = 0.0;
            p._is_on = 0;
            p._power_percentage_wanted = 1.0;
            p._power_wanted = 0.0;
            p._power_received = 0.0;
            p._efficiency = 1.0;
            p._power_factor = 1.0;
            p.POWER_MODE = power_mode;
            p.DRAWS_DIRECT_FROM_MAIN = draws_direct;
            break;
        }
        case kInitSensor: {
            r->powered_mut()._is_on = 1;
            Sensors& sn = r->sensors_mut();
            sn._base_sensor_range = 0.0;
            sn.max_probes = 0;
            sn.num_probes = 0;
            break;
        }
        case kInitImpulse: {
            r->powered_mut()._is_on = 1;
            r->powered_mut()._power_percentage_wanted = 1.0;
            Impulse& ie = r->impulse_mut();
            ie._max_speed = 0.0;
            ie._max_accel = 0.0;
            ie._max_angular_velocity = 0.0;
            ie._max_angular_accel = 0.0;
            break;
        }
        case kInitWarp: {
            r->powered_mut()._is_on = 1;
            r->powered_mut()._power_percentage_wanted = 1.0;
            // The deleted __init__'s `_warp_state = WES_NOT_WARPING`,
            // `_transition_remaining = None` (a write: present) and
            // `_dewarp_drive = None` (T20 slice 20-WE).
            Warp& w = r->warp_mut();
            w._warp_state = 0;
            w._transition_remaining.clear();
            w._transition_remaining_set = 1;
            w._dewarp_drive.clear();
            break;
        }
        case kInitRepair:
            r->powered_mut()._is_on = 1;
            break;
        case kInitShield: {
            r->powered_mut()._is_on = 1;
            Shields& sh = r->shields_mut();
            sh._max_shields.assign(6, 0.0);
            sh._current_shields.assign(6, 0.0);
            sh._charge_per_second.assign(6, 0.0);
            sh._ramp_fraction.assign(6, 0.0);
            sh._ramp_set.assign(6, 0.0);  // None: no charge tick yet
            sh.has_shields = 0;
            sh._charge_accum = 0.0;
            break;
        }
        case kInitPower: {
            Plant& pl = r->plant_mut();
            pl._available_power = 0.0;
            pl._main_battery_power = 0.0;
            pl._backup_battery_power = 0.0;
            pl._main_conduit_current = 0.0;
            pl._backup_conduit_current = 0.0;
            pl._interval_elapsed = 0.0;
            pl._power_dispensed = 0.0;
            pl._power_wanted_total = 0.0;
            pl._breach_fired = 0;
            break;
        }
        default:
            break;
    }
    wrote(row);
    if (kind == kInitPowered) return slot_set(self, n.power_source, Py_None);
    // The generator's seven watchers (indices 0..5 the faces, 6 the
    // combined percentage) and the plant's main / backup battery watchers,
    // made and adopted here (the deleted __init__s' FloatRangeWatcher()s
    // through ShieldWatchersField / PowerWatcherField).
    if (kind == kInitShield) return init_owned_watchers(self, true);
    if (kind == kInitPower) return init_owned_watchers(self, false);
    return 0;
}

// The parked moves' field list (everything this family owns in the row):
// copied from a const source (park keeps the row), MOVED from an rvalue one
// (unpark deletes the parked record after it: no list or name is copied;
// checkpoint A sweep 9f-N3). A HAND-KEPT list: a field added to the row
// belongs here, unless registration writes it again from the class or the
// instance, in which case it is named with its reason in the REDERIVED
// list of tests/unit/test_subsystem_park_family.py (R-t9-4: that test
// writes every record member and the condition watchers' row state, then
// compares the whole row after a park; and its
// test_every_row_field_is_walked_or_named fails for a row field no walk
// writes and no list names -- T20 slice 20-G5b fix round 1, review X I-1).
template <class F>
void copy_family(F&& f, Row& t) {
    static_assert(std::is_same_v<std::remove_cv_t<std::remove_reference_t<F>>, Row>);
#define DAUNTLESS_FAMILY(m) t.m = std::forward<F>(f).m
    DAUNTLESS_FAMILY(_condition);
    DAUNTLESS_FAMILY(_max_condition);
    DAUNTLESS_FAMILY(_disabled_percentage);
    DAUNTLESS_FAMILY(_destroyed);
    DAUNTLESS_FAMILY(_radius);
    DAUNTLESS_FAMILY(_parent_subsystem);
    DAUNTLESS_FAMILY(_parent_ship);
    DAUNTLESS_FAMILY(_property);
    DAUNTLESS_FAMILY(_children);
    DAUNTLESS_FAMILY(_position);
    DAUNTLESS_FAMILY(_direction);
    DAUNTLESS_FAMILY(_up);
    DAUNTLESS_FAMILY(_right);
    DAUNTLESS_FAMILY(_arc_width_lo);
    DAUNTLESS_FAMILY(_arc_width_hi);
    DAUNTLESS_FAMILY(_arc_height_lo);
    DAUNTLESS_FAMILY(_arc_height_hi);
    DAUNTLESS_FAMILY(_arc_set);
    DAUNTLESS_FAMILY(_length);
    DAUNTLESS_FAMILY(_length_texture_tile_per_unit);
    DAUNTLESS_FAMILY(_phaser_width);
    DAUNTLESS_FAMILY(_main_radius);
    DAUNTLESS_FAMILY(_core_scale);
    DAUNTLESS_FAMILY(_taper_radius);
    DAUNTLESS_FAMILY(_taper_ratio);
    DAUNTLESS_FAMILY(_taper_min_length);
    DAUNTLESS_FAMILY(_taper_max_length);
    DAUNTLESS_FAMILY(_perimeter_tile);
    DAUNTLESS_FAMILY(_texture_speed);
    DAUNTLESS_FAMILY(_num_sides);
    DAUNTLESS_FAMILY(_outer_shell_color);
    DAUNTLESS_FAMILY(outer_shell_color_set);
    DAUNTLESS_FAMILY(_inner_core_color);
    DAUNTLESS_FAMILY(inner_core_color_set);
    DAUNTLESS_FAMILY(_max_damage);
    DAUNTLESS_FAMILY(_max_damage_distance);
    DAUNTLESS_FAMILY(_damage_radius_factor);
    DAUNTLESS_FAMILY(_threshold_state);
    DAUNTLESS_FAMILY(_invincible);
    DAUNTLESS_FAMILY(_repair_complexity);
    DAUNTLESS_FAMILY(_critical);
    DAUNTLESS_FAMILY(_in_repair_queue);
    // Radiation's outage flag (Task 19), handed back at a drop as its
    // deleted IS_TRUE descriptor did.
    DAUNTLESS_FAMILY(_radiation_out);
    DAUNTLESS_FAMILY(cond_watch_checks);
    DAUNTLESS_FAMILY(comb_watch_checks);
    DAUNTLESS_FAMILY(cond_watch_value);
    DAUNTLESS_FAMILY(comb_watch_value);
    // The kind records, whole: every kind field a row carries is in them
    // (subsystem_members.h), so none is left behind by a hand-kept list.
    if constexpr (std::is_rvalue_reference_v<F&&>)
        t.take_kind_state(f);
    else
        t.set_kind_state(f.powered_record(), f.kind_record(), f.weapon_record(), f.wsys_record());
    DAUNTLESS_FAMILY(members);
#undef DAUNTLESS_FAMILY
}

// A reference's parked form: None stays -1, any referent is -2 (its keep
// answers: the handle dies with the reset that parked it).
std::int64_t parked_ref(std::int64_t h) { return h == -1 ? -1 : cb::kRefUnrepresentable; }

// The handle a fresh registration would push for the kept referent `keep`.
std::int64_t unparked_ref(PyObject* self, std::int64_t h, PyObject* keep, cb::Kind kind) {
    if (h == -1) return -1;
    PyObject* d = nullptr;
    PyObject** dp = _PyObject_GetDictPtr(self);
    if (dp != nullptr) d = *dp;
    PyObject* k = nullptr;
    if (d != nullptr && PyDict_CheckExact(d)) {
        k = PyDict_GetItemWithError(d, keep);
        if (k == nullptr) PyErr_Clear();
    }
    return k != nullptr ? ref_handle(k, kind) : cb::kRefUnrepresentable;
}

}  // namespace

// ── Shared (subsystems_native_fns.h) ────────────────────────────────────────

const Row* rrec(PyObject* self) {
    native_base::Object* b = base(self);
    if (has_row(self)) {
        const Row* r = mirror().subsystem(b->h);
        if (r == nullptr) stale(self);
        return r;
    }
    return b->sub_parked != nullptr ? b->sub_parked : &empty_record();
}

Row* wrec(PyObject* self, const char* method, bool* row) {
    if (main_only(self, method) < 0) return nullptr;
    native_base::Object* b = base(self);
    *row = has_row(self);
    if (*row) {
        try {
            cb::refuse_during_compute("a subsystem's record write");
        } catch (const std::logic_error& e) {
            PyErr_SetString(PyExc_RuntimeError, e.what());
            return nullptr;
        }
        Row* r = mirror().subsystem_mut(b->h);
        if (r == nullptr) stale(self);
        return r;
    }
    if (b->sub_parked == nullptr) {
        try {
            b->sub_parked = new Row();
        } catch (const std::bad_alloc&) {
            PyErr_NoMemory();
            return nullptr;
        }
    }
    return b->sub_parked;
}

void wrote(bool row) {
    if (row) mirror().bump_epoch();
}

int to_double(PyObject* v, double* out) {
    if (PyFloat_CheckExact(v)) {
        *out = PyFloat_AS_DOUBLE(v);
        return 0;
    }
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

int to_int64(PyObject* v, std::int64_t* out) {
    PyObject* i = PyNumber_Long(v);
    if (i == nullptr) return -1;
    int overflow = 0;
    const long long x = PyLong_AsLongLongAndOverflow(i, &overflow);
    Py_DECREF(i);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) {
        PyErr_SetString(PyExc_OverflowError,
                        "a subsystem's int member holds a 64-bit signed int");
        return -1;
    }
    *out = x;
    return 0;
}

// An int member's write: int(v) (int()'s own error), then the int64 check
// the deleted descriptors made -- TypeError past it (Stage 3e; the member's
// contract, test_index_beyond_int64_raises_and_keeps_the_row).
int to_int64_member(PyObject* v, std::int64_t* out) {
    PyObject* i = PyNumber_Long(v);
    if (i == nullptr) return -1;
    int overflow = 0;
    const long long x = PyLong_AsLongLongAndOverflow(i, &overflow);
    Py_DECREF(i);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) {
        PyErr_SetString(PyExc_TypeError,
                        "a subsystem's int member holds a 64-bit signed int");
        return -1;
    }
    *out = x;
    return 0;
}

int to_truth(PyObject* v, std::int64_t* out) {
    const int t = PyObject_IsTrue(v);
    if (t < 0) return -1;
    *out = t;
    return 0;
}

const Base* base_r(PyObject* self) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : &r->members.base;
}
int kind_mismatch(const Row& r, cb::SubsystemKind want, const char* method) {
    PyErr_Format(PyExc_TypeError,
                 "%s: a %s subsystem's state on a %s subsystem (a subsystem is one kind)",
                 method, cb::subsystem_kind_name(want), cb::subsystem_kind_name(r.kind()));
    return -1;
}

// ── THE PARKED RECORD ───────────────────────────────────────────────────────

// Each reference's handle re-derived from its kept referent (a fresh
// registration's push: unpark, and THE PUSH (row_register.h) once every
// pending row exists). Runs no Python.
void rederive_refs(PyObject* o, Row* row) noexcept;

// The weapon references' parked form (park's note). Runs no Python code
// (dict stores of plain objects only); errors are cleared.
PyObject* weapon_dict(PyObject* o) {
    if (Py_REFCNT(o) <= 0) return nullptr;
    PyObject** dp = _PyObject_GetDictPtr(o);
    if (dp == nullptr) return nullptr;
    if (*dp == nullptr) *dp = PyDict_New();
    return *dp != nullptr && PyDict_CheckExact(*dp) ? *dp : nullptr;
}

std::int64_t park_ref(PyObject* d, const char* keep, std::int64_t h) noexcept {
    if (h < 0) return h;
    PyObject* ref = rowobj::borrowed(h);
    if (d == nullptr || ref == nullptr) return -1;
    if (PyDict_SetItemString(d, keep, ref) < 0) {
        PyErr_Clear();
        return -1;
    }
    return cb::kRefUnrepresentable;
}

void park_weapon_refs(PyObject* o, Row& p) noexcept {
    PyObject* d = weapon_dict(o);
    if (p.is_weapon()) {
        cb::SubsystemWeapon& w = p.weapon_mut();
        w._target = park_ref(d, "_target_keep", w._target);
        w.target_offset_src = -1;
    }
    if (p.is_weapon_system_part()) {
        cb::SubsystemWeaponSystem& ws = p.wsys_mut();
        ws._held_target = park_ref(d, "_held_target_keep", ws._held_target);
        // The live members into the side list, in order; each -2.
        PyObject* side = d != nullptr ? PyList_New(0) : nullptr;
        std::vector<std::int64_t> ids;
        PyObject* old_side = d != nullptr ? PyDict_GetItemString(d, "_target_list_unnamed") : nullptr;
        Py_ssize_t next = 0;
        for (const std::int64_t h : ws._target_list) {
            PyObject* ref = nullptr;
            if (h >= 0) {
                ref = rowobj::borrowed(h);
            } else if (h == cb::kRefUnrepresentable && old_side != nullptr &&
                       PyList_Check(old_side) && next < PyList_GET_SIZE(old_side)) {
                ref = PyList_GET_ITEM(old_side, next++);
            }
            if (ref == nullptr || side == nullptr || PyList_Append(side, ref) < 0) {
                PyErr_Clear();
                continue;
            }
            ids.push_back(cb::kRefUnrepresentable);
        }
        ws._target_list = ids;
        if (side != nullptr) {
            if (PyDict_SetItemString(d, "_target_list_unnamed", side) < 0) PyErr_Clear();
            Py_DECREF(side);
        }
    }
    if (p.kind() == cb::SubsystemKind::TorpedoSystem) {
        cb::SubsystemTorpedoSystem& t = p.torpedo_system_mut();
        PyObject* side = d != nullptr ? PyDict_New() : nullptr;
        PyObject* old_side = d != nullptr ? PyDict_GetItemString(d, "_ammo_by_slot_unnamed") : nullptr;
        for (std::size_t i = 0; i + 1 < t._ammo_by_slot.size(); i += 2) {
            const std::int64_t h = t._ammo_by_slot[i + 1];
            if (h == -1) continue;
            PyObject* slot = PyLong_FromLongLong(t._ammo_by_slot[i]);
            PyObject* ref = nullptr;
            if (h >= 0) ref = rowobj::borrowed(h);
            else if (old_side != nullptr && slot != nullptr)
                ref = PyDict_GetItem(old_side, slot);
            if (slot == nullptr || ref == nullptr || side == nullptr ||
                PyDict_SetItem(side, slot, ref) < 0)
                PyErr_Clear();
            else
                t._ammo_by_slot[i + 1] = cb::kRefUnrepresentable;
            if (t._ammo_by_slot[i + 1] >= 0) t._ammo_by_slot[i + 1] = -1;
            Py_XDECREF(slot);
        }
        if (side != nullptr) {
            if (PyDict_SetItemString(d, "_ammo_by_slot_unnamed", side) < 0) PyErr_Clear();
            Py_DECREF(side);
        }
    }
}

// Unpark's half: each -2 weapon reference re-derived from its keep.
void rederive_weapon_refs(PyObject* o, Row* row) noexcept {
    // A side entry's store or delete below may drop the last reference to
    // its old value, whose dealloc may run Python that grows the table and
    // moves the row (OD-R7): the row is fetched again after each
    // (checkpoint A sweep A6-1 fix round 1, I2).
    const std::int64_t own = base(o)->h;
    auto again = [&]() {
        row = has_row(o) ? mirror().subsystem_mut(own) : nullptr;
        return row != nullptr;
    };
    PyObject** dp = _PyObject_GetDictPtr(o);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    if (d == nullptr || !PyDict_CheckExact(d)) return;
    auto handle_from = [&](PyObject* ref, cb::Kind kind) -> std::int64_t {
        if (ref == nullptr || ref == Py_None) return -1;
        const std::int64_t h = native_base::handle_of(ref, kind);
        return h >= 0 ? h : cb::kRefUnrepresentable;
    };
    // A -2 with no keep (a holder whose keep lives elsewhere: a test's
    // OwnedRef stand-in over the same field) stays -2: only a keep names the
    // referent to re-derive.
    if (row->is_weapon() && row->weapon()._target == cb::kRefUnrepresentable)
        if (PyObject* k = PyDict_GetItemString(d, "_target_keep"))
            row->weapon_mut()._target = handle_from(k, cb::Kind::Object);
    if (row->is_weapon_system_part()) {
        cb::SubsystemWeaponSystem& ws = row->wsys_mut();
        if (ws._held_target == cb::kRefUnrepresentable)
            if (PyObject* k = PyDict_GetItemString(d, "_held_target_keep"))
                ws._held_target = handle_from(k, cb::Kind::Object);
        PyObject* side = PyDict_GetItemString(d, "_target_list_unnamed");
        if (side != nullptr && PyList_Check(side)) {
            std::vector<std::int64_t> ids;
            PyObject* still = PyList_New(0);
            Py_ssize_t next = 0;
            for (const std::int64_t h : ws._target_list) {
                if (h != cb::kRefUnrepresentable) {
                    ids.push_back(h);
                    continue;
                }
                PyObject* ref = next < PyList_GET_SIZE(side) ? PyList_GET_ITEM(side, next++) : nullptr;
                const std::int64_t nh = handle_from(ref, cb::Kind::Object);
                ids.push_back(nh);
                if (nh == cb::kRefUnrepresentable && still != nullptr && ref != nullptr &&
                    PyList_Append(still, ref) < 0)
                    PyErr_Clear();
            }
            ws._target_list = ids;
            if (still != nullptr) {
                const int rc = PyList_GET_SIZE(still) != 0
                                   ? PyDict_SetItemString(d, "_target_list_unnamed", still)
                                   : PyDict_DelItemString(d, "_target_list_unnamed");
                if (rc < 0) PyErr_Clear();
                Py_DECREF(still);
                if (!again()) return;
            }
        }
    }
    if (row->kind() == cb::SubsystemKind::TorpedoSystem) {
        PyObject* side = PyDict_GetItemString(d, "_ammo_by_slot_unnamed");
        if (side != nullptr && PyDict_Check(side)) {
            Py_INCREF(side);  // held: a dealloc below may replace the dict's entry
            for (std::size_t i = 0; i + 1 < row->torpedo_system()._ammo_by_slot.size(); i += 2) {
                cb::SubsystemTorpedoSystem& t = row->torpedo_system_mut();
                if (t._ammo_by_slot[i + 1] != cb::kRefUnrepresentable) continue;
                PyObject* slot = PyLong_FromLongLong(t._ammo_by_slot[i]);
                PyObject* ref = slot != nullptr ? PyDict_GetItem(side, slot) : nullptr;
                const std::int64_t nh = handle_from(ref, cb::Kind::Ammo);
                t._ammo_by_slot[i + 1] = nh;
                if (nh >= 0 && slot != nullptr && PyDict_DelItem(side, slot) < 0) PyErr_Clear();
                Py_XDECREF(slot);
                if (!again()) {
                    Py_DECREF(side);
                    return;
                }
            }
            if (PyDict_GET_SIZE(side) == 0 && PyDict_DelItemString(d, "_ammo_by_slot_unnamed") < 0)
                PyErr_Clear();
            Py_DECREF(side);  // after the row's last use
        }
    }
}

void park(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Subsystem))) return;
    if (!native_base::check(o)) return;
    const Row* row = mirror().subsystem(h);
    native_base::Object* b = base(o);
    if (row == nullptr) return;  // already freed: nothing to keep
    try {
        if (b->sub_parked == nullptr) b->sub_parked = new Row();
    } catch (...) {
        return;  // out of memory: the record is lost, as the row
    }
    Row& p = *b->sub_parked;
    copy_family(*row, p);
    p._property = parked_ref(p._property);
    p._parent_ship = parked_ref(p._parent_ship);
    p._parent_subsystem = parked_ref(p._parent_subsystem);
    for (std::int64_t& c : p._children) c = cb::kRefUnrepresentable;
    // A warp engine's placement (T20 slice 20-WE): parked as every
    // reference (its `_placement_keep` answers; unpark re-derives it).
    if (p.kind() == cb::SubsystemKind::Warp)
        p.warp_mut()._placement = parked_ref(p.warp()._placement);
    // A weapon's references (C runtime phase 2 Task 11): parked, each live
    // referent is -2 and kept in the instance dict (`_target_keep`,
    // `_held_target_keep`, the target list's and slot table's side
    // entries), so it answers while parked and unpark re-derives its handle
    // (rederive_refs); a referent already gone reads None. Not for an
    // object being freed (no dict to keep in).
    park_weapon_refs(o, p);
    // A bay's queue holds no live handle while parked (Task 10): its
    // entries -2 (the keep answers), the notified set the queue positions it
    // named (unpark re-derives both).
    if (p.kind() == cb::SubsystemKind::Repair) {
        Repair& q = p.repair_mut();
        q.parked_notified.clear();
        for (std::size_t i = 0; i < q._queue.size(); ++i) {
            const std::int64_t m = q._queue[i];
            if (m >= 0 && std::find(q._cannot_complete_notified.begin(),
                                    q._cannot_complete_notified.end(),
                                    m) != q._cannot_complete_notified.end())
                q.parked_notified.push_back(static_cast<std::int64_t>(i));
            q._queue[i] = cb::kRefUnrepresentable;
        }
        q._cannot_complete_notified.clear();
    }
}

void unpark(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Subsystem))) return;
    if (!native_base::check(o)) return;
    native_base::Object* b = base(o);
    Row* row = mirror().subsystem_mut(h);
    if (row == nullptr || b->sub_parked == nullptr) return;
    copy_family(std::move(*b->sub_parked), *row);
    delete b->sub_parked;
    b->sub_parked = nullptr;
    rederive_refs(o, row);
    mirror().bump_epoch();
}

void rederive_refs(PyObject* o, Row* row) noexcept {
    if (n.property_keep == nullptr) return;  // install() never ran: no keeps
    rederive_weapon_refs(o, row);
    // Fetched again: rederive_weapon_refs' side stores may run Python
    // (a dropped entry's dealloc) that moves the row (OD-R7).
    row = has_row(o) ? mirror().subsystem_mut(base(o)->h) : nullptr;
    if (row == nullptr) return;
    row->_property = unparked_ref(o, row->_property, n.property_keep, cb::Kind::Property);
    row->_parent_ship = unparked_ref(o, row->_parent_ship, n.parent_ship_keep, cb::Kind::Object);
    row->_parent_subsystem =
        unparked_ref(o, row->_parent_subsystem, n.parent_subsystem_keep, cb::Kind::Subsystem);
    if (row->kind() == cb::SubsystemKind::Warp)
        row->warp_mut()._placement =
            unparked_ref(o, row->warp()._placement, n.placement_keep, cb::Kind::Object);
    PyObject** dp = _PyObject_GetDictPtr(o);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    PyObject* keep = nullptr;
    if (d != nullptr && PyDict_CheckExact(d)) {
        keep = PyDict_GetItemWithError(d, n.children_keep);
        if (keep == nullptr) PyErr_Clear();
    }
    for (std::size_t i = 0; i < row->_children.size(); ++i) {
        PyObject* c = keep != nullptr && PyTuple_Check(keep) &&
                              static_cast<Py_ssize_t>(i) < PyTuple_GET_SIZE(keep)
                          ? PyTuple_GET_ITEM(keep, static_cast<Py_ssize_t>(i))
                          : nullptr;
        const std::int64_t ch =
            c != nullptr ? native_base::handle_of(c, cb::Kind::Subsystem) : -1;
        row->_children[i] = ch >= 0 ? ch : cb::kRefUnrepresentable;
    }
    // A bay's queue from `_queue_keep`, then (unparking) its notified set
    // from the positions park kept.
    if (row->kind() != cb::SubsystemKind::Repair) return;
    Repair& q = row->repair_mut();
    PyObject* qkeep = nullptr;
    if (d != nullptr && PyDict_CheckExact(d)) {
        qkeep = PyDict_GetItemWithError(d, n.queue_keep);
        if (qkeep == nullptr) PyErr_Clear();
    }
    for (std::size_t i = 0; i < q._queue.size(); ++i) {
        PyObject* c = qkeep != nullptr && PyTuple_Check(qkeep) &&
                              static_cast<Py_ssize_t>(i) < PyTuple_GET_SIZE(qkeep)
                          ? PyTuple_GET_ITEM(qkeep, static_cast<Py_ssize_t>(i))
                          : nullptr;
        const std::int64_t mh =
            c != nullptr ? native_base::handle_of(c, cb::Kind::Subsystem) : -1;
        q._queue[i] = mh >= 0 ? mh : cb::kRefUnrepresentable;
    }
    // A member that has not re-registered yet re-derives to -2 and its
    // notified position is dropped: it may be told
    // ET_REPAIR_CANNOT_BE_COMPLETED once more (the deleted _notify_key's
    // accepted case, a re-keyed member).
    if (q.parked_notified.empty()) return;
    std::vector<std::int64_t> notified;
    for (const std::int64_t pos : q.parked_notified)
        if (pos >= 0 && static_cast<std::size_t>(pos) < q._queue.size() &&
            q._queue[static_cast<std::size_t>(pos)] >= 0)
            notified.push_back(q._queue[static_cast<std::size_t>(pos)]);
    std::sort(notified.begin(), notified.end());
    notified.erase(std::unique(notified.begin(), notified.end()), notified.end());
    q._cannot_complete_notified = std::move(notified);
    q.parked_notified.clear();
}

const cb::SubsystemRow* record_of(PyObject* o) {
    if (!native_base::check(o) || is_subsystem(o) != 1) return nullptr;
    native_base::Object* b = base(o);
    if (has_row(o)) return mirror().subsystem(b->h);
    return b->sub_parked;
}

int is_subsystem(PyObject* o) {
    if (g_sub_cls == nullptr || o == nullptr) return 0;
    return PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_sub_cls)) ? 1 : 0;
}

int is_cloaking_subsystem(PyObject* o) {
    if (g_cloak_cls == nullptr || o == nullptr) return 0;
    return PyObject_TypeCheck(o, reinterpret_cast<PyTypeObject*>(g_cloak_cls)) ? 1 : 0;
}

PyObject* parent_ship_of(PyObject* sub) {
    if (is_subsystem(sub)) return ref_field<&Row::_parent_ship>(sub, n.parent_ship_keep);
    PyObject* v = nullptr;
    if (_PyObject_LookupAttr(sub, n.parent_ship, &v) < 0) return nullptr;
    return v != nullptr ? v : Py_NewRef(Py_None);
}

PyObject* parent_subsystem_of(PyObject* sub) {
    if (is_subsystem(sub))
        return ref_field<&Row::_parent_subsystem>(sub, n.parent_subsystem_keep);
    PyObject* v = nullptr;
    if (_PyObject_LookupAttr(sub, n.parent_subsystem, &v) < 0) return nullptr;
    return v != nullptr ? v : Py_NewRef(Py_None);
}

// ── ShipSubsystem ───────────────────────────────────────────────────────────

PyObject* get_name(PyObject* self, PyObject*) { return slot_read(self, n.name); }

PyObject* set_name(PyObject* self, PyObject* name) {
    if (main_only(self, "SetName") < 0) return nullptr;
    if (slot_set(self, n.name, name) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_property(PyObject* self, PyObject*) {
    return ref_field<&Row::_property>(self, n.property_keep);
}

namespace {

// One SetProperty copy into a float field, from `prop.<getter>()` when it
// answers an int or a float (isinstance): 0, or -1.
template <double Row::*F>
int copy_number(PyObject* self, PyObject* prop, const char* getter) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (is_number(v)) {
        double d;
        rc = to_double(v, &d);
        if (rc == 0) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else {
                r->*F = d;
                wrote(row);
            }
        }
    }
    Py_DECREF(v);
    return rc;
}

// A point SetProperty copies when `prop.<getter>()` is a TGPoint3. `bump`:
// the field is a part-slot key (`_position`). 0, or -1.
template <cb::Vec3 Row::*F>
int copy_point(PyObject* self, PyObject* prop, const char* getter, bool bump) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    const int pt = properties::is_point(v);
    int rc = pt < 0 ? -1 : 0;
    if (pt == 1) {
        double xyz[3];
        rc = properties::point_attrs(v, xyz);
        if (rc == 0) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else {
                r->*F = {xyz[0], xyz[1], xyz[2]};
                wrote(row);
                if (bump) rc = bump_part_gen();
            }
        }
    }
    Py_DECREF(v);
    return rc;
}

// The two arcs: `(lo, hi)` a 2-tuple -> float() of each, then `_arc_set`.
template <double Row::*Lo, double Row::*Hi>
int copy_arc(PyObject* self, PyObject* prop, const char* getter) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (PyTuple_Check(v) && PyTuple_GET_SIZE(v) == 2) {
        double lo, hi;
        rc = to_double(PyTuple_GET_ITEM(v, 0), &lo);
        if (rc == 0) rc = to_double(PyTuple_GET_ITEM(v, 1), &hi);
        if (rc == 0) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else {
                r->*Lo = lo;
                r->*Hi = hi;
                r->_arc_set = 1;
                wrote(row);
            }
        }
    }
    Py_DECREF(v);
    return rc;
}

// A WeaponsDisplay icon member: int(v) or float(v) of an int / float answer.
template <std::int64_t Base::*M>
int copy_icon_i(PyObject* self, PyObject* prop, const char* getter) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (is_number(v)) {
        std::int64_t x;
        rc = to_int64(v, &x);
        if (rc == 0) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else r->members.base.*M = x;
        }
    }
    Py_DECREF(v);
    return rc;
}
template <double Base::*M>
int copy_icon_f(PyObject* self, PyObject* prop, const char* getter) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (is_number(v)) {
        double d;
        rc = to_double(v, &d);
        if (rc == 0) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else r->members.base.*M = d;
        }
    }
    Py_DECREF(v);
    return rc;
}

// A beam colour: `setattr(self, attr, v)` for a 4-tuple. The two the row
// holds refuse one that is not four numbers (the default stays: the deleted
// OwnedVecTuple raised TypeError, which the body passed over); the two
// slots take it as given.
template <cb::Vec4 Row::*F, bool Row::*Set>
int copy_color_row(PyObject* self, PyObject* prop, const char* getter) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (PyTuple_Check(v) && PyTuple_GET_SIZE(v) == 4) {
        double c[4];
        const int ok = four_numbers(v, c);
        if (ok < 0) rc = -1;
        else if (ok == 1) {
            bool row;
            Row* r = wrec(self, "SetProperty", &row);
            if (r == nullptr) rc = -1;
            else {
                r->*F = {c[0], c[1], c[2], c[3]};
                r->*Set = true;
                wrote(row);
            }
        }
    }
    Py_DECREF(v);
    return rc;
}
int copy_color_slot(PyObject* self, PyObject* prop, const char* getter, PyObject* slot) {
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    if (got <= 0) return got;
    int rc = 0;
    if (PyTuple_Check(v) && PyTuple_GET_SIZE(v) == 4) rc = slot_set(self, slot, v);
    Py_DECREF(v);
    return rc;
}

}  // namespace

PyObject* set_property(PyObject* self, PyObject* prop) {
    if (main_only(self, "SetProperty") < 0) return nullptr;
    // self._property = prop (part_key: the part-slot generation bumps).
    if (ref_write<&Row::_property>(self, "SetProperty", n.property_keep, cb::Kind::Property,
                                   prop) < 0 ||
        bump_part_gen() < 0)
        return nullptr;
    if (prop == Py_None) Py_RETURN_NONE;
    if (copy_point<&Row::_position>(self, prop, "GetPosition", true) < 0 ||
        copy_point<&Row::_direction>(self, prop, "GetDirection", false) < 0 ||
        copy_point<&Row::_right>(self, prop, "GetRight", false) < 0 ||
        copy_point<&Row::_up>(self, prop, "GetUp", false) < 0 ||
        copy_arc<&Row::_arc_width_lo, &Row::_arc_width_hi>(self, prop, "GetArcWidthAngles") < 0 ||
        copy_arc<&Row::_arc_height_lo, &Row::_arc_height_hi>(self, prop, "GetArcHeightAngles") <
            0 ||
        copy_number<&Row::_max_damage>(self, prop, "GetMaxDamage") < 0 ||
        copy_number<&Row::_max_damage_distance>(self, prop, "GetMaxDamageDistance") < 0 ||
        copy_number<&Row::_damage_radius_factor>(self, prop, "GetDamageRadiusFactor") < 0 ||
        copy_number<&Row::_length>(self, prop, "GetLength") < 0)
        return nullptr;
    {
        // GetWidth: the strip's lateral size (a member).
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, "GetWidth", &v);
        if (got < 0) return nullptr;
        if (got == 1) {
            int rc = 0;
            if (is_number(v)) {
                double d;
                rc = to_double(v, &d);
                if (rc == 0) {
                    bool row;
                    Row* r = wrec(self, "SetProperty", &row);
                    if (r == nullptr) rc = -1;
                    else r->members.base.width = d;
                }
            }
            Py_DECREF(v);
            if (rc < 0) return nullptr;
        }
    }
    if (copy_number<&Row::_length_texture_tile_per_unit>(self, prop,
                                                         "GetLengthTextureTilePerUnit") < 0 ||
        copy_number<&Row::_phaser_width>(self, prop, "GetPhaserWidth") < 0 ||
        copy_number<&Row::_main_radius>(self, prop, "GetMainRadius") < 0 ||
        copy_number<&Row::_core_scale>(self, prop, "GetCoreScale") < 0 ||
        copy_color_row<&Row::_outer_shell_color, &Row::outer_shell_color_set>(
            self, prop, "GetOuterShellColor") < 0 ||
        copy_color_slot(self, prop, "GetInnerShellColor", n.inner_shell_color) < 0 ||
        copy_color_slot(self, prop, "GetOuterCoreColor", n.outer_core_color) < 0 ||
        copy_color_row<&Row::_inner_core_color, &Row::inner_core_color_set>(
            self, prop, "GetInnerCoreColor") < 0)
        return nullptr;
    {
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, "GetTextureName", &v);
        if (got < 0) return nullptr;
        if (got == 1) {
            const int rc = PyUnicode_Check(v) ? slot_set(self, n.texture_name, v) : 0;
            Py_DECREF(v);
            if (rc < 0) return nullptr;
        }
    }
    {
        // GetNumSides: int(v) of an int / float answer.
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, "GetNumSides", &v);
        if (got < 0) return nullptr;
        if (got == 1) {
            int rc = 0;
            if (is_number(v)) {
                std::int64_t x;
                rc = to_int64(v, &x);
                if (rc == 0) {
                    bool row;
                    Row* r = wrec(self, "SetProperty", &row);
                    if (r == nullptr) rc = -1;
                    else {
                        r->_num_sides = x;
                        wrote(row);
                    }
                }
            }
            Py_DECREF(v);
            if (rc < 0) return nullptr;
        }
    }
    if (copy_number<&Row::_taper_radius>(self, prop, "GetTaperRadius") < 0 ||
        copy_number<&Row::_taper_ratio>(self, prop, "GetTaperRatio") < 0 ||
        copy_number<&Row::_taper_min_length>(self, prop, "GetTaperMinLength") < 0 ||
        copy_number<&Row::_taper_max_length>(self, prop, "GetTaperMaxLength") < 0 ||
        copy_number<&Row::_perimeter_tile>(self, prop, "GetPerimeterTile") < 0 ||
        copy_number<&Row::_texture_speed>(self, prop, "GetTextureSpeed") < 0 ||
        copy_icon_i<&Base::icon_num>(self, prop, "GetIconNum") < 0 ||
        copy_icon_f<&Base::icon_position_x_px>(self, prop, "GetIconPositionX") < 0 ||
        copy_icon_f<&Base::icon_position_y_px>(self, prop, "GetIconPositionY") < 0 ||
        copy_icon_i<&Base::icon_above_ship>(self, prop, "IsIconAboveShip") < 0 ||
        copy_icon_i<&Base::indicator_icon_num>(self, prop, "GetIndicatorIconNum") < 0 ||
        copy_icon_f<&Base::indicator_icon_position_x_px>(self, prop,
                                                         "GetIndicatorIconPositionX") < 0 ||
        copy_icon_f<&Base::indicator_icon_position_y_px>(self, prop,
                                                         "GetIndicatorIconPositionY") < 0)
        return nullptr;
    {
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, "GetPosition2D", &v);
        if (got < 0) return nullptr;
        if (got == 1) {
            int rc = 0;
            if (PyTuple_Check(v) && PyTuple_GET_SIZE(v) == 2 &&
                is_number(PyTuple_GET_ITEM(v, 0)) && is_number(PyTuple_GET_ITEM(v, 1))) {
                double a, b;
                rc = to_double(PyTuple_GET_ITEM(v, 0), &a);
                if (rc == 0) rc = to_double(PyTuple_GET_ITEM(v, 1), &b);
                if (rc == 0) {
                    bool row;
                    Row* r = wrec(self, "SetProperty", &row);
                    if (r == nullptr) rc = -1;
                    else {
                        r->members.base.position_2d[0] = a;
                        r->members.base.position_2d[1] = b;
                    }
                }
            }
            Py_DECREF(v);
            if (rc < 0) return nullptr;
        }
    }
    Py_RETURN_NONE;
}

// ShipSubsystem.IsTypeOf: istype's C body (is_type_of.h; checkpoint A sweep
// A8c-3, H7: a patch of subsystem_is_type_of is not called).
PyObject* is_type_of(PyObject* self, PyObject* cls) {
    return istype::subsystem_is_type_of(self, cls);
}

PyObject* get_obj_type(PyObject* self, PyObject*) {
    return call_mod("engine.appc.subsystem_types", "ct_for_subsystem", {self});
}

PyObject* get_parent_subsystem(PyObject* self, PyObject*) {
    return ref_field<&Row::_parent_subsystem>(self, n.parent_subsystem_keep);
}

PyObject* set_parent_ship(PyObject* self, PyObject* ship) {
    if (ref_write<&Row::_parent_ship>(self, "SetParentShip", n.parent_ship_keep, cb::Kind::Object,
                                      ship) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// _climb_to_ship: `_parent_ship`, else each ancestor's `_parent_ship` FIELD
// (never its GetParentShip, which climbs back here), a cyclic chain bounded
// by the ancestors seen.
PyObject* climb_to_ship(PyObject* self, PyObject*) {
    PyObject* ps = ref_field<&Row::_parent_ship>(self, n.parent_ship_keep);
    if (ps == nullptr || ps != Py_None) return ps;
    Py_DECREF(ps);
    std::vector<PyObject*> seen;  // owned
    auto drop = [&seen]() {
        for (PyObject* o : seen) Py_DECREF(o);
    };
    PyObject* node = get_parent_subsystem(self, nullptr);
    while (node != nullptr && node != Py_None &&
           std::find(seen.begin(), seen.end(), node) == seen.end()) {
        seen.push_back(node);  // owns node
        PyObject* owner = parent_ship_of(node);
        if (owner == nullptr) {
            drop();
            return nullptr;
        }
        if (owner != Py_None) {
            drop();
            return owner;
        }
        Py_DECREF(owner);
        if (is_subsystem(node)) {
            node = get_parent_subsystem(node, nullptr);
        } else {
            PyObject* m = nullptr;
            if (_PyObject_LookupAttr(node, n.GetParentSubsystem, &m) < 0) {
                drop();
                return nullptr;
            }
            if (m == nullptr) {
                node = Py_NewRef(Py_None);
            } else {
                node = PyObject_CallNoArgs(m);
                Py_DECREF(m);
            }
        }
    }
    if (node == nullptr) {
        drop();
        return nullptr;
    }
    // node is a fresh reference: None, or an ancestor already seen.
    Py_DECREF(node);
    drop();
    Py_RETURN_NONE;
}

PyObject* get_parent_ship(PyObject* self, PyObject*) {
    PyObject* ps = ref_field<&Row::_parent_ship>(self, n.parent_ship_keep);
    if (ps == nullptr || ps != Py_None) return ps;
    Py_DECREF(ps);
    return climb_to_ship(self, nullptr);
}

// _owning_ship: up to 16 hops of `_parent_ship`, else `_parent_subsystem`.
PyObject* owning_ship(PyObject* self, PyObject*) {
    PyObject* obj = Py_NewRef(self);
    for (int hops = 0; obj != Py_None && hops < 16; ++hops) {
        PyObject* ship = parent_ship_of(obj);
        if (ship == nullptr) {
            Py_DECREF(obj);
            return nullptr;
        }
        if (ship != Py_None) {
            Py_DECREF(obj);
            return ship;
        }
        Py_DECREF(ship);
        PyObject* up = parent_subsystem_of(obj);
        Py_DECREF(obj);
        if (up == nullptr) return nullptr;
        obj = up;
    }
    Py_DECREF(obj);
    Py_RETURN_NONE;
}

PyObject* get_condition(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyFloat_FromDouble(r->_condition);
}

PyObject* set_condition(PyObject* self, PyObject* value) {
    return chain_set_condition(self, value, Py_None, Py_None);
}

PyObject* set_condition_percentage(PyObject* self, PyObject* fraction) {
    double f, mx;
    if (to_double(fraction, &f) < 0 || max_condition(self, &mx) < 0) return nullptr;
    PyObject* v = PyFloat_FromDouble(f * mx);
    if (v == nullptr) return nullptr;
    PyObject* r = set_condition(self, v);
    Py_DECREF(v);
    return r;
}

PyObject* set_max_condition(PyObject* self, PyObject* value) {
    PyObject* done = call_mod("engine.appc.native_combat", "set_max_condition", {self, value});
    if (done == nullptr) return nullptr;
    const int t = PyObject_IsTrue(done);
    Py_DECREF(done);
    if (t < 0) return nullptr;
    if (t == 0) {
        PyObject* f = PyNumber_Float(value);  // the reference's float(value)
        if (f == nullptr) return nullptr;
        Py_DECREF(f);
    }
    Py_RETURN_NONE;
}

PyObject* get_max_condition(PyObject* self, PyObject*) { return max_condition_obj(self); }

PyObject* get_condition_percentage(PyObject* self, PyObject*) {
    double p;
    if (condition_percentage(self, &p) < 0) return nullptr;
    return PyFloat_FromDouble(p);
}

PyObject* is_disabled(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    if (r->_max_condition <= 0.0) return PyLong_FromLong(0);
    const double threshold = r->_disabled_percentage * r->_max_condition;
    return PyLong_FromLong(r->_condition <= threshold ? 1 : 0);
}

PyObject* get_damage(PyObject* self, PyObject*) {
    double mx;
    if (max_condition(self, &mx) < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double d = mx - r->_condition;
    return PyFloat_FromDouble(d > 0.0 ? d : 0.0);  // max(0.0, d)
}

PyObject* get_repair_points_needed(PyObject* self, PyObject*) {
    double mx;
    if (max_condition(self, &mx) < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double d = mx - r->_condition;
    return PyLong_FromDouble(d > 0.0 ? d : 0.0);  // int(max(0.0, d))
}

PyObject* repair(PyObject* self, PyObject* points) {
    if (points == Py_None) Py_RETURN_NONE;
    double p;
    if (to_double(points, &p) < 0) return nullptr;
    if (p <= 0.0) Py_RETURN_NONE;
    double mx;
    if (max_condition(self, &mx) < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double up = r->_condition + p;
    PyObject* v = PyFloat_FromDouble(up < mx ? up : mx);  // min(mx, up)
    if (v == nullptr) return nullptr;
    PyObject* res = set_condition(self, v);
    Py_DECREF(v);
    return res;
}

namespace {

template <cb::Vec3 Row::*F>
PyObject* point_get(PyObject* self) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const cb::Vec3 p = r->*F;
    return properties::make_point(p[0], p[1], p[2]);
}

// SetX(v): a copy when v is a TGPoint3, else nothing.
template <cb::Vec3 Row::*F>
PyObject* point_set(PyObject* self, PyObject* v, const char* method) {
    if (main_only(self, method) < 0) return nullptr;
    const int pt = properties::is_point(v);
    if (pt < 0) return nullptr;
    if (pt == 1) {
        double xyz[3];
        if (properties::point_attrs(v, xyz) < 0) return nullptr;
        bool row;
        Row* r = wrec(self, method, &row);
        if (r == nullptr) return nullptr;
        r->*F = {xyz[0], xyz[1], xyz[2]};
        wrote(row);
    }
    Py_RETURN_NONE;
}

PyObject* pair(double a, double b) { return Py_BuildValue("(dd)", a, b); }

}  // namespace

PyObject* get_position(PyObject* self, PyObject*) { return point_get<&Row::_position>(self); }
PyObject* get_direction(PyObject* self, PyObject*) { return point_get<&Row::_direction>(self); }
PyObject* get_right(PyObject* self, PyObject*) { return point_get<&Row::_right>(self); }
PyObject* get_up(PyObject* self, PyObject*) { return point_get<&Row::_up>(self); }
PyObject* set_direction(PyObject* self, PyObject* v) {
    return point_set<&Row::_direction>(self, v, "SetDirection");
}
PyObject* set_right(PyObject* self, PyObject* v) {
    return point_set<&Row::_right>(self, v, "SetRight");
}
PyObject* set_up(PyObject* self, PyObject* v) { return point_set<&Row::_up>(self, v, "SetUp"); }

PyObject* get_arc_width_angles(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : pair(r->_arc_width_lo, r->_arc_width_hi);
}
PyObject* get_arc_height_angles(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : pair(r->_arc_height_lo, r->_arc_height_hi);
}
PyObject* get_position_2d(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr
                        : pair(r->members.base.position_2d[0], r->members.base.position_2d[1]);
}

namespace {
template <cb::Vec4 Row::*F, bool Row::*Set>
PyObject* color_get(PyObject* self, const char* attr) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    if (!(r->*Set)) {
        PyErr_SetString(PyExc_AttributeError, attr);  // never written
        return nullptr;
    }
    const cb::Vec4 c = r->*F;
    return Py_BuildValue("(dddd)", c[0], c[1], c[2], c[3]);
}
}  // namespace

PyObject* get_outer_shell_color(PyObject* self, PyObject*) {
    return color_get<&Row::_outer_shell_color, &Row::outer_shell_color_set>(self,
                                                                            "_outer_shell_color");
}
PyObject* get_inner_core_color(PyObject* self, PyObject*) {
    return color_get<&Row::_inner_core_color, &Row::inner_core_color_set>(self,
                                                                          "_inner_core_color");
}
PyObject* get_inner_shell_color(PyObject* self, PyObject*) {
    return slot_read(self, n.inner_shell_color);
}
PyObject* get_outer_core_color(PyObject* self, PyObject*) {
    return slot_read(self, n.outer_core_color);
}
PyObject* get_texture_name(PyObject* self, PyObject*) { return slot_read(self, n.texture_name); }

// GetWorldLocation: the owning ship's (or the climbed one's) mount, else
// the bare mount. The mount is THE MOUNT (weapons_native.h: CanHit's twin
// where it answers, else its C port of the deleted
// subsystems.subsystem_world_position; T20 slice 20-Xb X-1b): no Python
// function answers it.
PyObject* get_world_location(PyObject* self, PyObject*) {
    PyObject* ship = ref_field<&Row::_parent_ship>(self, n.parent_ship_keep);
    if (ship == nullptr) return nullptr;
    if (ship == Py_None) {
        Py_DECREF(ship);
        ship = climb_to_ship(self, nullptr);
        if (ship == nullptr) return nullptr;
    }
    if (ship != Py_None) {
        double v[3];
        const int got = weapons::mount_world(self, ship, true, v);
        Py_DECREF(ship);
        return got < 0 ? nullptr : properties::make_point(v[0], v[1], v[2]);
    }
    Py_DECREF(ship);
    return get_position(self, nullptr);
}

PyObject* none_(PyObject*, PyObject*) { Py_RETURN_NONE; }

PyObject* get_condition_watcher(PyObject* self, PyObject*) {
    return lazy_watcher(self, n.condition_watcher);
}
PyObject* get_combined_percentage_watcher(PyObject* self, PyObject*) {
    return lazy_watcher(self, n.combined_watcher);
}

PyObject* add_child_subsystem(PyObject* self, PyObject* sub) {
    if (main_only(self, "AddChildSubsystem") < 0) return nullptr;
    // sub._parent_subsystem = self
    if (is_subsystem(sub)) {
        if (ref_write<&Row::_parent_subsystem>(sub, "AddChildSubsystem",
                                               n.parent_subsystem_keep, cb::Kind::Subsystem,
                                               self) < 0)
            return nullptr;
    } else if (PyObject_SetAttr(sub, n.parent_subsystem, self) < 0) {
        return nullptr;
    }
    // self._children = list(self._children) + [sub] (a whole write)
    PyObject* old = children_tuple(self);
    if (old == nullptr) return nullptr;
    const Py_ssize_t k = PyTuple_GET_SIZE(old);
    PyObject* now = PyTuple_New(k + 1);
    if (now == nullptr) {
        Py_DECREF(old);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < k; ++i) PyTuple_SET_ITEM(now, i, Py_NewRef(PyTuple_GET_ITEM(old, i)));
    PyTuple_SET_ITEM(now, k, Py_NewRef(sub));
    Py_DECREF(old);
    const int rc = children_write(self, "AddChildSubsystem", now);
    Py_DECREF(now);
    if (rc < 0) return nullptr;
    // A system not yet attached has no ship; attaching it pushes the order.
    PyObject* ship = climb_to_ship(self, nullptr);
    if (ship == nullptr) return nullptr;
    if (ship != Py_None) {
        // The mount order: the part state's C body (part_slots.h; T20 slice
        // 20-I3a).
        const int rc = part_slots::push_mount_order_c(ship);
        Py_DECREF(ship);
        if (rc < 0) return nullptr;
        Py_RETURN_NONE;
    }
    Py_DECREF(ship);
    Py_RETURN_NONE;
}

PyObject* get_num_child_subsystems(PyObject* self, PyObject*) {
    PyObject* t = children_tuple(self);
    if (t == nullptr) return nullptr;
    const Py_ssize_t k = PyTuple_GET_SIZE(t);
    Py_DECREF(t);
    return PyLong_FromSsize_t(k);
}

// GetChildSubsystem(arg=None): the child at index `arg` (an int), the first
// child named `arg` (a str), else None.
PyObject* get_child_subsystem(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames) {
    PyObject* arg = Py_None;
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    if (nargs + nkw > 1) {
        PyErr_Format(PyExc_TypeError,
                     "GetChildSubsystem() takes from 1 to 2 positional arguments but %zd were "
                     "given",
                     nargs + nkw + 1);
        return nullptr;
    }
    if (nargs == 1) {
        arg = args[0];
    } else if (nkw == 1) {
        if (PyUnicode_CompareWithASCIIString(PyTuple_GET_ITEM(kwnames, 0), "arg") != 0) {
            PyErr_Format(PyExc_TypeError,
                         "GetChildSubsystem() got an unexpected keyword argument '%U'",
                         PyTuple_GET_ITEM(kwnames, 0));
            return nullptr;
        }
        arg = args[0];
    }
    if (arg == Py_None) Py_RETURN_NONE;
    if (PyLong_Check(arg)) {
        PyObject* t = children_tuple(self);
        if (t == nullptr) return nullptr;
        int overflow = 0;
        const long long i = PyLong_AsLongLongAndOverflow(arg, &overflow);
        if (i == -1 && PyErr_Occurred()) {
            Py_DECREF(t);
            return nullptr;
        }
        PyObject* out = Py_None;
        if (overflow == 0 && i >= 0 && i < PyTuple_GET_SIZE(t))
            out = PyTuple_GET_ITEM(t, static_cast<Py_ssize_t>(i));
        Py_INCREF(out);
        Py_DECREF(t);
        return out;
    }
    if (PyUnicode_Check(arg)) {
        PyObject* t = children_tuple(self);
        if (t == nullptr) return nullptr;
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(t); ++i) {
            PyObject* c = PyTuple_GET_ITEM(t, i);
            PyObject* nm = c_call0(c, n.GetName);
            if (nm == nullptr) {
                Py_DECREF(t);
                return nullptr;
            }
            const int eq = PyObject_RichCompareBool(nm, arg, Py_EQ);
            Py_DECREF(nm);
            if (eq < 0) {
                Py_DECREF(t);
                return nullptr;
            }
            if (eq) {
                Py_INCREF(c);
                Py_DECREF(t);
                return c;
            }
        }
        Py_DECREF(t);
    }
    Py_RETURN_NONE;
}

PyObject* get_critical(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : py_one_if(r->_critical);
}

PyObject* set_critical(PyObject* self, PyObject* v) {
    // self._critical = int(v), held as an owned bool.
    if (main_only(self, "SetCritical") < 0) return nullptr;
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, "SetCritical", &row);
    if (r == nullptr) return nullptr;
    r->_critical = x != 0 ? 1 : 0;
    wrote(row);
    Py_RETURN_NONE;
}

PyObject* is_targetable(PyObject* self, PyObject*) {
    const Base* m = base_r(self);
    return m == nullptr ? nullptr : py_one_if(m->targetable);
}

PyObject* set_repair_complexity(PyObject* self, PyObject* v) {
    if (main_only(self, "SetRepairComplexity") < 0) return nullptr;
    double d;
    if (to_double(v, &d) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, "SetRepairComplexity", &row);
    if (r == nullptr) return nullptr;
    r->_repair_complexity = d > 0.0 ? d : 1.0;
    wrote(row);
    Py_RETURN_NONE;
}

PyObject* is_damaged(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    if (r->members.base.damaged) return PyLong_FromLong(1);
    if (r->_max_condition > 0.0 && 0.0 < r->_condition && r->_condition < r->_max_condition)
        return PyLong_FromLong(1);
    return PyLong_FromLong(0);
}

PyObject* is_destroyed(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    if (r->_destroyed) return PyLong_FromLong(1);
    if (r->_max_condition > 0.0 && r->_condition <= 0.0) return PyLong_FromLong(1);
    return PyLong_FromLong(0);
}

PyObject* is_hittable_from_location(PyObject*, PyObject*) { return PyFloat_FromDouble(1.0); }

PyObject* has_arc(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : py_bool(r->_arc_set);
}

// ── WeaponSystem: the aggregate predicates (the children's own, each asked
// through its class's C method) ─────────────────────────────────────────────

PyObject* ws_is_damaged(PyObject* self, PyObject*) {
    PyObject* kids = children_tuple(self);
    if (kids == nullptr) return nullptr;
    if (PyTuple_GET_SIZE(kids) == 0) {
        Py_DECREF(kids);
        return is_damaged(self, nullptr);  // a leaf: the condition rule
    }
    const Row* r = rrec(self);
    if (r == nullptr) {
        Py_DECREF(kids);
        return nullptr;
    }
    if (r->members.base.damaged) {
        Py_DECREF(kids);
        return PyLong_FromLong(1);
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(kids); ++i) {
        PyObject* c = PyTuple_GET_ITEM(kids, i);
        int t = c_truth0(c, n.IsDamaged);
        if (t == 0) t = c_truth0(c, n.IsDestroyed);
        if (t != 0) {
            Py_DECREF(kids);
            return t < 0 ? nullptr : PyLong_FromLong(1);
        }
    }
    Py_DECREF(kids);
    return PyLong_FromLong(0);
}

PyObject* ws_is_disabled(PyObject* self, PyObject*) {
    PyObject* kids = children_tuple(self);
    if (kids == nullptr) return nullptr;
    if (PyTuple_GET_SIZE(kids) == 0) {
        Py_DECREF(kids);
        return is_disabled(self, nullptr);
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(kids); ++i) {
        const int t = c_truth0(PyTuple_GET_ITEM(kids, i), n.IsDisabled);
        if (t <= 0) {
            Py_DECREF(kids);
            return t < 0 ? nullptr : PyLong_FromLong(0);
        }
    }
    Py_DECREF(kids);
    return PyLong_FromLong(1);
}

PyObject* ws_is_destroyed(PyObject* self, PyObject*) {
    PyObject* kids = children_tuple(self);
    if (kids == nullptr) return nullptr;
    if (PyTuple_GET_SIZE(kids) == 0) {
        Py_DECREF(kids);
        return is_destroyed(self, nullptr);
    }
    const Row* r = rrec(self);
    if (r == nullptr) {
        Py_DECREF(kids);
        return nullptr;
    }
    if (r->_destroyed) {
        Py_DECREF(kids);
        return PyLong_FromLong(1);
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(kids); ++i) {
        const int t = c_truth0(PyTuple_GET_ITEM(kids, i), n.IsDestroyed);
        if (t <= 0) {
            Py_DECREF(kids);
            return t < 0 ? nullptr : PyLong_FromLong(0);
        }
    }
    Py_DECREF(kids);
    return PyLong_FromLong(1);
}

// ── PoweredSubsystem ────────────────────────────────────────────────────────

PyObject* turn_on(PyObject* self, PyObject*) {
    return store_b<&Powered::_is_on, 1, "TurnOn">(self, nullptr);
}
PyObject* turn_off(PyObject* self, PyObject*) {
    return store_b<&Powered::_is_on, 0, "TurnOff">(self, nullptr);
}
PyObject* turn(PyObject* self, PyObject* on) {
    const int t = PyObject_IsTrue(on);
    if (t < 0) return nullptr;
    return t ? turn_on(self, nullptr) : turn_off(self, nullptr);
}

PyObject* set_power_percentage_wanted(PyObject* self, PyObject* pct) {
    if (main_only(self, "SetPowerPercentageWanted") < 0) return nullptr;
    double p;
    if (to_double(pct, &p) < 0) return nullptr;
    if (p < 0.0) p = 0.0;
    if (p > 1.25) p = 1.25;
    {
        bool row;
        Row* r = wrec(self, "SetPowerPercentageWanted", &row);
        if (r == nullptr) return nullptr;
        Powered& pw = r->powered_mut();
        const double old = pw._power_percentage_wanted;
        pw._power_percentage_wanted = p;
        // BC FUN_00562430: rescale current demand in place.
        if (old != 0.0) pw._power_wanted = pw._power_wanted * p / old;
        wrote(row);
    }
    if (fire(self, "ET_SUBSYSTEM_POWER_CHANGED") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_power_source(PyObject* self, PyObject* src) {
    if (main_only(self, "SetPowerSource") < 0) return nullptr;
    if (slot_set(self, n.power_source, src) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── ImpulseEngineSubsystem: the live limits ────────────────────────────────

namespace {
// `self.<authored> * impulse_output_fraction(self)`: the output of
// impulse.cc's walk (cb::impulse_fractions, which the motion API and kernel
// M read), called directly (Ruling CPA-4; checkpoint A sweep A8b). An engine
// the mirror cannot answer for -- no row of its own (parked), a gone row, a
// pod it cannot name (foreign, None, parked), a parent that is no ShipClass
// row -- raises RuntimeError "<method>: ...", the type and shape the motion
// API's reader of the same walk raises (ship_motion_native.cc ies_row /
// raise_cpp; Ruling CPA-8 OD7 as corrected by CPA-22: the reach probe found
// no test, vector or fixture there). Any other C++ exception is left to
// the entry's guard (cxx_errors.h), as the binding's boundary translates it.
template <auto F>
PyObject* ie_live(PyObject* self, const char* what) {
    const std::int64_t h = native_base::handle_of(self, cb::Kind::Subsystem);
    if (h < 0) {
        PyErr_Format(PyExc_RuntimeError, "%s: the impulse engine has no native record", what);
        return nullptr;
    }
    double fr;
    try {
        fr = cb::impulse_fractions(cb::mirror(), h).output;
    } catch (const std::invalid_argument&) {
        // The walk's refusal (impulse_fractions' fall_back, whose own text
        // names the sensor kernel it shares, not this operation): the
        // motion API's words (ship_motion_native.cc output_fraction; T20
        // slice 20-Xb, 20-M2 review X m2).
        PyErr_Format(PyExc_RuntimeError,
                     "%s: the impulse engine's live limits are read through its ship's "
                     "native row, and the ship has none",
                     what);
        return nullptr;
    } catch (const std::exception& e) {
        PyErr_Format(PyExc_RuntimeError, "%s: %s", what, e.what());
        return nullptr;
    }
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyFloat_FromDouble(part_get<class_of<F>>(*r).*F * fr);
}
}  // namespace

PyObject* ie_get_max_speed(PyObject* self, PyObject*) {
    return ie_live<&Impulse::_max_speed>(self, "GetMaxSpeed");
}
PyObject* ie_get_max_accel(PyObject* self, PyObject*) {
    return ie_live<&Impulse::_max_accel>(self, "GetMaxAccel");
}
PyObject* ie_get_max_angular_velocity(PyObject* self, PyObject*) {
    return ie_live<&Impulse::_max_angular_velocity>(self, "GetMaxAngularVelocity");
}
PyObject* ie_get_max_angular_accel(PyObject* self, PyObject*) {
    return ie_live<&Impulse::_max_angular_accel>(self, "GetMaxAngularAccel");
}

// ── ShieldSubsystem ─────────────────────────────────────────────────────────

namespace {

// `self._shield_watchers[i]` (the generator's Python-object slot), NEW.
PyObject* shield_watcher(PyObject* self, PyObject* index) {
    PyObject* ws = slot_read(self, n.shield_watchers);
    if (ws == nullptr) return nullptr;
    PyObject* w = PyObject_GetItem(ws, index);
    Py_DECREF(ws);
    return w;
}

// `self._<faces>[int(face)]`.
template <std::vector<double> Shields::*F>
PyObject* face_get(PyObject* self, PyObject* face) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const std::size_t k = (r->shields().*F).size();
    std::size_t i;
    if (face_of(face, k, "tuple index", &i) < 0) return nullptr;
    r = rrec(self);  // int(face) may have run Python
    if (r == nullptr) return nullptr;
    return PyFloat_FromDouble((r->shields().*F)[i]);
}

// `set_at(self, int(face), float(value))` into a face list, the one
// element, IndexError past the end (a negative face from the end).
template <std::vector<double> Shields::*F>
int face_store(PyObject* self, const char* method, std::size_t i, double v) {
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return -1;
    Shields* sh = part_mut<Shields>(*r, method);
    if (sh == nullptr) return -1;
    (sh->*F)[i] = v;
    if constexpr (F == &Shields::_max_shields) {
        double sum = 0.0;
        for (const double x : sh->_max_shields) sum += x;
        sh->has_shields = sum > 0.0 ? 1 : 0;
    }
    wrote(row);
    return 0;
}

int two_args(const char* name, Py_ssize_t nargs, PyObject* kwnames) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0) {
        PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", name,
                     PyTuple_GET_ITEM(kwnames, 0));
        return -1;
    }
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError, "%s() takes 3 positional arguments but %zd were given",
                     name, nargs + 1);
        return -1;
    }
    return 0;
}

double sum_of(const std::vector<double>& v) {
    double s = 0.0;  // sum() of floats: a left fold from 0
    for (const double x : v) s += x;
    return s;
}

int is_on(PyObject* self, bool* on) {
    const Row* r = rrec(self);
    if (r == nullptr) return -1;
    *on = r->powered()._is_on != 0;
    return 0;
}

// GetShieldPercentage: total current / total max (1.0 unshielded, 0.0 off).
int shield_percentage(PyObject* self, double* out) {
    const Row* r = rrec(self);
    if (r == nullptr) return -1;
    const double total_max = sum_of(r->shields()._max_shields);
    if (total_max <= 0.0) {
        *out = 1.0;
        return 0;
    }
    if (r->powered()._is_on == 0) {
        *out = 0.0;
        return 0;
    }
    *out = sum_of(r->shields()._current_shields) / total_max;
    return 0;
}

// GetSingleShieldPercentage(face) for an int face `f` (already int()).
int single_percentage(PyObject* self, PyObject* f, double* out) {
    int overflow = 0;
    const long long fv = PyLong_AsLongLongAndOverflow(f, &overflow);
    if (fv == -1 && PyErr_Occurred()) return -1;
    if (overflow == 0 && fv == 6) {  // NUM_SHIELDS: the whole generator
        bool on;
        if (is_on(self, &on) < 0) return -1;
        if (!on) {
            *out = 0.0;
            return 0;
        }
        return shield_percentage(self, out);
    }
    const Row* r = rrec(self);
    if (r == nullptr) return -1;
    std::size_t i;
    if (face_of(f, r->shields()._max_shields.size(), "tuple index", &i) < 0) return -1;
    const double mx = r->shields()._max_shields[i];
    if (mx == 0.0 || r->powered()._is_on == 0) {
        *out = 0.0;
        return 0;
    }
    *out = r->shields()._current_shields[i] / mx;
    return 0;
}

}  // namespace

PyObject* sh_get_shield_watcher(PyObject* self, PyObject* face) {
    PyObject* f = PyNumber_Long(face);
    if (f == nullptr) return nullptr;
    PyObject* w = shield_watcher(self, f);
    Py_DECREF(f);
    return w;
}

PyObject* sh_get_combined_percentage_watcher(PyObject* self, PyObject*) {
    PyObject* six = PyLong_FromLong(6);
    if (six == nullptr) return nullptr;
    PyObject* w = shield_watcher(self, six);
    Py_DECREF(six);
    return w;
}

PyObject* sh_has_shields(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    return PyLong_FromLong(sum_of(r->shields()._max_shields) > 0.0 ? 1 : 0);
}

PyObject* sh_get_max_shields(PyObject* self, PyObject* face) {
    return face_get<&Shields::_max_shields>(self, face);
}

PyObject* sh_set_max_shields(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kwnames) {
    if (two_args("SetMaxShields", nargs, kwnames) < 0) return nullptr;
    if (main_only(self, "SetMaxShields") < 0) return nullptr;
    // f = int(face); v = float(value)
    PyObject* f = PyNumber_Long(args[0]);
    if (f == nullptr) return nullptr;
    double v;
    if (to_double(args[1], &v) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    const Row* r = rrec(self);
    if (r == nullptr) {
        Py_DECREF(f);
        return nullptr;
    }
    std::size_t i;
    // if self._current_shields[f] == 0.0: the current face seeded first.
    if (face_of(f, r->shields()._current_shields.size(), "tuple index", &i) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    Py_DECREF(f);
    r = rrec(self);
    if (r == nullptr) return nullptr;
    if (r->shields()._current_shields[i] == 0.0 &&
        face_store<&Shields::_current_shields>(self, "SetMaxShields", i, v) < 0)
        return nullptr;
    r = rrec(self);
    if (r == nullptr) return nullptr;
    if (i >= r->shields()._max_shields.size()) {
        PyErr_SetString(PyExc_IndexError, "list assignment index out of range");
        return nullptr;
    }
    if (face_store<&Shields::_max_shields>(self, "SetMaxShields", i, v) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* sh_get_current_shields(PyObject* self, PyObject* face) {
    return face_get<&Shields::_current_shields>(self, face);
}

PyObject* sh_set_current_shields(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (two_args("SetCurrentShields", nargs, kwnames) < 0) return nullptr;
    if (main_only(self, "SetCurrentShields") < 0) return nullptr;
    PyObject* f = PyNumber_Long(args[0]);
    if (f == nullptr) return nullptr;
    double v;
    if (to_double(args[1], &v) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    const Row* r = rrec(self);
    std::size_t i;
    if (r == nullptr || face_of(f, r->shields()._current_shields.size(), "list assignment index", &i) < 0 ||
        face_store<&Shields::_current_shields>(self, "SetCurrentShields", i, v) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    // self._shield_watchers[f]._update(self.GetSingleShieldPercentage(f))
    PyObject* w = shield_watcher(self, f);
    double pct = 0.0;
    int rc = w == nullptr ? -1 : single_percentage(self, f, &pct);
    if (rc == 0) rc = watcher::native_update(w, pct, "SetCurrentShields");
    Py_XDECREF(w);
    Py_DECREF(f);
    if (rc < 0) return nullptr;
    // self._shield_watchers[NUM_SHIELDS]._update(self.GetShieldPercentage())
    PyObject* six = PyLong_FromLong(6);
    PyObject* all = six ? shield_watcher(self, six) : nullptr;
    Py_XDECREF(six);
    if (all == nullptr) return nullptr;
    rc = shield_percentage(self, &pct);
    if (rc == 0) rc = watcher::native_update(all, pct, "SetCurrentShields");
    Py_DECREF(all);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* sh_get_num_shields(PyObject*, PyObject*) { return PyLong_FromLong(6); }

PyObject* sh_get_single_shield_percentage(PyObject* self, PyObject* face) {
    PyObject* f = PyNumber_Long(face);
    if (f == nullptr) return nullptr;
    double pct;
    const int rc = single_percentage(self, f, &pct);
    Py_DECREF(f);
    if (rc < 0) return nullptr;
    return PyFloat_FromDouble(pct);
}

PyObject* sh_get_shield_percentage(PyObject* self, PyObject*) {
    double pct;
    if (shield_percentage(self, &pct) < 0) return nullptr;
    return PyFloat_FromDouble(pct);
}

PyObject* sh_get_charge_per_second(PyObject* self, PyObject* face) {
    return face_get<&Shields::_charge_per_second>(self, face);
}

PyObject* sh_set_charge_per_second(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kwnames) {
    if (two_args("SetShieldChargePerSecond", nargs, kwnames) < 0) return nullptr;
    if (main_only(self, "SetShieldChargePerSecond") < 0) return nullptr;
    PyObject* f = PyNumber_Long(args[0]);
    if (f == nullptr) return nullptr;
    double v;
    if (to_double(args[1], &v) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    const Row* r = rrec(self);
    std::size_t i;
    const int rc = r == nullptr ? -1
                                : face_of(f, r->shields()._charge_per_second.size(),
                                          "list assignment index", &i);
    Py_DECREF(f);
    if (rc < 0 ||
        face_store<&Shields::_charge_per_second>(self, "SetShieldChargePerSecond", i, v) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

// ── PowerSubsystem ──────────────────────────────────────────────────────────

namespace {

// _prop_f(getter): `float(getattr(prop, getter)() or 0.0)`, 0.0 with no
// property. 0, or -1.
int prop_f(PyObject* self, const char* getter, double* out) {
    PyObject* prop = get_property(self, nullptr);
    if (prop == nullptr) return -1;
    if (prop == Py_None) {
        Py_DECREF(prop);
        *out = 0.0;
        return 0;
    }
    PyObject* v = nullptr;
    const int got = prop_call_str(prop, getter, &v);
    Py_DECREF(prop);
    if (got < 0) return -1;
    if (got == 0) {
        PyErr_Format(PyExc_AttributeError, "%s", getter);
        return -1;
    }
    const int t = PyObject_IsTrue(v);
    if (t < 0) {
        Py_DECREF(v);
        return -1;
    }
    int rc = 0;
    if (t == 0) *out = 0.0;
    else rc = to_double(v, out);
    Py_DECREF(v);
    return rc;
}

int rated_main(PyObject* self, double* out) {
    double cap, pct;
    if (prop_f(self, "GetMainConduitCapacity", &cap) < 0 ||
        condition_percentage(self, &pct) < 0)
        return -1;
    *out = cap * pct;
    return 0;
}

}  // namespace

PyObject* pw_set_property(PyObject* self, PyObject* prop) {
    PyObject* r = set_property(self, prop);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    if (prop == Py_None) Py_RETURN_NONE;
    // Batteries full on bind (BC FUN_005636D0):
    // float(prop.GetMainBatteryLimit() or 0.0), then the backup's.
    const char* getters[2] = {"GetMainBatteryLimit", "GetBackupBatteryLimit"};
    for (int k = 0; k < 2; ++k) {
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, getters[k], &v);
        if (got < 0) return nullptr;
        if (got == 0) {
            PyErr_Format(PyExc_AttributeError, "%s", getters[k]);
            return nullptr;
        }
        const int t = PyObject_IsTrue(v);
        double d = 0.0;
        const int rc = t < 0 ? -1 : (t == 0 ? 0 : to_double(v, &d));
        Py_DECREF(v);
        if (rc < 0) return nullptr;
        bool row;
        Row* rr = wrec(self, "SetProperty", &row);
        if (rr == nullptr) return nullptr;
        Plant* pl = part_mut<Plant>(*rr, "SetProperty");
        if (pl == nullptr) return nullptr;
        (k == 0 ? pl->_main_battery_power : pl->_backup_battery_power) = d;
        wrote(row);
    }
    Py_RETURN_NONE;
}

PyObject* pw_get_main_battery_limit(PyObject* self, PyObject*) {
    double v;
    return prop_f(self, "GetMainBatteryLimit", &v) < 0 ? nullptr : PyFloat_FromDouble(v);
}
PyObject* pw_get_backup_battery_limit(PyObject* self, PyObject*) {
    double v;
    return prop_f(self, "GetBackupBatteryLimit", &v) < 0 ? nullptr : PyFloat_FromDouble(v);
}
PyObject* pw_get_power_output(PyObject* self, PyObject*) {
    double out, pct;
    if (prop_f(self, "GetPowerOutput", &out) < 0 || condition_percentage(self, &pct) < 0)
        return nullptr;
    return PyFloat_FromDouble(out * pct);
}
PyObject* pw_get_max_main_conduit_capacity(PyObject* self, PyObject*) {
    double v;
    return prop_f(self, "GetMainConduitCapacity", &v) < 0 ? nullptr : PyFloat_FromDouble(v);
}
PyObject* pw_get_main_conduit_capacity(PyObject* self, PyObject*) {
    double rated;
    if (rated_main(self, &rated) < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double main = r->plant()._main_battery_power;
    return PyFloat_FromDouble(rated < main ? rated : main);  // min(main, rated)
}
PyObject* pw_get_backup_conduit_capacity(PyObject* self, PyObject*) {
    double rated;
    if (prop_f(self, "GetBackupConduitCapacity", &rated) < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double backup = r->plant()._backup_battery_power;
    return PyFloat_FromDouble(rated < backup ? rated : backup);
}
PyObject* pw_get_main_battery_watcher(PyObject* self, PyObject*) {
    return slot_read(self, n.main_battery_watcher);
}
PyObject* pw_get_backup_battery_watcher(PyObject* self, PyObject*) {
    return slot_read(self, n.backup_battery_watcher);
}

PyObject* pw_add_power(PyObject* self, PyObject* amount) {
    if (main_only(self, "AddPower") < 0) return nullptr;
    double a;
    if (to_double(amount, &a) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, "AddPower", &row);
    if (r == nullptr) return nullptr;
    Plant* pl = part_mut<Plant>(*r, "AddPower");
    if (pl == nullptr) return nullptr;
    pl->_available_power += a;
    wrote(row);
    Py_RETURN_NONE;
}

PyObject* pw_deduct_power(PyObject* self, PyObject* amount) {
    if (main_only(self, "DeductPower") < 0) return nullptr;
    double a;
    if (to_double(amount, &a) < 0) return nullptr;
    const Row* rr = rrec(self);
    if (rr == nullptr) return nullptr;
    if (a > rr->plant()._available_power) return PyLong_FromLong(0);
    bool row;
    Row* r = wrec(self, "DeductPower", &row);
    if (r == nullptr) return nullptr;
    Plant* pl = part_mut<Plant>(*r, "DeductPower");
    if (pl == nullptr) return nullptr;
    pl->_available_power -= a;
    wrote(row);
    return PyLong_FromLong(1);
}

namespace {
template <double Plant::*F>
PyObject* steal(PyObject* self, PyObject* amount, const char* method) {
    if (main_only(self, method) < 0) return nullptr;
    double a;
    if (to_double(amount, &a) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return nullptr;
    Plant* pl = part_mut<Plant>(*r, method);
    if (pl == nullptr) return nullptr;
    const double have = pl->*F;
    const double take = have < a ? have : a;  // min(float(amount), have)
    pl->*F -= take;
    wrote(row);
    return PyFloat_FromDouble(take);
}
}  // namespace

PyObject* pw_steal_power(PyObject* self, PyObject* amount) {
    return steal<&Plant::_main_battery_power>(self, amount, "StealPower");
}
PyObject* pw_steal_power_from_reserve(PyObject* self, PyObject* amount) {
    return steal<&Plant::_backup_battery_power>(self, amount, "StealPowerFromReserve");
}

// ── RepairSubsystem ─────────────────────────────────────────────────────────

namespace {
// `prop = self._property; v = prop.<getter>() if prop else None`, then
// float(v) / int(v), 0.0 / 0 for None.
PyObject* repair_prop(PyObject* self, const char* getter, bool as_int) {
    PyObject* prop = get_property(self, nullptr);
    if (prop == nullptr) return nullptr;
    if (prop != Py_None) {
        PyObject* v = nullptr;
        const int got = prop_call_str(prop, getter, &v);
        Py_DECREF(prop);
        if (got < 0) return nullptr;
        if (got == 0) {
            PyErr_Format(PyExc_AttributeError, "%s", getter);
            return nullptr;
        }
        if (v != Py_None) {
            PyObject* out = as_int ? PyNumber_Long(v) : PyNumber_Float(v);
            Py_DECREF(v);
            return out;
        }
        Py_DECREF(v);
    } else {
        Py_DECREF(prop);
    }
    return as_int ? PyLong_FromLong(0) : PyFloat_FromDouble(0.0);
}
}  // namespace

PyObject* rp_get_max_repair_points(PyObject* self, PyObject*) {
    return repair_prop(self, "GetMaxRepairPoints", false);
}
PyObject* rp_get_num_repair_teams(PyObject* self, PyObject*) {
    return repair_prop(self, "GetNumRepairTeams", true);
}

// ── THE REPAIR QUEUE (C runtime phase 2 Task 10) ────────────────────────────
// The deleted RepairSubsystem queue methods and _RepairQueueField, body for
// body. The queue is the bay's record (SubsystemRepair::_queue, handles in
// order; -2 for a member with no Subsystem row), its members kept in order
// in the shadow's `_queue_keep` (liveness and the -2 read, as `_children`).
// Every whole write keeps each member's `_in_repair_queue` true exactly
// while it is a member (ruling I3): the members that left unmarked, then
// the ones that arrived marked; a member that is no subsystem is carried
// unmarked. THE MAIN-THREAD RULE: every method that may write checks the
// thread FIRST, nothing written off it.

namespace {

// The queue's members in order (a NEW tuple): a handle's shadow (a
// collected one left out), a -2 entry its kept member.
PyObject* queue_tuple(PyObject* self) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t> ids = r->repair()._queue;
    PyObject* keep = slot_get(self, n.queue_keep);
    if (keep == nullptr && PyErr_Occurred()) return nullptr;
    PyObject* out = PyList_New(0);
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < ids.size(); ++i) {
        PyObject* o = nullptr;
        if (ids[i] >= 0) {
            o = rowobj::borrowed(ids[i]);
        } else if (keep != nullptr && PyTuple_Check(keep) &&
                   static_cast<Py_ssize_t>(i) < PyTuple_GET_SIZE(keep)) {
            o = PyTuple_GET_ITEM(keep, static_cast<Py_ssize_t>(i));
        }
        if (o == nullptr) continue;
        if (PyList_Append(out, o) < 0) {
            Py_DECREF(out);
            return nullptr;
        }
    }
    PyObject* t = PyList_AsTuple(out);
    Py_DECREF(out);
    return t;
}

bool in_tuple(PyObject* t, PyObject* o) {
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(t); ++i)
        if (PyTuple_GET_ITEM(t, i) == o) return true;
    return false;
}

// `sub._in_repair_queue = queued` for a ShipSubsystem member. 0, or -1.
int mark_queued(PyObject* sub, bool queued, const char* method) {
    if (is_subsystem(sub) != 1) return 0;
    bool row;
    Row* r = wrec(sub, method, &row);
    if (r == nullptr) return -1;
    r->_in_repair_queue = queued ? 1 : 0;
    wrote(row);
    return 0;
}

}  // namespace

// `self._queue = members` (the deleted _RepairQueueField.__set__): the
// record, the keep, then the marks. 0, or -1.
int queue_write(PyObject* self, const char* method, PyObject* members) {
    if (main_only(self, method) < 0) return -1;  // first: nothing written
    PyObject* old = queue_tuple(self);
    if (old == nullptr) return -1;
    std::vector<std::int64_t> ids;
    ids.reserve(static_cast<std::size_t>(PyTuple_GET_SIZE(members)));
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(members); ++i) {
        const std::int64_t h =
            native_base::handle_of(PyTuple_GET_ITEM(members, i), cb::Kind::Subsystem);
        ids.push_back(h >= 0 ? h : cb::kRefUnrepresentable);
    }
    {
        bool row;
        Row* r = wrec(self, method, &row);
        Repair* q = r == nullptr ? nullptr : part_mut<Repair>(*r, method);
        if (q == nullptr) {
            Py_DECREF(old);
            return -1;
        }
        q->_queue = std::move(ids);
        wrote(row);
    }
    if (slot_set(self, n.queue_keep, PyTuple_GET_SIZE(members) ? members : nullptr) < 0) {
        Py_DECREF(old);
        return -1;
    }
    int rc = 0;
    for (Py_ssize_t i = 0; rc == 0 && i < PyTuple_GET_SIZE(old); ++i) {
        PyObject* s = PyTuple_GET_ITEM(old, i);
        if (!in_tuple(members, s)) rc = mark_queued(s, false, method);
    }
    for (Py_ssize_t i = 0; rc == 0 && i < PyTuple_GET_SIZE(members); ++i) {
        PyObject* s = PyTuple_GET_ITEM(members, i);
        if (!in_tuple(old, s)) rc = mark_queued(s, true, method);
    }
    Py_DECREF(old);
    return rc;
}

namespace {

// obj.<name>() as native code calls it (prop_call's rule), NEW; an
// AttributeError for no such attribute.
PyObject* ncall0(PyObject* obj, const char* name) {
    PyObject* nm = PyUnicode_InternFromString(name);
    if (nm == nullptr) return nullptr;
    PyObject* r = c_call0(obj, nm);
    Py_DECREF(nm);
    return r;
}

// `x <op> 0.0`: 1 / 0 / -1.
int cmp_zero(PyObject* x, int op) {
    PyObject* zero = PyFloat_FromDouble(0.0);
    if (zero == nullptr) return -1;
    const int r = PyObject_RichCompareBool(x, zero, op);
    Py_DECREF(zero);
    return r;
}

// The deleted _worked(): the first GetNumRepairTeams() queued items that
// are not destroyed (`s.GetCondition() > 0.0`, every member asked first,
// then the slice). A NEW list.
PyObject* worked(PyObject* self) {
    PyObject* q = queue_tuple(self);
    if (q == nullptr) return nullptr;
    PyObject* live = PyList_New(0);
    if (live == nullptr) {
        Py_DECREF(q);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(q); ++i) {
        PyObject* s = PyTuple_GET_ITEM(q, i);
        PyObject* c = ncall0(s, "GetCondition");
        const int up = c == nullptr ? -1 : cmp_zero(c, Py_GT);
        Py_XDECREF(c);
        if (up < 0 || (up == 1 && PyList_Append(live, s) < 0)) {
            Py_DECREF(q);
            Py_DECREF(live);
            return nullptr;
        }
    }
    Py_DECREF(q);
    PyObject* teams = rp_get_num_repair_teams(self, nullptr);
    if (teams == nullptr) {
        Py_DECREF(live);
        return nullptr;
    }
    // live[:teams] (Python's slice: a negative end counts from the end).
    PyObject* zero = PyLong_FromLong(0);
    PyObject* sl = zero ? PySlice_New(zero, teams, nullptr) : nullptr;
    Py_XDECREF(zero);
    Py_DECREF(teams);
    PyObject* out = sl ? PyObject_GetItem(live, sl) : nullptr;
    Py_XDECREF(sl);
    Py_DECREF(live);
    return out;
}

// IsBeingRepaired's truth: 1 / 0 / -1.
int being_repaired(PyObject* self, PyObject* sub) {
    PyObject* w = worked(self);
    if (w == nullptr) return -1;
    bool in = false;
    for (Py_ssize_t i = 0; !in && i < PyList_GET_SIZE(w); ++i) in = PyList_GET_ITEM(w, i) == sub;
    Py_DECREF(w);
    return in ? 1 : 0;
}

}  // namespace

// `hasattr(obj, name)`: 1 / 0, -1 for an error other than AttributeError
// (hasattr's rule; PyObject_HasAttrString swallows every error).
static int has_attr_str(PyObject* obj, const char* name) {
    PyObject* v = PyObject_GetAttrString(obj, name);
    if (v != nullptr) {
        Py_DECREF(v);
        return 1;
    }
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
    PyErr_Clear();
    return 0;
}

PyObject* rp_add_to_repair_list(PyObject* self, PyObject* sub) {
    if (main_only(self, "AddToRepairList") < 0) return nullptr;
    if (sub == Py_None || sub == Py_True || sub == Py_False) return PyLong_FromLong(0);
    const int has = has_attr_str(sub, "GetCondition");
    if (has < 0) return nullptr;
    if (!has) return PyLong_FromLong(0);
    PyObject* q = queue_tuple(self);
    if (q == nullptr) return nullptr;
    if (in_tuple(q, sub)) {
        Py_DECREF(q);
        return PyLong_FromLong(0);
    }
    PyObject* cond = ncall0(sub, "GetCondition");
    int no = cond == nullptr ? -1 : cmp_zero(cond, Py_LE);
    if (no == 0) {
        PyObject* mx = ncall0(sub, "GetMaxCondition");
        no = mx == nullptr ? -1 : PyObject_RichCompareBool(cond, mx, Py_GE);
        Py_XDECREF(mx);
    }
    Py_XDECREF(cond);
    if (no != 0) {
        Py_DECREF(q);
        return no < 0 ? nullptr : PyLong_FromLong(0);
    }
    const Py_ssize_t k = PyTuple_GET_SIZE(q);
    PyObject* now = PyTuple_New(k + 1);
    if (now == nullptr) {
        Py_DECREF(q);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < k; ++i) PyTuple_SET_ITEM(now, i, Py_NewRef(PyTuple_GET_ITEM(q, i)));
    PyTuple_SET_ITEM(now, k, Py_NewRef(sub));
    Py_DECREF(q);
    const int rc = queue_write(self, "AddToRepairList", now);
    Py_DECREF(now);
    if (rc < 0) return nullptr;
    if (subsystem_deliveries::repair_event(self, "ET_ADD_TO_REPAIR_LIST", sub, self) < 0)
        return nullptr;
    return PyLong_FromLong(1);
}

PyObject* rp_is_being_repaired(PyObject* self, PyObject* sub) {
    const int in = being_repaired(self, sub);
    return in < 0 ? nullptr : PyLong_FromLong(in);
}

// Stock's binary toggle (FUN_00565B50), not move-up-one: an entry holding a
// team demotes to the tail; a waiting one promotes to the head; unqueued is
// a no-op.
PyObject* rp_handle_increase_priority(PyObject* self, PyObject* sub) {
    if (main_only(self, "HandleIncreasePriority") < 0) return nullptr;
    PyObject* q = queue_tuple(self);
    if (q == nullptr) return nullptr;
    Py_ssize_t idx = -1;
    for (Py_ssize_t i = 0; idx < 0 && i < PyTuple_GET_SIZE(q); ++i)
        if (PyTuple_GET_ITEM(q, i) == sub) idx = i;
    if (idx < 0) {
        Py_DECREF(q);
        Py_RETURN_NONE;
    }
    const int active = being_repaired(self, sub);
    if (active < 0) {
        Py_DECREF(q);
        return nullptr;
    }
    const Py_ssize_t k = PyTuple_GET_SIZE(q);
    PyObject* now = PyTuple_New(k);
    if (now == nullptr) {
        Py_DECREF(q);
        return nullptr;
    }
    Py_ssize_t j = 0;
    if (!active) PyTuple_SET_ITEM(now, j++, Py_NewRef(sub));
    for (Py_ssize_t i = 0; i < k; ++i)
        if (i != idx) PyTuple_SET_ITEM(now, j++, Py_NewRef(PyTuple_GET_ITEM(q, i)));
    if (active) PyTuple_SET_ITEM(now, j++, Py_NewRef(sub));
    Py_DECREF(q);
    const int rc = queue_write(self, "HandleIncreasePriority", now);
    Py_DECREF(now);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

int rp_discard(PyObject* bay, PyObject* sub) {
    if (main_only(bay, "_discard") < 0) return -1;
    PyObject* q = queue_tuple(bay);
    if (q == nullptr) return -1;
    const Py_ssize_t k = PyTuple_GET_SIZE(q);
    for (Py_ssize_t i = 0; i < k; ++i) {
        if (PyTuple_GET_ITEM(q, i) != sub) continue;
        PyObject* now = PyTuple_New(k - 1);
        if (now == nullptr) {
            Py_DECREF(q);
            return -1;
        }
        Py_ssize_t j = 0;
        for (Py_ssize_t m = 0; m < k; ++m)
            if (m != i) PyTuple_SET_ITEM(now, j++, Py_NewRef(PyTuple_GET_ITEM(q, m)));
        Py_DECREF(q);
        const int rc = queue_write(bay, "_discard", now);
        Py_DECREF(now);
        return rc;
    }
    Py_DECREF(q);
    return 0;
}

PyObject* rp_repair_queue(PyObject* self, PyObject*) { return queue_tuple(self); }

int native_call0(PyObject* obj, const char* name, PyObject** out) {
    PyObject* nm = PyUnicode_InternFromString(name);
    if (nm == nullptr) return -1;
    const int got = prop_call(obj, nm, out);
    Py_DECREF(nm);
    return got;
}

PyObject* rp_clear_repair_queue(PyObject* self, PyObject*) {
    PyObject* empty = PyTuple_New(0);
    if (empty == nullptr) return nullptr;
    const int rc = queue_write(self, "_clear_repair_queue", empty);
    Py_DECREF(empty);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// HandleRepairPriorityEvent(pObject, pEvent): the bay's instance handler for
// ET_REPAIR_INCREASE_PRIORITY (EngRepairPane's click): `sub =
// pEvent.GetObjPtr() if hasattr(...) else None`; a RepairSubsystem with a
// sub toggles it (the C function); then `pObject.CallNextHandler(pEvent)`,
// the C function.
PyObject* rp_priority_event(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "HandleRepairPriorityEvent(pObject, pEvent)");
        return nullptr;
    }
    PyObject *obj = args[0], *evt = args[1];
    PyObject* sub = nullptr;
    const int has = has_attr_str(evt, "GetObjPtr");
    if (has < 0) return nullptr;
    if (has) {
        sub = PyObject_CallMethod(evt, "GetObjPtr", nullptr);
        if (sub == nullptr) return nullptr;
    } else {
        sub = Py_NewRef(Py_None);
    }
    // The RepairSubsystem class, cached at first use (a strong reference).
    static PyObject* bay_cls = nullptr;
    if (bay_cls == nullptr) bay_cls = mod_attr("engine.appc.subsystems", "RepairSubsystem");
    if (bay_cls == nullptr) {
        Py_DECREF(sub);
        return nullptr;
    }
    // Its REAL type decides (F3's is_object shape): a native object whose
    // type is RepairSubsystem or a subclass. Never PyObject_IsInstance,
    // which honours a `__class__` claiming the class (a
    // Mock(spec=RepairSubsystem)): such an object has no record, and the
    // toggle reads one through rrec (a reinterpret_cast of its memory).
    // Checkpoint A sweep A7-X5 (memory safety). A lookalike only passes the
    // event on.
    const bool is_bay = PyType_Check(bay_cls) && native_base::check(obj) &&
                        PyObject_TypeCheck(obj, reinterpret_cast<PyTypeObject*>(bay_cls));
    if (is_bay && sub != Py_None) {
        PyObject* r = rp_handle_increase_priority(obj, sub);
        if (r == nullptr) {
            Py_DECREF(sub);
            return nullptr;
        }
        Py_DECREF(r);
    }
    Py_DECREF(sub);
    // TGEventHandlerObject's C CallNextHandler (method_table.h THE RULE;
    // Ruling OVR-1): a patch or override of it is seen by Python callers
    // only.
    // Retry-safe (A7-X11): a failed intern leaves the slot empty for the
    // next call, never a null with no error set.
    static PyObject* next_name = nullptr;
    if (next_name == nullptr) next_name = PyUnicode_InternFromString("CallNextHandler");
    if (next_name == nullptr) return nullptr;
    PyObject* r = method_table::call_native(obj, "CallNextHandler", next_name, &evt, 1);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    Py_RETURN_NONE;
}

// ── CloakingSubsystem ───────────────────────────────────────────────────────

namespace {

int cloak_state(PyObject* self, std::int64_t* out) {
    const Row* r = rrec(self);
    if (r == nullptr) return -1;
    *out = r->cloak()._cloak_state;
    return 0;
}

// `self._cloak_state = self.<to>; self._transition_elapsed = 0.0`.
int cloak_to(PyObject* self, PyObject* to, const char* method) {
    std::int64_t v;
    if (cloak_const(self, to, &v) < 0) return -1;
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return -1;
    Cloak* c = part_mut<Cloak>(*r, method);
    if (c == nullptr) return -1;
    c->_cloak_state = v;
    c->_transition_elapsed = 0.0;
    wrote(row);
    return 0;
}

// `self._cloak_state == self.<c>` (Python's ==, the constant read through
// the instance: a huge or odd constant compares as the body compared it):
// 1 / 0, -1.
int cloak_eq(PyObject* self, PyObject* c, std::int64_t s) {
    PyObject* k = PyObject_GetAttr(self, c);
    if (k == nullptr) return -1;
    int eq;
    if (PyLong_CheckExact(k)) {
        int overflow = 0;
        const long long kv = PyLong_AsLongLongAndOverflow(k, &overflow);
        eq = (kv == -1 && PyErr_Occurred()) ? -1 : (overflow == 0 && kv == s);
    } else {
        PyObject* sv = PyLong_FromLongLong(s);
        eq = sv == nullptr ? -1 : PyObject_RichCompareBool(sv, k, Py_EQ);
        Py_XDECREF(sv);
    }
    Py_DECREF(k);
    return eq;
}

// `1 if self._cloak_state == self.<c> else 0`.
PyObject* cloak_is(PyObject* self, PyObject* c) {
    std::int64_t s;
    if (cloak_state(self, &s) < 0) return nullptr;
    const int eq = cloak_eq(self, c, s);
    return eq < 0 ? nullptr : PyLong_FromLong(eq);
}

// `self._cloak_state in (self.<a>, self.<b>)`: 1 / 0, -1.
int cloak_in(PyObject* self, PyObject* a, PyObject* b) {
    std::int64_t s;
    if (cloak_state(self, &s) < 0) return -1;
    const int x = cloak_eq(self, a, s);
    if (x != 0) return x;
    return cloak_eq(self, b, s);
}

}  // namespace

PyObject* cl_start_cloaking(PyObject* self, PyObject*) {
    if (main_only(self, "StartCloaking") < 0) return nullptr;
    const int in = cloak_in(self, n.CLOAK_CLOAKED, n.CLOAK_CLOAKING);
    if (in < 0) return nullptr;
    if (in) Py_RETURN_NONE;
    if (cloak_to(self, n.CLOAK_CLOAKING, "StartCloaking") < 0 ||
        subsystem_deliveries::cloak_begin_effects(self) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cl_stop_cloaking(PyObject* self, PyObject*) {
    if (main_only(self, "StopCloaking") < 0) return nullptr;
    const int in = cloak_in(self, n.CLOAK_DECLOAKED, n.CLOAK_DECLOAKING);
    if (in < 0) return nullptr;
    if (in) Py_RETURN_NONE;
    if (cloak_to(self, n.CLOAK_DECLOAKING, "StopCloaking") < 0 ||
        subsystem_deliveries::decloak_begin_effects(self) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cl_instant_cloak(PyObject* self, PyObject*) {
    if (cloak_to(self, n.CLOAK_CLOAKED, "InstantCloak") < 0 ||
        fire(self, "ET_CLOAK_COMPLETED") < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cl_instant_decloak(PyObject* self, PyObject*) {
    if (cloak_to(self, n.CLOAK_DECLOAKED, "InstantDecloak") < 0 ||
        fire(self, "ET_DECLOAK_COMPLETED") < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* cl_is_cloaked(PyObject* self, PyObject*) { return cloak_is(self, n.CLOAK_CLOAKED); }
PyObject* cl_is_cloaking(PyObject* self, PyObject*) { return cloak_is(self, n.CLOAK_CLOAKING); }
PyObject* cl_is_decloaking(PyObject* self, PyObject*) {
    return cloak_is(self, n.CLOAK_DECLOAKING);
}

PyObject* cl_is_trying_to_cloak(PyObject* self, PyObject*) {
    const int in = cloak_in(self, n.CLOAK_CLOAKING, n.CLOAK_CLOAKED);
    return in < 0 ? nullptr : PyLong_FromLong(in);
}

PyObject* cl_get_transition_fraction(PyObject* self, PyObject*) {
    std::int64_t s;
    if (cloak_state(self, &s) < 0) return nullptr;
    int eq = cloak_eq(self, n.CLOAK_DECLOAKED, s);
    if (eq < 0) return nullptr;
    if (eq) return PyFloat_FromDouble(0.0);
    if ((eq = cloak_eq(self, n.CLOAK_CLOAKED, s)) < 0) return nullptr;
    if (eq) return PyFloat_FromDouble(1.0);
    const int cloaking = cloak_eq(self, n.CLOAK_CLOAKING, s);
    if (cloaking < 0) return nullptr;
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const double dur = r->cloak()._transition_duration > 0.0 ? r->cloak()._transition_duration : 1.0;
    double f = r->cloak()._transition_elapsed / dur;
    f = f < 0.0 ? 0.0 : (f > 1.0 ? 1.0 : f);
    return PyFloat_FromDouble(cloaking ? f : 1.0 - f);
}

// _force_decloak: CLOAKING / CLOAKED snap to DECLOAKED, the dev log, and
// ET_DECLOAK_COMPLETED when it was fully cloaked.
PyObject* cl_force_decloak(PyObject* self, PyObject*) {
    if (main_only(self, "_force_decloak") < 0) return nullptr;
    const int in = cloak_in(self, n.CLOAK_CLOAKING, n.CLOAK_CLOAKED);
    if (in < 0) return nullptr;
    if (!in) Py_RETURN_NONE;
    std::int64_t s;
    if (cloak_state(self, &s) < 0) return nullptr;
    const int was_cloaked = cloak_eq(self, n.CLOAK_CLOAKED, s);
    if (was_cloaked < 0) return nullptr;
    if (cloak_to(self, n.CLOAK_DECLOAKED, "_force_decloak") < 0) return nullptr;
    if (subsystem_deliveries::cloak_dev_log(self, "forced decloak") < 0) return nullptr;
    if (was_cloaked && fire(self, "ET_DECLOAK_COMPLETED") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* cl_set_transition_duration(PyObject* self, PyObject* v) {
    return set_f<&Cloak::_transition_duration, "_set_transition_duration">(self, v);
}

// ── SensorSubsystem: the known set and the probe list (Task 19) ────────────
//
// The deleted Python bodies (engine/appc/subsystems.py, the OwnedIds
// `_known_objects` / `_probe_ids`), over the sensors' kind record. A
// contact's id is its GetObjID's as native code calls it, the ONE C
// function every native reader uses (object_ids.h obj_id; Ruling OVR-1): a
// patch or override of GetObjID is never consulted; an object that is no
// App object (a test double) is asked by attribute.

namespace {

// `obj.GetObjID()` as native code calls it: NEW, or nullptr with its error.
PyObject* obj_id_of(PyObject* obj) { return object_ids::obj_id(obj); }

// `dev_mode.log_swallowed(what, e)` for the pending Exception (taken):
// 0, or -1 with the logger's error. The C log (dev_log.h; Ruling OVR-1
// slice 4f: no lookup).
int log_swallowed(const char* what) {
    PyObject *t, *e, *tb;
    PyErr_Fetch(&t, &e, &tb);
    PyErr_NormalizeException(&t, &e, &tb);
    if (tb != nullptr) PyException_SetTraceback(e, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    PyObject* w = PyUnicode_FromString(what);
    const int rc = w == nullptr ? -1 : dauntless::host::dev_log::log_swallowed(w, e);
    Py_XDECREF(w);
    Py_DECREF(e);
    return rc;
}

// The id of `obj` for a known-set write of `method`: 1 with `*oid`; 0 when
// GetObjID raised an Exception (swallowed and logged as `method`, as the
// deleted body's `except Exception`); -1 with an error (a refused id: the
// write sat outside the swallow).
int known_id(PyObject* obj, const char* method, std::int64_t* oid) {
    PyObject* id = obj_id_of(obj);
    if (id == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        return log_swallowed(method) < 0 ? -1 : 0;
    }
    const int rc = to_int64(id, oid);
    Py_DECREF(id);
    return rc < 0 ? -1 : 1;
}

// AddKnownObject (add) / RemoveKnownObject (!add). Refused off the main
// thread FIRST (nothing asked, nothing written); then the record (the
// compute tripwire, a stale handle, another kind's row: nothing asked, and
// a refusal is never swallowed with a raising GetObjID); then the id. The
// ask may run Python (a double's GetObjID) that grows the table and moves
// the row, so the row is fetched again for the write (OD-R7).
PyObject* known_write(PyObject* self, PyObject* obj, bool add) {
    const char* method = add ? "AddKnownObject" : "RemoveKnownObject";
    if (main_only(self, method) < 0) return nullptr;
    // The check reads (rrec: a stale handle's ValueError; nothing made for
    // a row-less sensor, A6-1 fix round 1 M2) and trips the compute guard
    // as wrec would; the write below takes wrec.
    {
        const Row* r = rrec(self);
        if (r == nullptr) return nullptr;
        if (has_row(self)) {
            try {
                cb::refuse_during_compute("a subsystem's record write");
            } catch (const std::logic_error& e) {
                PyErr_SetString(PyExc_RuntimeError, e.what());
                return nullptr;
            }
        }
        constexpr auto want = cb::kind_of<Sensors>();
        if (r->kind() != cb::SubsystemKind::None && r->kind() != want) {
            kind_mismatch(*r, want, method);
            return nullptr;
        }
    }
    std::int64_t oid = 0;
    const int got = known_id(obj, method, &oid);
    if (got < 0) return nullptr;
    if (got == 0) Py_RETURN_NONE;
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return nullptr;
    Sensors* sn = part_mut<Sensors>(*r, method);
    if (sn == nullptr) return nullptr;
    std::vector<std::int64_t>& k = sn->_known_objects;
    const auto it = std::lower_bound(k.begin(), k.end(), oid);
    const bool present = it != k.end() && *it == oid;
    if (add == present) Py_RETURN_NONE;
    if (add) k.insert(it, oid);
    else k.erase(it);
    wrote(row);
    Py_RETURN_NONE;
}

}  // namespace

PyObject* sn_add_probe(PyObject* self, PyObject* obj_id) {
    if (main_only(self, "AddProbe") < 0) return nullptr;
    std::int64_t oid;
    if (to_int64(obj_id, &oid) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, "AddProbe", &row);
    if (r == nullptr) return nullptr;
    Sensors* sn = part_mut<Sensors>(*r, "AddProbe");
    if (sn == nullptr) return nullptr;
    sn->_probe_ids.push_back(oid);
    wrote(row);
    Py_RETURN_NONE;
}

PyObject* sn_probes(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t> ids = r->sensors()._probe_ids;  // a copy
    PyObject* live = PyList_New(0);
    if (live == nullptr || ids.empty()) return live;
    std::vector<std::int64_t> keep;
    for (std::int64_t oid : ids) {
        PyObject* key = PyLong_FromLongLong(oid);
        PyObject* o = key == nullptr ? nullptr : object_ids::get_object_by_id(key);
        Py_XDECREF(key);
        if (o == nullptr) {
            Py_DECREF(live);
            return nullptr;
        }
        if (o != Py_None) {
            if (PyList_Append(live, o) < 0) {
                Py_DECREF(o);
                Py_DECREF(live);
                return nullptr;
            }
            keep.push_back(oid);
        }
        Py_DECREF(o);
    }
    // A write only when a probe died: this runs every frame. So off the
    // main thread it answers, and refuses (RuntimeError) only when it must
    // prune (checkpoint A sweep 19-2).
    if (keep.size() != ids.size()) {
        bool row;
        Row* w = wrec(self, "probes", &row);
        Sensors* sn = w == nullptr ? nullptr : part_mut<Sensors>(*w, "probes");
        if (sn == nullptr) {
            Py_DECREF(live);
            return nullptr;
        }
        sn->_probe_ids = std::move(keep);
        wrote(row);
    }
    return live;
}

PyObject* sn_is_object_known(PyObject* self, PyObject* obj) {
    PyObject* id = obj_id_of(obj);
    if (id == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyErr_Clear();
        return PyLong_FromLong(0);
    }
    int overflow = 0;
    const long long oid = PyLong_Check(id) ? PyLong_AsLongLongAndOverflow(id, &overflow) : -1;
    const bool is_int = PyLong_Check(id) && overflow == 0 && !PyErr_Occurred();
    Py_DECREF(id);
    if (!is_int) {
        PyErr_Clear();
        return PyLong_FromLong(0);
    }
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const std::vector<std::int64_t>& k = r->sensors()._known_objects;
    return PyLong_FromLong(std::binary_search(k.begin(), k.end(), oid) ? 1 : 0);
}

PyObject* sn_add_known_object(PyObject* self, PyObject* obj) {
    return known_write(self, obj, true);
}

PyObject* sn_remove_known_object(PyObject* self, PyObject* obj) {
    return known_write(self, obj, false);
}

PyObject* sn_forget_known_objects(PyObject* self, PyObject*) {
    bool row;
    Row* r = wrec(self, "_forget_known_objects", &row);
    if (r == nullptr) return nullptr;
    Sensors* sn = part_mut<Sensors>(*r, "_forget_known_objects");
    if (sn == nullptr) return nullptr;
    sn->_known_objects.clear();
    wrote(row);
    Py_RETURN_NONE;
}

// ── SensorSubsystem: the range bands and IsObjectVisible ───────────────────
// (C runtime phase 2, T19b part B slice S1; BC RE'd: sensor-subsystem.md.)
//
// The owner is GetParentShip's C body; the sets are ObjectClass's C
// GetContainingSet; the range is the sensor queries' counted
// effective_sensor_range body and IsObjectVisible their can_detect body
// (sensor_queries.h): a patch or an override of any of them is never
// consulted. The dials are engine Python that stays: read by name at every
// use (callout.h).
//
// AN OWNER OR A TARGET THAT IS NO ObjectClass (routed by its REAL type,
// objects::is_object_class) has no native record and no Python path
// (rulings T14-1, CPA-49 NB-2): RuntimeError "SensorSubsystem.<method>: no
// native record (<type>)", raised where the Python first called a method of
// it (so None, a sensor with no owner and an owner in no set still answer
// 0 first). No production caller hands one: the SDK passes objects it took
// from a set or a group, the contact sweep ShipClass / Planet.
//
// THREADS: no check of their own. probes() answers off the main thread
// while it prunes nothing, and the sensor queries' bodies refuse an
// off-main caller themselves (RuntimeError).
//
// ROWS: nothing here holds a record: every step asks the object again, so
// a dial read, a swallow log or a clock read that moves the rows is safe.

namespace {

namespace mg = dauntless::host::method_getters::detail;
namespace cm = dauntless::combat;

int sensor_no_record(PyObject* o, const char* method) {
    PyErr_Format(PyExc_RuntimeError, "SensorSubsystem.%s: no native record (%.200s)", method,
                 Py_TYPE(o)->tp_name);
    return -1;
}

// `o` is an ObjectClass: 0; else -1 with the refusal (or the check's error).
int sensor_need_object(PyObject* o, const char* method) {
    const int is = objects::is_object_class(o);
    if (is < 0) return -1;
    return is != 0 ? 0 : sensor_no_record(o, method);
}

// float(p.x), float(p.y), float(p.z): 0, or -1.
int sensor_point_xyz(PyObject* p, double out[3]) {
    if (mg::point_doubles(p, out)) return 0;
    if (PyErr_Occurred()) return -1;
    static const char* const kAxes[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        PyObject* c = PyObject_GetAttrString(p, kAxes[k]);
        if (c == nullptr) return -1;
        out[k] = PyFloat_AsDouble(c);
        Py_DECREF(c);
        if (out[k] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// subsystems._get_xyz(o) for an ObjectClass: its GetTranslate, then its
// GetWorldLocation (the C getters), an Exception from either swallowed
// under the Python's context; the origin when both raised. 0, or -1 (a
// BaseException, or the log's own error).
int sensor_object_xyz(PyObject* o, double out[3]) {
    static const char* const kWhat[2] = {"ship position via GetTranslate",
                                         "ship position via GetWorldLocation"};
    for (int k = 0; k < 2; ++k) {
        PyObject* p = k == 0 ? mg::get_translate(o, nullptr) : mg::get_world_location(o, nullptr);
        if (p != nullptr) {
            const int rc = sensor_point_xyz(p, out);
            Py_DECREF(p);
            if (rc == 0) return 0;
        }
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        if (log_swallowed(kWhat[k]) < 0) return -1;
    }
    out[0] = out[1] = out[2] = 0.0;
    return 0;
}

// The set gate both band walks and IsObjectVisible open with: the owner
// (GetParentShip) and its set, then `obj`'s set. 1 with *ship and *pset
// (NEW references): the owner and `obj` are in one set. 0: the Python's
// early answer (no owner, obj None, the owner in no set, another set). -1.
int sensor_same_set(PyObject* self, PyObject* obj, const char* method, PyObject** ship,
                    PyObject** pset) {
    *ship = *pset = nullptr;
    PyObject* owner = get_parent_ship(self, nullptr);
    if (owner == nullptr) return -1;
    int rc = 0;
    PyObject* own_set = nullptr;
    PyObject* obj_set = nullptr;
    do {
        if (owner == Py_None || obj == Py_None) break;
        rc = -1;
        if (sensor_need_object(owner, method) < 0) break;
        own_set = objects::get_containing_set(owner, nullptr);
        if (own_set == nullptr) break;
        rc = 0;
        if (own_set == Py_None) break;
        rc = -1;
        if (sensor_need_object(obj, method) < 0) break;
        obj_set = objects::get_containing_set(obj, nullptr);
        if (obj_set == nullptr) break;
        rc = obj_set == own_set ? 1 : 0;
    } while (false);
    Py_XDECREF(obj_set);
    if (rc == 1) {
        *ship = owner;
        *pset = own_set;
    } else {
        Py_DECREF(owner);
        Py_XDECREF(own_set);
    }
    return rc;
}

// SensorSubsystem._band_distance(obj): the centre distance owner -> obj in
// GU. 1 with *d; 0 for the Python's None (not in the same set); -1.
// Python's `((tx-ox)**2 + (ty-oy)**2 + (tz-oz)**2) ** 0.5`, to the bit:
// CPython's float_pow is libm pow of |x| (py_math.h), summed left to right.
int sensor_band_distance(PyObject* self, PyObject* obj, const char* method, double* d) {
    PyObject *ship, *pset;
    const int same = sensor_same_set(self, obj, method, &ship, &pset);
    if (same != 1) return same;
    Py_DECREF(pset);
    double o[3], t[3];
    const int rc = sensor_object_xyz(ship, o) < 0 || sensor_object_xyz(obj, t) < 0 ? -1 : 1;
    Py_DECREF(ship);
    if (rc < 0) return -1;
    const double sum = cm::py_pow(std::fabs(t[0] - o[0]), 2.0) +
                       cm::py_pow(std::fabs(t[1] - o[1]), 2.0) +
                       cm::py_pow(std::fabs(t[2] - o[2]), 2.0);
    *d = cm::py_pow(sum, 0.5);
    return 1;
}

// GetSensorRange: 0.0 with no owner, else the one rule's
// effective_sensor_range(owner), counted there. 0 with *out, or -1.
int sensor_range(PyObject* self, double* out) {
    *out = 0.0;
    PyObject* ship = get_parent_ship(self, nullptr);
    if (ship == nullptr) return -1;
    const int rc = ship == Py_None ? 0 : sensor_queries::effective_sensor_range_of(ship, out);
    Py_DECREF(ship);
    return rc;
}

// SensorSubsystem._own_band(obj, fraction): the distance FIRST, then the
// range (asked, and counted, also when there is no distance: the Python's
// order). 1 / 0, or -1.
int sensor_own_band(PyObject* self, PyObject* obj, double fraction, const char* method) {
    double d = 0.0;
    const int has = sensor_band_distance(self, obj, method, &d);
    if (has < 0) return -1;
    double r;
    if (sensor_range(self, &r) < 0) return -1;
    return has == 1 && r > 0.0 && d <= r * fraction ? 1 : 0;
}

// `o` is a SensorSubsystem by its real type: the first class on its MRO
// that declares IsObjectFar is the one this file's rows are installed on.
bool is_sensor_subsystem(PyObject* o) {
    return method_table::resolve_fixed(o, "IsObjectFar") != nullptr;
}

// SensorSubsystem._probe_band(obj, fraction): any live probe, in the
// owner's set, whose own band covers obj (BC: IsObjectNear / IsObjectFar
// fall back to walking the probe list). The probes are taken as a list of
// strong references first (probes() can prune); a probe that is no
// ShipClass has no GetSensorSubsystem (its real type: the method table's
// answer) and is skipped. 1 / 0, or -1.
int sensor_probe_band(PyObject* self, PyObject* obj, double fraction, const char* method) {
    PyObject *ship, *pset;
    const int same = sensor_same_set(self, obj, method, &ship, &pset);
    if (same != 1) return same;
    Py_DECREF(ship);
    PyObject* probes = sn_probes(self, nullptr);
    if (probes == nullptr) {
        Py_DECREF(pset);
        return -1;
    }
    int rc = 0;
    for (Py_ssize_t i = 0; rc == 0 && i < PyList_GET_SIZE(probes); ++i) {
        PyObject* probe = PyList_GET_ITEM(probes, i);  // the list is ours alone
        const method_table::Entry* e = method_table::resolve_fixed(probe, "GetSensorSubsystem");
        if (e == nullptr) continue;
        PyObject* ps = method_table::call_fixed0(*e, probe);
        if (ps == nullptr) {
            rc = -1;
            break;
        }
        if (ps != Py_None) {
            PyObject* probe_set = objects::get_containing_set(probe, nullptr);
            if (probe_set == nullptr) {
                rc = -1;
            } else if (probe_set == pset) {
                rc = is_sensor_subsystem(ps) ? sensor_own_band(ps, obj, fraction, method)
                                             : sensor_no_record(ps, method);
            }
            Py_XDECREF(probe_set);
        }
        Py_DECREF(ps);
    }
    Py_DECREF(probes);
    Py_DECREF(pset);
    return rc;
}

// `1 if (_own_band(obj, f) or _probe_band(obj, f)) else 0`.
PyObject* sensor_in_band(PyObject* self, PyObject* obj, double fraction, const char* method) {
    int in = sensor_own_band(self, obj, fraction, method);
    if (in == 0) in = sensor_probe_band(self, obj, fraction, method);
    return in < 0 ? nullptr : PyLong_FromLong(in);
}

}  // namespace

int object_xyz(PyObject* o, double out[3]) { return sensor_object_xyz(o, out); }

PyObject* sn_get_identification_time(PyObject*, PyObject*) {
    PyObject* dial = callout::name("identification_time_s");
    return dial == nullptr ? nullptr : call_mod("engine.appc.sensor_dials", "get", {dial});
}

PyObject* sn_get_sensor_range(PyObject* self, PyObject*) {
    double r;
    return sensor_range(self, &r) < 0 ? nullptr : PyFloat_FromDouble(r);
}

PyObject* sn_is_object_near(PyObject* self, PyObject* obj) {
    // The dial FIRST (the Python's order), then the bands.
    PyObject* dial = callout::name("near_fraction");
    PyObject* nf = dial == nullptr ? nullptr : call_mod("engine.appc.sensor_dials", "get", {dial});
    if (nf == nullptr) return nullptr;
    const double fraction = PyFloat_AsDouble(nf);
    Py_DECREF(nf);
    if (fraction == -1.0 && PyErr_Occurred()) return nullptr;
    return sensor_in_band(self, obj, fraction, "IsObjectNear");
}

PyObject* sn_is_object_far(PyObject* self, PyObject* obj) {
    return sensor_in_band(self, obj, 1.0, "IsObjectFar");
}

PyObject* sn_is_object_visible(PyObject* self, PyObject* obj) {
    PyObject *ship, *pset;
    const int same = sensor_same_set(self, obj, "IsObjectVisible", &ship, &pset);
    if (same < 0) return nullptr;
    if (same == 0) return PyLong_FromLong(0);
    Py_DECREF(pset);
    const int seen = sensor_queries::can_detect_objects(ship, obj);
    Py_DECREF(ship);
    return seen < 0 ? nullptr : PyLong_FromLong(seen);
}

// ── SensorSubsystem: the SDK's scan entries ────────────────────────────────
// (C runtime phase 2, T19b part B slice S2.) The contact manager
// (sensor_contacts_native.h) is called by its C functions: a patch of
// sensor_contacts.current_player / schedule_scan or of
// sensor_identification._identify_one is never consulted. The owner is
// GetParentShip's C body, which climbs the subsystem chain.

namespace {

// The entries that write the contact manager check the thread FIRST
// (Ruling CPA-53): nothing asked, nothing written. 0, or -1.
int sensor_scan_main_only(const char* method) {
    const int on = so::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "SensorSubsystem.%s: off the main thread (the main thread)",
                     method);
        return -1;
    }
    return 0;
}

// BC's contact manager is player-only (every entry point gated on
// GetParentShip() == GetPlayerShip()): `owner is not None and owner is
// current_player()`, by identity. 1 / 0, or -1.
int sensor_is_the_players(PyObject* self) {
    PyObject* owner = get_parent_ship(self, nullptr);
    if (owner == nullptr) return -1;
    int rc = 0;
    if (owner != Py_None) {
        PyObject* player = sensor_contacts::current_player();
        rc = player == nullptr ? -1 : (player == owner ? 1 : 0);
        Py_XDECREF(player);
    }
    Py_DECREF(owner);
    return rc;
}

// The script action of ScanAllObjects' sequence, built and added:
//   seq.AddAction(App.TGScriptAction_Create(
//       "engine.appc.sensor_identification", "ScanAllObjectsAction",
//       ship.GetObjID()))
// The App name is read at this call; the id is the C GetObjID. 0, or -1.
int scan_add_action(PyObject* seq, PyObject* ship) {
    PyObject* create = callout::mod_attr("App", "TGScriptAction_Create");
    if (create == nullptr) return -1;
    PyObject* id = obj_id_of(ship);
    PyObject* module = callout::name("engine.appc.sensor_identification");
    PyObject* fn = callout::name("ScanAllObjectsAction");
    PyObject* action = nullptr;
    if (id != nullptr && module != nullptr && fn != nullptr) {
        PyObject* const argv[3] = {module, fn, id};
        action = PyObject_Vectorcall(create, argv, 3, nullptr);
    }
    Py_DECREF(create);
    Py_XDECREF(id);
    if (action == nullptr) return -1;
    PyObject* add = callout::name("AddAction");
    PyObject* r = add == nullptr ? nullptr : PyObject_CallMethodOneArg(seq, add, action);
    Py_DECREF(action);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

}  // namespace

// ScanAllObjects(): the active area scan (Science "Scan Area"). The SDK
// plays what this returns with no None guard (E1M2.ScanComplete), so it
// ALWAYS answers the sequence, also when the action's build raised (an
// Exception there is logged as "ScanAllObjects build"). Playing the action
// IS the scan (sensor_identification.ScanAllObjectsAction), so nothing of
// the contact manager is written here and no thread is checked.
PyObject* sn_scan_all_objects(PyObject* self, PyObject*) {
    PyObject* seq = callout::call_mod("App", "TGSequence_Create", {});
    if (seq == nullptr) return nullptr;
    PyObject* ship = get_parent_ship(self, nullptr);
    if (ship == nullptr) {
        Py_DECREF(seq);
        return nullptr;
    }
    int rc = 0;
    if (ship != Py_None && scan_add_action(seq, ship) < 0) {
        rc = PyErr_ExceptionMatches(PyExc_Exception) ? log_swallowed("ScanAllObjects build")
                                                     : -1;
    }
    Py_DECREF(ship);
    if (rc < 0) {
        Py_DECREF(seq);
        return nullptr;
    }
    return seq;
}

// IdentifyObject(pTarget): the single-target scan. BC schedules a DEFERRED
// identification on its player-only contact manager: one identification
// time (the dial, read after the gate) from now.
PyObject* sn_identify_object(PyObject* self, PyObject* target) {
    if (sensor_scan_main_only("IdentifyObject") < 0) return nullptr;
    const int ours = sensor_is_the_players(self);
    if (ours < 0) return nullptr;
    if (ours == 0) Py_RETURN_NONE;
    PyObject* dwell = sn_get_identification_time(self, nullptr);
    if (dwell == nullptr) return nullptr;
    const int rc = sensor_contacts::schedule_scan(target, dwell, Py_None);
    Py_DECREF(dwell);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// ForceObjectIdentified(pTarget): the commit at once, no dwell (BC
// @0x005678B0); the same player gate. None-safe and de-duped by the commit.
PyObject* sn_force_object_identified(PyObject* self, PyObject* target) {
    if (sensor_scan_main_only("ForceObjectIdentified") < 0) return nullptr;
    const int ours = sensor_is_the_players(self);
    if (ours < 0) return nullptr;
    if (ours == 0) Py_RETURN_NONE;
    if (sensor_contacts::identify_one(self, target) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ShipSubsystem._radiation_outage: the outage flag (radiation_step.cc
// writes it), True / False.
PyObject* radiation_outage(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : py_bool(r->_radiation_out);
}

// ── Module functions ────────────────────────────────────────────────────────

namespace {

PyObject* py_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "subsystem_install(ShipSubsystem, CloakingSubsystem): two classes");
        return nullptr;
    }
    Py_XSETREF(g_sub_cls, Py_NewRef(args[0]));
    Py_XSETREF(g_cloak_cls, Py_NewRef(args[1]));
    Py_RETURN_NONE;
}

// subsystem_init(obj, kind, name=None): an __init__'s defaults, its own level.
PyObject* py_init(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 2 || nargs > 3 || !PyLong_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "subsystem_init(obj, kind, name=None)");
        return nullptr;
    }
    if (!is_subsystem(args[0])) {
        PyErr_SetString(PyExc_TypeError, "subsystem_init: not a ShipSubsystem");
        return nullptr;
    }
    const long kind = PyLong_AsLong(args[1]);
    if (kind == -1 && PyErr_Occurred()) return nullptr;
    const int rc = kind == kInitBase ? init_base(args[0], nargs == 3 ? args[2] : Py_None)
                                     : init_kind(args[0], kind);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// subsystem_set_condition(sub, value, killer, ship): the one condition write
// (objects.write_condition, the off-main replay): the native chain.
PyObject* py_set_condition(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_SetString(PyExc_TypeError, "subsystem_set_condition(sub, value, killer, ship)");
        return nullptr;
    }
    return chain_set_condition(args[0], args[1], args[2], args[3]);
}

// subsystem_has_parked(sub): whether `sub` carries a parked record (the
// record a row-less subsystem's writes make). TEST ONLY, stateless.
PyObject* py_has_parked(PyObject*, PyObject* sub) {
    if (!native_base::check(sub)) Py_RETURN_FALSE;
    return PyBool_FromLong(base(sub)->sub_parked != nullptr);
}

// subsystem_refresh_refs(sub): the references re-derived from their keeps
// (THE PUSH, row_register.h, once every pending row exists).
PyObject* py_refresh_refs(PyObject*, PyObject* sub) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the row is
    // re-derived and the epoch bumped, so off the main thread nothing is.
    store_offmain::require_main("subsystem_refresh_refs");
    if (!is_subsystem(sub) || !has_row(sub)) Py_RETURN_NONE;
    Row* r = mirror().subsystem_mut(base(sub)->h);
    if (r != nullptr) {
        rederive_refs(sub, r);
        mirror().bump_epoch();
    }
    Py_RETURN_NONE;
}

// subsystem_parent_ship(sub): the raw `_parent_ship` field (no climb):
// objects._release_attached_ids' owner test.
PyObject* py_parent_ship(PyObject*, PyObject* sub) { return parent_ship_of(sub); }
// subsystem_parent_subsystem(sub): the `_parent_subsystem` field (a
// non-ShipSubsystem's attribute, None when it has none).
PyObject* py_parent_subsystem(PyObject*, PyObject* sub) { return parent_subsystem_of(sub); }

PyObject* py_set_max_condition(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !is_subsystem(args[0])) {
        PyErr_SetString(PyExc_TypeError, "subsystem_set_max_condition(sub, value)");
        return nullptr;
    }
    return set_max_condition(args[0], args[1]);
}

// combat._iter_subsystems (the walk; C runtime phase 2 Task 12, so the hull
// cascade and the hit read no Python walk): a NEW list.
PyObject* py_iter_subsystems(PyObject*, PyObject* ship) { return iter_subsystems(ship); }

// subsystem_children(sub): the children walk's tuple (combat._iter_subsystems,
// native_combat._slot_subsystems); a non-ShipSubsystem's `_children`
// attribute (a test double), () when it has none.
PyObject* py_children(PyObject*, PyObject* sub) {
    if (is_subsystem(sub)) return children_tuple(sub);
    PyObject* c = nullptr;
    PyObject* name = PyUnicode_InternFromString("_children");
    if (name == nullptr) return nullptr;
    const int rc = _PyObject_LookupAttr(sub, name, &c);
    Py_DECREF(name);
    if (rc < 0) return nullptr;
    return c != nullptr ? c : PyTuple_New(0);
}

// ── The warp engine's placement (T20 slice 20-WE) ──────────────────────────
// The record's `_placement` (SubsystemWarp): an Object handle, -1 for None,
// -2 for a referent the mirror cannot name (kept in `_placement_keep`, as
// every subsystem reference). The keep also holds a named referent alive
// (the deleted OwnedRef's liveness copy): the native step's end clears the
// handle (-1) and leaves the keep, as before.

// The placement as a read gives it (ref_read: a handle's live shadow, None
// for a collected one; -1 None; -2 the keep), NEW.
PyObject* placement_read(PyObject* self) {
    const Row* r = rrec(self);
    if (r == nullptr) return nullptr;
    const std::int64_t h = r->kind() == cb::SubsystemKind::Warp ? r->warp()._placement : -1;
    return ref_read(self, h, n.placement_keep);
}

// `self._placement = value`: THE MAIN-THREAD RULE first; a stale referent
// raises (nothing written); the handle, then the keep. 0, or -1.
int placement_write(PyObject* self, const char* method, PyObject* value) {
    if (main_only(self, method) < 0) return -1;
    const std::int64_t h = ref_handle(value, cb::Kind::Object);
    if (h >= 0 && !ref_live(h, cb::Kind::Object)) {
        PyErr_Format(PyExc_ValueError, "%.200s.%s: the referent's row %lld is gone",
                     Py_TYPE(self)->tp_name, method, static_cast<long long>(h));
        return -1;
    }
    bool row;
    Row* r = wrec(self, method, &row);
    if (r == nullptr) return -1;
    Warp* w = part_mut<Warp>(*r, method);
    if (w == nullptr) return -1;
    w->_placement = h;
    wrote(row);
    return slot_set(self, n.placement_keep, value == Py_None ? nullptr : value);
}

// A warp engine member by its deleted attribute name (TEST ONLY reads):
// `_warp_state` an int; `_transition_remaining` None or a float;
// `_dewarp_drive` None or its 16 floats, a tuple; `_placement` the referent.
PyObject* we_member_get(PyObject* self, const Row& r, const char* name) {
    const Warp& w = r.warp();
    if (std::strcmp(name, "_warp_state") == 0) return PyLong_FromLongLong(w._warp_state);
    if (std::strcmp(name, "_placement") == 0) return placement_read(self);
    const std::vector<double> v =
        std::strcmp(name, "_dewarp_drive") == 0 ? w._dewarp_drive : w._transition_remaining;
    if (v.empty()) Py_RETURN_NONE;
    if (std::strcmp(name, "_transition_remaining") == 0) return PyFloat_FromDouble(v[0]);
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
    if (t == nullptr) return nullptr;
    for (std::size_t i = 0; i < v.size(); ++i) {
        PyObject* x = PyFloat_FromDouble(v[i]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
    }
    return t;
}

// float(x) of an int or float that is no str (the deleted validators'
// number rule), or the refusal under `name` (counted). 0, or -1.
int we_number(const char* name, PyObject* whole, PyObject* x, double* out) {
    if (PyUnicode_Check(x) || PyBytes_Check(x) || !(PyLong_Check(x) || PyFloat_Check(x))) {
        PyObject* tn = PyType_GetName(Py_TYPE(x));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("not a number: %R", tn);
        Py_DECREF(tn);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, whole, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    const double d = PyFloat_AsDouble(x);
    if (d == -1.0 && PyErr_Occurred()) {
        // float()'s OverflowError, as the deleted `except OverflowError`.
        PyObject *t, *v, *tb;
        PyErr_Fetch(&t, &v, &tb);
        PyObject* why = v != nullptr ? PyObject_Str(v) : nullptr;
        Py_XDECREF(t);
        Py_XDECREF(v);
        Py_XDECREF(tb);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, whole, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    *out = d;
    return 0;
}

// One raw member write of a warp engine (TEST ONLY: sub_members.put), the
// deleted descriptors' validation (OwnedScalar(int), OwnedOptFloat,
// OwnedOptView(16), OwnedRef("Object")): THE MAIN-THREAD RULE first, a
// refused value counted in setter_refusals() and nothing written; no side
// effect (no arriving push). 0, or -1.
int we_member_set(PyObject* sub, const char* name, PyObject* v) {
    static const char* const kWhat = "subsystem_set_members";
    if (main_only(sub, kWhat) < 0) return -1;
    if (std::strcmp(name, "_placement") == 0) return placement_write(sub, kWhat, v);
    std::int64_t state = 0;
    std::vector<double> fl;
    if (std::strcmp(name, "_warp_state") == 0) {
        // native_combat._integral: an int, a bool or an integral float
        // within int64.
        PyObject* tn = nullptr;
        if (PyFloat_Check(v)) {
            const double d = PyFloat_AS_DOUBLE(v);
            if (!std::isfinite(d) || d != std::trunc(d)) {
                PyObject* why = PyUnicode_FromFormat("not integral: %R", v);
                if (why == nullptr) return -1;
                const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
                Py_DECREF(why);
                return rc;
            }
        } else if (!PyLong_Check(v)) {
            tn = PyType_GetName(Py_TYPE(v));
            if (tn == nullptr) return -1;
            PyObject* why = PyUnicode_FromFormat("not an int: %R", tn);
            Py_DECREF(tn);
            if (why == nullptr) return -1;
            const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
            Py_DECREF(why);
            return rc;
        }
        PyObject* i = PyNumber_Long(v);
        if (i == nullptr) return -1;
        int overflow = 0;
        state = PyLong_AsLongLongAndOverflow(i, &overflow);
        Py_DECREF(i);
        if (state == -1 && PyErr_Occurred()) return -1;
        if (overflow != 0) return refusals::cannot_hold(name, v, "does not fit the int64 row");
    } else if (std::strcmp(name, "_transition_remaining") == 0) {
        if (v != Py_None) {
            if (PyUnicode_Check(v) || PyBytes_Check(v) || !(PyLong_Check(v) || PyFloat_Check(v)))
                return refusals::cannot_hold(name, v, "needs None or a number");
            double d;
            if (we_number(name, v, v, &d) < 0) return -1;
            fl.push_back(d);
        }
    } else {  // _dewarp_drive
        if (v != Py_None) {
            const bool seq = PyList_CheckExact(v) || PyTuple_CheckExact(v);
            if (!seq || PySequence_Size(v) != 16)
                return refusals::cannot_hold(name, v, "_dewarp_drive needs None or 16 numbers");
            PyObject* f = PySequence_Fast(v, "a sequence");
            if (f == nullptr) return -1;
            for (Py_ssize_t k = 0; k < 16; ++k) {
                double d;
                if (we_number(name, v, PySequence_Fast_GET_ITEM(f, k), &d) < 0) {
                    Py_DECREF(f);
                    return -1;
                }
                fl.push_back(d);
            }
            Py_DECREF(f);
        }
    }
    bool row;
    Row* r = wrec(sub, kWhat, &row);
    if (r == nullptr) return -1;
    Warp* w = part_mut<Warp>(*r, kWhat);
    if (w == nullptr) return -1;
    if (std::strcmp(name, "_warp_state") == 0) {
        w->_warp_state = state;
    } else if (std::strcmp(name, "_transition_remaining") == 0) {
        w->_transition_remaining = std::move(fl);
        w->_transition_remaining_set = 1;  // any write makes it present
    } else {
        w->_dewarp_drive = std::move(fl);
    }
    wrote(row);
    return 0;
}

// ── The power class defaults' members (T20 slice 20-NC; TEST ONLY) ─────────

// POWER_MODE an int, DRAWS_DIRECT_FROM_MAIN a bool, the cloak's drain a
// float (the deleted OwnedClassDefault's instance read).
PyObject* cd_member_get(const Row& r, const char* name) {
    if (std::strcmp(name, "POWER_MODE") == 0) return PyLong_FromLongLong(r.powered().POWER_MODE);
    if (std::strcmp(name, "DRAWS_DIRECT_FROM_MAIN") == 0)
        return PyBool_FromLong(r.powered().DRAWS_DIRECT_FROM_MAIN != 0);
    return PyFloat_FromDouble(r.cloak().CLOAK_RESERVE_DRAIN_PER_SECOND);
}

// One raw write (sub_members.put): THE MAIN-THREAD RULE first, the deleted
// descriptor's validation (a refusal counted, nothing written), no side
// effect. 0, or -1.
int cd_member_set(PyObject* sub, const char* name, PyObject* v) {
    static const char* const kWhat = "subsystem_set_members";
    if (main_only(sub, kWhat) < 0) return -1;
    const bool mode = std::strcmp(name, "POWER_MODE") == 0;
    const bool draws = std::strcmp(name, "DRAWS_DIRECT_FROM_MAIN") == 0;
    std::int64_t i = 0;
    double d = 0.0;
    if (class_default_value(name, mode ? 'i' : draws ? 'b' : 'f', v, &i, &d) < 0) return -1;
    // A member the record does not hold is refused, as the read refuses it
    // (members_table's held predicates): a raw write never makes a Powered
    // piece on a hull or a Cloak record on a kind-less row (T20 slice
    // 20-Xa; 20-NC review X m5). Decided on the READ record, before wrec
    // can make a parked one (fix round 1, 20-Xa review X m-7): nothing
    // written.
    {
        const Row* seen = rrec(sub);
        if (seen == nullptr) return -1;
        if ((mode || draws) ? !seen->is_powered()
                            : seen->kind() != cb::SubsystemKind::Cloak) {
            PyErr_Format(PyExc_AttributeError, "%.200s: its record holds no %s",
                         Py_TYPE(sub)->tp_name, name);
            return -1;
        }
    }
    bool row;
    Row* r = wrec(sub, kWhat, &row);
    if (r == nullptr) return -1;
    if (mode || draws) {
        Powered& p = r->powered_mut();
        (mode ? p.POWER_MODE : p.DRAWS_DIRECT_FROM_MAIN) = i;
    } else {
        Cloak* c = part_mut<Cloak>(*r, kWhat);
        if (c == nullptr) return -1;
        c->CLOAK_RESERVE_DRAIN_PER_SECOND = d;
    }
    wrote(row);
    return 0;
}

// ── TEST ONLY: the record's members by their deleted attribute names ───────

// A member's part, for a raw write (TEST ONLY): the kind record made when
// the row holds none (std::invalid_argument when another: member_store turns it
// into TypeError).
template <class C>
C& part_raw(Row& r) {
    if constexpr (std::is_same_v<C, Row>) return r;
    else if constexpr (std::is_same_v<C, Base>) return r.members.base;
    else if constexpr (std::is_same_v<C, Powered>) return r.powered_mut();
    else if constexpr (std::is_same_v<C, Weapon>) return r.weapon_mut();
    else if constexpr (std::is_same_v<C, WSys>) return r.wsys_mut();
    else if constexpr (std::is_same_v<C, Energy>) return r.energy_mut();
    else if constexpr (std::is_same_v<C, Pulse>) return r.pulse_mut();
    else return r.template kind_mut<C>();
}
template <auto M>
const auto& mread(const Row& r) {
    return part_get<class_of<M>>(r).*M;
}
template <auto M>
auto& mwrite(Row& r) {
    return part_raw<class_of<M>>(r).*M;
}

enum class T { F, B, I, P, V4, FL, RAMP, REF, KIDS, BPAIR, QUEUE, NOTIF, IDS, ISTRUE, WX, WE, CD };
struct Member {
    const char* name;
    T type;
    const double& (*fr)(const Row&) = nullptr;
    double& (*fw)(Row&) = nullptr;
    const std::int64_t& (*ir)(const Row&) = nullptr;
    std::int64_t& (*iw)(Row&) = nullptr;
    const cb::Vec3& (*pr)(const Row&) = nullptr;
    cb::Vec3& (*pw)(Row&) = nullptr;
    const std::vector<double>& (*flr)(const Row&) = nullptr;
    std::vector<double>& (*flw)(Row&) = nullptr;
    const std::vector<std::int64_t>& (*idr)(const Row&) = nullptr;
    std::vector<std::int64_t>& (*idw)(Row&) = nullptr;
    bool ids_sorted = false;  // set semantics (_known_objects)
    cb::Vec4 Row::* v4 = nullptr;
    bool Row::* v4set = nullptr;
    std::int64_t Row::* ref = nullptr;
    PyObject** keep = nullptr;
    cb::Kind kind = cb::Kind::Object;
    // A weapon member (Task 11): answered only by a row holding its part or
    // kind (nullptr: every row answers it).
    bool (*held)(const Row&) = nullptr;
};

bool hold_weapon(const Row& r) { return r.is_weapon(); }
bool hold_powered(const Row& r) { return r.is_powered(); }
bool hold_wsys(const Row& r) { return r.is_weapon_system_part(); }
bool hold_energy(const Row& r) {
    return r.kind() == cb::SubsystemKind::EnergyWeapon || r.kind() == cb::SubsystemKind::PulseWeapon;
}
template <cb::SubsystemKind K>
bool hold_kind(const Row& r) {
    return r.kind() == K;
}
Member held(Member m, bool (*h)(const Row&)) {
    m.held = h;
    return m;
}

template <auto M>
Member mF(const char* nm) {
    Member m{nm, T::F};
    m.fr = &mread<M>;
    m.fw = &mwrite<M>;
    return m;
}
template <auto M>
Member mI(const char* nm, T t = T::I) {
    Member m{nm, t};
    m.ir = &mread<M>;
    m.iw = &mwrite<M>;
    return m;
}
template <auto M>
Member mB(const char* nm) {
    return mI<M>(nm, T::B);
}
template <auto M>
Member mP(const char* nm) {
    Member m{nm, T::P};
    m.pr = &mread<M>;
    m.pw = &mwrite<M>;
    return m;
}
template <auto M>
Member mFL(const char* nm) {
    Member m{nm, T::FL};
    m.flr = &mread<M>;
    m.flw = &mwrite<M>;
    return m;
}
// An id list (`sorted`: a set's, kept sorted and unique).
template <auto M>
Member mIDS(const char* nm, bool sorted) {
    Member m{nm, T::IDS};
    m.idr = &mread<M>;
    m.idw = &mwrite<M>;
    m.ids_sorted = sorted;
    return m;
}
Member mREF(const char* nm, std::int64_t Row::* ref, PyObject** keep, cb::Kind k) {
    Member m{nm, T::REF};
    m.ref = ref;
    m.keep = keep;
    m.kind = k;
    return m;
}

std::vector<Member>& members_table() {
    static std::vector<Member> t;
    if (!t.empty()) return t;
    t = {
        mF<&Row::_condition>("_condition"), mF<&Row::_max_condition>("_max_condition"),
        mF<&Row::_disabled_percentage>("_disabled_percentage"),
        mB<&Row::_destroyed>("_destroyed"), mF<&Row::_radius>("_radius"),
        mREF("_parent_subsystem", &Row::_parent_subsystem, &n.parent_subsystem_keep,
             cb::Kind::Subsystem),
        mREF("_parent_ship", &Row::_parent_ship, &n.parent_ship_keep, cb::Kind::Object),
        mREF("_property", &Row::_property, &n.property_keep, cb::Kind::Property),
        Member{"_children", T::KIDS},
        // The repair queue (Task 10): a bay's members in order, its notified
        // handles, and every subsystem's membership flag.
        Member{"_queue", T::QUEUE}, Member{"_cannot_complete_notified", T::NOTIF},
        mB<&Row::_in_repair_queue>("_in_repair_queue"),
        mP<&Row::_position>("_position"), mP<&Row::_direction>("_direction"),
        mP<&Row::_up>("_up"), mP<&Row::_right>("_right"),
        mF<&Row::_arc_width_lo>("_arc_width_lo"), mF<&Row::_arc_width_hi>("_arc_width_hi"),
        mF<&Row::_arc_height_lo>("_arc_height_lo"), mF<&Row::_arc_height_hi>("_arc_height_hi"),
        mB<&Row::_arc_set>("_arc_set"), mF<&Row::_length>("_length"),
        mF<&Row::_length_texture_tile_per_unit>("_length_texture_tile_per_unit"),
        mF<&Row::_phaser_width>("_phaser_width"), mF<&Row::_main_radius>("_main_radius"),
        mF<&Row::_core_scale>("_core_scale"), mF<&Row::_taper_radius>("_taper_radius"),
        mF<&Row::_taper_ratio>("_taper_ratio"), mF<&Row::_taper_min_length>("_taper_min_length"),
        mF<&Row::_taper_max_length>("_taper_max_length"),
        mF<&Row::_perimeter_tile>("_perimeter_tile"), mF<&Row::_texture_speed>("_texture_speed"),
        mI<&Row::_num_sides>("_num_sides"), mF<&Row::_max_damage>("_max_damage"),
        mF<&Row::_max_damage_distance>("_max_damage_distance"),
        mF<&Row::_damage_radius_factor>("_damage_radius_factor"),
        mI<&Row::_threshold_state>("_threshold_state"), mB<&Row::_invincible>("_invincible"),
        mF<&Row::_repair_complexity>("_repair_complexity"), mB<&Row::_critical>("_critical"),
        mB<&Powered::_is_on>("_is_on"), mF<&Powered::_normal_power>("_normal_power"),
        mF<&Powered::_power_percentage_wanted>("_power_percentage_wanted"),
        mF<&Powered::_power_wanted>("_power_wanted"),
        mF<&Powered::_power_received>("_power_received"),
        mF<&Powered::_efficiency>("_efficiency"), mF<&Powered::_power_factor>("_power_factor"),
        mF<&Sensors::_base_sensor_range>("_base_sensor_range"),
        mF<&Impulse::_max_speed>("_max_speed"), mF<&Impulse::_max_accel>("_max_accel"),
        mF<&Impulse::_max_angular_velocity>("_max_angular_velocity"),
        mF<&Impulse::_max_angular_accel>("_max_angular_accel"),
        mFL<&Shields::_max_shields>("_max_shields"),
        mFL<&Shields::_current_shields>("_current_shields"),
        mFL<&Shields::_charge_per_second>("_charge_per_second"),
        Member{"_ramp_fraction", T::RAMP},
        mF<&Shields::_charge_accum>("_charge_accum"),
        mF<&Plant::_available_power>("_available_power"),
        mF<&Plant::_main_battery_power>("_main_battery_power"),
        mF<&Plant::_backup_battery_power>("_backup_battery_power"),
        mF<&Plant::_main_conduit_current>("_main_conduit_current"),
        mF<&Plant::_backup_conduit_current>("_backup_conduit_current"),
        mF<&Plant::_interval_elapsed>("_interval_elapsed"),
        mF<&Plant::_power_dispensed>("_power_dispensed"),
        mF<&Plant::_power_wanted_total>("_power_wanted_total"),
        mB<&Plant::_breach_fired>("_breach_fired"), mI<&Cloak::_cloak_state>("_cloak_state"),
        mF<&Cloak::_transition_elapsed>("_transition_elapsed"),
        mF<&Cloak::_transition_duration>("_transition_duration"),
        mF<&Cloak::_backup_reserve>("_backup_reserve"),
        mB<&Base::damaged>("_damaged"), mI<&Base::targetable>("_targetable"),
        mI<&Base::primary>("_primary"), mF<&Base::width>("_width"),
        mI<&Base::icon_num>("_icon_num"), mF<&Base::icon_position_x_px>("_icon_position_x_px"),
        mF<&Base::icon_position_y_px>("_icon_position_y_px"),
        mI<&Base::icon_above_ship>("_icon_above_ship"),
        mI<&Base::indicator_icon_num>("_indicator_icon_num"),
        mF<&Base::indicator_icon_position_x_px>("_indicator_icon_position_x_px"),
        mF<&Base::indicator_icon_position_y_px>("_indicator_icon_position_y_px"),
        Member{"_position_2d", T::BPAIR}, mF<&Powered::current_power>("_current_power"),
        mI<&Sensors::max_probes>("_max_probes"), mI<&Sensors::num_probes>("_num_probes"),
        // IS_TRUE (the deleted descriptor's encoding): out only for the
        // literal True (a raw write of 1 reads as not out).
        mI<&Row::_radiation_out>("_radiation_out", T::ISTRUE),
        mIDS<&Sensors::_known_objects>("_known_objects", true),
        mIDS<&Sensors::_probe_ids>("_probe_ids", false),
        // The weapon kinds (C runtime phase 2 Task 11, weapons_native.h):
        // each answered by a row holding its part or kind only.
        held(mB<&Weapon::_firing>("_firing"), hold_weapon),
        held(mF<&Weapon::_fire_timer>("_fire_timer"), hold_weapon),
        held(Member{"_target", T::WX}, hold_weapon),
        held(Member{"_target_offset", T::WX}, hold_weapon),
        held(mB<&WSys::_fire_held>("_fire_held"), hold_wsys),
        held(mB<&WSys::_force_update>("_force_update"), hold_wsys),
        held(mI<&WSys::_last_weapon_idx>("_last_weapon_idx"), hold_wsys),
        held(mI<&WSys::_last_group_fired>("_last_group_fired"), hold_wsys),
        held(mI<&WSys::_firing_chain_mode>("_firing_chain_mode"), hold_wsys),
        held(mI<&WSys::_group_fire_mode>("_group_fire_mode"), hold_wsys),
        held(mI<&WSys::_single_fire>("_single_fire"), hold_wsys),
        held(Member{"_held_target", T::WX}, hold_wsys),
        held(Member{"_held_offset", T::WX}, hold_wsys),
        held(Member{"_target_list", T::WX}, hold_wsys),
        held(mF<&Energy::_charge_level>("_charge_level"), hold_energy),
        held(mF<&Energy::_max_charge>("_max_charge"), hold_energy),
        held(mF<&Energy::_min_firing_charge>("_min_firing_charge"), hold_energy),
        held(mB<&Energy::_depleted>("_depleted"), hold_energy),
        held(mF<&Energy::_normal_discharge_rate>("_normal_discharge_rate"), hold_energy),
        held(mI<&Energy::_power_setting>("_power_setting"), hold_energy),
        held(mF<&Energy::_beam_on_countdown>("_beam_on_countdown"), hold_energy),
        held(mF<&Energy::_dwell>("_dwell"), hold_energy),
        held(mF<&Energy::_recharge_rate>("_recharge_rate"), hold_energy),
        held(mF<&Pulse::_cooldown_remaining>("_cooldown_remaining"),
             hold_kind<cb::SubsystemKind::PulseWeapon>),
        held(mF<&Pulse::_cooldown_time>("_cooldown_time"),
             hold_kind<cb::SubsystemKind::PulseWeapon>),
        held(mI<&Pulse::_watch_checks>("_watch_checks"),
             hold_kind<cb::SubsystemKind::PulseWeapon>),
        held(mF<&Pulse::_watch_value>("_watch_value"),
             hold_kind<cb::SubsystemKind::PulseWeapon>),
        held(mI<&Tube::_num_ready>("_num_ready"), hold_kind<cb::SubsystemKind::Tube>),
        held(mI<&Tube::_max_ready>("_max_ready"), hold_kind<cb::SubsystemKind::Tube>),
        held(mF<&Tube::_last_fire_time>("_last_fire_time"), hold_kind<cb::SubsystemKind::Tube>),
        held(mF<&Tube::_immediate_delay>("_immediate_delay"), hold_kind<cb::SubsystemKind::Tube>),
        held(mB<&Tube::_skew_fire>("_skew_fire"), hold_kind<cb::SubsystemKind::Tube>),
        held(mF<&Tube::_reload_delay>("_reload_delay"), hold_kind<cb::SubsystemKind::Tube>),
        held(mFL<&Tube::_reload_timers>("_reload_timers"), hold_kind<cb::SubsystemKind::Tube>),
        held(mFL<&Tube::_reload_advanced_at>("_reload_advanced_at"),
             hold_kind<cb::SubsystemKind::Tube>),
        held(mF<&TorpSys::_last_system_fire_time>("_last_system_fire_time"),
             hold_kind<cb::SubsystemKind::TorpedoSystem>),
        held(Member{"_ammo_by_slot", T::WX}, hold_kind<cb::SubsystemKind::TorpedoSystem>),
        held(Member{"_selected_slot", T::WX}, hold_kind<cb::SubsystemKind::TorpedoSystem>),
        held(mI<&PhaserSys::_power_level>("_power_level"),
             hold_kind<cb::SubsystemKind::PhaserSystem>),
        held(mI<&TractorSys::_mode>("_mode"), hold_kind<cb::SubsystemKind::TractorSystem>),
        held(mB<&TractorSys::_was_firing>("_was_firing"),
             hold_kind<cb::SubsystemKind::TractorSystem>),
        held(mI<&TractorSys::_next_emitter_index>("_next_emitter_index"),
             hold_kind<cb::SubsystemKind::TractorSystem>),
        held(Member{"_engage_state", T::WX}, hold_kind<cb::SubsystemKind::TractorSystem>),
        // The warp engine's kind record (T20 slice 20-WE): by name,
        // we_member_get / we_member_set.
        held(Member{"_warp_state", T::WE}, hold_kind<cb::SubsystemKind::Warp>),
        held(Member{"_transition_remaining", T::WE}, hold_kind<cb::SubsystemKind::Warp>),
        held(Member{"_dewarp_drive", T::WE}, hold_kind<cb::SubsystemKind::Warp>),
        held(Member{"_placement", T::WE}, hold_kind<cb::SubsystemKind::Warp>),
        // The power class defaults' record members (T20 slice 20-NC): by
        // name, cd_member_get / cd_member_set.
        held(Member{"POWER_MODE", T::CD}, hold_powered),
        held(Member{"DRAWS_DIRECT_FROM_MAIN", T::CD}, hold_powered),
        held(Member{"CLOAK_RESERVE_DRAIN_PER_SECOND", T::CD}, hold_kind<cb::SubsystemKind::Cloak>),
    };
    Member osc{"_outer_shell_color", T::V4};
    osc.v4 = &Row::_outer_shell_color;
    osc.v4set = &Row::outer_shell_color_set;
    Member icc{"_inner_core_color", T::V4};
    icc.v4 = &Row::_inner_core_color;
    icc.v4set = &Row::inner_core_color_set;
    t.push_back(osc);
    t.push_back(icc);
    return t;
}

PyObject* member_value(PyObject* obj, const Row& r, const Member& m) {
    switch (m.type) {
        case T::F: return PyFloat_FromDouble(m.fr(r));
        case T::B: case T::ISTRUE: return py_bool(m.ir(r));
        case T::I: return PyLong_FromLongLong(m.ir(r));
        case T::P: {
            const cb::Vec3 p = m.pr(r);
            return properties::make_point(p[0], p[1], p[2]);
        }
        case T::V4: {
            if (!(r.*m.v4set)) Py_RETURN_NONE;
            const cb::Vec4 c = r.*m.v4;
            return Py_BuildValue("(dddd)", c[0], c[1], c[2], c[3]);
        }
        case T::FL: {
            const std::vector<double>& v = m.flr(r);
            PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
            if (t == nullptr) return nullptr;
            for (std::size_t i = 0; i < v.size(); ++i) {
                PyObject* x = PyFloat_FromDouble(v[i]);
                if (x == nullptr) {
                    Py_DECREF(t);
                    return nullptr;
                }
                PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
            }
            return t;
        }
        case T::RAMP: {
            const Shields& sh = r.shields();
            PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(sh._ramp_fraction.size()));
            if (t == nullptr) return nullptr;
            for (std::size_t i = 0; i < sh._ramp_fraction.size(); ++i) {
                const bool set = i < sh._ramp_set.size() && sh._ramp_set[i] != 0.0;
                PyObject* x = set ? PyFloat_FromDouble(sh._ramp_fraction[i]) : Py_NewRef(Py_None);
                if (x == nullptr) {
                    Py_DECREF(t);
                    return nullptr;
                }
                PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
            }
            return t;
        }
        case T::REF: return ref_read(obj, r.*m.ref, *m.keep);
        case T::KIDS: return children_tuple(obj);
        case T::QUEUE: return queue_tuple(obj);
        case T::NOTIF: {
            const std::vector<std::int64_t>& ids = r.repair()._cannot_complete_notified;
            PyObject* l = PyList_New(0);
            if (l == nullptr) return nullptr;
            for (const std::int64_t h : ids) {
                PyObject* x = PyLong_FromLongLong(h);
                if (x == nullptr || PyList_Append(l, x) < 0) {
                    Py_XDECREF(x);
                    Py_DECREF(l);
                    return nullptr;
                }
                Py_DECREF(x);
            }
            PyObject* fs = PyFrozenSet_New(l);
            Py_DECREF(l);
            return fs;
        }
        case T::IDS: {
            const std::vector<std::int64_t>& v = m.idr(r);
            PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
            if (t == nullptr) return nullptr;
            for (std::size_t i = 0; i < v.size(); ++i) {
                PyObject* x = PyLong_FromLongLong(v[i]);
                if (x == nullptr) {
                    Py_DECREF(t);
                    return nullptr;
                }
                PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), x);
            }
            return t;
        }
        case T::BPAIR:
            return Py_BuildValue("(dd)", r.members.base.position_2d[0],
                                 r.members.base.position_2d[1]);
        case T::WX: return weapons::member_get(obj, m.name);
        case T::WE: return we_member_get(obj, r, m.name);
        case T::CD: return cd_member_get(r, m.name);
    }
    Py_RETURN_NONE;
}

// subsystem_members(sub): every member by its deleted attribute name (TEST
// ONLY: the golden harness's probe, the tests' reads).
PyObject* py_members(PyObject*, PyObject* sub) {
    if (!is_subsystem(sub)) {
        PyErr_SetString(PyExc_TypeError, "subsystem_members: not a ShipSubsystem");
        return nullptr;
    }
    const Row* r = rrec(sub);
    if (r == nullptr) return nullptr;
    const Row copy = *r;  // the values below may run Python (a point's class)
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const Member& m : members_table()) {
        if (m.held != nullptr && !m.held(copy)) continue;  // not this row's
        PyObject* v = member_value(sub, copy, m);
        if (v == nullptr || PyDict_SetItemString(d, m.name, v) < 0) {
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(v);
    }
    return d;
}

// subsystem_member(sub, name): one member, as subsystem_members answers it;
// KeyError when the record does not hold it (TEST ONLY: the per-read path
// of tests/helpers/sub_members and state_probe, which would otherwise build
// every member per read).
PyObject* py_member(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "subsystem_member(sub, name)");
        return nullptr;
    }
    PyObject* sub = args[0];
    if (!is_subsystem(sub)) {
        PyErr_SetString(PyExc_TypeError, "subsystem_member: not a ShipSubsystem");
        return nullptr;
    }
    static std::unordered_map<std::string, const Member*>* by_name = nullptr;
    if (by_name == nullptr) {
        by_name = new std::unordered_map<std::string, const Member*>();
        for (const Member& m : members_table()) (*by_name)[m.name] = &m;
    }
    const char* name = PyUnicode_AsUTF8(args[1]);
    if (name == nullptr) return nullptr;
    auto it = by_name->find(name);
    const Row* r = rrec(sub);
    if (r == nullptr) return nullptr;
    if (it == by_name->end() || (it->second->held != nullptr && !it->second->held(*r))) {
        PyErr_SetObject(PyExc_KeyError, args[1]);
        return nullptr;
    }
    const Row copy = *r;
    return member_value(sub, copy, *it->second);
}

// subsystem_member_names(): the names subsystem_members answers (TEST ONLY).
PyObject* py_member_names(PyObject*, PyObject*) {
    const std::vector<Member>& t = members_table();
    PyObject* out = PyTuple_New(static_cast<Py_ssize_t>(t.size()));
    if (out == nullptr) return nullptr;
    for (std::size_t i = 0; i < t.size(); ++i) {
        PyObject* s = PyUnicode_FromString(t[i].name);
        if (s == nullptr) {
            Py_DECREF(out);
            return nullptr;
        }
        PyTuple_SET_ITEM(out, static_cast<Py_ssize_t>(i), s);
    }
    return out;
}

// ── The raw writer's refusals (Ruling CPA-81; T20 slice 20-G5a commit C2) ──
// What the deleted owned kinds' setters refused, refused here as they did
// (native_combat's deleted `_cannot_hold`): TypeError "<name> cannot hold
// '<type>': <why>", counted in setter_refusals() under the member's name,
// nothing written. THE MAIN-THREAD RULE is checked first (a refusal counts:
// C state). Each `why` is the deleted validator's own text.

// The refusal for a caught TypeError / OverflowError (and, for the slot
// map, AttributeError): its str as the why. -1 (a different error is left
// set and returned as it is).
int refuse_caught(const char* name, PyObject* v, bool attribute_too) {
    if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
        !PyErr_ExceptionMatches(PyExc_OverflowError) &&
        !(attribute_too && PyErr_ExceptionMatches(PyExc_AttributeError)))
        return -1;
    PyObject *t, *e, *tb;
    PyErr_Fetch(&t, &e, &tb);
    PyErr_NormalizeException(&t, &e, &tb);
    PyObject* why = e != nullptr ? PyObject_Str(e) : nullptr;
    Py_XDECREF(t);
    Py_XDECREF(e);
    Py_XDECREF(tb);
    if (why == nullptr) return -1;
    const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
    Py_DECREF(why);
    return rc;
}

// A why built from `fmt` and the quoted type name of `x` ("%R" of a str).
int refuse_type(const char* name, PyObject* v, const char* fmt, PyObject* x) {
    PyObject* tn = PyType_GetName(Py_TYPE(x));
    if (tn == nullptr) return -1;
    PyObject* why = PyUnicode_FromFormat(fmt, tn);
    Py_DECREF(tn);
    if (why == nullptr) return -1;
    const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
    Py_DECREF(why);
    return rc;
}

// isinstance(x, (str, bytes)) or not isinstance(x, (int, float)).
bool not_a_number(PyObject* x) {
    return PyUnicode_Check(x) || PyBytes_Check(x) || !(PyLong_Check(x) || PyFloat_Check(x));
}

// float(x) for a number `not_a_number` passed; an OverflowError (an int
// past a double) is a refusal when `overflow_refused` (the vec tuple's
// `except (TypeError, OverflowError)`), else it propagates (the float
// list's `except TypeError`). 0, or -1.
int number(const char* name, PyObject* v, PyObject* x, bool overflow_refused, double* out) {
    const double d = PyFloat_Check(x) ? PyFloat_AS_DOUBLE(x) : PyLong_AsDouble(x);
    if (d == -1.0 && PyErr_Occurred())
        return overflow_refused ? refuse_caught(name, v, false) : -1;
    *out = d;
    return 0;
}

// OwnedVecTuple(4)._validate (non-optional): a list or tuple of 4 ints and
// floats (`_numbers`).
int vec4_value(const char* name, PyObject* v, std::vector<double>* out) {
    if (v == Py_None) {
        PyObject* why = PyUnicode_FromFormat("%s is not optional", name);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)) || PySequence_Fast_GET_SIZE(v) != 4) {
        PyObject* tn = PyType_GetName(Py_TYPE(v));
        if (tn == nullptr) return -1;
        PyObject* why = PyUnicode_FromFormat("%s needs %d numbers, not %R", name, 4, tn);
        Py_DECREF(tn);
        if (why == nullptr) return -1;
        const int rc = refusals::cannot_hold(name, v, PyUnicode_AsUTF8(why));
        Py_DECREF(why);
        return rc;
    }
    for (Py_ssize_t i = 0; i < 4; ++i) {
        PyObject* x = PySequence_Fast_GET_ITEM(v, i);
        if (not_a_number(x)) return refuse_type(name, v, "not a number: %R", x);
        double d = 0.0;
        if (number(name, v, x, true, &d) < 0) return -1;
        out->push_back(d);
    }
    return 0;
}

// OwnedFloatList._floats: a list or tuple of ints and floats.
int float_list_value(const char* name, PyObject* v, std::vector<double>* out) {
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)))
        return refuse_type(name, v, "not a list: %R", v);
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(v);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* x = PySequence_Fast_GET_ITEM(v, i);
        if (not_a_number(x)) return refuse_type(name, v, "not a number: %R", x);
        double d = 0.0;
        if (number(name, v, x, false, &d) < 0) return -1;
        out->push_back(d);
    }
    return 0;
}

// An int within int64 (the deleted `_int64`), else OverflowError "<v>
// does not fit the int64 row". 0, or -1.
int int64_id(PyObject* x, std::int64_t* out) {
    int overflow = 0;
    const long long y = PyLong_AsLongLongAndOverflow(x, &overflow);
    if (y == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) {
        PyErr_Format(PyExc_OverflowError, "%S does not fit the int64 row", x);
        return -1;
    }
    *out = y;
    return 0;
}

// OwnedIds._validate: an iterable of ints within int64.
int ids_value(const char* name, PyObject* v, std::vector<std::int64_t>* out) {
    PyObject* it = PyObject_GetIter(v);
    if (it == nullptr) return refuse_caught(name, v, false);
    while (PyObject* x = PyIter_Next(it)) {
        if (!PyLong_Check(x)) {
            const int rc = refuse_type(name, v, "not an int id: %R", x);
            Py_DECREF(x);
            Py_DECREF(it);
            return rc;
        }
        std::int64_t y = 0;
        const int bad = int64_id(x, &y);
        Py_DECREF(x);
        if (bad < 0) {
            Py_DECREF(it);
            return refuse_caught(name, v, false);
        }
        out->push_back(y);
    }
    Py_DECREF(it);
    return PyErr_Occurred() ? refuse_caught(name, v, false) : 0;
}

// `slot, ammo = kv`, Python's unpack of two targets: any iterable of
// exactly two items (NEW references in *a and *b); TypeError "cannot unpack
// non-iterable <type> object", or ValueError "not enough values to unpack
// (expected 2, got N)" / "too many values to unpack (expected 2)". 0, or -1.
int unpack_pair(PyObject* kv, PyObject** a, PyObject** b) {
    *a = *b = nullptr;
    PyObject* it = PyObject_GetIter(kv);
    if (it == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError)) return -1;
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "cannot unpack non-iterable %.200s object",
                     Py_TYPE(kv)->tp_name);
        return -1;
    }
    PyObject* got[2] = {nullptr, nullptr};
    int n = 0;
    for (; n < 2; ++n) {
        got[n] = PyIter_Next(it);
        if (got[n] == nullptr) break;
    }
    int rc = 0;
    if (PyErr_Occurred()) {
        rc = -1;
    } else if (n < 2) {
        PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected 2, got %d)", n);
        rc = -1;
    } else if (PyObject* extra = PyIter_Next(it)) {
        Py_DECREF(extra);
        PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 2)");
        rc = -1;
    } else if (PyErr_Occurred()) {
        rc = -1;
    }
    Py_DECREF(it);
    if (rc < 0) {
        Py_XDECREF(got[0]);
        Py_XDECREF(got[1]);
        return -1;
    }
    *a = got[0];
    *b = got[1];
    return 0;
}

// OwnedSlotMap._validate: `value.items()` whose slots are ints within
// int64, as a fresh {slot: ammo} dict (a NEW reference), or nullptr.
PyObject* slot_map_value(const char* name, PyObject* v) {
    PyObject* items = PyObject_CallMethod(v, "items", nullptr);
    if (items == nullptr) {
        refuse_caught(name, v, true);
        return nullptr;
    }
    PyObject* it = PyObject_GetIter(items);
    Py_DECREF(items);
    if (it == nullptr) {
        refuse_caught(name, v, true);
        return nullptr;
    }
    PyObject* out = PyDict_New();
    if (out == nullptr) {
        Py_DECREF(it);
        return nullptr;
    }
    while (PyObject* kv = PyIter_Next(it)) {
        PyObject *slot = nullptr, *ammo = nullptr;
        int rc = unpack_pair(kv, &slot, &ammo);
        if (rc < 0) {
            // Unpacking's TypeError (no iterable) refused; its ValueError (a
            // pair of another length) through, uncounted, as the deleted
            // `except (TypeError, OverflowError, AttributeError)` let it.
            rc = refuse_caught(name, v, true);
        } else if (!PyLong_Check(slot)) {
            rc = refuse_type(name, v, "not an int slot: %R", slot);
        } else {
            std::int64_t y = 0;
            if (int64_id(slot, &y) < 0) rc = refuse_caught(name, v, true);
            else {
                PyObject* k = PyLong_FromLongLong(y);  // int(slot)
                rc = k == nullptr ? -1 : PyDict_SetItem(out, k, ammo);
                Py_XDECREF(k);
            }
        }
        Py_XDECREF(slot);
        Py_XDECREF(ammo);
        Py_DECREF(kv);
        if (rc < 0) {
            Py_DECREF(it);
            Py_DECREF(out);
            return nullptr;
        }
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) {
        refuse_caught(name, v, true);
        Py_DECREF(out);
        return nullptr;
    }
    return out;
}

// One raw member write (no side effect): 0, or -1.
int member_store(PyObject* sub, const Member& m, PyObject* v) {
    double d = 0.0, xyz[3] = {};
    std::int64_t x = 0;
    std::vector<double> fl;
    if (m.type == T::WX && std::strcmp(m.name, "_ammo_by_slot") == 0) {
        // The slot map validated first (Ruling CPA-81), the thread before it.
        if (main_only(sub, "subsystem_set_members") < 0) return -1;
        PyObject* d = slot_map_value(m.name, v);
        if (d == nullptr) return -1;
        const int rc = weapons::member_set(sub, m.name, d);
        Py_DECREF(d);
        return rc;
    }
    if (m.type == T::WX) return weapons::member_set(sub, m.name, v);
    if (m.type == T::WE) return we_member_set(sub, m.name, v);
    if (m.type == T::CD) return cd_member_set(sub, m.name, v);
    if (m.type == T::QUEUE) {
        // The deleted `bay._queue = members` (its marks included).
        PyObject* seq = PySequence_Tuple(v);
        if (seq == nullptr) return -1;
        const int rc = queue_write(sub, "subsystem_set_members", seq);
        Py_DECREF(seq);
        return rc;
    }
    if (m.type == T::NOTIF) {
        std::vector<std::int64_t> ids;
        PyObject* it = PyObject_GetIter(v);
        if (it == nullptr) return -1;
        while (PyObject* e = PyIter_Next(it)) {
            std::int64_t h = 0;
            const int bad = to_int64(e, &h);
            Py_DECREF(e);
            if (bad < 0) {
                Py_DECREF(it);
                return -1;
            }
            ids.push_back(h);
        }
        Py_DECREF(it);
        if (PyErr_Occurred()) return -1;
        std::sort(ids.begin(), ids.end());
        ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
        bool row;
        Row* r = wrec(sub, "subsystem_set_members", &row);
        Repair* q = r == nullptr ? nullptr : part_mut<Repair>(*r, "subsystem_set_members");
        if (q == nullptr) return -1;
        q->_cannot_complete_notified = std::move(ids);
        wrote(row);
        return 0;
    }
    std::vector<std::int64_t> ids;
    switch (m.type) {
        case T::IDS: {
            // OwnedIds' rule (Ruling CPA-81), the thread first.
            if (main_only(sub, "subsystem_set_members") < 0) return -1;
            if (ids_value(m.name, v, &ids) < 0) return -1;
            if (m.ids_sorted) {
                std::sort(ids.begin(), ids.end());
                ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
            }
            break;
        }
        case T::F:
            if (to_double(v, &d) < 0) return -1;
            break;
        case T::B:
            if (to_truth(v, &x) < 0) return -1;
            break;
        case T::ISTRUE:
            x = v == Py_True ? 1 : 0;
            break;
        case T::I:
            if (to_int64_member(v, &x) < 0) return -1;
            break;
        case T::P:
            if (properties::point_attrs(v, xyz) < 0) return -1;
            break;
        case T::V4:
            // OwnedVecTuple(4)'s rule (Ruling CPA-81), the thread first.
            if (main_only(sub, "subsystem_set_members") < 0) return -1;
            if (vec4_value(m.name, v, &fl) < 0) return -1;
            break;
        case T::FL:
            // OwnedFloatList's rule (Ruling CPA-81), the thread first.
            if (main_only(sub, "subsystem_set_members") < 0) return -1;
            if (float_list_value(m.name, v, &fl) < 0) return -1;
            break;
        case T::RAMP: case T::BPAIR: {
            PyObject* seq = PySequence_Fast(v, "a subsystem member needs a sequence");
            if (seq == nullptr) return -1;
            for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq); ++i) {
                PyObject* e = PySequence_Fast_GET_ITEM(seq, i);
                double y = 0.0;
                if (!(m.type == T::RAMP && e == Py_None) && to_double(e, &y) < 0) {
                    Py_DECREF(seq);
                    return -1;
                }
                fl.push_back(m.type == T::RAMP && e == Py_None
                                 ? std::numeric_limits<double>::quiet_NaN()
                                 : y);
            }
            Py_DECREF(seq);
            break;
        }
        case T::REF: {
            return m.ref == &Row::_parent_subsystem
                       ? ref_write<&Row::_parent_subsystem>(sub, "subsystem_set_members",
                                                            *m.keep, m.kind, v)
                   : m.ref == &Row::_parent_ship
                       ? ref_write<&Row::_parent_ship>(sub, "subsystem_set_members", *m.keep,
                                                       m.kind, v)
                       : ref_write<&Row::_property>(sub, "subsystem_set_members", *m.keep,
                                                    m.kind, v);
        }
        case T::KIDS: {
            PyObject* seq = PySequence_Tuple(v);
            if (seq == nullptr) return -1;
            const int rc = children_write(sub, "subsystem_set_members", seq);
            Py_DECREF(seq);
            return rc;
        }
    }
    bool row;
    Row* r = wrec(sub, "subsystem_set_members", &row);
    if (r == nullptr) return -1;
    try {
        switch (m.type) {
            case T::F: m.fw(*r) = d; break;
            case T::B: case T::I: case T::ISTRUE: m.iw(*r) = x; break;
            case T::IDS: m.idw(*r) = std::move(ids); break;
            case T::P: m.pw(*r) = {xyz[0], xyz[1], xyz[2]}; break;
            case T::V4:  // four numbers (vec4_value)
                r->*m.v4 = {fl[0], fl[1], fl[2], fl[3]};
                r->*m.v4set = true;
                break;
            case T::FL: {
                std::vector<double>& dst = m.flw(*r);
                dst = fl;
                if (&dst == &r->shields()._max_shields) {
                    Shields& sh = r->shields_mut();
                    sh.has_shields = sum_of(sh._max_shields) > 0.0 ? 1 : 0;
                }
                break;
            }
            case T::RAMP: {
                Shields& sh = r->shields_mut();
                sh._ramp_fraction.assign(fl.size(), 0.0);
                sh._ramp_set.assign(fl.size(), 0.0);
                for (std::size_t i = 0; i < fl.size(); ++i)
                    if (!std::isnan(fl[i])) {
                        sh._ramp_fraction[i] = fl[i];
                        sh._ramp_set[i] = 1.0;
                    }
                break;
            }
            case T::BPAIR:
                if (fl.size() == 2) {
                    r->members.base.position_2d[0] = fl[0];
                    r->members.base.position_2d[1] = fl[1];
                }
                break;
            default: break;
        }
    } catch (const std::logic_error& e) {
        PyErr_Format(PyExc_TypeError, "subsystem_set_members(%s): %s", m.name, e.what());
        return -1;
    }
    wrote(row);
    return 0;
}

// subsystem_record_kind(sub): (kind record name, powered) of `sub`'s record
// (TEST ONLY: the per-kind split's pins, subsystem_members.h).
PyObject* py_record_kind(PyObject*, PyObject* sub) {
    if (!is_subsystem(sub)) {
        PyErr_SetString(PyExc_TypeError, "subsystem_record_kind: not a ShipSubsystem");
        return nullptr;
    }
    const Row* r = rrec(sub);
    if (r == nullptr) return nullptr;
    return Py_BuildValue("(sO)", cb::subsystem_kind_name(r->kind()),
                         r->is_powered() ? Py_True : Py_False);
}

// subsystem_set_members(sub, **members): raw writes (TEST ONLY), the
// deleted `sub._x = v` with no setter's side effect.
PyObject* py_set_members(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    if (nargs != 1 || !is_subsystem(args[0])) {
        PyErr_SetString(PyExc_TypeError, "subsystem_set_members(sub, **members)");
        return nullptr;
    }
    // THE MAIN-THREAD RULE before the loop: off it no member's value is
    // converted (a float(), an iteration can run Python) and nothing is
    // written (CPA-53; 20-M M2). member_store's own per-type checks stay:
    // each keeps its function's rule whole, should it gain another caller.
    if (main_only(args[0], "subsystem_set_members") < 0) return nullptr;
    const Py_ssize_t nk = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nk; ++k) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, k);
        const char* name = PyUnicode_AsUTF8(key);
        if (name == nullptr) return nullptr;
        const Member* found = nullptr;
        for (const Member& m : members_table())
            if (std::strcmp(m.name, name) == 0) found = &m;
        if (found == nullptr) {
            PyErr_Format(PyExc_KeyError, "%s: no such subsystem member", name);
            return nullptr;
        }
        if (member_store(args[0], *found, args[nargs + k]) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"subsystem_install", cxx_errors::meth<&py_install>(),
     METH_FASTCALL, "subsystem_install(ShipSubsystem, CloakingSubsystem): the classes."},
    {"subsystem_init", cxx_errors::meth<&py_init>(),
     METH_FASTCALL,
     "subsystem_init(sub, kind, name=None): an __init__'s defaults into the record, its own "
     "level (kind 0 base .. 9 cloak: subsystems.py _INIT_*)."},
    {"subsystem_set_condition",
     cxx_errors::meth<&py_set_condition>(),
     METH_FASTCALL,
     "subsystem_set_condition(sub, value, killer, ship): THE condition write (the native "
     "chain)."},
    {"subsystem_set_max_condition",
     cxx_errors::meth<&py_set_max_condition>(),
     METH_FASTCALL, "subsystem_set_max_condition(sub, value): SetMaxCondition's C function."},
    {"subsystem_repair_priority_event",
     cxx_errors::meth<&rp_priority_event>(),
     METH_FASTCALL,
     "HandleRepairPriorityEvent(pObject, pEvent): a bay's ET_REPAIR_INCREASE_PRIORITY "
     "instance handler (subsystems.HandleRepairPriorityEvent): the toggle, then "
     "CallNextHandler."},
    {"subsystem_record_kind", cxx_errors::meth<&py_record_kind>(), METH_O,
     "subsystem_record_kind(sub): (its kind record's name, powered) -- TEST ONLY."},
    {"subsystem_has_parked", cxx_errors::meth<&py_has_parked>(), METH_O,
     "subsystem_has_parked(sub): whether it carries a parked record (TEST ONLY)."},
    {"subsystem_refresh_refs", cxx_errors::meth<&py_refresh_refs>(), METH_O,
     "subsystem_refresh_refs(sub): the references' handles re-derived from their keeps."},
    {"subsystem_parent_ship", cxx_errors::meth<&py_parent_ship>(), METH_O,
     "subsystem_parent_ship(sub): the raw _parent_ship field (no climb)."},
    {"subsystem_parent_subsystem", cxx_errors::meth<&py_parent_subsystem>(), METH_O,
     "subsystem_parent_subsystem(sub): the _parent_subsystem field."},
    {"subsystem_children", cxx_errors::meth<&py_children>(), METH_O,
     "subsystem_children(sub): the children, a tuple (a non-ShipSubsystem's _children)."},
    {"combat_iter_subsystems", cxx_errors::meth<&py_iter_subsystems>(), METH_O,
     "combat._iter_subsystems(ship): every leaf subsystem, the hull excluded, a list "
     "(THE SUBSYSTEM WALK)."},
    {"subsystem_member", cxx_errors::meth<&py_member>(),
     METH_FASTCALL, "subsystem_member(sub, name): one member (TEST ONLY)."},
    {"children_gen", cxx_errors::meth<&py_children_gen>(), METH_NOARGS,
     "children_gen(): how many `_children` writes there have been (the glow "
     "item's re-check key; it only grows)."},
    {"subsystem_member_names", cxx_errors::meth<&py_member_names>(), METH_NOARGS,
     "subsystem_member_names(): the member names (TEST ONLY)."},
    {"subsystem_members", cxx_errors::meth<&py_members>(), METH_O,
     "subsystem_members(sub): the record's members by attribute name (TEST ONLY)."},
    {"subsystem_set_members",
     cxx_errors::meth<&py_set_members>(),
     METH_FASTCALL | METH_KEYWORDS,
     "subsystem_set_members(sub, **members): raw member writes (TEST ONLY)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } const names[] = {
        {&n.name, "_name"},
        {&n.inner_shell_color, "_inner_shell_color"},
        {&n.outer_core_color, "_outer_core_color"},
        {&n.texture_name, "_texture_name"},
        {&n.power_source, "_power_source"},
        {&n.parent_subsystem_keep, "_parent_subsystem_keep"},
        {&n.parent_ship_keep, "_parent_ship_keep"},
        {&n.property_keep, "_property_keep"},
        {&n.children_keep, "_children_keep"},
        {&n.condition_watcher, "_condition_watcher"},
        {&n.combined_watcher, "_combined_watcher"},
        {&n.shield_watchers, "_shield_watchers"},
        {&n.main_battery_watcher, "_main_battery_watcher"},
        {&n.backup_battery_watcher, "_backup_battery_watcher"},
        {&n.queue_keep, "_queue_keep"},
        {&n.GetName, "GetName"},
        {&n.GetParentSubsystem, "GetParentSubsystem"},
        {&n.parent_ship, "_parent_ship"},
        {&n.parent_subsystem, "_parent_subsystem"},
        {&n.CLOAK_DECLOAKED, "CLOAK_DECLOAKED"},
        {&n.CLOAK_CLOAKING, "CLOAK_CLOAKING"},
        {&n.CLOAK_CLOAKED, "CLOAK_CLOAKED"},
        {&n.CLOAK_DECLOAKING, "CLOAK_DECLOAKING"},
        {&n.IsCloaked, "IsCloaked"},
        {&n.GetConditionPercentage, "GetConditionPercentage"},
        {&n.GetMaxCondition, "GetMaxCondition"},
        {&n.IsDamaged, "IsDamaged"},
        {&n.IsDisabled, "IsDisabled"},
        {&n.IsDestroyed, "IsDestroyed"},
        {&n.placement_keep, "_placement_keep"},
    };
    for (const auto& e : names)
        if ((*e.slot = intern(e.text)) == nullptr) return -1;
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(mod_name);
            return -1;
        }
    }
    Py_DECREF(mod_name);
    return 0;
}

PyObject* we_placement(PyObject* sub) { return placement_read(sub); }

int we_write_placement(PyObject* sub, const char* method, PyObject* value) {
    return placement_write(sub, method, value);
}

int we_drop_placement_keep(PyObject* sub) { return slot_set(sub, n.placement_keep, nullptr); }

namespace shared {
int main_only(PyObject* self, const char* method) { return subsystems::main_only(self, method); }
PyObject* slot_get(PyObject* self, PyObject* name) { return subsystems::slot_get(self, name); }
int slot_set(PyObject* self, PyObject* name, PyObject* v) {
    return subsystems::slot_set(self, name, v);
}
PyObject* ref_read(PyObject* self, std::int64_t h, PyObject* keep) {
    return subsystems::ref_read(self, h, keep);
}
std::int64_t ref_handle(PyObject* value, int kind) {
    return subsystems::ref_handle(value, static_cast<cb::Kind>(kind));
}
bool ref_live(std::int64_t h, int kind) {
    return subsystems::ref_live(h, static_cast<cb::Kind>(kind));
}
PyObject* c_call0(PyObject* obj, PyObject* name) { return subsystems::c_call0(obj, name); }
int prop_call(PyObject* prop, PyObject* name, PyObject** out) {
    return subsystems::prop_call(prop, name, out);
}
int condition_percentage(PyObject* self, double* out) {
    return subsystems::condition_percentage(self, out);
}
PyObject* mod_attr(const char* module, const char* attr) {
    return callout::mod_attr(module, attr);
}
PyObject* call_mod(const char* module, const char* fn, std::initializer_list<PyObject*> args) {
    return callout::call_mod(module, fn, args);
}
PyObject* children_tuple(PyObject* self) { return subsystems::children_tuple(self); }
int is_subsystem(PyObject* o) { return subsystems::is_subsystem(o); }
}  // namespace shared

// The watcher's record calls (THE WATCHERS above; watcher_native.cc).
int watcher_record_value(PyObject* w, double* out) { return record_value(w, out); }
int watcher_record_write(PyObject* w, double v) { return record_write(w, v); }
int watcher_changed(PyObject* w) { return changed_watcher(w); }

// THE SUBSYSTEM WALK (the deleted combat._iter_subsystems, statement by
// statement; C runtime phase 2 Task 12): every leaf subsystem of `ship`, the
// hull excluded. A TGObject whose class does not implement GetSubsystems
// (engine.core.ids.implements: a plain DamageableObject, a planet) has
// none; else GetSubsystems() each followed by its children
// (subsystem_children), None entries and the hull skipped; an object with
// no GetSubsystems at all walks the legacy GetNumChildSubsystems /
// GetChildSubsystem(i); with neither, none. GetHull, GetSubsystems and the
// legacy pair are asked as native code asks (native_call0: the C function
// the method table installed, else the attribute: a test double). A NEW
// list, or nullptr.
PyObject* iter_subsystems(PyObject* ship) {
    PyObject* out = PyList_New(0);
    if (out == nullptr) return nullptr;
    auto fail = [&]() -> PyObject* {
        Py_DECREF(out);
        return nullptr;
    };
    PyObject* tgobject = mod_attr("engine.core.ids", "TGObject");
    if (tgobject == nullptr) return fail();
    const int is_tg = PyObject_IsInstance(ship, tgobject);
    Py_DECREF(tgobject);
    if (is_tg < 0) return fail();
    PyObject* name = PyUnicode_InternFromString("GetSubsystems");
    if (name == nullptr) return fail();
    PyObject* impl = is_tg ? call_mod("engine.core.ids", "implements", {ship, name}) : nullptr;
    Py_DECREF(name);
    if (is_tg) {
        if (impl == nullptr) return fail();
        const int has = PyObject_IsTrue(impl);
        Py_DECREF(impl);
        if (has < 0) return fail();
        if (!has) return out;
    }
    PyObject* hull = nullptr;
    const int got_hull = native_call0(ship, "GetHull", &hull);
    if (got_hull <= 0) {
        if (got_hull == 0) PyErr_SetString(PyExc_AttributeError, "GetHull");
        return fail();
    }
    auto done = [&](PyObject* r) {
        Py_DECREF(hull);
        return r;
    };
    auto add = [&](PyObject* s) -> int {
        if (s == Py_None || s == hull) return 0;
        return PyList_Append(out, s);
    };
    PyObject* subs = nullptr;
    const int got = native_call0(ship, "GetSubsystems", &subs);
    if (got < 0) return done(fail());
    if (got == 1) {
        PyObject* it = PyObject_GetIter(subs);
        Py_DECREF(subs);
        if (it == nullptr) return done(fail());
        while (PyObject* s = PyIter_Next(it)) {
            if (s == Py_None || s == hull) {
                Py_DECREF(s);
                continue;
            }
            int rc = PyList_Append(out, s);
            PyObject* kids = rc < 0 ? nullptr : py_children(nullptr, s);
            Py_DECREF(s);
            if (kids == nullptr) {
                Py_DECREF(it);
                return done(fail());
            }
            const int truthy = PyObject_IsTrue(kids);
            if (truthy > 0) {
                PyObject* kit = PyObject_GetIter(kids);
                if (kit == nullptr) rc = -1;
                while (rc == 0 && kit != nullptr) {
                    PyObject* c = PyIter_Next(kit);
                    if (c == nullptr) break;
                    rc = add(c);
                    Py_DECREF(c);
                }
                Py_XDECREF(kit);
            }
            Py_DECREF(kids);
            if (truthy < 0 || rc < 0 || PyErr_Occurred()) {
                Py_DECREF(it);
                return done(fail());
            }
        }
        Py_DECREF(it);
        if (PyErr_Occurred()) return done(fail());
        return done(out);
    }
    // The legacy walk: GetNumChildSubsystems / GetChildSubsystem(i).
    PyObject* n_obj = nullptr;
    const int got_n = native_call0(ship, "GetNumChildSubsystems", &n_obj);
    if (got_n < 0) return done(fail());
    if (got_n == 0) return done(out);
    const Py_ssize_t n = PyNumber_AsSsize_t(n_obj, PyExc_OverflowError);
    Py_DECREF(n_obj);
    if (n == -1 && PyErr_Occurred()) return done(fail());
    // GetChildSubsystem(i) as native code calls it (method_table::call_native;
    // checkpoint A sweep A8c-4, M6): the C function, the attribute only for
    // an object no App class declares it on.
    static PyObject* const child_name = PyUnicode_InternFromString("GetChildSubsystem");
    if (child_name == nullptr) return done(fail());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* idx = PyLong_FromSsize_t(i);
        if (idx == nullptr) return done(fail());
        PyObject* s = method_table::call_native(ship, "GetChildSubsystem", child_name, &idx, 1);
        Py_DECREF(idx);
        if (s == nullptr) return done(fail());
        const int rc = add(s);
        Py_DECREF(s);
        if (rc < 0) return done(fail());
    }
    return done(out);
}

PyObject* set_condition_chain(PyObject* sub, PyObject* value, PyObject* killer, PyObject* ship) {
    return chain_set_condition(sub, value, killer, ship);
}

// py_refresh_refs(obj) as native code calls it (row_register.h's push_all; T20 slice
// 20-Z): 0, or -1 with the error.
int refresh_refs_c(PyObject* o) {
    try {
        PyObject* r = py_refresh_refs(nullptr, o);
        if (r == nullptr) return -1;
        Py_DECREF(r);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace dauntless::host::subsystems
