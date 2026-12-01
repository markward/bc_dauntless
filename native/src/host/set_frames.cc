// native/src/host/set_frames.cc
//
// THE SET FRAMES AND THE PROFILE TABLE, natively: see set_frames.h. Each
// body follows the Python it replaced (native_combat.py at c6d357701)
// statement for statement (CC-5), each by-name callout in the same place.
#include "set_frames.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <optional>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "cxx_errors.h"
#include "combat_drain.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "frames_rows.h"
#include "kernel_session.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "set_index.h"
#include "store_offmain.h"
#include "travel_native.h"
#include "row_register.h"
#include "dev_log.h"

namespace dauntless::host::set_frames {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::own;
using ks::Ref;

const char* const kFrames = "engine.systems.frames";
const char* const kResolve = "engine.systems.resolve";

// SetRow.set_frame_sys's non-system values (mirror.h kFrameOwn /
// kFrameUnresolved): _dauntless_host.FRAME_OWN / FRAME_UNRESOLVED.
constexpr std::int64_t kFrameOwn = cb::kFrameOwn;
constexpr std::int64_t kFrameUnresolved = cb::kFrameUnresolved;
constexpr std::int64_t kRefNone = -1;
constexpr std::int64_t kRefUnrepresentable = cb::kRefUnrepresentable;

using Floats = std::vector<double>;
const Floats kZero{0.0, 0.0, 0.0};

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

// THE PROFILE TABLE and THE SET LISTS (set_frames.h). References owned.
struct ProfileEntry {
    PyObject* system;  // the key
    PyObject* prof;    // the map's Profile object, held strongly (I3-3)
    std::int64_t h;    // its Profile row
};

struct SetList {
    PyObject* system;               // the key
    std::vector<PyObject*> refs;    // weak references (no callback), one per set
};

struct State {
    std::vector<ProfileEntry> profiles;  // registration order
    std::vector<SetList> lists;
    // TEST ONLY (test_set_frame_counts): the bodies run, the replaces, the
    // re-pushes (repush_set_frames), the records queued off the main thread.
    std::uint64_t pushes = 0, replaces = 0, repushes = 0, queued = 0;
};

State& st() {
    static auto* s = new State();  // never destroyed (it owns references at exit)
    return *s;
}

// THE MAIN-THREAD RULE: the refusal's text (the deleted
// native_combat._refuse_off_main's).
void main_only(const char* door) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: off the main thread (the main thread only); nothing was written",
                     door);
        throw py::error_already_set();
    }
}

// What `wr` refers to now: a NEW reference, or a null Ref (dead). No
// Python runs.
Ref referent(PyObject* wr) {
#if PY_VERSION_HEX >= 0x030D0000
    PyObject* o = nullptr;
    if (PyWeakref_GetRef(wr, &o) < 0) throw py::error_already_set();
    return Ref(o);
#else
    PyObject* o = PyWeakref_GetObject(wr);  // borrowed; None when dead
    if (o == nullptr) throw py::error_already_set();
    return o == Py_None ? Ref() : borrow(o);
#endif
}

// The entry of `v` keyed `system` as a dict finds it (identity, else equal
// hash and ==), or nullopt. Two exact strs compare with no Python; any
// other key is hashed and compared over a COPY of the keys (the compare
// may run Python), the match then found again by identity.
template <class Entry>
std::optional<std::size_t> find_key(const std::vector<Entry>& v, PyObject* system) {
    const bool str = PyUnicode_CheckExact(system);
    bool generic = !str;
    for (std::size_t i = 0; i < v.size(); ++i) {
        PyObject* k = v[i].system;
        if (k == system) return i;
        if (str && PyUnicode_CheckExact(k)) {
            if (PyUnicode_Compare(k, system) == 0) return i;
        } else {
            generic = true;
        }
    }
    if (!generic) return std::nullopt;
    const Py_hash_t hs = PyObject_Hash(system);
    if (hs == -1 && PyErr_Occurred()) throw py::error_already_set();
    std::vector<Ref> keys;
    keys.reserve(v.size());
    for (const Entry& e : v) keys.push_back(borrow(e.system));
    for (const Ref& k : keys) {
        if (str && PyUnicode_CheckExact(k.p)) continue;  // compared above
        const Py_hash_t hk = PyObject_Hash(k.p);
        if (hk == -1 && PyErr_Occurred()) throw py::error_already_set();
        if (hk != hs) continue;
        const int eq = PyObject_RichCompareBool(k.p, system, Py_EQ);
        if (eq < 0) throw py::error_already_set();
        if (eq == 1) {
            for (std::size_t i = 0; i < v.size(); ++i)
                if (v[i].system == k.p) return i;
            return std::nullopt;
        }
    }
    return std::nullopt;
}

