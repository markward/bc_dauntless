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
#include "set_index.h"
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
// Sweeps begun on the main thread since the process started (never reset;
// a reader takes the difference). sensor_contacts_sweeps_run reads it: the
// witness that the C sweep ran, now that no Python frame is one.
unsigned long long g_sweeps_run = 0;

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
                     "%s: off the main thread (the main thread)", door);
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

// Two FIELD reads, no Python function called (Ruling CPA-59; the Appc
// contract, as collision_stops.h's player: a patched Game_GetCurrentGame
// or a GetPlayer override is not consulted): the module global
// engine.core.game._current_game (the module and the attribute read at this
// call), then that object's own `_player` (its instance dict). What is no
// game, has no dict or holds no `_player` has no player: None, where the
// Python's `except Exception` answered None for the AttributeError.
PyObject* current_player() {
    Ref game(callout::mod_attr("engine.core.game", "_current_game"));
    if (!game) return swallow_exception() ? Py_NewRef(Py_None) : nullptr;
    if (game.get() == Py_None) Py_RETURN_NONE;
    PyObject* field = callout::name("_player");
    Ref dict(field != nullptr ? PyObject_GenericGetDict(game.get(), nullptr) : nullptr);
    if (!dict) return swallow_exception() ? Py_NewRef(Py_None) : nullptr;
    if (!PyDict_Check(dict.get())) Py_RETURN_NONE;
    PyObject* player = PyDict_GetItemWithError(dict.get(), field);  // borrowed
    if (player == nullptr) {
        if (PyErr_Occurred() && !swallow_exception()) return nullptr;
        Py_RETURN_NONE;
    }
    return Py_NewRef(player);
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

// ── The sweep (slice S4) ────────────────────────────────────────────────────
// engine/appc/sensor_contacts.py's tick / _commit_due / _sweep / _continuity
// / _lose_track / is_concealed / _unknown_by_medium / _in_near_band /
// _scan_blocked / _contacts / _post, statement for statement (the deleted
// Python's traces are recorded in tests/fixtures/sensor_vectors.json.gz).
// Times are doubles
// (`now_gt` is converted once, where the Python's begin_tick did its
// float()). Nothing of a table or of a record is held across a step that
// can run Python: every post, callout, dial read and commit is followed by
// a fresh lookup; the walks go over strong references taken first.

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
int sync_player(PyObject* player) {
    if (main_only("sensor_contacts_sync_player") < 0) return -1;
    if (!st().player_recorded) {
        if (player == Py_None) return 0;
        PyObject* wr = PyWeakref_NewRef(player, nullptr);  // can run a collection
        if (wr == nullptr) return -1;
        State& s = st();
        PyObject* old = s.player_wr;
        s.player_wr = wr;
        s.player_recorded = true;
        Py_XDECREF(old);
        return 0;
    }
    {
        // `_player_ref() is player`: a dead record reads None.
        PyObject* current = recorded_player();
        const bool same = (current == nullptr ? Py_None : current) == player;
        Py_XDECREF(current);  // the caller holds `player`; a different one is held elsewhere
        if (same) return 0;
    }
    wipe_tables();
    PyObject* wr = nullptr;
    if (player != Py_None) {
        wr = PyWeakref_NewRef(player, nullptr);
        if (wr == nullptr) return -1;  // the record stays, as the Python's raise left it
    }
    State& s = st();
    PyObject* old = s.player_wr;
    s.player_wr = wr;
    s.player_recorded = wr != nullptr;
    Py_XDECREF(old);
    return 0;
}


// `x.GetContainingSet() if implements(x, "GetContainingSet") else None`:
// its C function for an ObjectClass, None for anything else (which has no
// record). NEW, or nullptr.
PyObject* set_of(PyObject* x) {
    if (objects::is_object_class(x) != 1) Py_RETURN_NONE;
    bool found = false;
    PyObject* r = fixed(x, "GetContainingSet", nullptr, 0, &found);
    if (!found) Py_RETURN_NONE;
    return r;
}

// `sensors.IsObjectFar(obj)` / `IsObjectNear(obj)` as a truth, by their C
// functions: 1 / 0, or -1. A `sensors` that is no SensorSubsystem has no
// band, counted (refuse_sensors).
int is_far(PyObject* sensors, PyObject* obj) {
    bool found = false;
    Ref r(fixed(sensors, "IsObjectFar", &obj, 1, &found));
    if (!found) return refuse_sensors();
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

int is_near(PyObject* sensors, PyObject* obj) {
    bool found = false;
    Ref r(fixed(sensors, "IsObjectNear", &obj, 1, &found));
    if (!found) return refuse_sensors();
    if (!r) return -1;
    return PyObject_IsTrue(r.get());
}

// is_concealed's `try` body: 1 / 0, or -1 with the error.
int concealed_body(PyObject* player, PyObject* obj) {
    Ref pset(set_of(player));
    if (!pset) return -1;
    Ref oset(set_of(obj));
    if (!oset) return -1;
    if (pset.get() == Py_None || oset.get() != pset.get()) return 0;
    const int reach = sensor_queries::in_reach_objects(player, obj);
    if (reach <= 0) return reach;
    const int cloaked = sensor_queries::is_hidden_by_cloak_object(obj);
    if (cloaked != 0) return cloaked < 0 ? -1 : 0;
    const int seen = sensor_queries::can_detect_objects(player, obj);
    if (seen < 0) return -1;
    return seen == 0 ? 1 : 0;
}

// Does `obj` run the lost-track clock? In the player's set, IN REACH,
// HIDDEN (not can_detect) and not fully cloaked; never for what is no ship
// (only a ship has a signature). An Exception on the way is logged as
// "sensor_contacts.is_concealed" and answers no. The main thread FIRST (the
// queries count, and a refusal writes the swallow log). 1 / 0, or -1.
int is_concealed(PyObject* player, PyObject* obj) {
    if (main_only("sensor_contacts_is_concealed") < 0) return -1;
    if (player == Py_None || obj == Py_None) return 0;
    const int ship = is_ship(obj);
    if (ship <= 0) return ship;
    const int r = concealed_body(player, obj);
    if (r >= 0) return r;
    return log_swallowed("sensor_contacts.is_concealed") < 0 ? -1 : 0;
}

// Does `obj` read Unknown by medium? Ships only. It gates the passive
// identification; it never starts the lost-track clock. An Exception is
// logged as "sensor_contacts._unknown_by_medium" and answers no.
int unknown_by_medium(PyObject* obj) {
    const int ship = is_ship(obj);
    if (ship <= 0) return ship;
    Ref unknown(callout::call_mod("engine.appc.sensor_media", "medium_unknown", {obj}));
    const int t = unknown ? PyObject_IsTrue(unknown.get()) : -1;
    if (t >= 0) return t;
    return log_swallowed("sensor_contacts._unknown_by_medium") < 0 ? -1 : 0;
}

// Concealed for the whole window: the identity is forgotten and the Hail
// button dropped (sensor_contacts._helm_exited_set, the SDK callout, BY
// NAME at this call). Never an ET_EXITED_SET: the contact is still in the
// set. The main thread FIRST. 0, or -1.
int lose_track(PyObject* sensors, PyObject* obj) {
    if (main_only("sensor_contacts_lose_track") < 0) return -1;
    {
        bool found = false;
        Ref removed(fixed(sensors, "RemoveKnownObject", &obj, 1, &found));
        if (!found) {
            if (refuse_sensors() < 0) return -1;  // no record to forget from: counted
        } else if (!removed &&
                   log_swallowed("sensor_contacts lost-track RemoveKnownObject") < 0) {
            return -1;
        }
    }
    {
        Ref left(callout::call_mod("engine.appc.sensor_contacts", "_helm_exited_set", {obj}));
        if (!left && log_swallowed("sensor_contacts lost-track Helm ExitedSet") < 0) return -1;
    }
    drop(&State::concealed_since, obj);
    drop(&State::scanned_at, obj);
    PyObject* why = callout::name("lose_track");
    if (why == nullptr) return -1;
    Ref marked(callout::call_mod("engine.appc.contact_refresh", "mark_dirty", {why}));
    return marked ? 0 : -1;
}

// A scan never sees through a major rock, under the switch that gates
// occlusion inside can_detect: sensor_detection.ENHANCED_SENSOR_CONTEST,
// the module attribute read at this call (the kernel reads its own pushed
// copy), and only then the occlusion query. 1 / 0, or -1.
int scan_blocked(PyObject* player, PyObject* obj) {
    if (main_only("sensor_contacts_scan_blocked") < 0) return -1;
    Ref contest(callout::mod_attr("engine.appc.sensor_detection", "ENHANCED_SENSOR_CONTEST"));
    if (!contest) return -1;
    const int on = PyObject_IsTrue(contest.get());
    if (on <= 0) return on;
    return sensor_queries::blocked_objects(player, obj);
}

// _post(event_type, obj, entered, sensors): a TGBoolEvent (engine Python,
// by name at this call) with the contact as SOURCE and the sensors as
// destination, through the C AddEvent (synchronously: handlers run here).
// `event_type` is the caller's read of App's constant (nullptr: its error).
int band_post(PyObject* event_type, PyObject* obj, bool entered, PyObject* sensors) {
    if (event_type == nullptr) return -1;
    Ref evt(callout::call_mod("App", "TGBoolEvent_Create", {}));
    if (!evt) return -1;
    PyObject* set_type = callout::name("SetEventType");
    PyObject* set_bool = callout::name("SetBool");
    PyObject* set_source = callout::name("SetSource");
    PyObject* set_dest = callout::name("SetDestination");
    if (set_type == nullptr || set_bool == nullptr || set_source == nullptr ||
        set_dest == nullptr)
        return -1;
    Ref typed(PyObject_CallMethodOneArg(evt.get(), set_type, event_type));
    if (!typed) return -1;
    Ref flag(PyLong_FromLong(entered ? 1 : 0));
    if (!flag) return -1;
    Ref flagged(PyObject_CallMethodOneArg(evt.get(), set_bool, flag.get()));
    if (!flagged) return -1;
    Ref sourced(PyObject_CallMethodOneArg(evt.get(), set_source, obj));
    if (!sourced) return -1;
    Ref aimed(PyObject_CallMethodOneArg(evt.get(), set_dest, sensors));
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

int post_far(PyObject* obj, bool entered, PyObject* sensors) {
    Ref et(callout::mod_attr("App", "ET_SENSORS_SHIP_FAR_PROXIMITY"));
    return band_post(et.get(), obj, entered, sensors);
}

int post_near(PyObject* obj, bool entered, PyObject* sensors) {
    Ref et(callout::mod_attr("App", "ET_SENSORS_SHIP_NEAR_PROXIMITY"));
    return band_post(et.get(), obj, entered, sensors);
}

// _in_near_band(player, obj): live sensors, and the near band.
int in_near_band(PyObject* player, PyObject* obj) {
    double range;
    if (sensor_queries::effective_sensor_range_of(player, &range) < 0) return -1;
    if (range <= 0.0) return 0;
    Ref sensors(sensors_of(player));
    if (!sensors) return -1;
    if (sensors.get() == Py_None) return 0;
    return is_near(sensors.get(), obj);
}

// `now_gt + x` for a dial's value `x`, as a time: 0 with *out, or -1.
int time_plus(double now, PyObject* x, double* out) {
    Ref base(PyFloat_FromDouble(now));
    if (!base) return -1;
    Ref sum(PyNumber_Add(base.get(), x));
    if (!sum) return -1;
    return as_float(sum.get(), out);
}

// _commit_due: every pending entry that has fallen due, in pending's order
// as it stood when the walk began (the Python's list(_pending.items())).
// A scan entry commits unless a major rock blocks the line now (a KNOWN
// contact is a rescan of one reading Unknown in a medium: its glimpse
// restarts with no second ET_SENSORS_SHIP_IDENTIFIED), and a hidden one
// starts one window from the scan; a passive entry asks the near band,
// can_detect and the medium again.
int commit_due(PyObject* player, PyObject* sensors, double now) {
    LiveList due;
    if (snapshot(st().pending, &due) < 0) return -1;
    for (const Live& entry : due.v) {
        PyObject* obj = entry.obj;
        if (now < entry.a) continue;
        drop(&State::pending, obj);
        const int k = known(sensors, obj);
        if (k < 0) return -1;
        if (entry.b) {
            const int blocked = scan_blocked(player, obj);
            if (blocked < 0) return -1;
            if (blocked) continue;
            int shown = k;
            if (!shown) {
                shown = identify_one(sensors, obj);
                if (shown < 0) return -1;
            }
            if (!shown) continue;
            if (put(&State::scanned_at, obj, now, false) < 0) return -1;
            const int hidden = is_concealed(player, obj);
            if (hidden < 0) return -1;
            // One window from the scan.
            if (hidden && put(&State::concealed_since, obj, now, false) < 0) return -1;
        } else if (!k) {
            const int near = in_near_band(player, obj);
            if (near < 0) return -1;
            if (!near) continue;
            const int seen = sensor_queries::can_detect_objects(player, obj);
            if (seen < 0) return -1;
            if (!seen) continue;
            const int medium = unknown_by_medium(obj);
            if (medium < 0) return -1;
            if (medium) continue;
            if (identify_one(sensors, obj) < 0) return -1;
        }
    }
    return 0;
}

// The continuity clock for one KNOWN contact.
int continuity(PyObject* player, PyObject* sensors, PyObject* obj, double now) {
    const int hidden = is_concealed(player, obj);
    if (hidden < 0) return -1;
    if (!hidden) {
        drop(&State::concealed_since, obj);
        return 0;
    }
    // `since = _concealed_since.setdefault(obj, now_gt)`.
    double since = now;
    bool running = false;
    {
        const Table& t = st().concealed_since;
        const Py_ssize_t i = find(t, obj);
        if (i >= 0) {
            since = t[i].a;
            running = true;
        }
    }
    if (!running && put(&State::concealed_since, obj, now, false) < 0) return -1;
    PyObject* dial = callout::name("continuity_window_s");
    if (dial == nullptr) return -1;
    Ref window(callout::call_mod("engine.appc.sensor_dials", "get", {dial}));
    if (!window) return -1;
    Ref elapsed(PyFloat_FromDouble(now - since));
    if (!elapsed) return -1;
    Ref lost(PyObject_RichCompare(elapsed.get(), window.get(), Py_GE));
    if (!lost) return -1;
    const int t = PyObject_IsTrue(lost.get());
    if (t <= 0) return t;
    return lose_track(sensors, obj);
}

// Strong references, for a walk that runs Python at every step.
struct Held {
    std::vector<PyObject*> v;
    Held() = default;
    Held(const Held&) = delete;
    Held& operator=(const Held&) = delete;
    ~Held() {
        for (PyObject* o : v) Py_DECREF(o);
    }
};

// _contacts(player): the ships and planets in the player's set, minus the
// player, in the set's order. The members come from the C set index
// (set_index::members: `list(pset._objects.values())`, the body of
// SetClass.GetObjectList, which is never called: Ruling CPA-59; a set the
// index does not hold has no members). By REAL type: a ship (is_ship), or
// an object whose type is engine.appc.planet.Planet or a subclass (the
// class read by name at this call; a Python class with no record of its
// own). 0, or -1.
int contacts_of(PyObject* player, Held* out) {
    Ref planet(callout::mod_attr("engine.appc.planet", "Planet"));
    if (!planet) return -1;
    Ref pset(set_of(player));
    if (!pset) return -1;
    if (pset.get() == Py_None) return 0;
    // A list of strong references no one else holds: nothing below can
    // change it.
    Ref list(set_index::members(pset.get()));
    if (!list) return -1;
    const Py_ssize_t n = PyList_GET_SIZE(list.get());
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* item = PyList_GET_ITEM(list.get(), i);  // borrowed: the list's
        if (item == Py_None || item == player) continue;
        const int ship = is_ship(item);
        if (ship < 0) return -1;
        if (ship == 0 &&
            !(PyType_Check(planet.get()) &&
              PyObject_TypeCheck(item, reinterpret_cast<PyTypeObject*>(planet.get()))))
            continue;
        try {
            out->v.push_back(item);
        } catch (...) {
            cxx_errors::set_from_current();
            return -1;
        }
        Py_INCREF(item);
    }
    return 0;
}

// player_knows(obj): the current player's sensors have identified obj.
// 1 / 0, or -1.
int player_knows(PyObject* obj) {
    Ref player(current_player());
    if (!player) return -1;
    Ref sensors(sensors_of(player.get()));
    if (!sensors) return -1;
    if (sensors.get() == Py_None || obj == Py_None) return 0;
    const int k = known(sensors.get(), obj);
    if (k < 0 && !swallow_exception()) return -1;
    return k > 0 ? 1 : 0;
}

// _listed's `try` body: is obj a targetable row in the player's target
// list? target_menu.STTargetMenu_GetTargetMenu by name at this call; the
// menu and its row are engine Python, asked by attribute.
int listed_body(PyObject* obj) {
    Ref menu(callout::call_mod("engine.appc.target_menu", "STTargetMenu_GetTargetMenu", {}));
    if (!menu) return -1;
    if (menu.get() == Py_None) return 0;
    PyObject* contact_for = callout::name("contact_for");
    PyObject* targetable = callout::name("targetable");
    if (contact_for == nullptr || targetable == nullptr) return -1;
    Ref row(PyObject_CallMethodOneArg(menu.get(), contact_for, obj));
    if (!row) return -1;
    if (row.get() == Py_None) return 0;
    Ref flag(PyObject_GetAttr(row.get(), targetable));
    if (!flag) return -1;
    return PyObject_IsTrue(flag.get());
}

// _listed(obj): any Exception answers no (not logged, as the Python).
int listed(PyObject* obj) {
    const int r = listed_body(obj);
    if (r >= 0) return r;
    return swallow_exception() ? 0 : -1;
}

// The label sync's `try` body: the Scan Object button of `obj` renamed
// between its "Unknown N" placeholder and its real name. Science's submenu
// (sensor_contacts._scan_menu, the SDK callout) and unknown_labels BY NAME
// at this call; the display name by its C function; the SDK menu's
// GetButtonW / RenameButton by attribute (no App method rows). 0, or -1
// with the error.
int label_body(PyObject* obj, bool want_real) {
    Ref labels(callout::module("engine.appc.unknown_labels"));  // the Python's import, first
    if (!labels) return -1;
    Ref menu(callout::call_mod("engine.appc.sensor_contacts", "_scan_menu", {}));
    if (!menu) return -1;
    bool found = false;
    Ref real(fixed(obj, "GetDisplayName", nullptr, 0, &found));
    if (!found) no_record("_sync_science_label", obj);
    if (!real) return -1;
    PyObject* get_button = callout::name("GetButtonW");
    PyObject* rename = callout::name("RenameButton");
    if (get_button == nullptr || rename == nullptr) return -1;
    bool has_real_button = false;
    if (menu.get() != Py_None) {
        Ref button(PyObject_CallMethodOneArg(menu.get(), get_button, real.get()));
        if (!button) return -1;
        has_real_button = button.get() != Py_None;
    }
    Ref label(callout::call_mod("engine.appc.unknown_labels", "current", {obj}));
    if (!label) return -1;
    if (want_real) {
        if (label.get() != Py_None && menu.get() != Py_None) {
            Ref renamed(PyObject_CallMethodObjArgs(menu.get(), rename, label.get(), real.get(),
                                                   nullptr));
            if (!renamed) return -1;
        }
        return 0;
    }
    if (label.get() == Py_None) {
        const int wanted = has_real_button ? 1 : listed(obj);
        if (wanted < 0) return -1;
        if (wanted) {
            label.reset(callout::call_mod("engine.appc.unknown_labels", "placeholder", {obj}));
            if (!label) return -1;
        }
    }
    if (label.get() != Py_None && has_real_button) {
        Ref renamed(
            PyObject_CallMethodObjArgs(menu.get(), rename, real.get(), label.get(), nullptr));
        if (!renamed) return -1;
    }
    return 0;
}

// _sync_science_label(obj, now_gt): the Scan Object button follows the ONE
// display answer (shows_identity). The last answer is remembered in
// shown_real as THREE states (none / False / True): the Python compared
// `prior is want_real`, an identity of bools, so an answer that is no bool
// never equals the remembered one. First sight of a never-identified
// contact renames nothing: its button (if any) was built with the
// placeholder already, and buttons are keyed by LABEL, so looking one up
// by this contact's real name could find a known NAMESAKE's. An Exception
// in the rename is logged as "sensor_contacts science label sync".
int sync_science_label(PyObject* obj, double now) {
    Ref when(PyFloat_FromDouble(now));
    if (!when) return -1;
    Ref want(shows_identity(obj, when.get(), Py_None, Py_None));
    if (!want) return -1;
    int prior = -1;
    {
        const Table& t = st().shown_real;
        const Py_ssize_t i = find(t, obj);
        if (i >= 0) prior = t[i].b ? 1 : 0;
    }
    if (prior >= 0 && want.get() == (prior == 1 ? Py_True : Py_False)) return 0;
    const int want_real = PyObject_IsTrue(want.get());
    if (want_real < 0) return -1;
    if (put(&State::shown_real, obj, 0.0, want_real == 1) < 0) return -1;
    if (prior < 0 && !want_real) {
        const int known_to_player = player_knows(obj);
        if (known_to_player < 0) return -1;
        if (!known_to_player) return 0;
    }
    if (label_body(obj, want_real == 1) < 0 &&
        log_swallowed("sensor_contacts science label sync") < 0)
        return -1;
    return 0;
}

// _sweep: the player's set walked once. Per contact, in this order (the
// order of the events is the contract): the two bands asked, then up to
// four posts (far entered, near entered, near left, far left; the
// membership written BEFORE its post), then the continuity clock for a
// known contact or the passive arming of an unknown one, then the Science
// label. Then the contact list is marked dirty. The main thread FIRST.
int sweep(PyObject* player, PyObject* sensors, double now) {
    if (main_only("sensor_contacts_sweep") < 0) return -1;
    ++g_sweeps_run;
    double range;
    if (sensor_queries::effective_sensor_range_of(player, &range) < 0) return -1;
    const bool alive = range > 0.0;  // BC's sweep bails on dead sensors
    PyObject* dwell_name = callout::name("identification_time_s");
    if (dwell_name == nullptr) return -1;
    Ref dwell(callout::call_mod("engine.appc.sensor_dials", "get", {dwell_name}));
    if (!dwell) return -1;
    Held contacts;
    if (contacts_of(player, &contacts) < 0) return -1;
    for (PyObject* obj : contacts.v) {
        int far = 0, near = 0;
        if (alive) {
            far = is_far(sensors, obj);
            if (far < 0) return -1;
            near = is_near(sensors, obj);
            if (near < 0) return -1;
        }
        const bool was_far = find(st().far_band, obj) >= 0;
        const bool was_near = find(st().near_band, obj) >= 0;
        if (far && !was_far) {
            if (put(&State::far_band, obj, 0.0, true) < 0) return -1;
            if (post_far(obj, true, sensors) < 0) return -1;
        }
        if (near && !was_near) {
            if (put(&State::near_band, obj, 0.0, true) < 0) return -1;
            if (post_near(obj, true, sensors) < 0) return -1;
        }
        if (was_near && !near) {
            drop(&State::near_band, obj);
            if (post_near(obj, false, sensors) < 0) return -1;
        }
        if (was_far && !far) {
            drop(&State::far_band, obj);
            if (post_far(obj, false, sensors) < 0) return -1;
        }
        const int k = known(sensors, obj);
        if (k < 0) return -1;
        if (k) {
            if (continuity(player, sensors, obj, now) < 0) return -1;
        } else {
            drop(&State::concealed_since, obj);
            if (near && find(st().pending, obj) < 0) {
                const int seen = sensor_queries::can_detect_objects(player, obj);
                if (seen < 0) return -1;
                const int medium = seen ? unknown_by_medium(obj) : 1;
                if (medium < 0) return -1;
                if (!medium) {
                    double due;
                    if (time_plus(now, dwell.get(), &due) < 0) return -1;
                    if (put(&State::pending, obj, due, false) < 0) return -1;
                }
            }
        }
        if (sync_science_label(obj, now) < 0) return -1;
    }
    // The contact list's membership and verdicts follow the sweep (range
    // and cloak-bubble crossings, sensor damage and media have no event).
    PyObject* why = callout::name("sweep");
    if (why == nullptr) return -1;
    Ref marked(callout::call_mod("engine.appc.contact_refresh", "mark_dirty", {why}));
    return marked ? 0 : -1;
}

// tick(player, now_gt): the host's per-frame contact pass. The main thread
// FIRST; then, as the Python: the occlusion tick begun (its float(now_gt),
// the one conversion), the player synced, and with sensors the due commits
// and, every sweep_period_s (the dial read when a sweep is due), the sweep.
// A player without sensors only marks the contact list dirty, every tick.
int tick(PyObject* player, PyObject* now_gt) {
    if (main_only("sensor_contacts_tick") < 0) return -1;
    const double now = PyFloat_AsDouble(now_gt);
    if (now == -1.0 && PyErr_Occurred()) return -1;
    if (sensor_queries::begin_tick(now) < 0) return -1;
    if (sync_player(player) < 0) return -1;
    Ref sensors(sensors_of(player));
    if (!sensors) return -1;
    if (sensors.get() == Py_None) {
        PyObject* why = callout::name("no_sensors");
        if (why == nullptr) return -1;
        Ref marked(callout::call_mod("engine.appc.contact_refresh", "mark_dirty", {why}));
        return marked ? 0 : -1;
    }
    if (commit_due(player, sensors.get(), now) < 0) return -1;
    {
        const State& s = st();
        if (s.has_next_sweep && !(now >= s.next_sweep)) return 0;
    }
    PyObject* period_name = callout::name("sweep_period_s");
    if (period_name == nullptr) return -1;
    Ref period(callout::call_mod("engine.appc.sensor_dials", "get", {period_name}));
    if (!period) return -1;
    double next;
    if (time_plus(now, period.get(), &next) < 0) return -1;
    State& s = st();
    s.has_next_sweep = true;
    s.next_sweep = next;
    return sweep(player, sensors.get(), now);
}

}  // namespace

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
    const int k = player_knows(obj);
    if (k < 0) return nullptr;
    return PyBool_FromLong(k);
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

PyObject* py_sync_player(PyObject*, PyObject* player) {
    if (sync_player(player) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── The sweep's entries ─────────────────────────────────────────────────────
// `tick` is what the host calls each frame; `_sweep`, `_lose_track`,
// `_scan_blocked` and `is_concealed` keep their module names for the tests
// that call them. Each: the main thread FIRST, before any argument is read.

PyObject* py_tick(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (main_only("sensor_contacts_tick") < 0) return nullptr;
    static const char* const params[] = {"player", "now_gt"};
    PyObject* a[2];
    if (parse("tick", args, nargs, kwnames, params, 2, 2, 2, a) < 0) return nullptr;
    if (tick(a[0], a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_sweep(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (main_only("sensor_contacts_sweep") < 0) return nullptr;
    static const char* const params[] = {"player", "sensors", "now_gt"};
    PyObject* a[3];
    if (parse("_sweep", args, nargs, kwnames, params, 3, 3, 3, a) < 0) return nullptr;
    double now;
    if (as_float(a[2], &now) < 0) return nullptr;
    if (sweep(a[0], a[1], now) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_lose_track(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    if (main_only("sensor_contacts_lose_track") < 0) return nullptr;
    static const char* const params[] = {"player", "sensors", "obj"};
    PyObject* a[3];
    if (parse("_lose_track", args, nargs, kwnames, params, 3, 3, 3, a) < 0) return nullptr;
    if (lose_track(a[1], a[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_scan_blocked(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (main_only("sensor_contacts_scan_blocked") < 0) return nullptr;
    static const char* const params[] = {"player", "obj"};
    PyObject* a[2];
    if (parse("_scan_blocked", args, nargs, kwnames, params, 2, 2, 2, a) < 0) return nullptr;
    const int r = scan_blocked(a[0], a[1]);
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

PyObject* py_is_concealed(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    if (main_only("sensor_contacts_is_concealed") < 0) return nullptr;
    static const char* const params[] = {"player", "obj"};
    PyObject* a[2];
    if (parse("is_concealed", args, nargs, kwnames, params, 2, 2, 2, a) < 0) return nullptr;
    const int r = is_concealed(a[0], a[1]);
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

// ── The test seams ──────────────────────────────────────────────────────────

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

// TEST ONLY: test_put(table, obj, value): one entry of the state written
// as the sweep writes it, for the tests that arm a state the entries
// cannot reach (a plain weakable object as a contact, a table alone).
// The table is near / far (value ignored), pending ((due, by_scan)),
// concealed_since / scanned_at (a time), shown_real (a flag); a value of
// None drops obj's entry. The table "next_sweep" writes the next sweep's
// time (obj ignored; None clears it). The main thread FIRST.
// sensor_contacts.reset() undoes all of it.
PyObject* py_test_put(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only("sensor_contacts_test_put") < 0) return nullptr;
    if (arity("sensor_contacts_test_put", nargs, 3) < 0) return nullptr;
    const char* name = PyUnicode_Check(args[0]) ? PyUnicode_AsUTF8(args[0]) : nullptr;
    if (name == nullptr && PyErr_Occurred()) return nullptr;
    PyObject* value = args[2];
    if (name != nullptr && std::strcmp(name, "next_sweep") == 0) {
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
    const Named* n = nullptr;
    if (name != nullptr)
        for (const Named& candidate : kTables)
            if (std::strcmp(candidate.name, name) == 0) n = &candidate;
    if (n == nullptr) {
        PyErr_Format(PyExc_ValueError, "sensor_contacts: no table %R", args[0]);
        return nullptr;
    }
    if (value == Py_None) {
        drop(n->table, args[1]);
        Py_RETURN_NONE;
    }
    double a = 0.0;
    bool b = false;
    switch (n->shape) {
        case Shape::Member:
            break;
        case Shape::Pending: {
            if (!PyTuple_Check(value) || PyTuple_GET_SIZE(value) != 2) {
                PyErr_SetString(PyExc_TypeError,
                                "sensor_contacts_test_put: pending is (due, by_scan)");
                return nullptr;
            }
            Ref due(Py_NewRef(PyTuple_GET_ITEM(value, 0)));
            Ref scan(Py_NewRef(PyTuple_GET_ITEM(value, 1)));
            a = PyFloat_AsDouble(due.get());
            if (a == -1.0 && PyErr_Occurred()) return nullptr;
            const int t = PyObject_IsTrue(scan.get());
            if (t < 0) return nullptr;
            b = t == 1;
            break;
        }
        case Shape::Time:
            a = PyFloat_AsDouble(value);
            if (a == -1.0 && PyErr_Occurred()) return nullptr;
            break;
        case Shape::Flag: {
            const int t = PyObject_IsTrue(value);
            if (t < 0) return nullptr;
            b = t == 1;
            break;
        }
    }
    if (put(n->table, args[1], a, b) < 0) return nullptr;
    Py_RETURN_NONE;
}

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
    Ref sweep(st().has_next_sweep ? PyFloat_FromDouble(st().next_sweep) : Py_NewRef(Py_None));
    if (!sweep || PyDict_SetItemString(out.get(), "next_sweep", sweep.get()) < 0) return nullptr;
    if (PyDict_SetItemString(out.get(), "player_recorded",
                             st().player_recorded ? Py_True : Py_False) < 0)
        return nullptr;
    Ref player(recorded_player());
    if (PyDict_SetItemString(out.get(), "player", player ? player.get() : Py_None) < 0)
        return nullptr;
    return out.release();
}

// TEST ONLY: how many sweeps have begun since the process started.
PyObject* py_sweeps_run(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_sweeps_run);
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
     "sensor_contacts.current_player(): the current game's player (its _player field), "
     "or None."},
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
    {"sensor_contacts_tick", cxx_errors::meth<&py_tick>(), METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts.tick(player, now_gt): the host's per-frame contact pass."},
    {"sensor_contacts_sweep", cxx_errors::meth<&py_sweep>(), METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts._sweep(player, sensors, now_gt): one sweep of the player's set."},
    {"sensor_contacts_lose_track", cxx_errors::meth<&py_lose_track>(),
     METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts._lose_track(player, sensors, obj): the identity forgotten, the Hail "
     "button dropped."},
    {"sensor_contacts_scan_blocked", cxx_errors::meth<&py_scan_blocked>(),
     METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts._scan_blocked(player, obj): a major rock blocks a scan's line."},
    {"sensor_contacts_is_concealed", cxx_errors::meth<&py_is_concealed>(),
     METH_FASTCALL | METH_KEYWORDS,
     "sensor_contacts.is_concealed(player, obj): does obj run the lost-track clock?"},
    {"sensor_contacts_state", cxx_errors::meth<&py_state>(), METH_NOARGS,
     "TEST ONLY: the manager's state, live objects only."},
    {"sensor_contacts_sweeps_run", cxx_errors::meth<&py_sweeps_run>(), METH_NOARGS,
     "TEST ONLY: sweeps begun since the process started (a count that only grows)."},
    {"sensor_contacts_test_put", cxx_errors::meth<&py_test_put>(), METH_FASTCALL,
     "TEST ONLY: test_put(table, obj, value): one entry of the state written (None drops "
     "it; the table next_sweep writes the sweep time)."},
    {"sensor_contacts_test_set_scanned", cxx_errors::meth<&py_test_set_scanned>(),
     METH_FASTCALL, "TEST ONLY: scanned_at[obj] = t."},
    {"sensor_contacts_test_drop_player_ref", cxx_errors::meth<&py_test_drop_player_ref>(),
     METH_NOARGS, "TEST ONLY: the player record made recorded-and-dead."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) { return PyModule_AddFunctions(module, g_defs); }

// What perception_native.cc shares with this file (the header's last block).
int require_main(const char* door) { return main_only(door); }

int is_ship_object(PyObject* o) { return is_ship(o); }

int sensors_know(PyObject* sensors, PyObject* obj) { return known(sensors, obj); }

PyObject* call_fixed_method(PyObject* obj, const char* name, PyObject* const* args,
                            Py_ssize_t nargs, bool* found) {
    return fixed(obj, name, args, nargs, found);
}

int parse_signature(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
                    const char* const* params, int n, int max_pos, int required,
                    PyObject** out) {
    return parse(fn, args, nargs, kwnames, params, n, max_pos, required, out);
}

}  // namespace dauntless::host::sensor_contacts
