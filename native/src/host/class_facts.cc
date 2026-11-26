// native/src/host/class_facts.cc -- THE CLASS FACTS (class_facts.h).
//
// The deleted native_combat `_flags` and its per-type functions, statement
// for statement (CC-5); frozen in tests/helpers/oracle_class_facts.py.
#include "class_facts.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <utility>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "cxx_errors.h"
#include "dauntless/combat/mirror.h"
#include "instance_dict.h"
#include "kernel_session.h"
#include "native_base.h"
#include "part_slots.h"
#include "store_offmain.h"
#include "travel_native.h"

namespace dauntless::host::class_facts {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;

using ks::own;
using ks::Ref;

// THE MAIN-THREAD RULE (class_facts.h): the text every door's refusal has.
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

// `from <pkg> import <name>`: the package's attribute; the submodule
// imported first when the package has none (the import statement's rule).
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

// `getattr(module, name)`.
Ref attr(PyObject* module, const char* name) {
    PyObject* n = co::name(name);
    if (n == nullptr) throw py::error_already_set();
    return own(PyObject_GetAttr(module, n));
}

// issubclass(cls, klass) / isinstance(obj, klass), as Python asks them.
bool subclass(PyObject* cls, PyObject* klass) {
    const int r = PyObject_IsSubclass(cls, klass);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}
bool instance(PyObject* obj, PyObject* klass) {
    const int r = PyObject_IsInstance(obj, klass);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// ── The stock tables, read once per process (the deleted _WEAPON_KINDS,
// _POWER_KINDS and _dmg_stock: no reset cleared them) ───────────────────────

struct Kinded {
    PyObject* klass;  // held for the process
    int kind;
};

struct Stock {
    bool weapon_read = false;
    std::array<Kinded, 8> weapon{};
    bool power_read = false;
    std::array<Kinded, 4> power{};
    PyObject* aggregate = nullptr;  // WeaponSystem, held for the process
};

Stock& stock() {
    static auto* s = new Stock();  // never destroyed (it owns references at exit)
    return *s;
}

// _WEAPON_KINDS: `from engine.appc import weapon_subsystems as ws`, then
// the tuple's classes in order. Built whole before it is kept.
const std::array<Kinded, 8>& weapon_table() {
    Stock& s = stock();
    if (!s.weapon_read) {
        Ref ws = from_import("engine.appc", "weapon_subsystems");
        std::array<Ref, 8> got;
        got[0] = attr(ws.p, "PhaserSystem");
        got[1] = attr(ws.p, "PulseWeaponSystem");
        got[2] = attr(ws.p, "TractorBeamSystem");
        got[3] = attr(ws.p, "TorpedoSystem");
        got[4] = attr(ws.p, "PhaserBank");
        got[5] = attr(ws.p, "PulseWeapon");
        got[6] = attr(ws.p, "TractorBeam");
        got[7] = attr(ws.p, "TorpedoTube");
        for (int i = 0; i < 8; ++i) s.weapon[i] = Kinded{got[i].release(), i + 1};
        s.weapon_read = true;
    }
    return s.weapon;
}

// _POWER_KINDS: `from engine.appc import subsystems as ss` and
// `weapon_subsystems as ws`, then (ss.PowerSubsystem, ss.CloakingSubsystem,
// ws.TractorBeamSystem, ss.PoweredSubsystem) read in that order.
const std::array<Kinded, 4>& power_table() {
    Stock& s = stock();
    if (!s.power_read) {
        Ref ss = from_import("engine.appc", "subsystems");
        Ref ws = from_import("engine.appc", "weapon_subsystems");
        std::array<Ref, 4> got;
        got[0] = attr(ss.p, "PowerSubsystem");
        got[1] = attr(ss.p, "CloakingSubsystem");
        got[2] = attr(ws.p, "TractorBeamSystem");
        got[3] = attr(ss.p, "PoweredSubsystem");
        static constexpr int kKinds[4] = {3, 2, 1, 0};
        for (int i = 0; i < 4; ++i) s.power[i] = Kinded{got[i].release(), kKinds[i]};
        s.power_read = true;
    }
    return s.power;
}

// _dmg_snapshot()["aggregate"]: `from engine.appc.weapon_subsystems
// import WeaponSystem`.
PyObject* aggregate_class() {
    Stock& s = stock();
    if (s.aggregate == nullptr)
        s.aggregate = own(co::mod_attr("engine.appc.weapon_subsystems", "WeaponSystem")).release();
    return s.aggregate;
}

// ── The per-type decisions ──────────────────────────────────────────────────

int decide_weapon_kind(PyObject* cls) {
    for (const Kinded& k : weapon_table())
        if (subclass(cls, k.klass)) return k.kind;
    return 0;
}

int decide_dmg_class(PyObject* cls) { return subclass(cls, aggregate_class()) ? 1 : 0; }

int decide_power_kind(PyObject* cls) {
    for (const Kinded& k : power_table())
        if (subclass(cls, k.klass)) return k.kind;
    return -1;
}

// `from engine.appc.subsystems import RepairSubsystem`, read at each
// decision.
int decide_repair_bay(PyObject* cls) {
    Ref bay = own(co::mod_attr("engine.appc.subsystems", "RepairSubsystem"));
    return subclass(cls, bay.p) ? 1 : 0;
}

// `from engine.appc import subsystems; subsystems.WarpEngineSubsystem`, at
// every call (no cache).
int warp_in_kind(PyObject* cls) {
    Ref ss = from_import("engine.appc", "subsystems");
    Ref we = attr(ss.p, "WarpEngineSubsystem");
    return subclass(cls, we.p) ? 1 : 0;
}

// ── THE MEMO (class_facts.h) ────────────────────────────────────────────────

enum Answer : unsigned { kWeapon = 0, kDmg, kPower, kRepair, kAnswers };

struct Slot {
    unsigned int tag = 0;  // 0: empty
    unsigned decided = 0;  // a bit per Answer
    std::array<int, kAnswers> value{};
};

constexpr std::size_t kSlots = 64;

struct Memo {
    std::array<Slot, kSlots> slots{};
    std::uint64_t decided = 0;  // decisions made (TEST ONLY counts)
    std::uint64_t written = 0;  // rows written (TEST ONLY counts)
};

Memo& memo() {
    static Memo m;
    return m;
}

int decide(Answer a, PyObject* cls) {
    switch (a) {
        case kWeapon: return decide_weapon_kind(cls);
        case kDmg: return decide_dmg_class(cls);
        case kPower: return decide_power_kind(cls);
        default: return decide_repair_bay(cls);
    }
}

// The answer `a` for `cls`: the memo's when it holds this version's, else
// decided now and (on the main thread, the version unchanged by the
// decision) kept. No slot is held across the decision, which runs Python.
int answer(Answer a, PyObject* cls) {
    PyTypeObject* t = PyType_Check(cls) ? reinterpret_cast<PyTypeObject*>(cls) : nullptr;
    const unsigned int tag = t != nullptr ? dauntless::host::type_tag(t) : 0u;
    if (tag != 0) {
        const Slot& s = memo().slots[tag % kSlots];
        if (s.tag == tag && (s.decided & (1u << a)) != 0) return s.value[a];
    }
    const int v = decide(a, cls);
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0) return v;  // another thread writes nothing (the counter too)
    memo().decided += 1;
    if (tag == 0 || dauntless::host::type_tag(t) != tag) return v;
    Slot& s = memo().slots[tag % kSlots];
    if (s.tag != tag) s = Slot{tag, 0u, {}};
    s.value[a] = v;
    s.decided |= 1u << a;
    return v;
}

// ── The write ───────────────────────────────────────────────────────────────

using Fact = std::pair<cb::Field, std::int64_t>;

// The deleted `_flags(obj, h)` for an Object row: every value computed, in
// the dict's order, before anything is written.
std::array<Fact, 9> object_facts(PyObject* obj) {
    Ref meta = own(co::mod_attr("engine.appc.nebula", "MetaNebula"));
    Ref damageable = own(co::mod_attr("engine.appc.objects", "DamageableObject"));
    Ref ship_class = own(co::mod_attr("engine.appc.ships", "ShipClass"));
    const std::int64_t is_meta_nebula = instance(obj, meta.p);
    const std::int64_t nebula_stock = instance(obj, meta.p);
    const std::int64_t is_damageable = instance(obj, damageable.p);
    std::int64_t has_posed_parts = 0;
    if (instance(obj, ship_class.p)) {
        has_posed_parts = dauntless::host::part_slots::posed_flag_c(obj);
        if (has_posed_parts < 0) throw py::error_already_set();
    }
    const std::int64_t is_ship_class = instance(obj, ship_class.p);
    const std::int64_t arriving = dauntless::host::travel::arriving_flag(obj);
    if (arriving < 0) throw py::error_already_set();
    const std::int64_t warp_hold_stock = instance(obj, ship_class.p);
    return {Fact{cb::Field::is_meta_nebula, is_meta_nebula},
            Fact{cb::Field::nebula_stock, nebula_stock},
            Fact{cb::Field::is_damageable, is_damageable},
            Fact{cb::Field::has_posed_parts, has_posed_parts},
            Fact{cb::Field::is_ship_class, is_ship_class},
            Fact{cb::Field::arriving, arriving},
            Fact{cb::Field::warp_lookup_stock, 1},
            Fact{cb::Field::def_ship_stock, 1},
            Fact{cb::Field::warp_hold_stock, warp_hold_stock}};
}

// ... and for a Subsystem row: its type's answers, in the dict's order.
std::array<Fact, 6> subsystem_facts(PyObject* obj) {
    PyObject* cls = reinterpret_cast<PyObject*>(Py_TYPE(obj));
    Ref hold(Py_NewRef(cls));  // the type outlives the Python the answers run
    const std::int64_t weapon_kind = answer(kWeapon, cls);
    const std::int64_t dmg_class = answer(kDmg, cls);
    const std::int64_t power_kind = answer(kPower, cls);
    const std::int64_t is_repair_bay = answer(kRepair, cls);
    const std::int64_t warp_in = warp_in_kind(cls);
    return {Fact{cb::Field::weapon_kind, weapon_kind},
            Fact{cb::Field::dmg_class, dmg_class},
            Fact{cb::Field::power_kind, power_kind},
            Fact{cb::Field::is_repair_bay, is_repair_bay},
            Fact{cb::Field::is_warping_stock, 1},
            Fact{cb::Field::warp_in_kind, warp_in}};
}

template <std::size_t N>
void write_all(std::int64_t h, const std::array<Fact, N>& facts) {
    for (const Fact& f : facts) ks::kernel([&] { cb::mirror().set_i(h, f.first, f.second); });
}

void write_body(PyObject* obj, std::int64_t h) {
    main_only("class_facts_write");
    Ref hold(Py_NewRef(obj));
    if (cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Object))) {
        write_all(h, object_facts(obj));
        memo().written += 1;
        // `_push_extras`' next statement: a ship's pose table, with the
        // facts read back from the row (into locals: CPA-66).
        std::int64_t is_ship = 0, posed = 0;
        ks::kernel([&] {
            const cb::ObjectRow* r = cb::mirror().object(h);
            if (r != nullptr) {
                is_ship = r->is_ship_class;
                posed = r->has_posed_parts;
            }
            return 0;
        });
        if (is_ship != 0 && dauntless::host::native_base::handle_of(obj) >= 0) {
            if (dauntless::host::part_slots::push_pose_table_c(obj, h, static_cast<int>(posed)) <
                0)
                throw py::error_already_set();
        }
    } else if (cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Subsystem))) {
        write_all(h, subsystem_facts(obj));
        memo().written += 1;
    }
}