// A mirror write, its C++ errors as the binding raised them (pybind's
// translation: a stale handle's ValueError).
template <class F>
void mirror_write(F&& f) {
    ks::kernel([&] {
        f();
        return 0;
    });
}

// A 3-vector of the push: a sequence of another length is refused
// (TypeError) where the deleted Python's binding call refused it. The text
// names the push and the value (fix round 1, review X m-5: the bindings the
// deleted Python called are gone, T20 slice 20-G5b, so the text no longer
// names them).
cb::Vec3 vec3(const Floats& v, const char* what) {
    if (v.size() != 3) {
        PyErr_Format(PyExc_TypeError, "push_set_frame: %s is not a 3-vector", what);
        throw py::error_already_set();
    }
    return {v[0], v[1], v[2]};
}

// `float(x)`.
double float_of(PyObject* x) {
    Ref f = own(PyNumber_Float(x));
    return PyFloat_AS_DOUBLE(f.p);
}

// `tuple(float(c) for c in seq)`.
Floats floats(PyObject* seq) {
    Floats out;
    Ref it = own(PyObject_GetIter(seq));
    while (PyObject* raw = PyIter_Next(it.p)) {
        Ref c(raw);
        out.push_back(float_of(c.p));
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return out;
}

// `o.name` (an attribute of engine Python data: a frame, a map, a body, a
// Profile and its rows; never an App method).
Ref attr(PyObject* o, const char* name) { return own(PyObject_GetAttrString(o, name)); }

// `seq[i]`.
Ref item(PyObject* seq, long i) {
    Ref k = own(PyLong_FromLong(i));
    return own(PyObject_GetItem(seq, k.p));
}

// `a == b` / `a != b` as an `if` reads them (the comparison's truth).
bool compare(PyObject* a, const char* b, int op) {
    Ref s = own(PyUnicode_FromString(b));
    Ref r = own(PyObject_RichCompare(a, s.p, op));
    return ks::truth(r.p);
}

// frames_rows' system id of a frame key's system name (the binding's
// std::string conversion: a str, else TypeError).
std::int64_t system_id_of(PyObject* name) {
    if (!PyUnicode_Check(name)) {
        PyErr_SetString(PyExc_TypeError, "frame_system_id(): incompatible function arguments");
        throw py::error_already_set();
    }
    Py_ssize_t n = 0;
    const char* s = PyUnicode_AsUTF8AndSize(name, &n);
    if (s == nullptr) throw py::error_already_set();
    return dauntless::host::frames_rows::system_id(std::string(s, static_cast<std::size_t>(n)));
}

// `type(e).__name__` and `str(e)` of a caught exception's value.
std::pair<Ref, Ref> name_and_text(const py::error_already_set& e) {
    PyObject* v = e.value().ptr();
    Ref name = own(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(v)), nm("__name__")));
    Ref text = own(PyObject_Str(v));
    return {std::move(name), std::move(text)};
}

