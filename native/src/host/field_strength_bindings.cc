// native/src/host/field_strength_bindings.cc -- see
// field_strength_bindings.h.
//
// The field strength family, moved out of host_bindings.cc unchanged (C
// runtime phase 2 hygiene, Task 3 slice 3.10): native subsystems_hidden
// (`fieldstr`: far_tier's pushed inputs, the view, frames from the set
// rows, the belt, the target, field_strength_at), with its nine
// registrations (install, called at their old place in PYBIND11_MODULE).
// Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "field_strength_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <utility>
#include <variant>
#include <vector>

#include "cxx_errors.h"            // THE GUARD: every raw entry registered through it
#include "dev_log.h"               // log_swallowed
#include "firefb.h"                // the fire path's fallback counters
#include "host_bindings_shared.h"  // main_first
#include "instance_dict.h"         // k0_dict_of
#include "k1session.h"             // k1session::import_app / host
#include "native_context.h"        // nativectx::Scope
#include "pyhelp.h"
#include "sensor_queries.h"        // concealment_at_row, is_hidden_by_cloak_row
#include "set_frames.h"            // THE PROFILE TABLE
#include "set_index_bindings.h"    // cset::read (the set index family)
#include "startfire.h"             // startfire::need / host / row_of / xform_ok
#include "store_offmain.h"         // require_main
#include "dauntless/combat/field_strength.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/published_poses.h"   // combat_pose

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

namespace {

using dauntless::host::k0_dict_of;

}  // namespace

// ── subsystems_hidden native (Stage 5b, spec B9 and its §7.2 amendment) ─────
// combat_subsystems_hidden(obj) answers sensor_media.subsystems_hidden(obj)
// (its frozen copy's answers are recorded in tests/fixtures/
// fire_glue_vectors.json.gz, hidden/*) for the AI's
// target-subsystem sync, in its order:
//   1. sensor_detection.is_hidden_by_cloak: the kernel's (sensor_detect.h),
//      its counters bumped where the Python bumps them;
//   2. far_tier.field_strength_at: the double port (combat field_strength.h)
//      over far_tier's tiles and belt as far_tier last PUSHED them (every
//      writer pushes: _push_sources, reset, _fill_belt), the viewed set and
//      the target's set read in place (spec §7.2, "B9 amended"), each set's frame from its
//      mirror row (`profile` identity is the frame key, `anchor` its anchor);
//   3. `>= field_unknown_threshold` (a pushed Global);
//   4. sensor_detection.concealment_at: the kernel's; any exception is
//      medium_unknown's `except Exception` (log_swallowed, 0.0);
//   5. `>= nebula_unknown_threshold`.
// Only the viewed set's tiles exist (sensor_media.py:11-13): a target in an
// unviewed set reads 0 -- reproduced, not fixed (spec B9).
//
// FALLBACKS (B13), each counted in firefb by name:
//   hidden_target_row   the target is not a live, positioned Object row in a
//                       set the mirror names, or native combat is off:
//                       the whole sensor_media.subsystems_hidden;
//   hidden_view         frames.viewing_set()'s inputs are not of an exact
//                       shape (the set manager, its rendered name, the
//                       current game's player, a set's background model);
//   hidden_frame_row    a set row the frame needs is unnamed or stale, or a
//                       set flagged mapped has no profile (its frame could
//                       be a system's the row cannot name);
//   hidden_belt_miss    the view's system's belt is not the pushed one;
//   hidden_source_stale far_tier's live tiles (or belt) are not the pushed
//                       object, or a pushed source held a value with no exact
//                       double (not an exact int within 2**53 or float);
// the last four answer the field step with far_tier.field_strength_at.
// A belt-cache MISS Python would fill is filled by far_tier._fill_belt (one
// Python call, which pushes) at the point Python fills: counted
// hidden_belt_fill (combat_field_counts), a cache fill, not a fallback (spec
// §7.2, "B9 amended").
// Where the Python raises inside field_strength_at (FieldRaises), the
// exception is built as CPython builds it and handed to far_tier._swallow,
// then 0.0, as its `except` does.
// The module state, the classes and far_tier's _UNSET are read once (engine
// internals, B3); module globals and instance dicts are read in place at
// each call. No App method is checked for an override (the Appc contract).
// Our design.
namespace fieldstr {

namespace cb = dauntless::combat;
using firefb::Key;
using pyhelp::borrow;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

using pyhelp::boundary;
using pyhelp::call;
using pyhelp::global;
using startfire::need;

namespace {

struct Host {
    PyObject *sm_d, *ft_d, *game_d;
    PyObject *SetManager, *SetDict, *SetClass, *BridgeSet, *Game, *ObjectClass, *DiscSource;
    PyObject* UNSET;
    PyObject *s_subsystems_hidden, *s_tiles, *s_belt_cache, *s_fill_belt;
    PyObject *s_field_strength_at, *s_swallow, *s_current_game;
    PyObject *s_g_kSetManager, *s_rendered_set_name, *s_set_dict, *s_bridge;
    PyObject *s_background_model, *s_player, *s_mapped, *s_objects;
    PyObject *s_shape, *s_sphere, *s_centre_gu, *s_normal, *s_table;
    PyObject *s_outer_fade_gu, *s_scale_height_frac, *s_scale_height_min_gu;
    PyObject *s_sphere_radius_gu, *s_sphere_edge_frac, *s_ctx_field, *s_ctx_conceal;
};

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto intern = [](const char* s) { return need(PyUnicode_InternFromString(s)); };
        auto module = [](const char* name) { return need(PyImport_ImportModule(name)); };  // held
        auto globals_of = [&](const char* name) { return PyModule_GetDict(module(name)); };
        auto cls = [&](const char* mod, const char* name) {
            Ref m = own(PyImport_ImportModule(mod));
            return need(PyObject_GetAttrString(m.p, name));  // held
        };
        p->sm_d = globals_of("engine.appc.sensor_media");
        p->ft_d = globals_of("engine.rocks.far_tier");
        p->game_d = globals_of("engine.core.game");
        p->SetManager = cls("engine.appc.sets", "SetManager");
        p->SetDict = cls("engine.appc.sets", "_SetDict");
        p->SetClass = cls("engine.appc.sets", "SetClass");
        p->BridgeSet = cls("engine.appc.bridge_set", "BridgeSet");
        p->Game = cls("engine.core.game", "Game");
        p->ObjectClass = cls("engine.appc.objects", "ObjectClass");
        p->DiscSource = cls("engine.rocks.density", "DiscSource");
        p->UNSET = need(PyDict_GetItemString(p->ft_d, "_UNSET"));
        Py_INCREF(p->UNSET);
        p->s_subsystems_hidden = intern("subsystems_hidden");
        p->s_tiles = intern("_tiles");
        p->s_belt_cache = intern("_belt_cache");
        p->s_fill_belt = intern("_fill_belt");
        p->s_field_strength_at = intern("field_strength_at");
        p->s_swallow = intern("_swallow");
        p->s_current_game = intern("_current_game");
        p->s_g_kSetManager = intern("g_kSetManager");
        p->s_rendered_set_name = intern("_rendered_set_name");
        p->s_set_dict = intern("_set_dict");
        p->s_bridge = intern("bridge");
        p->s_background_model = intern("_background_model");
        p->s_player = intern("_player");
        p->s_mapped = intern("_system_map_applied");   // region_hooks._FLAG_ATTR
        p->s_objects = intern("_objects");
        p->s_shape = intern("shape");
        p->s_sphere = intern("sphere");
        p->s_centre_gu = intern("centre_gu");
        p->s_normal = intern("normal");
        p->s_table = intern("table");
        p->s_outer_fade_gu = intern("outer_fade_gu");
        p->s_scale_height_frac = intern("scale_height_frac");
        p->s_scale_height_min_gu = intern("scale_height_min_gu");
        p->s_sphere_radius_gu = intern("sphere_radius_gu");
        p->s_sphere_edge_frac = intern("sphere_edge_frac");
        p->s_ctx_field = intern("field_strength_at");
        p->s_ctx_conceal = intern("sensor_media.medium_unknown concealment_at");
        return p;
    }();
    return *h;
}