// A C-API caller's form: 0, or -1 with the Python error set (a C++
// exception translated as a binding's boundary translates it).
template <class F>
int as_c(F&& f) {
    try {
        f();
        return 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

}  // namespace

// ── The C entries (class_facts.h) ───────────────────────────────────────────

int write(PyObject* obj, std::int64_t h) { return as_c([&] { write_body(obj, h); }); }

int weapon_kind(PyObject* cls) {
    int k = -1;
    if (as_c([&] { k = answer(kWeapon, cls); }) < 0) return -1;
    return k;
}

int weapon_kind_of(PyObject* obj) {
    // The type held across the decision, which can run Python (CPA-66; as
    // subsystem_facts holds it).
    PyObject* cls = Py_NewRef(reinterpret_cast<PyObject*>(Py_TYPE(obj)));
    const int k = weapon_kind(cls);
    Py_DECREF(cls);
    return k;
}

int forget() {
    return as_c([] {
        main_only("class_facts_forget");
        memo().slots = {};
    });
}

void install(py::module_& m) {
    m.def(
        "class_facts_write",
        [](py::handle obj, std::int64_t h) {
            if (write(obj.ptr(), h) < 0) throw py::error_already_set();
        },
        py::arg("obj"), py::arg("h"),
        "Row `h` of `obj`'s class facts written (the deleted native_combat._flags and "
        "_push_extras' loop), then an Object ship's pose table: native_combat._push_extras' "
        "first statement. The main thread only (class_facts.h).");
    m.def(
        "weapon_kind_of_class",
        [](py::handle cls) {
            const int k = weapon_kind(cls.ptr());
            if (k < 0) throw py::error_already_set();
            return k;
        },
        py::arg("cls"),
        "The weapon kind of `cls` (the deleted native_combat._weapon_kind_of_class): 1-4 the "
        "phaser, pulse, tractor and torpedo systems, 5-8 the bank, cannon, beam and tube, "
        "else 0.");
    m.def(
        "class_facts_forget",
        [] {
            if (forget() < 0) throw py::error_already_set();
        },
        "THE MEMO emptied (native_combat.reset(): the deleted per-class caches' clears). The "
        "main thread only.");
    m.def(
        "test_class_facts_of_class",
        [](py::handle cls) {
            int a[kAnswers] = {};
            int warp_in = 0;
            if (as_c([&] {
                    for (unsigned i = 0; i < kAnswers; ++i) a[i] = answer(Answer(i), cls.ptr());
                    warp_in = warp_in_kind(cls.ptr());
                }) < 0)
                throw py::error_already_set();
            py::dict d;
            d["weapon_kind"] = a[kWeapon];
            d["dmg_class"] = a[kDmg];
            d["power_kind"] = a[kPower];
            d["is_repair_bay"] = a[kRepair];
            d["warp_in_kind"] = warp_in;
            return d;
        },
        py::arg("cls"),
        "TEST ONLY: the per-type answers C gives `cls` (weapon_kind, dmg_class, power_kind, "
        "is_repair_bay, warp_in_kind).");
    m.def(
        "test_class_facts_counts",
        [] {
            // Copied before anything is allocated (CPA-66).
            const std::uint64_t decided = memo().decided;
            const std::uint64_t written = memo().written;
            py::dict d;
            d["decided"] = decided;
            d["written"] = written;
            return d;
        },
        "TEST ONLY: {decided: per-type decisions made, written: rows written}, for the "
        "process.");
}

}  // namespace dauntless::host::class_facts