// `from <pkg> import <name>`: the package's attribute (IMPORT_FROM; never
// sys.modules' entry for the submodule first, as the Python's import
// statement), the submodule imported first when the package has none yet
// (the statement's fromlist import).
Ref from_import(const char* pkg, const char* name) {
    for (int pass = 0;; ++pass) {
        PyObject* v = co::mod_attr(pkg, name);
        if (v != nullptr) return Ref(v);
        if (pass == 1 || !PyErr_ExceptionMatches(PyExc_AttributeError))
            throw py::error_already_set();
        PyErr_Clear();
        Ref full = own(PyUnicode_FromFormat("%s.%s", pkg, name));
        own(PyImport_Import(full.p));
    }
}

Ref frames_module() { return from_import("engine.systems", "frames"); }
Ref resolve_module() { return from_import("engine.systems", "resolve"); }

void push_entry(PyObject* set);
void push_body(PyObject* set);

// _push_system_bodies(sys_id, system): resolve.map_of(system).bodies as
// (name, (x, y, z), radius) floats onto the travel's table ([] for no map).
void push_system_bodies(std::int64_t sys, PyObject* system) {
    // `from engine.systems import resolve`; resolve.map_of(system)
    Ref resolve = resolve_module();
    Ref m = own(PyObject_CallOneArg(attr(resolve.p, "map_of").p, system));
    Ref bodies = own(PyList_New(0));
    if (m.p != Py_None) {
        Ref seq = attr(m.p, "bodies");
        Ref it = own(PyObject_GetIter(seq.p));
        while (PyObject* raw = PyIter_Next(it.p)) {
            Ref b(raw);
            Ref name = attr(b.p, "name");
            Ref pos = attr(b.p, "position_gu");
            const Floats p = floats(pos.p);
            Ref t = own(PyTuple_New(static_cast<Py_ssize_t>(p.size())));
            for (std::size_t i = 0; i < p.size(); ++i)
                PyTuple_SET_ITEM(t.p, static_cast<Py_ssize_t>(i), own(PyFloat_FromDouble(p[i])).release());
            Ref radius = attr(b.p, "radius_gu");
            Ref r = own(PyFloat_FromDouble(float_of(radius.p)));
            Ref entry = own(PyTuple_Pack(3, name.p, t.p, r.p));
            if (PyList_Append(bodies.p, entry.p) < 0) throw py::error_already_set();
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    // The binding the deleted Python called translated every C++ failure of
    // its conversion (a position that is no 3-vector: py::value_error; a
    // name no str can be made of: py::cast_error) into the Python error the
    // row frame's `except Exception` catches: translated here, inside that
    // try, as pybind's dispatcher translated it (fix round 1, review X I-1).
    try {
        dauntless::host::travel::set_system_bodies(sys, bodies.p);
    } catch (py::error_already_set&) {
        throw;
    } catch (...) {
        ks::rethrow_as_python();
    }
}

// _push_row_frame(set, h): frames.frame_of(set) onto the Set row (its
// system's id and anchor, FRAME_OWN, or FRAME_UNRESOLVED with the raise
// logged once), then the set-manager membership.
void push_row_frame(PyObject* set, std::int64_t h) {
    std::int64_t sys = kFrameOwn;
    Floats anchor = kZero;
    try {
        // `_frames().frame_of(pSet)` (`from engine.systems import frames`)
        Ref frames = frames_module();
        Ref f = own(PyObject_CallOneArg(attr(frames.p, "frame_of").p, set));
        Ref k0 = item(attr(f.p, "key").p, 0);
        if (compare(k0.p, "system", Py_EQ)) {
            Ref k1 = item(attr(f.p, "key").p, 1);
            sys = system_id_of(k1.p);
            anchor = floats(attr(f.p, "anchor_gu").p);
            Ref k1b = item(attr(f.p, "key").p, 1);
            push_system_bodies(sys, k1b.p);
        } else {
            sys = kFrameOwn;
            anchor = kZero;
        }
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        sys = kFrameUnresolved;
        anchor = kZero;
        try {
            auto [name, text] = name_and_text(e);
            Ref key = own(PyTuple_Pack(3, nm("frame_of_raised"), name.p, text.p));
            Ref msg = own(PyUnicode_FromFormat(
                "frames.frame_of raised for a set (%U: %U): its row frame is unresolved, "
                "so every native frames reader refuses the set (the feeds count a `frames` "
                "skip, collisions native_collisions.frame_skips)",
                name.p, text.p));
            if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
        } catch (py::error_already_set& x) {
            ks::chain(x, e);
            throw;
        }
    }
    const cb::Vec3 a = vec3(anchor, "the row frame's anchor");
    mirror_write([&] { cb::mirror().set_system_frame(h, sys, a); });
    // Its set-manager membership (set_in_manager), for a row made while
    // the set is already in the manager.
    if (dauntless::host::set_index::member_push(set) < 0) throw py::error_already_set();
}

// _resolve_frame(set)'s answer.
enum class Found { kNone, kUnresolvable, kFrame };

struct Resolved {
    Ref system, prof;
    Floats anchor;
    Floats star;
};

// _resolve_frame(set): (system, Profile, anchor, star) as profile.locate
// resolves them for any object in the set; None (unmapped, unresolvable,
// no profile); _UNRESOLVABLE when the lookup raised.
Found resolve_frame(PyObject* set, Resolved* out) {
    // `from engine.systems import frames, resolve` (outside the try).
    Ref frames = frames_module();
    Ref resolve = resolve_module();
    try {
        Ref f = own(PyObject_CallOneArg(attr(frames.p, "frame_of").p, set));
        if (f.p == Py_None) return Found::kNone;
        Ref k0 = item(attr(f.p, "key").p, 0);
        if (compare(k0.p, "system", Py_NE)) return Found::kNone;
        Ref k1 = item(attr(f.p, "key").p, 1);
        Ref m = own(PyObject_CallOneArg(attr(resolve.p, "map_of").p, k1.p));
        if (m.p == Py_None) return Found::kNone;
        // next((b for b in m.bodies if b.orbits is None), None)
        Ref star;
        {
            Ref it = own(PyObject_GetIter(attr(m.p, "bodies").p));
            while (PyObject* raw = PyIter_Next(it.p)) {
                Ref b(raw);
                if (attr(b.p, "orbits").p == Py_None) {
                    star = std::move(b);
                    break;
                }
            }
            if (star.p == nullptr && PyErr_Occurred()) throw py::error_already_set();
        }
        if (star.p == nullptr) return Found::kNone;
        if (attr(m.p, "profile").p == Py_None) return Found::kNone;
        Floats anchor = floats(attr(f.p, "anchor_gu").p);
        // sx, sy, sz = star.position_gu
        Ref pos = attr(star.p, "position_gu");
        Ref it = own(PyObject_GetIter(pos.p));
        Ref xyz[3];
        for (int n = 0; n < 3; ++n) {
            xyz[n] = Ref(PyIter_Next(it.p));
            if (xyz[n].p == nullptr) {
                if (PyErr_Occurred()) throw py::error_already_set();
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected 3, got %d)",
                             n);
                throw py::error_already_set();
            }
        }
        Ref extra(PyIter_Next(it.p));
        if (extra.p != nullptr) {
            PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 3)");
            throw py::error_already_set();
        }
        if (PyErr_Occurred()) throw py::error_already_set();
        // return f.key[1], m.profile, anchor, (float(sx), float(sy), float(sz))
        Ref system = item(attr(f.p, "key").p, 1);
        Ref prof = attr(m.p, "profile");
        Floats star_at{float_of(xyz[0].p), float_of(xyz[1].p), float_of(xyz[2].p)};
        out->system = std::move(system);
        out->prof = std::move(prof);
        out->anchor = std::move(anchor);
        out->star = std::move(star_at);
        return Found::kFrame;
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return Found::kUnresolvable;  // the Python path re-raises it at use
    }
}