// A module global, borrowed (nullptr: missing; never raises past a lookup
// error).
PyObject* glob(PyObject* d, PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == nullptr && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// o's instance dict if it is an exact dict, read in place (built when the
// object has none yet: reading `__dict__` builds it in Python too).
Ref dict_of(PyObject* o) {
    if (PyObject* d = k0_dict_of(o)) return borrow(d);
    PyObject* d = PyObject_GenericGetDict(o, nullptr);
    if (d == nullptr) {
        PyErr_Clear();
        return Ref();
    }
    Ref r(d);
    if (!PyDict_CheckExact(d)) return Ref();
    return r;
}

// d[name], borrowed, or nullptr.
PyObject* item(PyObject* d, PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == nullptr && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// The row handle `obj` carries (native_base.h) naming a row of `kind`: its
// handle, else -1 (startfire's reader), which every caller takes as "no
// row" and answers with its counted fallback (hidden_target_row,
// hidden_frame_row; spec B13), never a guess.
std::int64_t row_of(PyObject* obj, cb::Kind kind) {
    return startfire::row_of(startfire::host(), obj, kind);
}

// ── far_tier's pushed inputs ────────────────────────────────────────────────

// A Python number as far_tier's arithmetic reads it: an exact float, or an
// exact int within +-2**53 (so its int arithmetic and the double arithmetic
// round alike).
bool number(PyObject* v, double* out) {
    if (PyFloat_CheckExact(v)) {
        *out = PyFloat_AS_DOUBLE(v);
        return true;
    }
    if (PyLong_CheckExact(v)) {
        int overflow = 0;
        const long long i = PyLong_AsLongLongAndOverflow(v, &overflow);
        if (overflow != 0 || (i == -1 && PyErr_Occurred())) {
            PyErr_Clear();
            return false;
        }
        constexpr long long kExact = 1LL << 53;
        if (i > kExact || i < -kExact) return false;
        *out = static_cast<double>(i);
        return true;
    }
    return false;
}

// An exact tuple or list of exactly `n` numbers.
bool numbers(PyObject* seq, std::size_t n, double* out) {
    if (!PyTuple_CheckExact(seq) && !PyList_CheckExact(seq)) return false;
    if (static_cast<std::size_t>(PySequence_Fast_GET_SIZE(seq)) != n) return false;
    PyObject** items = PySequence_Fast_ITEMS(seq);
    for (std::size_t i = 0; i < n; ++i)
        if (!number(items[i], &out[i])) return false;
    return true;
}

// One density.DiscSource as source_strength reads it, or false.
bool parse_source(PyObject* src, cb::FieldSource* out) {
    Host& h = host();
    if (Py_TYPE(src) != reinterpret_cast<PyTypeObject*>(h.DiscSource)) return false;
    Ref d = dict_of(src);
    if (d.p == nullptr) return false;
    auto field = [&](PyObject* name) { return item(d.p, name); };
    PyObject* shape = field(h.s_shape);
    if (shape == nullptr || !PyUnicode_CheckExact(shape)) return false;
    double c[3];
    PyObject* centre = field(h.s_centre_gu);
    if (centre == nullptr || !numbers(centre, 3, c)) return false;
    out->cx = c[0];
    out->cy = c[1];
    out->cz = c[2];
    const int sphere = PyUnicode_Compare(shape, h.s_sphere);
    if (sphere == -1 && PyErr_Occurred()) throw py::error_already_set();
    out->sphere = sphere == 0;
    if (out->sphere) {
        PyObject* r = field(h.s_sphere_radius_gu);
        PyObject* e = field(h.s_sphere_edge_frac);
        return r != nullptr && e != nullptr && number(r, &out->radius) &&
               number(e, &out->edge_frac);
    }
    double n[3];
    PyObject* normal = field(h.s_normal);
    if (normal == nullptr || !numbers(normal, 3, n)) return false;
    out->nx = n[0];
    out->ny = n[1];
    out->nz = n[2];
    for (auto [name, dst] : {std::pair{h.s_outer_fade_gu, &out->outer_fade_gu},
                             std::pair{h.s_scale_height_frac, &out->scale_height_frac},
                             std::pair{h.s_scale_height_min_gu, &out->scale_height_min_gu}}) {
        PyObject* v = field(name);
        if (v == nullptr || !number(v, dst)) return false;
    }
    PyObject* table = field(h.s_table);
    if (table == nullptr || (!PyTuple_CheckExact(table) && !PyList_CheckExact(table)))
        return false;
    const Py_ssize_t rows = PySequence_Fast_GET_SIZE(table);
    out->table.clear();
    out->table.reserve(static_cast<std::size_t>(rows));
    for (Py_ssize_t i = 0; i < rows; ++i) {
        double row[2];
        if (!numbers(PySequence_Fast_ITEMS(table)[i], 2, row)) return false;
        out->table.push_back({row[0], row[1]});
    }
    return true;
}

// A pushed list of sources: the list object and its members (held, so an
// identity compare can never meet a reused address), and what they parsed to
// (`ok` false: a member with no exact native value).
struct Sources {
    PyObject* obj = nullptr;
    std::vector<PyObject*> members;
    bool ok = true;
    std::vector<cb::FieldSource> parsed;

    void reset() {
        Py_CLEAR(obj);
        for (PyObject* o : members) Py_DECREF(o);
        members.clear();
        parsed.clear();
        ok = true;
    }

    // Store `seq` (an exact list or tuple; anything else stores ok = false).
    // `ok` is true only once every member parsed: a parse that throws
    // leaves it false, never a partial `parsed` marked usable.
    void store(PyObject* seq) {
        reset();
        ok = false;
        obj = Py_NewRef(seq);
        if (!PyTuple_CheckExact(seq) && !PyList_CheckExact(seq)) return;
        const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
        for (Py_ssize_t i = 0; i < n; ++i) members.push_back(Py_NewRef(PySequence_Fast_ITEMS(seq)[i]));
        for (PyObject* m : members) {
            cb::FieldSource s;
            if (!parse_source(m, &s)) {
                parsed.clear();
                return;
            }
            parsed.push_back(std::move(s));
        }
        ok = true;
    }

    // `live` is the pushed object, its members unchanged.
    bool matches(PyObject* live) const {
        if (live != obj || obj == nullptr) return false;
        if (!PyTuple_CheckExact(live) && !PyList_CheckExact(live)) return false;
        const Py_ssize_t n = PySequence_Fast_GET_SIZE(live);
        if (static_cast<std::size_t>(n) != members.size()) return false;
        for (Py_ssize_t i = 0; i < n; ++i)
            if (PySequence_Fast_ITEMS(live)[i] != members[static_cast<std::size_t>(i)])
                return false;
        return true;
    }
};

struct State {
    bool tiles_unset = true;   // far_tier._tiles is _UNSET (None pushed)
    Sources tiles;
    PyObject* belt_system = nullptr;   // str, held; nullptr: no belt pushed
    std::int64_t belt_profile = -1;
    Sources belt;
    std::uint64_t belt_fills = 0;

    void clear() {
        tiles_unset = true;
        tiles.reset();
        Py_CLEAR(belt_system);
        belt_profile = -1;
        belt.reset();
    }
};

State& state() {
    static State* s = new State();
    return *s;
}

// ── The view (P1: read in place) ────────────────────────────────────────────

bool is_type(PyObject* o, PyObject* cls) {
    return Py_TYPE(o) == reinterpret_cast<PyTypeObject*>(cls);
}

bool is_sub(PyObject* o, PyObject* cls) {
    return PyType_IsSubtype(Py_TYPE(o), reinterpret_cast<PyTypeObject*>(cls)) != 0;
}

// frames.is_space_scene(s) for a set the manager holds; nullopt: not
// answered here.
std::optional<bool> is_space_scene(Host& h, PyObject* s, PyObject* sets) {
    if (!is_sub(s, h.SetClass)) return false;
    if (is_sub(s, h.BridgeSet)) return false;
    if (!is_type(s, h.SetClass)) return std::nullopt;
    // App.g_kSetManager._sets.get("bridge") is pSet
    if (item(sets, h.s_bridge) == s) return false;
    // GetBackgroundModelNIF() is None: bm = getattr(self, "_background_model",
    // None); bm[0] if bm else None.
    Ref d = dict_of(s);
    if (d.p == nullptr) return std::nullopt;
    PyObject* bm = item(d.p, h.s_background_model);
    if (bm == nullptr || bm == Py_None) return true;
    if (!PyTuple_CheckExact(bm)) return std::nullopt;
    if (PyTuple_GET_SIZE(bm) == 0) return true;
    return PyTuple_GET_ITEM(bm, 0) == Py_None;
}

// frames.viewing_set(): a borrowed set (None for none), held alive by the
// manager, the game or the player that names it; nullptr: an input is not of
// an exact shape, or reading App.g_kSetManager raised (hidden_view: the
// Python then raises inside field_strength_at's `try`, as it would).
PyObject* viewing_set_in_place(Host& h);

PyObject* viewing_set(Host& h) {
    try {
        return viewing_set_in_place(h);
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_Exception)) throw;
        return nullptr;
    }
}

