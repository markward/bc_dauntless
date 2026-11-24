// native/src/host/sensor_contacts_native.cc
//
// The contact manager's state and its small entries
// (sensor_contacts_native.h has the contract).
#include "sensor_contacts_native.h"

#include "callout.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "dev_log.h"
#include "event_bus.h"
#include "method_table.h"
#include "objects_native.h"
#include "sensor_queries.h"
#include "store_offmain.h"

#include <algorithm>
#include <cstring>
#include <vector>

namespace dauntless::host::sensor_contacts {

namespace {

class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// ── The state ───────────────────────────────────────────────────────────────

// One entry: the object's address (never dereferenced), the callback-less
// weak reference that says whether it is still that object (owned), and
// the table's value (`a`: a game time; `b`: a flag; pending uses both).
struct Slot {
    PyObject* key;
    PyObject* wr;
    double a;
    bool b;
};
using Table = std::vector<Slot>;

struct State {
    Table near_band, far_band, pending, concealed_since, scanned_at, shown_real;
    bool has_next_sweep = false;
    double next_sweep = 0.0;
    // Three states: !player_recorded (never recorded); recorded with a weak
    // reference that answers (alive); recorded with one that does not, or
    // with none (dead: the drop seam).
    bool player_recorded = false;
    PyObject* player_wr = nullptr;
};

// Made at first use, never freed (one interpreter per process).
State& st() {
    static auto* s = new State();
    return *s;
}

// What `wr` refers to now: a NEW reference, or nullptr (dead). No error is
// left set; no Python runs.
PyObject* referent(PyObject* wr) {
#if PY_VERSION_HEX >= 0x030D0000
    PyObject* o = nullptr;
    if (PyWeakref_GetRef(wr, &o) < 0) PyErr_Clear();
    return o;
#else
    PyObject* o = PyWeakref_GetObject(wr);  // borrowed; None when dead
    if (o == nullptr) {
        PyErr_Clear();
        return nullptr;
    }
    return o == Py_None ? nullptr : Py_NewRef(o);
#endif
}

// `s` is `obj`'s entry: the address AND a weak reference still answering
// that object (an address reused by a new object has a dead one). The
// caller holds `obj`, so the reference taken and given back here is never
// the last.
bool is_entry_of(const Slot& s, PyObject* obj) {
    if (s.key != obj) return false;
    PyObject* o = referent(s.wr);
    const bool same = o == obj;
    Py_XDECREF(o);
    return same;
}

// The index of obj's entry, or -1. Runs no Python.
Py_ssize_t find(const Table& t, PyObject* obj) {
    for (std::size_t i = 0; i < t.size(); ++i)
        if (is_entry_of(t[i], obj)) return static_cast<Py_ssize_t>(i);
    return -1;
}

// The entries of dead objects, out. A plain weak reference's release runs
// no Python (no callback), so the table is not touched under it.
void purge(Table& t) {
    t.erase(std::remove_if(t.begin(), t.end(),
                           [](const Slot& s) {
                               PyObject* o = referent(s.wr);
                               if (o != nullptr) {
                                   Py_DECREF(o);  // held elsewhere: it was alive
                                   return false;
                               }
                               Py_DECREF(s.wr);
                               return true;
                           }),
            t.end());
}

// t[obj] = (a, b): an entry already there keeps its place. 0, or -1 (an
// object no weak reference can be made to: TypeError).
int put(Table State::*which, PyObject* obj, double a, bool b) {
    {
        Table& t = st().*which;
        const Py_ssize_t i = find(t, obj);
        if (i >= 0) {
            t[i].a = a;
            t[i].b = b;
            return 0;
        }
    }
    // Making the weak reference allocates, so a collection (and through it
    // any Python) can run here: the table is read again after it.
    PyObject* wr = PyWeakref_NewRef(obj, nullptr);
    if (wr == nullptr) return -1;
    Table& t = st().*which;
    const Py_ssize_t i = find(t, obj);
    if (i >= 0) {
        t[i].a = a;
        t[i].b = b;
        Py_DECREF(wr);
        return 0;
    }
    purge(t);
    try {
        t.push_back(Slot{obj, wr, a, b});
    } catch (...) {
        Py_DECREF(wr);
        cxx_errors::set_from_current();
        return -1;
    }
    return 0;
}

// obj's entry, out (nothing when there is none).
void drop(Table State::*which, PyObject* obj) {
    Table& t = st().*which;
    const Py_ssize_t i = find(t, obj);
    if (i < 0) return;
    PyObject* wr = t[i].wr;
    t.erase(t.begin() + i);
    Py_DECREF(wr);
}

void clear(Table& t) {
    for (const Slot& s : t) Py_DECREF(s.wr);
    t.clear();
}

void clear_continuity() {
    State& s = st();
    clear(s.concealed_since);
    clear(s.scanned_at);
    clear(s.shown_real);
}

void wipe_tables() {
    State& s = st();
    clear(s.near_band);
    clear(s.far_band);
    clear(s.pending);
    clear_continuity();
    s.has_next_sweep = false;
}

void do_reset() {
    wipe_tables();
    State& s = st();
    s.player_recorded = false;
    PyObject* wr = s.player_wr;
    s.player_wr = nullptr;
    Py_XDECREF(wr);
}

// The recorded player now: a NEW reference, or nullptr (never recorded, or
// dead).
PyObject* recorded_player() {
    const State& s = st();
    if (!s.player_recorded || s.player_wr == nullptr) return nullptr;
    return referent(s.player_wr);
}

// A live entry, held: what a readback builds its containers from.
struct Live {
    PyObject* obj;  // owned
    double a;
    bool b;
};

struct LiveList {
    std::vector<Live> v;
    LiveList() = default;
    LiveList(const LiveList&) = delete;
    LiveList& operator=(const LiveList&) = delete;
    ~LiveList() {
        for (Live& l : v) Py_DECREF(l.obj);
    }
};

// The live entries of `t`, in order, strongly held (no Python runs while
// the table is walked). 0, or -1.
int snapshot(const Table& t, LiveList* out) {
    try {
        out->v.reserve(t.size());
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    for (const Slot& s : t) {
        PyObject* o = referent(s.wr);
        if (o != nullptr) out->v.push_back(Live{o, s.a, s.b});  // reserved: no throw
    }
    return 0;
}

// ── Helpers ─────────────────────────────────────────────────────────────────

// The thread FIRST: nothing read, nothing written. 0, or -1.
int main_only(const char* door) {
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    if (on == 0) {
        PyErr_Format(PyExc_RuntimeError,
                     "%s: off the main thread (native_combat._MAIN_IDENT)", door);
        return -1;
    }
    return 0;
}

// The error pending is an Exception (not a KeyboardInterrupt / SystemExit):
// cleared, true. Else left pending, false.
bool swallow_exception() {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return false;
    PyErr_Clear();
    return true;
}

// `except Exception as e: dev_mode.log_swallowed(what, e)` for the pending
// error: an Exception is taken and logged by the C log (dev_log.h; no
// lookup), 0. Anything else is left pending, -1 (as the logger's own error).
int log_swallowed(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *e, *tb;
    PyErr_Fetch(&t, &e, &tb);
    PyErr_NormalizeException(&t, &e, &tb);
    if (tb != nullptr) PyException_SetTraceback(e, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    PyObject* w = PyUnicode_FromString(what);
    const int rc = w == nullptr ? -1 : dev_log::log_swallowed(w, e);
    Py_XDECREF(w);
    Py_DECREF(e);
    return rc;
}

// `obj.<name>(*args)` by the C function of obj's real class (a patch, an
// override and an instance attribute are never consulted). *found is false
// (and nullptr returned with NO error) when no App class on obj's MRO
// declares `name`. Else NEW, or nullptr with the error (a C++ exception of
// the body translated as its binding would).
PyObject* fixed(PyObject* obj, const char* name, PyObject* const* args, Py_ssize_t nargs,
                bool* found) {
    try {
        const method_table::Entry* e = method_table::resolve_fixed(obj, name);
        *found = e != nullptr;
        if (e == nullptr) return nullptr;
        return method_table::call_fixed(*e, obj, args, nargs);
    } catch (...) {
        *found = true;
        cxx_errors::set_from_current();
        return nullptr;
    }
}

// `o` is a ShipClass by its real type: the first class on its MRO that
// declares GetSensorSubsystem is the one ships.def's rows are installed on.
// 1 / 0, or -1.
int is_ship(PyObject* o) {
    try {
        return method_table::resolve_fixed(o, "GetSensorSubsystem") != nullptr ? 1 : 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

int no_record(const char* who, PyObject* o) {
    PyErr_Format(PyExc_RuntimeError, "sensor_contacts.%s: no native record (%s)", who,
                 Py_TYPE(o)->tp_name);
    return -1;
}

// A `sensors` argument that is no SensorSubsystem (the header's REAL
// TYPES): the COUNTED refusal (Ruling CPA-54; sensor_queries.h, one
// python_rowless, the thread first). 0: counted, the caller answers "not
// known"; -1: the RuntimeError of an off-main caller, which every caller
// treats as the Python's `except Exception` did a raise.
int refuse_sensors() { return sensor_queries::count_rowless_refusal(); }

// `sensors.IsObjectKnown(obj)` as a truth: 1 / 0, or -1. A `sensors` that
// is no SensorSubsystem knows nothing, counted (refuse_sensors).
int known(PyObject* sensors, PyObject* obj) {
    bool found = false;
    Ref r(fixed(sensors, "IsObjectKnown", &obj, 1, &found));
    if (!found) return refuse_sensors();
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

// float(x): 0 with *out, or -1.
int as_float(PyObject* x, double* out) {
    Ref f(PyNumber_Float(x));
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// `_now() if now_gt is None else float(now_gt)`.
int time_of(PyObject* now_gt, double* out) {
    if (now_gt == Py_None) return sensor_queries::occ_now(out);
    return as_float(now_gt, out);
}

// A Python signature (sensor_queries.cc's parse, the same messages): `n`
// parameters, the first `max_pos` positional-or-keyword, the first
// `required` without a default. out[i] is borrowed; Py_None where absent.
int parse(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          const char* const* params, int n, int max_pos, int required, PyObject** out) {
    for (int i = 0; i < n; ++i) out[i] = nullptr;
    if (nargs > max_pos) {
        PyErr_Format(PyExc_TypeError, "%s() takes %d positional argument%s but %zd were given",
                     fn, max_pos, max_pos == 1 ? "" : "s", nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) out[i] = args[i];
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* key = PyTuple_GET_ITEM(kwnames, k);
        int found = -1;
        for (int i = 0; i < n && found < 0; ++i)
            if (PyUnicode_CompareWithASCIIString(key, params[i]) == 0) found = i;
        if (found < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", fn,
                         key);
            return -1;
        }
        if (out[found] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", fn, key);
            return -1;
        }
        out[found] = args[nargs + k];
    }
    for (int i = 0; i < required; ++i) {
        if (out[i] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", fn, params[i]);
            return -1;
        }
    }
    for (int i = 0; i < n; ++i)
        if (out[i] == nullptr) out[i] = Py_None;
    return 0;
}

}  // namespace

// ── The C bodies ────────────────────────────────────────────────────────────

PyObject* current_player() {
    Ref game(callout::call_mod("engine.core.game", "Game_GetCurrentGame", {}));
    if (!game) return swallow_exception() ? Py_NewRef(Py_None) : nullptr;
    if (game.get() == Py_None) Py_RETURN_NONE;
    PyObject* get = callout::name("GetPlayer");
    PyObject* player = get != nullptr ? PyObject_CallMethodNoArgs(game.get(), get) : nullptr;
    if (player == nullptr) return swallow_exception() ? Py_NewRef(Py_None) : nullptr;
    return player;
}

PyObject* sensors_of(PyObject* ship) {
    if (ship == Py_None) Py_RETURN_NONE;
    bool found = false;
    PyObject* sensors = fixed(ship, "GetSensorSubsystem", nullptr, 0, &found);
    if (found) return sensors;
    if (objects::is_object_class(ship) == 1) Py_RETURN_NONE;  // a planet: no sensors
    no_record("_sensors_of", ship);
    return nullptr;
}

PyObject* shows_identity(PyObject* obj, PyObject* now_gt, PyObject* sensors,
                         PyObject* concealment) {
    if (obj == Py_None) Py_RETURN_FALSE;
    Ref own;
    if (sensors == Py_None) {
        Ref player(current_player());
        if (!player) return nullptr;
        own.reset(sensors_of(player.get()));
        if (!own) return nullptr;
        sensors = own.get();
    }
    if (sensors == Py_None) Py_RETURN_FALSE;
    const int k = known(sensors, obj);
    if (k < 0 && !swallow_exception()) return nullptr;
    if (k <= 0) Py_RETURN_FALSE;
    const int ship = is_ship(obj);  // _has_signature: only a ship has one
    if (ship < 0) return nullptr;
    if (ship == 0) Py_RETURN_TRUE;
    {
        Ref medium(callout::mod_attr("engine.appc.sensor_media", "medium_unknown"));
        PyObject* kw = callout::name("concealment");
        Ref kwnames(medium && kw != nullptr ? PyTuple_Pack(1, kw) : nullptr);
        if (!kwnames) return nullptr;
        PyObject* const argv[2] = {obj, concealment};
        Ref unknown(PyObject_Vectorcall(medium.get(), argv, 1, kwnames.get()));
        if (!unknown) return nullptr;
        const int t = PyObject_IsTrue(unknown.get());
        if (t < 0) return nullptr;
        if (t == 0) Py_RETURN_TRUE;
    }
    // The glimpse: read now (the medium's answer ran Python), by value.
    double scanned;
    {
        const Table& t = st().scanned_at;
        const Py_ssize_t i = find(t, obj);
        if (i < 0) Py_RETURN_FALSE;
        scanned = t[i].a;
    }
    double now;
    if (time_of(now_gt, &now) < 0) return nullptr;
    PyObject* dial_name = callout::name("continuity_window_s");
    if (dial_name == nullptr) return nullptr;
    Ref window(callout::call_mod("engine.appc.sensor_dials", "get", {dial_name}));
    if (!window) return nullptr;
    Ref since(PyFloat_FromDouble(now - scanned));
    if (!since) return nullptr;
    return PyObject_RichCompare(since.get(), window.get(), Py_LT);
}

// Arm a scan identification of `obj` (IdentifyObject / ScanAllObjects). It
// commits when due unless a major rock blocks the line then. The earlier
// due time is kept when one is already pending. Nothing for an object that
// already shows its identity; a KNOWN contact reading Unknown in a medium is
// armed again, and its commit restarts the glimpse.
int schedule_scan(PyObject* obj, PyObject* delay_s, PyObject* now_gt) {
    if (main_only("sensor_contacts_schedule_scan") < 0) return -1;
    if (obj == Py_None) return 0;
    {
        Ref shown(shows_identity(obj, Py_None, Py_None, Py_None));
        if (!shown) return -1;
        const int t = PyObject_IsTrue(shown.get());
        if (t != 0) return t < 0 ? -1 : 0;
    }
    double now, delay;
    if (time_of(now_gt, &now) < 0 || as_float(delay_s, &delay) < 0) return -1;
    double due = now + delay;
    {
        // min(t, prior[0]): the first wins a tie.
        const Table& t = st().pending;
        const Py_ssize_t i = find(t, obj);
        if (i >= 0 && t[i].a < due) due = t[i].a;
    }
    return put(&State::pending, obj, due, true);
}

namespace {

// The player-only half of the commit: `if sensors.GetParentShip() is
// current_player(): rename_on_identify(obj); release(obj)` (rename THEN
// release: Science's ShipIdentified de-dupes the Scan Object button by the
// REAL name, so the placeholder button must carry it before the event).
// 0, or -1 with the error (the caller's swallow).
int rename_and_release(PyObject* sensors, PyObject* obj) {
    bool found = false;
    Ref owner(fixed(sensors, "GetParentShip", nullptr, 0, &found));
    if (!found) no_record("_identify_one", sensors);
    if (!owner) return -1;
    Ref player(current_player());
    if (!player) return -1;
    if (owner.get() != player.get()) return 0;
    Ref renamed(
        callout::call_mod("engine.appc.science_scan_labels", "rename_on_identify", {obj}));
    if (!renamed) return -1;
    Ref released(callout::call_mod("engine.appc.unknown_labels", "release", {obj}));
    return released ? 0 : -1;
}

// evt = App.TGEvent_Create(); evt.SetEventType(App.ET_SENSORS_SHIP_IDENTIFIED);
// evt.SetDestination(obj); App.g_kEventManager.AddEvent(evt) -- the event
// and its setters are engine Python (by name, at this call); the post is
// the C AddEvent (event_bus.h). 0, or -1 with the error.
int post_identified(PyObject* obj) {
    Ref evt(callout::call_mod("App", "TGEvent_Create", {}));
    if (!evt) return -1;
    Ref et(callout::mod_attr("App", "ET_SENSORS_SHIP_IDENTIFIED"));
    if (!et) return -1;
    PyObject* set_type = callout::name("SetEventType");
    PyObject* set_dest = callout::name("SetDestination");
    if (set_type == nullptr || set_dest == nullptr) return -1;
    Ref typed(PyObject_CallMethodOneArg(evt.get(), set_type, et.get()));
    if (!typed) return -1;
    Ref aimed(PyObject_CallMethodOneArg(evt.get(), set_dest, obj));
    if (!aimed) return -1;
    Ref em(callout::mod_attr("App", "g_kEventManager"));
    if (!em) return -1;
    try {
        Ref posted(event_bus::post(em.get(), evt.get()));
        return posted ? 0 : -1;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace

// THE COMMIT (sensor_identification._identify_one). Nothing of the manager
// or of a record is held here: every step asks `sensors` again, so a
// callout or the synchronous post that comes back into the manager, moves
// the rows or swaps the player is safe.
int identify_one(PyObject* sensors, PyObject* obj) {
    if (main_only("sensor_contacts_identify_one") < 0) return -1;
    if (sensors == Py_None || obj == Py_None) return 0;
    bool found = false;
    {
        // `try: if sensors.IsObjectKnown(obj): return False; except
        // Exception: return False` (what is no sensor array has no
        // record: the counted refusal, the same False).
        Ref k(fixed(sensors, "IsObjectKnown", &obj, 1, &found));
        if (!found) return refuse_sensors() < 0 ? -1 : 0;  // counted (CPA-54)
        const int t = k ? PyObject_IsTrue(k.get()) : -1;
        if (t < 0) return swallow_exception() ? 0 : -1;
        if (t != 0) return 0;
    }
    {
        // The display name before the contact gets a Hail button / target
        // row (objects made after the mission-load batch pass).
        Ref named(callout::call_mod("engine.appc.display_names", "apply_display_name", {obj}));
        if (!named && log_swallowed("identify display-name") < 0) return -1;
    }
    {
        Ref added(fixed(sensors, "AddKnownObject", &obj, 1, &found));
        if (!found) no_record("_identify_one", sensors);
        if (!added) return -1;
    }
    {
        // The row's caption must not trail the reticle's shows_identity.
        PyObject* why = callout::name("identified");
        if (why == nullptr) return -1;
        Ref marked(callout::call_mod("engine.appc.contact_refresh", "mark_dirty", {why}));
        if (!marked) return -1;
    }
    if (rename_and_release(sensors, obj) < 0 &&
        log_swallowed("identify unknown-label rename") < 0)
        return -1;
    if (post_identified(obj) < 0 && log_swallowed("sensor identify broadcast") < 0) return -1;
    return 1;
}

namespace {

// ── The entries ─────────────────────────────────────────────────────────────

PyObject* py_reset(PyObject*, PyObject*) {
    if (main_only("sensor_contacts_reset") < 0) return nullptr;
    do_reset();
    Py_RETURN_NONE;
}

PyObject* py_is_pending(PyObject*, PyObject* obj) {
    return PyBool_FromLong(find(st().pending, obj) >= 0);
}

PyObject* py_current_player(PyObject*, PyObject*) { return current_player(); }

PyObject* py_sensors_of(PyObject*, PyObject* ship) { return sensors_of(ship); }

PyObject* py_player_knows(PyObject*, PyObject* obj) {
    Ref player(current_player());
    if (!player) return nullptr;
    Ref sensors(sensors_of(player.get()));
    if (!sensors) return nullptr;
    if (sensors.get() == Py_None || obj == Py_None) Py_RETURN_FALSE;
    const int k = known(sensors.get(), obj);
    if (k < 0 && !swallow_exception()) return nullptr;
    return PyBool_FromLong(k > 0);
}

PyObject* py_shows_identity(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    static const char* const params[] = {"obj", "now_gt", "sensors", "concealment"};
    PyObject* a[4];
    if (parse("shows_identity", args, nargs, kwnames, params, 4, 3, 1, a) < 0) return nullptr;
    return shows_identity(a[0], a[1], a[2], a[3]);
}

PyObject* py_concealed_since(PyObject*, PyObject* obj) {
    // `_concealed_since.get(obj)` made a weak reference first: an object
    // that cannot have one is a TypeError (CPython's own message). Making
    // it can run a collection: the table is read after.
    Ref probe(PyWeakref_NewRef(obj, nullptr));
    if (!probe) return nullptr;
    const Table& t = st().concealed_since;
    const Py_ssize_t i = find(t, obj);
    if (i < 0) Py_RETURN_NONE;
    return PyFloat_FromDouble(t[i].a);
}

PyObject* py_schedule_scan(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    if (main_only("sensor_contacts_schedule_scan") < 0) return nullptr;
    static const char* const params[] = {"obj", "delay_s", "now_gt"};
    PyObject* a[3];
    if (parse("schedule_scan", args, nargs, kwnames, params, 3, 3, 2, a) < 0) return nullptr;
    if (schedule_scan(a[0], a[1], a[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_identify_one(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (main_only("sensor_contacts_identify_one") < 0) return nullptr;
    static const char* const params[] = {"sensors", "obj"};
    PyObject* a[2];
    if (parse("_identify_one", args, nargs, kwnames, params, 2, 2, 2, a) < 0) return nullptr;
    const int rc = identify_one(a[0], a[1]);
    if (rc < 0) return nullptr;
    return PyBool_FromLong(rc);
}

// on_exited_set(pSet, obj): called by SetClass after the ET_EXITED_SET
// broadcast (so Science's ExitedSet has already found the placeholder
// button). Every set calls it, the bridge set included, so `obj` may be a
// set member that can never be a contact (the bridge model's
// BridgeObjectClass has no ObjID); anything that can be identified (a ship,
// a planet, whatever the SDK hands ForceObjectIdentified) is an
// ObjectClass. A contact leaving is purged and forgotten; the player
// leaving its set wipes the lot (BC HandleExitSet).
//
// Each by-name call can run Python that comes back into the manager: every
// table step after one is a fresh lookup.
PyObject* py_on_exited_set(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    if (main_only("sensor_contacts_on_exited_set") < 0) return nullptr;
    static const char* const params[] = {"pSet", "obj"};
    PyObject* a[2];
    if (parse("on_exited_set", args, nargs, kwnames, params, 2, 2, 2, a) < 0) return nullptr;
    PyObject* obj = a[1];
    if (objects::is_object_class(obj) != 1) Py_RETURN_NONE;
    PyObject* why = callout::name("exited_set");
    if (why == nullptr) return nullptr;
    Ref marked(callout::call_mod("engine.appc.contact_refresh", "mark_dirty", {why}));
    if (!marked) return nullptr;
    drop(&State::near_band, obj);
    drop(&State::far_band, obj);
    drop(&State::pending, obj);
    drop(&State::concealed_since, obj);
    drop(&State::scanned_at, obj);
    drop(&State::shown_real, obj);
    Ref released(callout::call_mod("engine.appc.unknown_labels", "release", {obj}));
    if (!released) return nullptr;
    Ref player(current_player());
    if (!player) return nullptr;
    Ref sensors(sensors_of(player.get()));
    if (!sensors) return nullptr;
    bool found = true;
    Ref done;
    if (obj == player.get()) {
        do_reset();
        Ref labels(callout::call_mod("engine.appc.unknown_labels", "reset", {}));
        if (!labels) return nullptr;
        if (sensors.get() == Py_None) Py_RETURN_NONE;
        done.reset(fixed(sensors.get(), "_forget_known_objects", nullptr, 0, &found));
    } else {
        if (sensors.get() == Py_None) Py_RETURN_NONE;
        done.reset(fixed(sensors.get(), "RemoveKnownObject", &obj, 1, &found));
    }
    if (!found) no_record("on_exited_set", sensors.get());
    if (!done) return nullptr;
    Py_RETURN_NONE;
}

// _sync_player(player): a different player ship starts a clean manager (BC
// HandleSetPlayer).
//
// The state is wiped only when a PREVIOUS player was recorded and differs
// from the new one. With none recorded (first sight, or right after
// reset()) the new player is recorded and pending is left alone: a scan
// scheduled before the manager's first tick (IdentifyObject calling
// schedule_scan) must still commit when due, not be cancelled by the first
// tick that sees it.
//
// A RECORDED player that no longer answers `player` is a swap too, also
// when it is dead (the old player was collected): "never recorded" is the
// ONLY state that skips the wipe. Reading a dead record as "first sight"
// kept the dead player's near / far membership across the swap, and the
// new player's sweep saw no crossing to post.
PyObject* py_sync_player(PyObject*, PyObject* player) {
    if (main_only("sensor_contacts_sync_player") < 0) return nullptr;
    if (!st().player_recorded) {
        if (player == Py_None) Py_RETURN_NONE;
        PyObject* wr = PyWeakref_NewRef(player, nullptr);  // can run a collection
        if (wr == nullptr) return nullptr;
        State& s = st();
        PyObject* old = s.player_wr;
        s.player_wr = wr;
        s.player_recorded = true;
        Py_XDECREF(old);
        Py_RETURN_NONE;
    }
    {
        // `_player_ref() is player`: a dead record reads None.
        PyObject* current = recorded_player();
        const bool same = (current == nullptr ? Py_None : current) == player;
        Py_XDECREF(current);  // the caller holds `player`; a different one is held elsewhere
        if (same) Py_RETURN_NONE;
    }
    wipe_tables();
    PyObject* wr = nullptr;
    if (player != Py_None) {
        wr = PyWeakref_NewRef(player, nullptr);
        if (wr == nullptr) return nullptr;  // the record stays, as the Python's raise left it
    }
    State& s = st();
    PyObject* old = s.player_wr;
    s.player_wr = wr;
    s.player_recorded = wr != nullptr;
    Py_XDECREF(old);
    Py_RETURN_NONE;
}

// ── The private readers and writers of the Python sweep ─────────────────────
// (engine/appc/sensor_contacts.py's tick / _sweep / _commit_due /
// _continuity / _lose_track / _sync_science_label read the state through
// these until slice S4 ports them and deletes these rows: Ruling B-3.)

enum class Shape { Member, Pending, Time, Flag };

struct Named {
    const char* name;
    Table State::*table;
    Shape shape;
};

const Named kTables[] = {
    {"near", &State::near_band, Shape::Member},
    {"far", &State::far_band, Shape::Member},
    {"pending", &State::pending, Shape::Pending},
    {"concealed_since", &State::concealed_since, Shape::Time},
    {"scanned_at", &State::scanned_at, Shape::Time},
    {"shown_real", &State::shown_real, Shape::Flag},
};

const Named* table_named(PyObject* name) {
    const char* s = PyUnicode_Check(name) ? PyUnicode_AsUTF8(name) : nullptr;
    if (s == nullptr && PyErr_Occurred()) return nullptr;
    if (s != nullptr)
        for (const Named& n : kTables)
            if (std::strcmp(n.name, s) == 0) return &n;
    PyErr_Format(PyExc_ValueError, "sensor_contacts: no table %R", name);
    return nullptr;
}

PyObject* value_of(Shape shape, double a, bool b) {
    switch (shape) {
        case Shape::Member:
            Py_RETURN_TRUE;
        case Shape::Pending:
            return Py_BuildValue("(dO)", a, b ? Py_True : Py_False);
        case Shape::Time:
            return PyFloat_FromDouble(a);
        case Shape::Flag:
            break;
    }
    return PyBool_FromLong(b);
}

int arity(const char* fn, Py_ssize_t nargs, Py_ssize_t want) {
    if (nargs == want) return 0;
    PyErr_Format(PyExc_TypeError, "%s() takes %zd arguments (%zd given)", fn, want, nargs);
    return -1;
}

// get(table, obj): the entry's value (True for a member), or None.
PyObject* py_get(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (arity("sensor_contacts_get", nargs, 2) < 0) return nullptr;
    const Named* n = table_named(args[0]);
    if (n == nullptr) return nullptr;
    const Table& t = st().*(n->table);
    const Py_ssize_t i = find(t, args[1]);
    if (i < 0) Py_RETURN_NONE;
    return value_of(n->shape, t[i].a, t[i].b);
}

// put(table, obj, value): value per the table ((due, by_scan), a time, a
// flag; ignored for a membership table).
PyObject* py_put(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only("sensor_contacts_put") < 0) return nullptr;
    if (arity("sensor_contacts_put", nargs, 3) < 0) return nullptr;
    const Named* n = table_named(args[0]);
    if (n == nullptr) return nullptr;
    double a = 0.0;
    bool b = false;
    switch (n->shape) {
        case Shape::Member:
            break;
        case Shape::Pending: {
            if (!PyTuple_Check(args[2]) || PyTuple_GET_SIZE(args[2]) != 2) {
                PyErr_SetString(PyExc_TypeError, "sensor_contacts_put: pending is (due, by_scan)");
                return nullptr;
            }
            Ref due(Py_NewRef(PyTuple_GET_ITEM(args[2], 0)));
            Ref scan(Py_NewRef(PyTuple_GET_ITEM(args[2], 1)));
            a = PyFloat_AsDouble(due.get());
            if (a == -1.0 && PyErr_Occurred()) return nullptr;
            const int t = PyObject_IsTrue(scan.get());
            if (t < 0) return nullptr;
            b = t == 1;
            break;
        }
        case Shape::Time:
            a = PyFloat_AsDouble(args[2]);
            if (a == -1.0 && PyErr_Occurred()) return nullptr;
            break;
        case Shape::Flag: {
            const int t = PyObject_IsTrue(args[2]);
            if (t < 0) return nullptr;
            b = t == 1;
            break;
        }
    }
    if (put(n->table, args[1], a, b) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_drop(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only("sensor_contacts_drop") < 0) return nullptr;
    if (arity("sensor_contacts_drop", nargs, 2) < 0) return nullptr;
    const Named* n = table_named(args[0]);
    if (n == nullptr) return nullptr;
    drop(n->table, args[1]);
    Py_RETURN_NONE;
}

// [(obj, (due, by_scan)), ...] in order, live objects only.
PyObject* py_pending_items(PyObject*, PyObject*) {
    LiveList live;
    if (snapshot(st().pending, &live) < 0) return nullptr;
    Ref out(PyList_New(static_cast<Py_ssize_t>(live.v.size())));
    if (!out) return nullptr;
    for (std::size_t i = 0; i < live.v.size(); ++i) {
        const Live& l = live.v[i];
        PyObject* item = Py_BuildValue("(O(dO))", l.obj, l.a, l.b ? Py_True : Py_False);
        if (item == nullptr) return nullptr;
        PyList_SET_ITEM(out.get(), static_cast<Py_ssize_t>(i), item);
    }
    return out.release();
}

PyObject* py_sweep_due(PyObject*, PyObject*) {
    const State& s = st();
    if (!s.has_next_sweep) Py_RETURN_NONE;
    return PyFloat_FromDouble(s.next_sweep);
}

PyObject* py_sweep_due_put(PyObject*, PyObject* value) {
    if (main_only("sensor_contacts_sweep_due_put") < 0) return nullptr;
    if (value == Py_None) {
        st().has_next_sweep = false;
        Py_RETURN_NONE;
    }
    const double v = PyFloat_AsDouble(value);
    if (v == -1.0 && PyErr_Occurred()) return nullptr;
    State& s = st();
    s.has_next_sweep = true;
    s.next_sweep = v;
    Py_RETURN_NONE;
}

// ── The test seams ──────────────────────────────────────────────────────────

int set_list(PyObject* out, const char* key, const Table& t, Shape shape) {
    LiveList live;
    if (snapshot(t, &live) < 0) return -1;
    Ref list(PyList_New(0));
    if (!list) return -1;
    for (const Live& l : live.v) {
        Ref item(shape == Shape::Pending
                     ? Py_BuildValue("(OdO)", l.obj, l.a, l.b ? Py_True : Py_False)
                     : Py_NewRef(l.obj));
        if (!item || PyList_Append(list.get(), item.get()) < 0) return -1;
    }
    return PyDict_SetItemString(out, key, list.get());
}

int set_map(PyObject* out, const char* key, const Table& t, Shape shape) {
    LiveList live;
    if (snapshot(t, &live) < 0) return -1;
    Ref map(PyDict_New());
    if (!map) return -1;
    for (const Live& l : live.v) {
        Ref value(value_of(shape, l.a, l.b));
        if (!value || PyDict_SetItem(map.get(), l.obj, value.get()) < 0) return -1;
    }
    return PyDict_SetItemString(out, key, map.get());
}

// TEST ONLY: the manager's state, live objects only.
PyObject* py_state(PyObject*, PyObject*) {
    Ref out(PyDict_New());
    if (!out) return nullptr;
    // Each table is snapshotted (strong references) before a container is
    // built from it: a key's __hash__ can run Python.
    if (set_list(out.get(), "pending", st().pending, Shape::Pending) < 0 ||
        set_list(out.get(), "near", st().near_band, Shape::Member) < 0 ||
        set_list(out.get(), "far", st().far_band, Shape::Member) < 0 ||
        set_map(out.get(), "scanned_at", st().scanned_at, Shape::Time) < 0 ||
        set_map(out.get(), "shown_real", st().shown_real, Shape::Flag) < 0 ||
        set_map(out.get(), "concealed_since", st().concealed_since, Shape::Time) < 0)
        return nullptr;
    Ref sweep(py_sweep_due(nullptr, nullptr));
    if (!sweep || PyDict_SetItemString(out.get(), "next_sweep", sweep.get()) < 0) return nullptr;
    if (PyDict_SetItemString(out.get(), "player_recorded",
                             st().player_recorded ? Py_True : Py_False) < 0)
        return nullptr;
    Ref player(recorded_player());
    if (PyDict_SetItemString(out.get(), "player", player ? player.get() : Py_None) < 0)
        return nullptr;
    return out.release();
}

// TEST ONLY: scanned_at[obj] = t (sensor_contacts.reset() clears it).
PyObject* py_test_set_scanned(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only("sensor_contacts_test_set_scanned") < 0) return nullptr;
    if (arity("sensor_contacts_test_set_scanned", nargs, 2) < 0) return nullptr;
    const double t = PyFloat_AsDouble(args[1]);
    if (t == -1.0 && PyErr_Occurred()) return nullptr;
    if (put(&State::scanned_at, args[0], t, false) < 0) return nullptr;
    Py_RETURN_NONE;
}

// TEST ONLY: the player record made "recorded, and dead" (what a collected
// player leaves; sensor_contacts.reset() clears it).
PyObject* py_test_drop_player_ref(PyObject*, PyObject*) {
    if (main_only("sensor_contacts_test_drop_player_ref") < 0) return nullptr;
    State& s = st();
    PyObject* wr = s.player_wr;
    s.player_wr = nullptr;
    s.player_recorded = true;
    Py_XDECREF(wr);
    Py_RETURN_NONE;
}

PyMethodDef g_defs[] = {
    {"sensor_contacts_reset", cxx_errors::meth<&py_reset>(), METH_NOARGS,
     "sensor_contacts.reset(): every table, the sweep time and the player record cleared."},
    {"sensor_contacts_is_pending", cxx_errors::meth<&py_is_pending>(), METH_O,
     "sensor_contacts.is_pending(obj)."},
    {"sensor_contacts_current_player", cxx_errors::meth<&py_current_player>(), METH_NOARGS,
     "sensor_contacts.current_player(): the current game's player, None on any Exception."},
    {"sensor_contacts_sensors_of", cxx_errors::meth<&py_sensors_of>(), METH_O,
     "sensor_contacts._sensors_of(ship): its sensor array, or None."},
    {"sensor_contacts_player_knows", cxx_errors::meth<&py_player_knows>(), METH_O,
     "sensor_contacts.player_knows(obj)."},
    {"sensor_contacts_shows_identity", cxx_errors::meth<&py_shows_identity>(),
     METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts.shows_identity(obj, now_gt=None, sensors=None, *, concealment=None)."},
    {"sensor_contacts_concealed_since", cxx_errors::meth<&py_concealed_since>(), METH_O,
     "sensor_contacts.concealed_since(obj): the continuity clock's start, or None."},
    {"sensor_contacts_schedule_scan", cxx_errors::meth<&py_schedule_scan>(),
     METH_FASTCALL | METH_KEYWORDS, "sensor_contacts.schedule_scan(obj, delay_s, now_gt=None)."},
    {"sensor_contacts_identify_one", cxx_errors::meth<&py_identify_one>(),
     METH_FASTCALL | METH_KEYWORDS,
     "sensor_identification._identify_one(sensors, obj): the identification commit; True "
     "when obj was newly identified."},
    {"sensor_contacts_on_exited_set", cxx_errors::meth<&py_on_exited_set>(),
     METH_FASTCALL | METH_KEYWORDS, "sensor_contacts.on_exited_set(pSet, obj)."},
    {"sensor_contacts_sync_player", cxx_errors::meth<&py_sync_player>(), METH_O,
     "sensor_contacts._sync_player(player)."},
    {"sensor_contacts_get", cxx_errors::meth<&py_get>(), METH_FASTCALL,
     "get(table, obj): the Python sweep's read of the C state (until slice S4)."},
    {"sensor_contacts_put", cxx_errors::meth<&py_put>(), METH_FASTCALL,
     "put(table, obj, value): the Python sweep's write of the C state (until slice S4)."},
    {"sensor_contacts_drop", cxx_errors::meth<&py_drop>(), METH_FASTCALL,
     "drop(table, obj): the Python sweep's removal (until slice S4)."},
    {"sensor_contacts_pending_items", cxx_errors::meth<&py_pending_items>(), METH_NOARGS,
     "[(obj, (due, by_scan)), ...] in order (until slice S4)."},
    {"sensor_contacts_sweep_due", cxx_errors::meth<&py_sweep_due>(), METH_NOARGS,
     "The next sweep's game time, or None (until slice S4)."},
    {"sensor_contacts_sweep_due_put", cxx_errors::meth<&py_sweep_due_put>(), METH_O,
     "The next sweep's game time written (None clears it; until slice S4)."},
    {"sensor_contacts_state", cxx_errors::meth<&py_state>(), METH_NOARGS,
     "TEST ONLY: the manager's state, live objects only."},
    {"sensor_contacts_test_set_scanned", cxx_errors::meth<&py_test_set_scanned>(),
     METH_FASTCALL, "TEST ONLY: scanned_at[obj] = t."},
    {"sensor_contacts_test_drop_player_ref", cxx_errors::meth<&py_test_drop_player_ref>(),
     METH_NOARGS, "TEST ONLY: the player record made recorded-and-dead."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) { return PyModule_AddFunctions(module, g_defs); }

}  // namespace dauntless::host::sensor_contacts
