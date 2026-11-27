// native/src/host/mirror_globals.cc
//
// THE MIRROR'S GLOBALS AND THE PLAYER, natively: see mirror_globals.h. The
// table follows the deleted native_combat._globals (at c6d357701) row for
// row, each module bound where the Python imported it and each value read
// where the Python read it (CC-5).
#include "mirror_globals.h"

#include <Python.h>

#include <cstdint>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "articulation_native.h"
#include "callout.h"
#include "cxx_errors.h"
#include "dauntless/combat/mirror.h"
#include "dev_log.h"
#include "kernel_session.h"
#include "native_base.h"
#include "store_offmain.h"
#include "row_register.h"

namespace dauntless::host::mirror_globals {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::own;
using ks::Ref;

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

// `o.name` (a module's, a class's or the game's attribute: engine Python
// data, never an App method).
Ref attr(PyObject* o, const char* name) { return own(PyObject_GetAttrString(o, name)); }

// `float(x)`.
Ref as_float(PyObject* x) { return own(PyNumber_Float(x)); }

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

// ── THE PLAYER ──────────────────────────────────────────────────────────────

// _current_player(): the current game's player, from the field (an
// overridden GetPlayer is not read: the Appc contract), or None.
Ref current_player() {
    Ref game = from_import("engine.core", "game");
    Ref g = attr(game.p, "_current_game");
    if (g.p == Py_None) return borrow(Py_None);
    PyObject* p = nullptr;
    const int found = ks::lookup_attr(g.p, co::name("_player"), &p);
    if (found < 0) throw py::error_already_set();
    return found == 1 ? Ref(p) : borrow(Py_None);
}

// _player_handle(): the player's Object row handle, -1 for no player or one
// with no Object row.
std::int64_t player_handle() {
    Ref p = current_player();
    if (p.p == Py_None) return -1;
    // `_h.handle_of(p) if hasattr(p, "__dict__") else None`
    PyObject* d = nullptr;
    const int has = ks::lookup_attr(p.p, co::name("__dict__"), &d);
    if (has < 0) throw py::error_already_set();
    Py_XDECREF(d);
    if (has == 0) return -1;
    const std::int64_t h = dauntless::host::native_base::handle_of(p.p);
    if (h < 0) return -1;  // `type(h) is not int`: no row
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) return -1;
    return h;
}

// push_player(): THE MAIN-THREAD RULE first; nothing before configure()
// (THE LIVE FLAG, row_register.h); the player's handle into the mirror's
// player global (-1 or an Object row's handle).
void push_player() {
    main_only("push_player");
    if (!dauntless::host::row_register::live()) return;
    const std::int64_t h = player_handle();
    if (h != -1 && (h < 0 || cb::Mirror::kind_of(h) != cb::Kind::Object)) {
        PyErr_SetString(PyExc_ValueError, "push_player: not an Object handle or -1");
        throw py::error_already_set();
    }
    cb::mirror().set_global_i(cb::Global::player_handle, h);
}

// ── THE GLOBALS TABLE ───────────────────────────────────────────────────────

// What a row does. Every module is bound by an kImport row where the
// Python imported it; every other row reads through a bound name.
enum class Op {
    kImport,     // `import <mod>` (bound as <mod>)
    kFrom,       // `from <mod> import <attr>` (bound as <attr>)
    kDial,       // g[key] = <mod>.get(<attr>)
    kCallFloat,  // g[key] = float(<mod>.<attr>())
    kCallBit,    // g[key] = 1 if <mod>.<attr>() else 0
    kAttrBit,    // g[key] = 1 if <mod>.<attr> else 0
    kAttrFloat,  // g[key] = float(<mod>.<attr>), <attr> dotted
    kAttrInt,    // g[key] = int(<mod>.<attr>)
    kEnumFloat,  // for i, v in enumerate(<mod>.<attr>): g[key % i] = float(v)
    kTable3,     // table = <mod>.<attr>; for i in range(3): g[key % i] =
                 //   float(table[i]) if i < len(table) else 0.0;
                 //   g[key % "LEN"-row] = len(table)
    kPlayer,     // g[key] = _player_handle()
    kArtOverride,  // g[key] = _h.art_dev_override_code()
    kDevFlag,    // g[key] = 1 if the --developer flag else 0: the C
                 //   dev_log::developer_mode() (Ruling OVR-1 slice 4f, which
                 //   refines I3-2 here: native code never asks
                 //   dev_mode.is_enabled() by name, so a patch of it is not
                 //   followed; a test sets _dauntless_host.developer_mode;
                 //   T20 slice 20-F2 fix round 1, review X I-1)
};

