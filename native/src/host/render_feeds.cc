// native/src/host/render_feeds.cc
//
// THE RENDER FEEDS, natively: see render_feeds.h. Each body follows the
// Python it replaced (native_combat._feed_ready / _view_handle /
// _count_skips / beam_feed, T20 slice 20-I1b) statement for statement
// (CC-5), each by-name callout (callout.h) in the same place.
#include "render_feeds.h"

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "dauntless/combat/beam_feed.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/torpedo_feed.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "native_base.h"
#include "particle_records.h"
#include "store_offmain.h"
#include "torpedoes_native.h"
#include "vfx_bindings.h"
#include "dev_log.h"

namespace dauntless::host::render_feeds {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace kd = dauntless::host::kernel_drivers;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::call;
using ks::call_global;
using ks::global;
using ks::Host;
using ks::own;
using ks::Ref;
using ks::truth;

constexpr std::int64_t kRefNone = -1;

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

Ref int_of(std::int64_t v) { return own(PyLong_FromLongLong(v)); }

std::int64_t as_i64(PyObject* x) {
    const long long v = PyLong_AsLongLong(x);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return static_cast<std::int64_t>(v);
}

void put(PyObject* d, const char* k, PyObject* v) {
    if (PyDict_SetItem(d, nm(k), v) < 0) throw py::error_already_set();
}

// ── THE TALLIES (render_feeds.h) ───────────────────────────────────────────

struct Tally {
    std::int64_t native = 0;          // frames built natively
    std::vector<std::string> names;   // the reasons, in order
    std::vector<std::int64_t> counts;
    std::size_t fixed = 0;            // the reasons a reset zeroes
};

Tally make_tally(std::vector<std::string> names) {
    Tally t;
    t.fixed = names.size();
    t.counts.assign(names.size(), 0);
    t.names = std::move(names);
    return t;
}

Tally& beam() {
    static Tally* t = [] {
        std::vector<std::string> names;
        for (int i = 0; i < static_cast<int>(cb::BeamSkip::kCount); ++i)
            names.emplace_back(cb::beam_skip_name(static_cast<cb::BeamSkip>(i)));
        names.emplace_back("view_row");
        return new Tally(make_tally(std::move(names)));
    }();  // never destroyed (no teardown order)
    return *t;
}

Tally& torp() {
    static Tally* t = [] {
        std::vector<std::string> names;
        for (int i = 0; i < static_cast<int>(cb::TorpedoSkip::kCount); ++i)
            names.emplace_back(cb::torpedo_skip_name(static_cast<cb::TorpedoSkip>(i)));
        names.emplace_back("duplicate");
        names.emplace_back("view_row");
        return new Tally(make_tally(std::move(names)));
    }();
    return *t;
}

Tally& vfx() {
    static Tally* t = new Tally(make_tally(
        {"hit_vfx_set_row", "hit_vfx_frames", "shockwaves_set_row", "shockwaves_frames",
         "warp_in_set_row", "warp_in_frames", "explosion_set_row", "explosion_frames",
         "particles_set_row", "particles_frames", "particles_iid", "view_row"}));
    return *t;
}

constexpr const char* kBeamFeed = "beam feed";
constexpr const char* kTorpedoFeed = "torpedo feed";
constexpr const char* kVfxFeed = "vfx feed";

// One reason's `n` added (`table[why] = table.get(why, 0) + n`); no Python
// runs between the lookup and the store.
void add(Tally& t, const std::string& why, std::int64_t n) {
    for (std::size_t i = 0; i < t.names.size(); ++i) {
        if (t.names[i] == why) {
            t.counts[i] += n;
            return;
        }
    }
    t.names.push_back(why);
    t.counts.push_back(n);
}

// _count_skips' line for one reason: native_combat._log_once((feed, why),
// text), by name. A VFX entry's "frames" skip is worded as what it is since
// the frames moved onto the Set rows (Stage 11+12 Task A3): an entry in a
// set outside the set manager, or whose frame is unresolved.
void log_skip(Host& h, const char* feed, PyObject* why) {
    Ref key = own(Py_BuildValue("(sO)", feed, why));
    Ref suffix = own(PyUnicode_FromString("_frames"));
    const Py_ssize_t frames =
        std::strcmp(feed, kVfxFeed) == 0 ? PyUnicode_Tailmatch(why, suffix.p, 0, PY_SSIZE_T_MAX, 1)
                                         : 0;
    if (frames < 0) throw py::error_already_set();
    Ref msg = own(frames == 1
                      ? PyUnicode_FromFormat(
                            "%s: an entry in a set outside the set manager, or whose frame is "
                            "unresolved (frames.frame_of raised at its door), was skipped (%S); "
                            "the rest of the frame is drawn",
                            feed, why)
                      : PyUnicode_FromFormat(
                            "%s: an item the mirror cannot answer was skipped (%S); the rest of "
                            "the frame is drawn",
                            feed, why));
    if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
}

// _count_skips(table, got, feed): each {reason: n} of `got` added into `t`
// (none: nothing counted), each reason's line logged once.
void count_skips(Host& h, Tally* t, const char* feed, PyObject* got) {
    Ref items = own(PyMapping_Items(got));
    const Py_ssize_t n = PyList_GET_SIZE(items.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        // `for why, n in got.items()`: each item unpacked as Python does (a
        // mapping's items() may yield any 2-sequence; T20 slice 20-Xa,
        // 20-I1b review X M-3: the tuple macros read a list as a tuple).
        Ref item = own(PySequence_Fast(PyList_GET_ITEM(items.p, i),
                                       "cannot unpack non-iterable object"));
        if (PySequence_Fast_GET_SIZE(item.p) != 2) {
            PyErr_Format(PyExc_ValueError, "%s (expected 2, got %zd)",
                         PySequence_Fast_GET_SIZE(item.p) > 2 ? "too many values to unpack"
                                                              : "not enough values to unpack",
                         PySequence_Fast_GET_SIZE(item.p));
            throw py::error_already_set();
        }
        // Both HELD (CPA-66; 20-Xa review X m-5): a list item is that
        // list's own element, and the count's __index__ or the log may
        // replace it while it is in use.
        Ref why = borrow(PySequence_Fast_GET_ITEM(item.p, 0));
        Ref count = borrow(PySequence_Fast_GET_ITEM(item.p, 1));
        const std::int64_t k = as_i64(count.p);
        if (t != nullptr) {
            const char* s = PyUnicode_AsUTF8(why.p);
            if (s == nullptr) throw py::error_already_set();
            add(*t, std::string(s), k);
        }
        log_skip(h, feed, why.p);
    }
}

// One reason counted `n` times (a feed's own: "view_row").
void count_one(Host& h, Tally* t, const char* feed, const char* why, std::int64_t n) {
    Ref got = own(PyDict_New());
    Ref nn = int_of(n);
    put(got.p, why, nn.p);
    count_skips(h, t, feed, got.p);
}

// {"native": n, "skips": {reason: n}}: the tally copied before anything is
// allocated (CPA-66: an allocation may collect, and a collection's
// callbacks may write the tally).
py::dict counts_of(const Tally& t) {
    const std::int64_t native = t.native;
    const std::vector<std::string> names = t.names;
    const std::vector<std::int64_t> counts = t.counts;
    py::dict skips;
    for (std::size_t i = 0; i < names.size(); ++i) skips[py::str(names[i])] = counts[i];
    py::dict d;
    d["native"] = native;
    d["skips"] = skips;
    return d;
}

void reset(Tally& t) {
    t.native = 0;
    for (std::size_t i = 0; i < t.fixed; ++i) t.counts[i] = 0;
}

py::list names_of(const Tally& t) {
    const std::vector<std::string> names(t.names.begin(),
                                         t.names.begin() + static_cast<std::ptrdiff_t>(t.fixed));
    py::list out;
    for (const std::string& n : names) out.append(py::str(n));
    return out;
}

// ── THE FEED CONTEXT (render_feeds.h) ──────────────────────────────────────

// _feed_ready(): the mirror configured (its RuntimeError), host_loop
// imported, and whether host_io has a native module to draw into.
bool ready(Host& h) {
    ks::require_configured(h);
    own(co::module("engine.host_loop"));
    Ref hio = own(co::mod_attr("engine.host_io", "_h"));
    return hio.p != Py_None;
}

struct View {
    Ref set;              // frames.viewing_set()'s answer (None for none)
    std::int64_t handle;  // its Set handle, -1 for none or no Set row
};

// _view_handle(fr, skips, feed): a viewed set with no Set row counted
// "view_row" into `t` (none: nothing counted), its line logged once.
View view_of(Host& h, Tally* t, const char* feed) {
    View v{own(co::call_mod("engine.systems.frames", "viewing_set", {})), kRefNone};
    if (v.set.p == Py_None) return v;
    const std::int64_t vh = dauntless::host::native_base::handle_of(v.set.p, cb::Kind::Set);
    if (vh < 0) {
        count_one(h, t, feed, "view_row", 1);
        return v;
    }
    v.handle = vh;
    return v;
}

// ── THE BEAM FEED (beam_feed) ──────────────────────────────────────────────

// combat_beam_feed(ships, ctx), or the armed "beam.feed" fn.
Ref beam_build(PyObject* ships, PyObject* ctx) {
    if (Ref f = kd::armed(kd::Hook::BeamFeed); f.p != nullptr) return call(f.p, {ships, ctx});
    py::tuple r = ks::kernel([&] {
        return dauntless::host::kbind::beam_feed(py::handle(ships),
                                                 py::reinterpret_borrow<py::dict>(ctx));
    });
    return Ref(r.release().ptr());
}

// The beam's _K2Context.delta, the view pre-set as sent (`cx.view = view`):
// "iids" when the key differs, "npc_shields_off" and "player" (a fresh
// context: always), "view_offsets" only when a second viewing_set() read
// is not the view.
Ref beam_delta(PyObject* cx_si, PyObject* view) {
    Ref iids;   // the context's table (`self.iids`), or null
    // THE CONTEXT HEAD (kernel_drivers.h; K2's and K3's too).
    Ref d = kd::context_head(kd::kIidsBeam, cx_si, &iids, true);
    // _view_delta: only while some ship has an instance.
    if (iids.p != nullptr && truth(iids.p)) {
        Ref again = own(co::call_mod("engine.systems.frames", "viewing_set", {}));
        if (again.p != view) {
            Ref offsets = own(PyDict_New());
            if (again.p != Py_None) {
                const std::int64_t h =
                    dauntless::host::native_base::handle_of(again.p, cb::Kind::Set);
                if (h >= 0) {
                    Ref off = own(co::call_mod("engine.systems.frames", "view_offset", {again.p}));
                    Ref hk = int_of(h);
                    if (PyDict_SetItem(offsets.p, hk.p, off.p) < 0) throw py::error_already_set();
                }
            }
            put(d.p, "view_offsets", offsets.p);
        }
    }
    return d;
}

PyObject* beam_feed(PyObject* ships_in, PyObject* si, PyObject* planet_instances) {
    dauntless::host::store_offmain::require_main("combat_beam_feed_frame");
    Host& h = ks::host();
    if (!ready(h)) Py_RETURN_FALSE;
    Ref ships = PyList_CheckExact(ships_in) ? borrow(ships_in) : own(PySequence_List(ships_in));
    kd::resolve_stale_parts(kd::ResolveSite::BeamFeed, ships.p);
    own(co::module("engine.core.step_memo"));
    View view = view_of(h, &beam(), kBeamFeed);
    bool plain = false;
    if (si != Py_None) {
        Ref tracked = own(co::mod_attr("engine.core.tracked_instances", "TrackedInstances"));
        plain = reinterpret_cast<PyObject*>(Py_TYPE(si)) != tracked.p;
    }
    Ref ctx = beam_delta(plain ? Py_None : si, view.set.p);
    if (plain) {
        Ref table = kd::iids_build(si);
        put(ctx.p, "iids", table.p);
    }
    Ref vh = int_of(view.handle);
    put(ctx.p, "view", vh.p);
    Ref origin = own(co::call_mod("engine.systems.frames", "render_origin", {}));
    put(ctx.p, "origin", origin.p);
    Ref memo = own(co::call_mod("engine.core.step_memo", "active", {}));
    put(ctx.p, "use_memo", memo.p);
    Ref width = own(co::mod_attr("engine.host_loop", "PHASER_BEAM_WIDTH_MUTATOR"));
    put(ctx.p, "width_mutator", width.p);
    Ref phaser = own(co::mod_attr("engine.host_loop", "PHASER_BEAM_BRIGHTNESS"));
    put(ctx.p, "phaser_brightness", phaser.p);
    Ref tractor = own(co::mod_attr("engine.host_loop", "TRACTOR_BEAM_BRIGHTNESS"));
    put(ctx.p, "tractor_brightness", tractor.p);
    Ref end_width = own(co::mod_attr("engine.host_loop", "TRACTOR_BEAM_END_WIDTH_SCALE"));
    put(ctx.p, "tractor_end_width_scale", end_width.p);
    {
        py::tuple sets_rows = ks::kernel([&] {
            return dauntless::host::kbind::k2_planets(py::handle(ships.p),
                                                      py::handle(planet_instances));
        });
        Ref rows = borrow(sets_rows[1].ptr());
        sets_rows = py::tuple();
        put(ctx.p, "planets", rows.p);
    }
    Ref r;
    try {
        r = beam_build(ships.p, ctx.p);
    } catch (...) {
        py::error_already_set err = ks::caught();
        kd::iids_unsend(kd::kIidsBeam);   // resend next frame
        throw err;
    }
    Ref parts = own(PySequence_Fast(r.p, "cannot unpack non-iterable object"));
    if (PySequence_Fast_GET_SIZE(parts.p) != 3) {
        PyErr_SetString(PyExc_ValueError, "combat_beam_feed: (n_phasers, n_tractors, skips)");
        throw py::error_already_set();
    }
    Ref skipped = borrow(PySequence_Fast_GET_ITEM(parts.p, 2));
    if (plain)
        kd::iids_unsend(kd::kIidsBeam);
    else
        kd::iids_commit(kd::kIidsBeam);
    if (truth(skipped.p)) count_skips(h, &beam(), kBeamFeed, skipped.p);
    ++beam().native;
    Py_RETURN_TRUE;
}

// ── THE VFX FEED (vfx_feed) ────────────────────────────────────────────────

// _vfx_ctx(skips): {"view": the viewed set's handle, "origin":
// frames.render_origin()}, a view with no Set row counted into `t` (none:
// logged only).
Ref vfx_ctx(Host& h, Tally* t) {
    View view = view_of(h, t, kVfxFeed);
    Ref d = own(PyDict_New());
    Ref vh = int_of(view.handle);
    put(d.p, "view", vh.p);
    Ref origin = own(co::call_mod("engine.systems.frames", "render_origin", {}));
    put(d.p, "origin", origin.p);
    return d;
}

PyObject* vfx_feed() {
    dauntless::host::store_offmain::require_main("combat_vfx_feed_frame");
    Host& h = ks::host();
    if (!ready(h)) Py_RETURN_FALSE;
    Ref ctx = vfx_ctx(h, &vfx());
    py::dict cd = py::reinterpret_borrow<py::dict>(ctx.p);
    {
        py::dict skipped = ks::kernel([&] { return dauntless::host::vfx::push_feeds(cd); });
        if (truth(skipped.ptr())) count_skips(h, &vfx(), kVfxFeed, skipped.ptr());
    }
    {
        py::dict skipped =
            ks::kernel([&] { return dauntless::host::particles::push_feed(cd); });
        if (truth(skipped.ptr())) count_skips(h, &vfx(), kVfxFeed, skipped.ptr());
    }
    ++vfx().native;
    Py_RETURN_TRUE;
}

// ── THE TORPEDO FEED (torpedo_feed) ────────────────────────────────────────

// combat_torpedo_feed(ctx), or the armed "torpedo.feed" fn.
Ref torpedo_build(PyObject* ctx) {
    if (Ref f = kd::armed(kd::Hook::TorpedoFeed); f.p != nullptr) return call(f.p, {ctx});
    py::tuple r = ks::kernel([&] {
        return dauntless::host::kbind::torpedo_feed(py::reinterpret_borrow<py::dict>(ctx));
    });
    return Ref(r.release().ptr());
}

// set_dynamic_lights_budgeted(emitters, caps), or the armed
// "torpedo.lights" fn.
void lights_budgeted(PyObject* emitters, PyObject* caps) {
    if (Ref f = kd::armed(kd::Hook::TorpedoLights); f.p != nullptr) {
        call(f.p, {emitters, caps});
        return;
    }
    if (!PyList_Check(emitters)) {
        PyErr_SetString(PyExc_TypeError,
                        "set_dynamic_lights_budgeted(): incompatible function arguments "
                        "(emitters must be a list)");
        throw py::error_already_set();
    }
    ks::kernel([&] {
        dauntless::host::kbind::set_dynamic_lights_budgeted(
            py::reinterpret_borrow<py::list>(emitters), py::reinterpret_borrow<py::tuple>(caps));
    });
}

PyObject* torpedo_feed(PyObject* /*ship_instances*/, PyObject* ship_emitters, PyObject* player) {
    dauntless::host::store_offmain::require_main("combat_torpedo_feed_frame");
    Host& h = ks::host();
    if (!ready(h)) Py_RETURN_FALSE;
    {
        // `"engine.appc.projectiles" not in sys.modules`: imported (the
        // registry's list). (The `_k3_proj is None` half went with the
        // Python K3 driver, T20 slice 20-I2b: the C driver holds no module.)
        PyObject* modules = PySys_GetObject("modules");  // borrowed
        if (modules == nullptr) {
            PyErr_SetString(PyExc_RuntimeError, "lost sys.modules");
            throw py::error_already_set();
        }
        const int in = PySequence_Contains(modules, nm("engine.appc.projectiles"));
        if (in < 0) throw py::error_already_set();
        if (in == 0) own(co::module("engine.appc.projectiles"));
    }
    // The table made current for the frame (C): (expected rows, repeats,
    // redirty).
    Ref prep = own(dauntless::host::torpedoes::reg::py_table_feed_prepare(nullptr, nullptr));
    Ref expected = borrow(PyTuple_GET_ITEM(prep.p, 0));
    Ref repeats = borrow(PyTuple_GET_ITEM(prep.p, 1));
    const bool redirty = truth(PyTuple_GET_ITEM(prep.p, 2));
    prep = Ref();
    View view = view_of(h, &torp(), kTorpedoFeed);
    Ref eye = own(co::mod_attr("engine.host_loop", "_last_camera_eye"));
    Ref r = ks::with_finally(
        [&] {
            Ref ctx = own(PyDict_New());
            Ref vh = int_of(view.handle);
            put(ctx.p, "view", vh.p);
            Ref origin = own(co::call_mod("engine.systems.frames", "render_origin", {}));
            put(ctx.p, "origin", origin.p);
            Ref brightness = own(co::mod_attr("engine.host_loop", "TORPEDO_BRIGHTNESS"));
            put(ctx.p, "brightness", brightness.p);
            Ref radius = own(co::mod_attr("engine.host_loop", "_TORPEDO_LIGHT_RADIUS_SCALE"));
            put(ctx.p, "light_radius_scale", radius.p);
            Ref intensity = own(co::mod_attr("engine.host_loop", "_TORPEDO_LIGHT_INTENSITY"));
            put(ctx.p, "light_intensity", intensity.p);
            Ref fade = own(co::mod_attr("engine.host_loop", "DYN_LIGHT_FADE_START_GU"));
            put(ctx.p, "fade_start", fade.p);
            Ref cull = own(co::mod_attr("engine.host_loop", "DYN_LIGHT_CULL_GU"));
            put(ctx.p, "cull", cull.p);
            Ref eye_t = eye.p == Py_None ? borrow(Py_None) : own(PySequence_Tuple(eye.p));
            put(ctx.p, "eye", eye_t.p);
            put(ctx.p, "expected_rows", expected.p);
            return torpedo_build(ctx.p);
        },
        [&] {
            if (redirty)   // K3 still sees the repeat
                own(dauntless::host::torpedoes::reg::py_table_mark_dirty(nullptr, nullptr));
        });
    Ref parts = own(PySequence_Fast(r.p, "cannot unpack non-iterable object"));
    if (PySequence_Fast_GET_SIZE(parts.p) != 3) {
        PyErr_SetString(PyExc_ValueError,
                        "combat_torpedo_feed: (n_torpedoes, n_torpedo_lights, skips)");
        throw py::error_already_set();
    }
    Ref skipped = borrow(PySequence_Fast_GET_ITEM(parts.p, 2));
    parts = Ref();
    if (truth(repeats.p) && view.handle != kRefNone) {
        // dict(skipped, duplicate=repeats)
        Ref d = own(PyDict_New());
        if (PyDict_Update(d.p, skipped.p) < 0) throw py::error_already_set();
        put(d.p, "duplicate", repeats.p);
        skipped = std::move(d);
    }
    if (truth(skipped.p)) count_skips(h, &torp(), kTorpedoFeed, skipped.p);
    {
        py::dict lights_skipped =
            ks::kernel([] { return dauntless::host::vfx::take_explosion_skips(); });
        if (truth(lights_skipped.ptr()))
            count_skips(h, &vfx(), kVfxFeed, lights_skipped.ptr());
    }
    // The emitter lights: the native render feed's item E (Python, by name).
    Ref emitters = own(co::call_mod("engine.appc.native_render_feed", "emitter_lights",
                                    {ship_emitters, player}));
    Ref cap = own(co::mod_attr("engine.host_loop", "_LIGHT_CAP"));
    Ref expl = own(co::mod_attr("engine.host_loop", "_LIGHT_BUDGET_EXPLOSIONS"));
    Ref torps = own(co::mod_attr("engine.host_loop", "_LIGHT_BUDGET_TORPEDOES"));
    Ref emit = own(co::mod_attr("engine.host_loop", "_LIGHT_BUDGET_EMITTERS"));
    Ref caps = own(PyTuple_Pack(4, cap.p, expl.p, torps.p, emit.p));
    lights_budgeted(emitters.p, caps.p);
    ++torp().native;
    Py_RETURN_TRUE;
}

}  // namespace