PyObject* viewing_set_in_place(Host& h) {
    Ref app = k1session::import_app(k1session::host());
    Ref mgr = own(PyObject_GetAttr(app.p, h.s_g_kSetManager));
    if (!is_type(mgr.p, h.SetManager)) return nullptr;
    Ref md = dict_of(mgr.p);
    if (md.p == nullptr) return nullptr;
    PyObject* name = item(md.p, h.s_rendered_set_name);
    PyObject* sets = item(md.p, h.s_set_dict);    // the _sets property's dict
    if (name == nullptr || sets == nullptr || !is_type(sets, h.SetDict)) return nullptr;
    // get_explicit_rendered_set(): None for no name, else _sets.get(name)
    if (name != Py_None) {
        if (!PyUnicode_CheckExact(name)) return nullptr;
        if (PyObject* s = item(sets, name)) {
            const std::optional<bool> space = is_space_scene(h, s, sets);
            if (!space) return nullptr;
            if (*space) return s;
        }
    }
    // ship_iter.active_set(): App.Game_GetCurrentPlayer(), its set
    PyObject* g = item(h.game_d, h.s_current_game);
    if (g == nullptr) return nullptr;
    if (g == Py_None) return Py_None;
    if (!is_type(g, h.Game)) return nullptr;
    Ref gd = dict_of(g);
    if (gd.p == nullptr) return nullptr;
    PyObject* player = item(gd.p, h.s_player);
    if (player == nullptr) return nullptr;
    if (player == Py_None) return Py_None;
    // player.GetContainingSet(): ObjectClass's getter reads the
    // `_containing_set` slot, an OwnedRef its Object row owns (Stage 7d
    // Task 5): cset::read, else the fallback (a row-less player).
    if (!is_sub(player, h.ObjectClass)) return nullptr;
    PyObject* s = nullptr;
    std::int64_t srow = -1;
    if (cset::read(player, &s, &srow) != 1) return nullptr;
    if (s == Py_None) return Py_None;
    // `pSet is not None and hasattr(pSet, "_objects")`
    if (!is_sub(s, h.SetClass)) return nullptr;
    Ref sd = dict_of(s);
    if (sd.p == nullptr || item(sd.p, h.s_objects) == nullptr) return nullptr;
    return s;
}