// The entry `system` keyed out of the profile table, its references
// returned (released by the caller, after the table is consistent).
std::optional<ProfileEntry> take_profile(PyObject* system) {
    const std::optional<std::size_t> i = find_key(st().profiles, system);
    if (!i) return std::nullopt;
    auto& v = st().profiles;
    ProfileEntry e = v[*i];
    v.erase(v.begin() + static_cast<std::ptrdiff_t>(*i));
    return e;
}

void release(ProfileEntry& e) {
    Py_XDECREF(e.system);
    Py_XDECREF(e.prof);
    e.system = e.prof = nullptr;
}

// The live sets of `system`'s list (`list(_profile_sets.get(system, ()))`),
// copied (NEW references) before any of them is pushed.
std::vector<Ref> live_sets(PyObject* system) {
    std::vector<Ref> out;
    const std::optional<std::size_t> i = find_key(st().lists, system);
    if (!i) return out;
    std::vector<Ref> refs;
    for (PyObject* wr : st().lists[*i].refs) refs.push_back(borrow(wr));
    for (const Ref& wr : refs) {
        Ref o = referent(wr.p);
        if (o.p != nullptr) out.push_back(std::move(o));
    }
    return out;
}

// _new_profile_row(system, prof, replaced): `system`'s Profile row for
// `prof` (REF_UNREPRESENTABLE when its rows cannot be represented); when an
// older row of the system is gone, every set pushed naming the system is
// pushed again, each finding the row registered here.
std::int64_t new_profile_row(PyObject* system, PyObject* prof, bool replaced) {
    // (A replace runs on the main thread only: its two callers -- the new
    // map object in profile_handle, the stale-row retry in push_body --
    // CHECK it before the old entry leaves, so before anything here is read
    // or written; CPA-53, fix round 1, review X m-3.)
    std::int64_t ph = kRefUnrepresentable;
    std::vector<cb::ProfileRow> rows;
    double full = 0.0;
    bool ok = true;
    try {
        // _profile_rows(prof): every row's (distance_gu, sensors,
        // radiation), then full_concealment.
        Ref it = own(PyObject_GetIter(attr(prof, "rows").p));
        while (PyObject* raw = PyIter_Next(it.p)) {
            Ref r(raw);
            const double d = float_of(attr(r.p, "distance_gu").p);
            const double s = float_of(attr(r.p, "sensors").p);
            const double x = float_of(attr(r.p, "radiation").p);
            rows.push_back({d, s, x});
        }
        if (PyErr_Occurred()) throw py::error_already_set();
        full = float_of(attr(prof, "full_concealment").p);
    } catch (py::error_already_set& e) {
        if (!(e.matches(PyExc_TypeError) || e.matches(PyExc_ValueError) ||
              e.matches(PyExc_OverflowError)))
            throw;
        ok = false;
    }
    if (ok) {
        mirror_write([&] { ph = cb::mirror().register_row(cb::Kind::Profile, -1, -1, -1, 0); });
        mirror_write([&] { cb::mirror().set_profile_rows(ph, std::move(rows), full); });
        // `_profiles[system] = (prof, ph)`: an entry the Python run since the
        // old one left (the rows' reads, unregister_handle) made is
        // OVERWRITTEN in its place, as the dict assignment did; else
        // appended (fix round 1, review X m-4).
        PyObject* key = Py_NewRef(system);
        PyObject* held = Py_NewRef(prof);
        std::vector<PyObject*> drop;
        const std::optional<std::size_t> at = find_key(st().profiles, system);
        if (at) {
            ProfileEntry& e = st().profiles[*at];
            drop.push_back(key);  // the dict keeps its first key object
            drop.push_back(e.prof);
            e.prof = held;
            e.h = ph;
        } else {
            st().profiles.push_back(ProfileEntry{key, held, ph});
        }
        for (PyObject* o : drop) Py_DECREF(o);
    }
    if (replaced) {
        st().replaces += 1;
        for (const Ref& other : live_sets(system)) push_body(other.p);
    }
    return ph;
}