py::dict debug_ctx() {
    Host& h = ks::host();
    ks::require_configured(h);
    Ref ctx = vfx_ctx(h, nullptr);
    return py::reinterpret_steal<py::dict>(ctx.release());
}

void install(py::module_& m) {
    m.def("combat_beam_feed_frame",
          [](py::handle ships, py::handle si, py::handle planet_instances) {
              return py::reinterpret_steal<py::object>(
                  beam_feed(ships.ptr(), si.ptr(), planet_instances.ptr()));
          },
          py::arg("ships"), py::arg("ship_instances"), py::arg("planet_instances") = py::none(),
          "native_combat.beam_feed (its alias): this frame's phaser and tractor beam feeds, "
          "built natively from the mirror and pushed: True; False only when host_io has no "
          "native module. native/src/host/render_feeds.h, THE BEAM FEED.");
    m.def("combat_beam_feed_counts", [] { return counts_of(beam()); },
          "native_combat.beam_feed_counts (its alias): {\"native\": frames built natively, "
          "\"skips\": {reason: items skipped}} since the last reset (every reason).");
    m.def("combat_beam_feed_reset_counts",
          [] {
              dauntless::host::store_offmain::require_main("combat_beam_feed_reset_counts");
              reset(beam());
          },
          "native_combat.reset_beam_feed_counts (its alias): the beam feed's tally zeroed.");
    m.def("combat_beam_skip_names", [] { return names_of(beam()); },
          "The beam feed's skip reasons, in order: the binding's (beam_feed.h BeamSkip), then "
          "\"view_row\" (native_combat._BEAM_SKIPS).");
    m.def("combat_torpedo_feed_frame",
          [](py::handle si, py::handle ship_emitters, py::handle player) {
              return py::reinterpret_steal<py::object>(
                  torpedo_feed(si.ptr(), ship_emitters.ptr(), player.ptr()));
          },
          py::arg("ship_instances"), py::arg("ship_emitters"), py::arg("player"),
          "native_combat.torpedo_feed (its alias): this frame's torpedo descriptors and "
          "dynamic lights, built natively and pushed: True; False only when host_io has no "
          "native module. native/src/host/render_feeds.h, THE TORPEDO FEED.");
    m.def("combat_torpedo_feed_counts", [] { return counts_of(torp()); },
          "native_combat.torpedo_feed_counts (its alias): {\"native\": frames built "
          "natively, \"skips\": {reason: torpedoes skipped}} since the last reset.");
    m.def("combat_torpedo_feed_reset_counts",
          [] {
              dauntless::host::store_offmain::require_main("combat_torpedo_feed_reset_counts");
              reset(torp());
          },
          "native_combat.reset_torpedo_feed_counts (its alias): the torpedo feed's tally "
          "zeroed.");
    m.def("combat_torpedo_skip_names", [] { return names_of(torp()); },
          "The torpedo feed's skip reasons, in order: the binding's (torpedo_feed.h "
          "TorpedoSkip), then \"duplicate\" and \"view_row\" (native_combat._TORP_SKIPS).");
    m.def("combat_vfx_feed_frame", [] { return py::reinterpret_steal<py::object>(vfx_feed()); },
          "native_combat.vfx_feed (its alias): this frame's hit-VFX, shockwave, warp-in flash "
          "and particle-emitter feeds, built natively and pushed: True; False only when "
          "host_io has no native module. native/src/host/render_feeds.h, THE VFX FEED.");
    m.def("combat_vfx_feed_counts", [] { return counts_of(vfx()); },
          "native_combat.vfx_feed_counts (its alias): {\"native\": frames pushed, "
          "\"skips\": {reason: entries skipped}} since the last reset.");
    m.def("combat_vfx_feed_reset_counts",
          [] {
              dauntless::host::store_offmain::require_main("combat_vfx_feed_reset_counts");
              reset(vfx());
              ks::kernel([] { return dauntless::host::vfx::take_explosion_skips(); });
          },
          "native_combat.reset_vfx_feed_counts (its alias): the VFX feeds' tally zeroed and "
          "the explosion lights' pending skips taken.");
    m.def("test_feed_ctx",
          [] {
              Host& h = ks::host();
              Ref ctx = vfx_ctx(h, nullptr);
              return py::reinterpret_steal<py::dict>(ctx.release());
          },
          "TEST-ONLY: the feeds' frame context {\"view\", \"origin\"} as the VFX feed "
          "builds it now (a view with no Set row logged, not counted).");
}

}  // namespace dauntless::host::render_feeds