// ── Frames from the set rows ────────────────────────────────────────────────

struct Frame {
    bool system = false;        // frame_for's system is not None
    std::int64_t profile = -1;  // its key (the Profile handle)
    double anchor[3] = {0.0, 0.0, 0.0};
};

// frame_for(view) from the view's row; nullopt: hidden_frame_row.
std::optional<Frame> view_frame(Host& h, PyObject* view, std::int64_t vh) {
    Frame f;
    if (view == Py_None) return f;
    const cb::Mirror& m = cb::mirror();
    const cb::SetRow* row = m.set(vh);
    if (row == nullptr || row->profile == cb::kRefUnrepresentable) return std::nullopt;
    if (row->profile == -1) {
        // Unmapped, or mapped with no profile: only the region hook's flag
        // tells (region_hooks.is_mapped); the second's frame may be a
        // system's, which the row cannot name.
        Ref d = dict_of(view);
        if (d.p == nullptr) return std::nullopt;
        PyObject* flag = item(d.p, h.s_mapped);
        if (flag != nullptr && flag != Py_False) return std::nullopt;
        return f;
    }
    if (m.profile(row->profile) == nullptr) return std::nullopt;
    f.system = true;
    f.profile = row->profile;
    for (int i = 0; i < 3; ++i) f.anchor[i] = row->anchor[i];
    return f;
}

// ── The belt ────────────────────────────────────────────────────────────────

// Python raised (FieldRaises) or the fill raised: answered 0.0 after
// far_tier._swallow("field_strength_at", exc), as its `except` does.
struct Swallowed {};

void swallow(Host& h, PyObject* exc) {
    Ref fn = global(h.ft_d, h.s_swallow);
    call(fn.p, {h.s_ctx_field, exc});
}