// _profile_handle(system, prof): the system's Profile row, registered at
// first use; a new map object replaces it (the old row's free recorded:
// THE DRAIN's defer_free, its C -- combat_drain.h; T20 slice 20-F2: no
// longer native_combat.unregister_handle by name).
std::int64_t profile_handle(PyObject* system, PyObject* prof) {
    {
        const std::optional<std::size_t> i = find_key(st().profiles, system);
        if (i && st().profiles[*i].prof == prof) return st().profiles[*i].h;
        // A replace: the main-thread CHECK before the old entry leaves and
        // its free is recorded (CPA-53; fix round 1, review X m-3).
        if (i) main_only("push_set_frame");
    }
    std::optional<ProfileEntry> ent = take_profile(system);
    if (!ent) return new_profile_row(system, prof, false);
    // `ent` (the local) holds the old entry until the function returns.
    struct Hold {
        ProfileEntry e;
        ~Hold() { release(e); }
    } hold{*ent};
    if (dauntless::host::combat_drain::defer_free(hold.e.h, -1, -1) < 0)
        throw py::error_already_set();
    return new_profile_row(system, prof, true);
}

// `sets.add(set)` into `system`'s list (made when absent): one weak entry
// per set, by identity; dead entries dropped.
void add_to_list(PyObject* system, PyObject* set) {
    if (!find_key(st().lists, system))
        st().lists.push_back(SetList{Py_NewRef(system), {}});
    // The weak reference is made before the list is touched (an
    // allocation may collect, and a collection may write the tables).
    PyObject* wr = PyWeakref_NewRef(set, nullptr);
    if (wr == nullptr) throw py::error_already_set();
    const std::optional<std::size_t> i = find_key(st().lists, system);
    if (!i) {  // a collection's callback cleared the tables meanwhile
        st().lists.push_back(SetList{Py_NewRef(system), {wr}});
        return;
    }
    std::vector<PyObject*> drop;
    std::vector<PyObject*>& refs = st().lists[*i].refs;
    bool present = false;
    for (std::size_t k = 0; k < refs.size();) {
#if PY_VERSION_HEX >= 0x030D0000
        PyObject* o = nullptr;
        if (PyWeakref_GetRef(refs[k], &o) < 0) PyErr_Clear();
        const bool dead = o == nullptr;
        const bool same = o == set;
        Py_XDECREF(o);  // the set itself is alive (the caller holds it)
#else
        PyObject* o = PyWeakref_GetObject(refs[k]);
        const bool dead = o == nullptr || o == Py_None;
        const bool same = o == set;
#endif
        if (dead) {
            drop.push_back(refs[k]);
            refs.erase(refs.begin() + static_cast<std::ptrdiff_t>(k));
            continue;
        }
        if (same) present = true;
        ++k;
    }
    if (present)
        drop.push_back(wr);
    else
        refs.push_back(wr);
    for (PyObject* o : drop) Py_DECREF(o);
}