struct Row {
    Op op;
    const char* mod;   // the bound name read (a module, or kFrom's attr)
    const char* attr;  // the attribute (or the dial's name; a kImport row's
                       // submodule name in its package)
    const char* key;   // the Global's Python name (a "%d" pattern for kEnum /
                       // kTable3; kTable3's length key is the next field)
    const char* len_key = nullptr;
    // A kImport row's package (the import statement binds the package's
    // attribute: `from engine import dev_nebula_dials`, `from engine.appc
    // import tractor`).
    const char* pkg = nullptr;
};

constexpr const char* kNebulaDials = "engine.dev_nebula_dials";
constexpr const char* kSd = "engine.appc.sensor_detection";
constexpr const char* kSensorDials = "engine.appc.sensor_dials";
constexpr const char* kOcc = "engine.appc.sensor_occlusion";
constexpr const char* kWs = "engine.appc.weapon_subsystems";
constexpr const char* kCombat = "engine.appc.combat";
constexpr const char* kProjectiles = "engine.appc.projectiles";
constexpr const char* kTractor = "engine.appc.tractor";
constexpr const char* kSubsystems = "engine.appc.subsystems";
constexpr const char* kShips = "engine.appc.ships";

// The deleted _globals(), row for row, in its dict's insertion order.
const Row kRows[] = {
    {Op::kImport, kNebulaDials, "dev_nebula_dials", nullptr, nullptr, "engine"},
    {Op::kImport, kSd, "sensor_detection", nullptr, nullptr, "engine.appc"},
    {Op::kImport, kSensorDials, "sensor_dials", nullptr, nullptr, "engine.appc"},
    {Op::kImport, kOcc, "sensor_occlusion", nullptr, nullptr, "engine.appc"},
    // _SENSOR_DIALS (sensor_media's identity thresholds last: Stage 5b B9).
    {Op::kDial, kSensorDials, "sensorless_range_gu", "sensorless_range_gu"},
    {Op::kDial, kSensorDials, "cloak_bubble_cap_gu", "cloak_bubble_cap_gu"},
    {Op::kDial, kSensorDials, "overboost_threshold", "overboost_threshold"},
    {Op::kDial, kSensorDials, "min_blocker_radius_gu", "min_blocker_radius_gu"},
    {Op::kDial, kSensorDials, "field_unknown_threshold", "field_unknown_threshold"},
    {Op::kDial, kSensorDials, "nebula_unknown_threshold", "nebula_unknown_threshold"},
    {Op::kCallFloat, kNebulaDials, "conceal_cap", "conceal_cap"},
    {Op::kDevFlag, nullptr, nullptr, "dev_mode"},
    {Op::kCallBit, kOcc, "enabled", "occ_enabled"},
    {Op::kAttrBit, kSd, "ENHANCED_SENSOR_CONTEST", "enhanced_sensor_contest"},
    // _CONSTANTS
    {Op::kAttrFloat, kSd, "CONCEAL_K", "CONCEAL_K"},
    {Op::kAttrFloat, kSd, "LOCK_BREAK_T", "LOCK_BREAK_T"},
    {Op::kAttrFloat, kSd, "HYSTERESIS", "HYSTERESIS"},
    {Op::kAttrFloat, kSd, "PROFILE_CONCEALMENT_CAP", "PROFILE_CONCEALMENT_CAP"},
    {Op::kAttrFloat, kSd, "CLOAK_RANGE_FACTOR", "CLOAK_RANGE_FACTOR"},
    {Op::kAttrFloat, kSd, "CLOAK_DETECTION_BASE_GU", "CLOAK_DETECTION_BASE_GU"},
    {Op::kImport, kWs, "weapon_subsystems", nullptr, nullptr, "engine.appc"},
    // _WEAPON_CONSTANTS (K1 geometry; PHASER_MAX_RANGE_GU: K1's pump gate)
    {Op::kAttrFloat, kWs, "_TORPEDO_CONE_HALF_ANGLE", "TORPEDO_CONE_HALF_ANGLE"},
    {Op::kAttrFloat, kWs, "_PULSE_RANGE_GATE_SECONDS", "PULSE_RANGE_GATE_SECONDS"},
    {Op::kAttrFloat, kWs, "PHASER_MAX_RANGE_GU", "PHASER_MAX_RANGE_GU"},
    {Op::kEnumFloat, kWs, "PULSE_COST_SCALE_BY_POWER_SETTING", "PULSE_COST_SCALE_%d"},
    // A cannon's native launch (launch deferral, Task 3): GetDamageScale.
    {Op::kEnumFloat, kWs, "PULSE_DAMAGE_SCALE_BY_POWER_SETTING", "PULSE_DAMAGE_SCALE_%d"},
    // K2: the dwell flush threshold and the shield ellipsoid scale.
    {Op::kImport, kCombat, "combat", nullptr, nullptr, "engine.appc"},
    {Op::kAttrFloat, kWs, "BEAM_DWELL_FLUSH_S", "BEAM_DWELL_FLUSH_S"},
    {Op::kAttrFloat, kCombat, "SHIELD_ELLIPSOID_AXIS_SCALE", "SHIELD_ELLIPSOID_AXIS_SCALE"},
    // K3: the guidance lead term.
    {Op::kImport, kProjectiles, "projectiles", nullptr, nullptr, "engine.appc"},
    {Op::kAttrFloat, kProjectiles, "_LEAD_ACCEL_K", "LEAD_ACCEL_K"},
    // K1's 0.33 s timer gate; K1's beam edge.
    {Op::kAttrFloat, kWs, "FIRE_TIMER_THRESHOLD", "FIRE_TIMER_THRESHOLD"},
    {Op::kAttrFloat, kWs, "BEAM_ON_DELAY_S", "BEAM_ON_DELAY_S"},
    // K0: the phaser drain by power level, three entries (0.0 past the
    // table's end) and its length.
    {Op::kTable3, kWs, "PHASER_DISCHARGE_BY_POWER_LEVEL", "PHASER_DISCHARGE_%d",
     "PHASER_DISCHARGE_LEN"},
    // Tractors native: the force constants and K1's engage range.
    {Op::kImport, kTractor, "tractor", nullptr, nullptr, "engine.appc"},
    {Op::kAttrFloat, kTractor, "TRACTOR_REFERENCE_MASS", "TRACTOR_REFERENCE_MASS"},
    {Op::kAttrFloat, kTractor, "TRACTOR_REFERENCE_SPEED_GUPS", "TRACTOR_REFERENCE_SPEED_GUPS"},
    {Op::kAttrFloat, kTractor, "TRACTOR_MAX_SPEED_GUPS", "TRACTOR_MAX_SPEED_GUPS"},
    {Op::kAttrFloat, kTractor, "TRACTOR_FALLBACK_MASS", "TRACTOR_FALLBACK_MASS"},
    {Op::kAttrFloat, kTractor, "TRACTOR_TOW_DRAG_FRACTION", "TRACTOR_TOW_DRAG_FRACTION"},
    {Op::kAttrFloat, kTractor, "TRACTOR_DOCK_GENTLE_FRACTION", "TRACTOR_DOCK_GENTLE_FRACTION"},
    {Op::kAttrFloat, kTractor, "TRACTOR_STANDOFF_MARGIN_GU", "TRACTOR_STANDOFF_MARGIN_GU"},
    {Op::kAttrFloat, kTractor, "_EPS", "TRACTOR_EPS"},
    {Op::kAttrFloat, kWs, "TRACTOR_MAX_RANGE_GU", "TRACTOR_MAX_RANGE_GU"},
    // The native shield piece's cadence, the power piece's interval, the
    // cloak piece's starvation threshold.
    {Op::kImport, kSubsystems, "subsystems", nullptr, nullptr, "engine.appc"},
    {Op::kAttrFloat, kSubsystems, "SHIELD_CHARGE_PERIOD_S", "SHIELD_CHARGE_PERIOD_S"},
    {Op::kAttrFloat, kSubsystems, "PowerSubsystem.POWER_INTERVAL", "POWER_INTERVAL"},
    {Op::kAttrFloat, kSubsystems, "CloakingSubsystem.MIN_RESERVE_TO_HOLD_CLOAK",
     "MIN_RESERVE_TO_HOLD_CLOAK"},
    // Articulation's state inputs: the player, the dev override and the
    // alert levels state_for compares against.
    {Op::kPlayer, nullptr, nullptr, "player_handle"},
    {Op::kArtOverride, nullptr, nullptr, "art_dev_override"},
    {Op::kFrom, kShips, "ShipClass", nullptr},
    {Op::kAttrInt, "ShipClass", "RED_ALERT", "RED_ALERT"},
    {Op::kAttrInt, "ShipClass", "YELLOW_ALERT", "YELLOW_ALERT"},
};