void swallow_raise(Host& h, const cb::FieldRaises& e) {
    if (e.kind == cb::FieldRaises::Kind::Overflow) {
        errno = ERANGE;   // CPython's float_pow: PyErr_SetFromErrno(OverflowError)
        PyErr_SetFromErrno(PyExc_OverflowError);
    } else {
        PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
    }
    py::error_already_set err;
    swallow(h, err.value().ptr());
}

// The system name whose frame key is `profile`: the pushed belt's, else
// THE PROFILE TABLE's (set_frames.h: system -> (Profile, handle); T20
// slice 20-I3b); nullptr: none. A str key only, as the deleted read of
// native_combat._profiles took. No Python runs.
PyObject* system_named(Host&, std::int64_t profile) {
    State& st = state();
    if (st.belt_system != nullptr && st.belt_profile == profile) return st.belt_system;
    PyObject* k = dauntless::host::set_frames::system_named(profile);
    if (k == nullptr || !PyUnicode_CheckExact(k)) return nullptr;
    return k;
}

// `if system not in _belt_cache: <fill>` then `_belt_cache[system]`, for the
// view's system (frame key `profile`): the pushed belt's sources, or the
// fallback key. Throws Swallowed where the fill raised.
std::variant<const std::vector<cb::FieldSource>*, Key> belt_for(Host& h, std::int64_t profile) {
    State& st = state();
    PyObject* name = system_named(h, profile);
    if (name == nullptr) return Key::hidden_belt_miss;
    Ref keep = borrow(name);
    PyObject* cache = glob(h.ft_d, h.s_belt_cache);
    if (cache == nullptr || !PyDict_CheckExact(cache)) return Key::hidden_belt_miss;
    PyObject* belt = item(cache, name);
    if (belt == nullptr) {
        // far_tier fills here (one system): _fill_belt clears, fills, pushes.
        ++st.belt_fills;
        try {
            Ref fill = global(h.ft_d, h.s_fill_belt);
            call(fill.p, {name});
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_Exception)) throw;
            swallow(h, e.value().ptr());
            throw Swallowed{};
        }
        cache = glob(h.ft_d, h.s_belt_cache);
        if (cache == nullptr || !PyDict_CheckExact(cache)) return Key::hidden_belt_miss;
        belt = item(cache, name);
        if (belt == nullptr) return Key::hidden_belt_miss;
    }
    if (st.belt_system == nullptr) return Key::hidden_belt_miss;
    const int same = PyUnicode_Compare(name, st.belt_system);
    if (same == -1 && PyErr_Occurred()) throw py::error_already_set();
    if (same != 0 || !st.belt.matches(belt)) return Key::hidden_belt_miss;
    if (!st.belt.ok) return Key::hidden_source_stale;
    return &st.belt.parsed;
}

// ── The target ──────────────────────────────────────────────────────────────

// What the target is, read once: its Object row and its containing set.
struct Target {
    std::int64_t row = -1;
    PyObject* pset = Py_None;   // borrowed: what its containing set reads
    std::int64_t pset_row = -1;
};

// The target answers natively (else hidden_target_row): a live,
// positioned Object row, a containing set the mirror names.
bool target_ok(Host& h, PyObject* obj, Target* t) {
    if (!is_sub(obj, h.ObjectClass)) return false;
    t->row = row_of(obj, cb::Kind::Object);
    const cb::Mirror& m = cb::mirror();
    const cb::ObjectRow* o = t->row < 0 ? nullptr : m.object(t->row);
    if (o == nullptr || !startfire::xform_ok(m, *o)) return false;
    // Its containing set, from the row that owns it (Stage 7d Task 5): None,
    // or a live Set row and its object; a -2 (a set the mirror cannot name)
    // and every case cset::read leaves are the fallback.
    PyObject* s = nullptr;
    std::int64_t srow = -1;
    if (cset::read(obj, &s, &srow) != 1) return false;
    t->pset = s;
    if (s == Py_None) return true;
    t->pset_row = srow;
    return srow >= 0 && m.set(srow) != nullptr;
}

// ── field_strength_at ───────────────────────────────────────────────────────

cb::SumRule sum_rule() {
#if PY_VERSION_HEX >= 0x030C0000
    return cb::SumRule::Py312;
#else
    return cb::SumRule::Py311;
#endif
}