// The set's resolved profile frame onto its row.
void write_frame(std::int64_t h, std::int64_t ph, const Floats& anchor, const Floats& star) {
    const cb::Vec3 a = vec3(anchor, "the profile frame's anchor");
    const cb::Vec3 s = vec3(star, "the profile frame's star");
    mirror_write([&] { cb::mirror().set_frame(h, ph, a, s); });
}

// push_set_frame's body (the main thread's).
void push_body(PyObject* set) {
    st().pushes += 1;
    const std::int64_t h = dauntless::host::native_base::handle_of(set);
    if (h < 0) return;
    push_row_frame(set, h);
    Resolved r;
    const Found found = resolve_frame(set, &r);
    if (found == Found::kNone) {
        write_frame(h, kRefNone, kZero, kZero);
        return;
    }
    if (found == Found::kUnresolvable) {
        write_frame(h, kRefUnrepresentable, kZero, kZero);
        return;
    }
    std::int64_t ph = profile_handle(r.system.p, r.prof.p);
    try {
        write_frame(h, ph, r.anchor, r.star);
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_ValueError)) throw;
        if (!(ph >= 0 && cb::mirror().valid(h))) throw;  // the set's own handle is stale
        // The profile row is the stale one (freed under it): a replace,
        // every other set of the system pushed again too.
        try {
            // The main-thread CHECK before the entry leaves (CPA-53).
            main_only("push_set_frame");
            std::optional<ProfileEntry> gone = take_profile(r.system.p);
            if (gone) release(*gone);
            ph = new_profile_row(r.system.p, r.prof.p, true);
            write_frame(h, ph, r.anchor, r.star);
        } catch (py::error_already_set& x) {
            ks::chain(x, e);
            throw;
        }
    }
    add_to_list(r.system.p, set);
}