// `<bound>.<a>.<b>...` (a dotted attribute: each step read in turn).
Ref dotted(PyObject* o, const char* path) {
    Ref cur = borrow(o);
    std::string s(path);
    std::size_t start = 0;
    for (;;) {
        const std::size_t dot = s.find('.', start);
        const std::string part = s.substr(start, dot == std::string::npos ? dot : dot - start);
        cur = attr(cur.p, part.c_str());
        if (dot == std::string::npos) return cur;
        start = dot + 1;
    }
}

std::string keyed(const char* pattern, Py_ssize_t i) {
    std::string out(pattern);
    const std::size_t at = out.find("%d");
    return out.replace(at, 2, std::to_string(i));
}

// g[key] = v (a Python dict: the deleted _globals()'s, built in its order).
void put(PyObject* g, const std::string& key, PyObject* v) {
    if (PyDict_SetItemString(g, key.c_str(), v) < 0) throw py::error_already_set();
}

// _globals(): the table read, in its order, into a new dict.
Ref read_globals() {
    std::unordered_map<std::string, Ref> bound;  // the function's locals
    auto name = [&](const char* n) -> PyObject* { return bound.at(n).p; };
    Ref g = own(PyDict_New());
    for (const Row& r : kRows) {
        switch (r.op) {
        case Op::kImport:
            // `import a.b as c` / `from a import b`: the package's attribute.
            bound[r.mod] = from_import(r.pkg, r.attr);
            break;
        case Op::kFrom: {
            Ref m = own(co::module(r.mod));
            bound[r.attr] = attr(m.p, r.attr);
            break;
        }
        case Op::kDial: {
            Ref get = attr(name(r.mod), "get");
            Ref dial = own(PyUnicode_FromString(r.attr));
            put(g.p, r.key, ks::call(get.p, {dial.p}).p);
            break;
        }
        case Op::kCallFloat: {
            Ref fn = attr(name(r.mod), r.attr);
            Ref v = ks::call(fn.p, {});
            put(g.p, r.key, as_float(v.p).p);
            break;
        }
        case Op::kCallBit: {
            Ref fn = attr(name(r.mod), r.attr);
            Ref v = ks::call(fn.p, {});
            Ref bit = own(PyLong_FromLong(ks::truth(v.p) ? 1 : 0));
            put(g.p, r.key, bit.p);
            break;
        }
        case Op::kAttrBit: {
            Ref v = attr(name(r.mod), r.attr);
            Ref bit = own(PyLong_FromLong(ks::truth(v.p) ? 1 : 0));
            put(g.p, r.key, bit.p);
            break;
        }
        case Op::kAttrFloat: {
            Ref v = dotted(name(r.mod), r.attr);
            put(g.p, r.key, as_float(v.p).p);
            break;
        }
        case Op::kAttrInt: {
            Ref v = attr(name(r.mod), r.attr);
            put(g.p, r.key, own(PyNumber_Long(v.p)).p);
            break;
        }
        case Op::kEnumFloat: {
            Ref seq = attr(name(r.mod), r.attr);
            Ref it = own(PyObject_GetIter(seq.p));
            Py_ssize_t i = 0;
            while (PyObject* raw = PyIter_Next(it.p)) {
                Ref v(raw);
                put(g.p, keyed(r.key, i), as_float(v.p).p);
                ++i;
            }
            if (PyErr_Occurred()) throw py::error_already_set();
            break;
        }
        case Op::kTable3: {
            Ref table = attr(name(r.mod), r.attr);
            for (Py_ssize_t i = 0; i < 3; ++i) {
                const Py_ssize_t n = PyObject_Length(table.p);
                if (n < 0) throw py::error_already_set();
                Ref v;
                if (i < n) {
                    Ref k = own(PyLong_FromSsize_t(i));
                    Ref item = own(PyObject_GetItem(table.p, k.p));
                    v = as_float(item.p);
                } else {
                    v = own(PyFloat_FromDouble(0.0));
                }
                put(g.p, keyed(r.key, i), v.p);
            }
            const Py_ssize_t n = PyObject_Length(table.p);
            if (n < 0) throw py::error_already_set();
            put(g.p, r.len_key, own(PyLong_FromSsize_t(n)).p);
            break;
        }
        case Op::kPlayer:
            put(g.p, r.key, own(PyLong_FromLongLong(player_handle())).p);
            break;
        case Op::kArtOverride:
            put(g.p, r.key,
                own(PyLong_FromLong(dauntless::host::articulation::dev_override_code())).p);
            break;
        case Op::kDevFlag: {
            const int on = dauntless::host::dev_log::developer_mode();
            if (on < 0) throw py::error_already_set();
            put(g.p, r.key, own(PyLong_FromLong(on)).p);
            break;
        }
        }
    }
    return g;
}