// far_tier.field_strength_at(obj) for a target_ok target, statement for
// statement: the answer in *out, or the fallback key (nothing answered).
std::optional<Key> field_strength(Host& h, const Target& t, double* out) {
    State& st = state();
    PyObject* view = viewing_set(h);
    if (view == nullptr) return Key::hidden_view;
    Ref keep_view = borrow(view);
    // `_tiles if _tiles is not _UNSET else []`
    PyObject* live = glob(h.ft_d, h.s_tiles);
    if (live == nullptr) return Key::hidden_source_stale;
    std::span<const cb::FieldSource> tiles;
    if (live == h.UNSET) {
        if (!st.tiles_unset) return Key::hidden_source_stale;
    } else {
        if (st.tiles_unset || !st.tiles.matches(live) || !st.tiles.ok)
            return Key::hidden_source_stale;
        tiles = st.tiles.parsed;
    }
    std::int64_t vh = -1;
    if (view != Py_None) {
        vh = row_of(view, cb::Kind::Set);
        if (vh < 0 || cb::mirror().set(vh) == nullptr) return Key::hidden_frame_row;
    }
    const std::optional<Frame> frame = view_frame(h, view, vh);
    if (!frame) return Key::hidden_frame_row;
    try {
        if (tiles.empty()) {
            if (!frame->system) {
                *out = 0.0;
                return std::nullopt;
            }
            auto belt = belt_for(h, frame->profile);
            if (const Key* why = std::get_if<Key>(&belt)) return *why;
            if (std::get<0>(belt)->empty()) {
                *out = 0.0;
                return std::nullopt;
            }
            // The Python reads `_tiles` again after this block, and the fill
            // ran Python: the tiles checked above must still be the live,
            // pushed ones (`tiles` is a view of the pushed parse). far_tier's
            // _fill_belt pushes only the belt, so this holds in stock play.
            if (glob(h.ft_d, h.s_tiles) != live || (live == h.UNSET) != st.tiles_unset ||
                (live != h.UNSET && (!st.tiles.matches(live) || !st.tiles.ok)))
                return Key::hidden_source_stale;
            if (live != h.UNSET) tiles = st.tiles.parsed;
        }
        // loc = player.GetWorldLocation(); p = (loc.x, loc.y, loc.z)
        const auto& pose = cb::combat_pose(cb::mirror(), t.row);
        double p[3] = {pose.pos[0], pose.pos[1], pose.pos[2]};
        if (t.pset != Py_None && t.pset != view) {
            // off = frames.offset_between(view, pset); None -> 0.0
            if (!frame->system) {
                *out = 0.0;
                return std::nullopt;
            }
            const cb::Mirror& m = cb::mirror();
            const cb::SetRow* row = m.set(t.pset_row);
            if (row == nullptr || row->profile == cb::kRefUnrepresentable) return Key::hidden_frame_row;
            // -1: an unmapped set, or a system without a profile, never the
            // view's (its map has one): another frame. INVARIANT (our
            // design): every set of a mapped system names that system's
            // CURRENT Profile row. A replaced row (a new map object,
            // resolve.reset_cache) is pushed again to every set that named
            // the old one (native_combat._profile_handle), so a set of the
            // view's system never reads -1 or a stale row here.
            if (row->profile == -1) {
                *out = 0.0;
                return std::nullopt;
            }
            // A handle naming no Profile row says nothing about the frame:
            // checked before the compare, so it is never read as another
            // frame. (Not reachable through the mirror today: freeing a
            // Profile row sets the sets naming it to -1, and set_frames.cc's
            // mirror write refuses a dead handle; combat_set_frame is
            // deleted.)
            if (m.profile(row->profile) == nullptr) return Key::hidden_frame_row;
            if (row->profile != frame->profile) {
                *out = 0.0;
                return std::nullopt;
            }
            const double set_anchor[3] = {row->anchor[0], row->anchor[1], row->anchor[2]};
            double q[3];
            cb::field_view_point(p, frame->anchor, set_anchor, q);
            for (int i = 0; i < 3; ++i) p[i] = q[i];
        }
        const double zero[3] = {0.0, 0.0, 0.0};
        const double* anchor = frame->system ? frame->anchor : zero;
        double best = 0.0;
        try {
            best = cb::fold_strength(best, tiles, p, anchor, sum_rule());
        } catch (const cb::FieldRaises& e) {
            swallow_raise(h, e);
            *out = 0.0;
            return std::nullopt;
        }
        if (frame->system) {
            auto belt = belt_for(h, frame->profile);
            if (const Key* why = std::get_if<Key>(&belt)) return *why;
            try {
                best = cb::fold_strength(best, *std::get<0>(belt), p, anchor, sum_rule());
            } catch (const cb::FieldRaises& e) {
                swallow_raise(h, e);
                *out = 0.0;
                return std::nullopt;
            }
        }
        *out = best;
        return std::nullopt;
    } catch (const Swallowed&) {
        *out = 0.0;
        return std::nullopt;
    }
}

// ── subsystems_hidden ───────────────────────────────────────────────────────

// `x >= threshold` for a value the Python returned.
bool at_least(PyObject* x, double threshold) {
    Ref t = own(PyFloat_FromDouble(threshold));
    const int r = PyObject_RichCompareBool(x, t.p, Py_GE);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// medium_unknown's concealment step: sensor_detection.concealment_at(obj)
// inside `except Exception: log_swallowed(...); 0.0`; then `>= threshold`.
// The C entry's body for the target's row (sensor_queries.h: the drift
// clock, the kernel, counted there; a refusal is 0.0): the
// name `concealment_at` is bound to that entry and is never looked up here.
// (The body's own off-main refusal cannot arrive here: subsystems_hidden,
// the only caller, checks the thread first.)
bool concealed(Host& h, const Target& t, double threshold) {
    double c = 0.0;
    if (dauntless::host::sensor_queries::concealment_at_row(t.row, &c) < 0) {
        py::error_already_set e;
        if (!e.matches(PyExc_Exception)) throw e;
        // The C log (dev_log.h; Ruling OVR-1 slice 4f: no lookup).
        if (dauntless::host::dev_log::log_swallowed(h.s_ctx_conceal, e.value().ptr()) < 0)
            throw py::error_already_set();
        return 0.0 >= threshold;
    }
    return c >= threshold;
}

}  // namespace