// The off-main record's replay (THE OFF-MAIN QUEUE's Call record): the
// drain calls it on the main thread with (owner, None).
PyObject* replay_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    return ks::boundary([&]() -> PyObject* {
        if (nargs != 2) {
            PyErr_SetString(PyExc_TypeError, "push_set_frame(owner, arg)");
            return nullptr;
        }
        push_entry(args[0]);
        Py_RETURN_NONE;
    });
}

PyMethodDef g_replay_def = {"push_set_frame", cxx_errors::meth<&replay_fn>(), METH_FASTCALL,
                            "THE OFF-MAIN QUEUE's replay of a set's frame push (set_frames.h)."};

PyObject* replay_callable() {
    static PyObject* fn = [] {
        PyObject* f = PyCFunction_NewEx(&g_replay_def, nullptr, nullptr);
        if (f == nullptr) throw py::error_already_set();
        return f;  // held for the process
    }();
    return fn;
}

// push_set_frame(set): THE MAIN-THREAD RULE FIRST -- off the main thread
// ONE Call record queued (the set held weakly) and nothing written; on it,
// the body.
void push_entry(PyObject* set) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0 && set != Py_None) {
        if (dauntless::host::offmain_queue::defer_call(set, replay_callable(), Py_None,
                                                       "push_set_frame") < 0)
            throw py::error_already_set();
        st().queued += 1;
        return;
    }
    push_body(set);
}

// repush_set_frames(): every live Set row's frame pushed again (nothing
// before configure(): THE LIVE FLAG, row_register.h; T20 slice 20-Z).
void repush() {
    main_only("repush_set_frames");
    if (!dauntless::host::row_register::live()) return;
    st().repushes += 1;
    Ref rows = own(dauntless::host::rowobj::live_list());
    const Py_ssize_t n = PyList_GET_SIZE(rows.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* pair = PyList_GET_ITEM(rows.p, i);  // the list holds it
        Ref keep = borrow(pair);
        const long long h = PyLong_AsLongLong(PyTuple_GET_ITEM(keep.p, 0));
        if (h == -1 && PyErr_Occurred()) throw py::error_already_set();
        if (cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Set)))
            push_entry(PyTuple_GET_ITEM(keep.p, 1));
    }
}

// forget_rows' clear: both tables emptied, their references released after.
void forget() {
    main_only("set_frames_forget");
    State& s = st();
    std::vector<PyObject*> drop;
    for (ProfileEntry& e : s.profiles) {
        drop.push_back(e.system);
        drop.push_back(e.prof);
    }
    for (SetList& l : s.lists) {
        drop.push_back(l.system);
        for (PyObject* wr : l.refs) drop.push_back(wr);
    }
    s.profiles.clear();
    s.lists.clear();
    for (PyObject* o : drop) Py_DECREF(o);
}