// The globals' store (push_globals' body; the deleted combat_set_globals'
// too): every key checked before any value is stored, then each value cast
// as the binding cast it.
void store_globals(const py::dict& d) {
    std::vector<std::pair<cb::Global, py::handle>> parsed;
    for (auto item : d)
        parsed.emplace_back(cb::global_by_name(py::cast<std::string>(item.first)), item.second);
    auto& mi = cb::mirror();
    for (const auto& [gl, v] : parsed) {
        if (cb::global_is_int(gl))
            mi.set_global_i(gl, py::cast<std::int64_t>(v));
        else
            mi.set_global_f(gl, py::cast<double>(v));
    }
}

// push_globals(): the thread FIRST; nothing before configure()
// (native_combat._enabled is True, by name); then every row read and
// stored.
// push_globals' bodies entered past the thread check (TEST ONLY:
// test_globals_pushes(), the CC-5 spies' gate).
std::uint64_t g_pushes = 0;

void push_globals() {
    main_only("push_globals");
    g_pushes += 1;
    if (!dauntless::host::row_register::live()) return;
    Ref g = read_globals();
    store_globals(py::reinterpret_borrow<py::dict>(g.p));
}

const char* op_name(Op op) {
    switch (op) {
    case Op::kImport: return "import";
    case Op::kFrom: return "from";
    case Op::kDial: return "dial";
    case Op::kCallFloat: return "call_float";
    case Op::kCallBit: return "call_bit";
    case Op::kAttrBit: return "attr_bit";
    case Op::kAttrFloat: return "attr_float";
    case Op::kAttrInt: return "attr_int";
    case Op::kEnumFloat: return "enum_float";
    case Op::kTable3: return "table3";
    case Op::kPlayer: return "player";
    case Op::kArtOverride: return "art_override";
    case Op::kDevFlag: return "dev_flag";
    }
    return "?";
}