// sensor_media.subsystems_hidden(obj). `probe`: nullopt where a fallback
// would be taken, and none is taken or counted (the test binding).
std::optional<bool> subsystems_hidden(PyObject* obj, bool probe) {
    // The thread FIRST (Ruling CPA-53): every step below counts (the
    // fallbacks, the native answer, the sensor queries), so off the main
    // thread nothing is looked at and nothing is counted.
    dauntless::host::store_offmain::require_main("combat_subsystems_hidden");
    Host& h = host();
    Target t;
    if (!target_ok(h, obj, &t)) {
        if (probe) return std::nullopt;
        firefb::count(Key::hidden_target_row);
        Ref fn = global(h.sm_d, h.s_subsystems_hidden);
        return truth(call(fn.p, {obj}).p);
    }
    // sensor_detection.is_hidden_by_cloak(obj)
    // (sensor_queries.h: counted there; a kernel refusal is False)
    const int cloaked = dauntless::host::sensor_queries::is_hidden_by_cloak_row(t.row);
    if (cloaked < 0) throw py::error_already_set();
    // Answered here (an input below may still be a counted fallback).
    if (!probe) firefb::count(firefb::Native::hidden_native);
    if (cloaked == 1) return true;
    // medium_unknown: field_strength_at(obj) >= field_unknown_threshold
    const cb::Globals& g = cb::mirror().globals();
    double fs = 0.0;
    if (const std::optional<Key> why = field_strength(h, t, &fs)) {
        if (probe) return std::nullopt;
        firefb::count(*why);
        Ref fn = global(h.ft_d, h.s_field_strength_at);
        if (at_least(call(fn.p, {obj}).p, g.field_unknown_threshold)) return true;
    } else if (fs >= g.field_unknown_threshold) {
        return true;
    }
    return concealed(h, t, g.nebula_unknown_threshold);
}

namespace {

// ── Bindings ────────────────────────────────────────────────────────────────

// THE MAIN-THREAD RULE (T20 slice 20-F1 fix round 1, Ruling CPA-85): the
// three writers below write what the native subsystems_hidden reads, and
// have no real off-main caller (far_tier's writers are the main thread's):
// off the main thread each refuses FIRST, RuntimeError, nothing written.
PyObject* push_tiles_fn(PyObject*, PyObject* tiles) {
    return boundary([&]() -> PyObject* {
        dauntless::host::store_offmain::require_main("combat_field_push_tiles");
        State& st = state();
        if (tiles == Py_None) {
            st.tiles_unset = true;
            st.tiles.reset();
        } else {
            st.tiles_unset = false;
            st.tiles.store(tiles);
        }
        Py_RETURN_NONE;
    });
}

PyObject* push_belt_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    return boundary([&]() -> PyObject* {
        dauntless::host::store_offmain::require_main("combat_field_push_belt");
        if (nargs != 2) {
            PyErr_Format(PyExc_TypeError,
                         "combat_field_push_belt() takes 2 arguments (%zd given)", nargs);
            return nullptr;
        }
        if (!PyUnicode_CheckExact(args[0])) {
            PyErr_SetString(PyExc_TypeError, "combat_field_push_belt: system must be a str");
            return nullptr;
        }
        // The system's Profile row (its set rows' `profile`): THE PROFILE
        // TABLE's (set_frames.h), REF_NONE while no set of the system has
        // resolved one -- read at the push, as the deleted forwarder read
        // native_combat._profiles.
        const long long ph = dauntless::host::set_frames::profile_of(args[0]);
        State& st = state();
        Py_XSETREF(st.belt_system, Py_NewRef(args[0]));
        st.belt_profile = ph;
        st.belt.store(args[1]);
        Py_RETURN_NONE;
    });
}

PyObject* clear_fn(PyObject*, PyObject*) {
    return boundary([&]() -> PyObject* {
        dauntless::host::store_offmain::require_main("combat_field_clear");
        state().clear();
        Py_RETURN_NONE;
    });
}

PyObject* counts_fn(PyObject*, PyObject*) {
    return Py_BuildValue("{s:K}", "hidden_belt_fill",
                         static_cast<unsigned long long>(state().belt_fills));
}

PyObject* reset_counts_fn(PyObject*, PyObject*) {
    if (!main_first("combat_field_reset_counts")) return nullptr;
    state().belt_fills = 0;
    Py_RETURN_NONE;
}

// The parsed sources as Python data (the test dump); nullptr with the error
// set on any failure (every allocation checked).
PyObject* sources_dump(const Sources& s) {
    return boundary([&]() -> PyObject* {
        Ref out = own(PyList_New(0));
        for (const cb::FieldSource& f : s.parsed) {
            Ref table = own(PyList_New(0));
            for (const auto& r : f.table) {
                Ref row = own(Py_BuildValue("(dd)", r[0], r[1]));
                if (PyList_Append(table.p, row.p) < 0) throw py::error_already_set();
            }
            Ref d = own(Py_BuildValue(
                "{s:O,s:(ddd),s:d,s:d,s:(ddd),s:d,s:d,s:d,s:O}", "sphere",
                f.sphere ? Py_True : Py_False, "centre", f.cx, f.cy, f.cz, "radius", f.radius,
                "edge_frac", f.edge_frac, "normal", f.nx, f.ny, f.nz, "outer_fade_gu",
                f.outer_fade_gu, "scale_height_frac", f.scale_height_frac, "scale_height_min_gu",
                f.scale_height_min_gu, "table", table.p));
            if (PyList_Append(out.p, d.p) < 0) throw py::error_already_set();
        }
        return out.release();
    });
}