// test_profiles(detail)'s read: the tables copied before anything is
// allocated (CPA-66).
py::object read_profiles(bool detail) {
    State& s = st();
    struct P {
        Ref system, prof;
        std::int64_t h;
    };
    std::vector<P> profiles;
    profiles.reserve(s.profiles.size());
    for (const ProfileEntry& e : s.profiles)
        profiles.push_back(P{borrow(e.system), borrow(e.prof), e.h});
    std::vector<std::pair<Ref, std::vector<Ref>>> lists;
    if (detail) {
        lists.reserve(s.lists.size());
        for (const SetList& l : s.lists) {
            std::vector<Ref> refs;
            refs.reserve(l.refs.size());
            for (PyObject* wr : l.refs) refs.push_back(borrow(wr));
            lists.emplace_back(borrow(l.system), std::move(refs));
        }
    }
    // Python objects from here.
    py::dict d_profiles;
    for (const P& p : profiles) {
        py::object key = py::reinterpret_borrow<py::object>(p.system.p);
        if (detail)
            d_profiles[key] =
                py::make_tuple(py::reinterpret_borrow<py::object>(p.prof.p), py::int_(p.h));
        else
            d_profiles[key] = py::int_(p.h);
    }
    if (!detail) return std::move(d_profiles);
    py::dict d_sets;
    for (auto& [system, refs] : lists) {
        py::list live;
        for (const Ref& wr : refs) {
            Ref o = referent(wr.p);
            if (o.p != nullptr) live.append(py::reinterpret_borrow<py::object>(o.p));
        }
        d_sets[py::reinterpret_borrow<py::object>(system.p)] = live;
    }
    py::dict out;
    out["profiles"] = d_profiles;
    out["sets"] = d_sets;
    return std::move(out);
}

}  // namespace

PyObject* system_named(std::int64_t profile) {
    for (const ProfileEntry& e : st().profiles)
        if (e.h == profile) return e.system;
    return nullptr;
}

std::int64_t profile_of(PyObject* system) {
    const std::optional<std::size_t> i = find_key(st().profiles, system);
    return i ? st().profiles[*i].h : kRefNone;
}

void install(py::module_& m) {
    m.attr("FRAME_OWN") = py::int_(kFrameOwn);
    m.attr("FRAME_UNRESOLVED") = py::int_(kFrameUnresolved);
    m.def("set_frame_push", [](py::handle set) { push_entry(set.ptr()); }, py::arg("set"),
          "native_combat.push_set_frame (its alias): the set's frames.frame_of and its RESOLVED "
          "profile frame onto its row (set_frames.h). Off the main thread ONE record is queued "
          "for the drain (label \"push_set_frame\") and nothing is written.");
    m.def("set_frames_repush", [] { repush(); },
          "native_combat.repush_set_frames (its alias): every live Set row's frame pushed "
          "again (resolve.reset_cache). The main thread only.");
    m.def("set_frames_forget", [] { forget(); },
          "forget_rows' clear: THE PROFILE TABLE and THE SET LISTS emptied (the next set "
          "push registers its system's row afresh). The main thread only.");
    m.def("test_profiles", [](bool detail) { return read_profiles(detail); },
          py::arg("detail") = false,
          "TEST-ONLY: THE PROFILE TABLE {system: Profile row handle}, read before any Python "
          "runs; detail: {\"profiles\": {system: (Profile, handle)}, \"sets\": {system: [the "
          "live sets of its list]}}.");
    m.def("test_set_frame_counts",
          [] {
              const State& s = st();
              const std::uint64_t pushes = s.pushes, replaces = s.replaces,
                                  repushes = s.repushes, queued = s.queued;
              py::dict d;
              d["pushes"] = pushes;
              d["replaces"] = replaces;
              d["repushes"] = repushes;
              d["queued"] = queued;
              return d;
          },
          "TEST-ONLY: {pushes, replaces, repushes, queued}: push_set_frame's bodies run, the "
          "profile replaces' re-pushes, repush_set_frames' passes and the records queued off "
          "the main thread, since the process began (compare deltas).");
}

int push_set_frame_c(PyObject* set) {
    try {
        push_entry(set);
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace dauntless::host::set_frames