py::object opt(const char* s) { return s == nullptr ? py::object(py::none()) : py::str(s); }

// test_globals_keys(rows): the table's keys in order (a "%d" pattern for an
// enumerated row), or its rows (op, bound name, attribute, key, length
// key), built from the static table alone.
py::list globals_keys(bool rows) {
    py::list out;
    for (const Row& r : kRows) {
        if (rows) {
            out.append(py::make_tuple(op_name(r.op), opt(r.mod), opt(r.attr), opt(r.key),
                                      opt(r.len_key)));
            continue;
        }
        if (r.key != nullptr) out.append(py::str(r.key));
        if (r.len_key != nullptr) out.append(py::str(r.len_key));
    }
    return out;
}

}  // namespace

void install(py::module_& m) {
    m.def("globals_push", [] { push_globals(); },
          "native_combat.push_globals (its alias): every dial, flag and constant read BY NAME "
          "from its Python home and pushed (mirror_globals.h THE GLOBALS TABLE). The main "
          "thread only; nothing before configure().");
    m.def("player_push", [] { push_player(); },
          "native_combat.push_player (its alias): the current game's player (its `_player` "
          "field, never GetPlayer) into the mirror's player global as its Object handle, -1 "
          "for none. The main thread only; nothing before configure().");
    m.def("player_current",
          [] { return py::reinterpret_steal<py::object>(current_player().release()); },
          "The current game's player, from its `_player` field (never GetPlayer: the Appc "
          "contract), or None (row_register.h THE PUSH's player test).");
    m.def("test_globals_pushes", [] { return g_pushes; },
          "TEST-ONLY: push_globals' bodies entered past the thread check, since the process "
          "began (compare deltas).");
    m.def("test_globals_keys", [](bool rows) { return globals_keys(rows); },
          py::arg("rows") = false,
          "TEST-ONLY: THE GLOBALS TABLE's keys in its read order (\"%d\" patterns for the "
          "enumerated rows), or with rows its rows (op, bound name, attribute, key, length "
          "key), from the static table.");
}

PyObject* player_current_c() {
    try {
        return current_player().release();
    } catch (...) {
        cxx_errors::set_from_current();
        return nullptr;
    }
}

int push_player_c() {
    try {
        push_player();
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace dauntless::host::mirror_globals