PyObject* dump_fn(PyObject*, PyObject*) {
    const State& st = state();
    PyObject* tiles = st.tiles_unset ? Py_None : st.tiles.obj;
    PyObject* belt = st.belt.obj != nullptr ? st.belt.obj : Py_None;
    PyObject* system = st.belt_system != nullptr ? st.belt_system : Py_None;
    return Py_BuildValue("{s:O,s:O,s:N,s:O,s:L,s:O,s:O,s:N}", "tiles", tiles, "tiles_ok",
                         st.tiles.ok ? Py_True : Py_False, "tiles_parsed", sources_dump(st.tiles),
                         "belt_system", system, "belt_profile",
                         static_cast<long long>(st.belt_profile), "belt", belt, "belt_ok",
                         st.belt.ok ? Py_True : Py_False, "belt_parsed", sources_dump(st.belt));
}

PyObject* hidden_fn(PyObject*, PyObject* obj) {
    return boundary([&]() -> PyObject* {
        nativectx::Scope scope(nativectx::kEngine);
        return PyBool_FromLong(*subsystems_hidden(obj, false));
    });
}

PyObject* hidden_native_fn(PyObject*, PyObject* obj) {
    return boundary([&]() -> PyObject* {
        nativectx::Scope scope(nativectx::kEngine);
        const std::optional<bool> r = subsystems_hidden(obj, true);
        if (!r) Py_RETURN_NONE;
        return PyBool_FromLong(*r);
    });
}

PyObject* field_native_fn(PyObject*, PyObject* obj) {
    return boundary([&]() -> PyObject* {
        Host& h = host();
        Target t;
        if (!target_ok(h, obj, &t)) Py_RETURN_NONE;
        double fs = 0.0;
        if (field_strength(h, t, &fs)) Py_RETURN_NONE;
        return PyFloat_FromDouble(fs);
    });
}

PyMethodDef push_tiles_def = {
    "combat_field_push_tiles", cxx_errors::meth<&push_tiles_fn>(), METH_O,
    "combat_field_push_tiles(tiles): far_tier._tiles changed (a list of DiscSources, kept "
    "by identity; None for _UNSET)."};
PyMethodDef push_belt_def = {
    "combat_field_push_belt",
    cxx_errors::meth<&push_belt_fn>(), METH_FASTCALL,
    "combat_field_push_belt(system, sources): far_tier._belt_cache[system] was filled with "
    "`sources` (kept by identity); the system's Profile row handle (THE PROFILE TABLE's, "
    "set_frames.h; REF_NONE for none) is read at the push."};
PyMethodDef clear_def = {"combat_field_clear", cxx_errors::meth<&clear_fn>(), METH_NOARGS,
                         "combat_field_clear(): far_tier.reset: no tiles (_UNSET), no belt."};
PyMethodDef counts_def = {
    "combat_field_counts", cxx_errors::meth<&counts_fn>(), METH_NOARGS,
    "combat_field_counts() -> {\"hidden_belt_fill\": n}: belt-cache fills the native "
    "subsystems_hidden made (one far_tier._fill_belt call each; not a fallback: spec "
    "§7.2, B9 amended)."};
PyMethodDef reset_counts_def = {"combat_field_reset_counts", cxx_errors::meth<&reset_counts_fn>(), METH_NOARGS,
                                "combat_field_reset_counts(): zero combat_field_counts()."};
PyMethodDef dump_def = {
    "combat_field_dump", cxx_errors::meth<&dump_fn>(), METH_NOARGS,
    "combat_field_dump() -> dict: the pushed tiles and belt (the objects themselves, "
    "whether they parsed, and what to). For tests."};
PyMethodDef hidden_def = {
    "combat_subsystems_hidden", cxx_errors::meth<&hidden_fn>(), METH_O,
    "combat_subsystems_hidden(obj) -> bool: sensor_media.subsystems_hidden(obj), native, "
    "with its counted fallbacks (spec B9, B13)."};
PyMethodDef hidden_native_def = {
    "combat_subsystems_hidden_native", cxx_errors::meth<&hidden_native_fn>(), METH_O,
    "combat_subsystems_hidden_native(obj) -> bool | None: as combat_subsystems_hidden, "
    "None where a fallback would be taken (none is taken or counted). For tests."};
PyMethodDef field_native_def = {
    "combat_field_strength_native", cxx_errors::meth<&field_native_fn>(), METH_O,
    "combat_field_strength_native(obj) -> float | None: far_tier.field_strength_at(obj) "
    "natively, None where subsystems_hidden would fall back. For tests."};

}  // namespace
}  // namespace fieldstr

namespace field_strength_bindings {

void install(py::module_& m) {
    for (PyMethodDef* def : {&fieldstr::push_tiles_def, &fieldstr::push_belt_def,
                             &fieldstr::clear_def, &fieldstr::counts_def,
                             &fieldstr::reset_counts_def, &fieldstr::dump_def,
                             &fieldstr::hidden_def, &fieldstr::hidden_native_def,
                             &fieldstr::field_native_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

}  // namespace field_strength_bindings
