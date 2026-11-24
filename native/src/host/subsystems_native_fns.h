// native/src/host/subsystems_native_fns.h -- the subsystem method table's
// member accessors (C runtime phase 2 Task 9; subsystems_native.h has the
// rules).
//
// Templates over a pointer to the record's field (dauntless/combat/mirror.h
// SubsystemRow) or a per-kind member (subsystem_members.h), defined here so
// method_table.cc's expansion of methods/subsystem.def instantiates them;
// everything they share is out of line in subsystems_native.cc. Each body is
// the deleted Python method's, step for step, after THE MAIN-THREAD RULE:
// off the main thread RuntimeError naming the method `N`, FIRST, before the
// value is converted (subsystems_native.h THREADS; checkpoint A sweep A5a,
// R-t9-2); then the conversion (float(v), int(v), bool(v)), then the record
// write; a getter builds a fresh object.
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <type_traits>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::subsystems {

using Row = dauntless::combat::SubsystemRow;
using Base = dauntless::combat::SubsystemBase;
// The kind records (dauntless/combat/subsystem_members.h).
using Powered = dauntless::combat::SubsystemPowered;
using Plant = dauntless::combat::SubsystemPowerPlant;
using Shields = dauntless::combat::SubsystemShields;
using Sensors = dauntless::combat::SubsystemSensors;
using Impulse = dauntless::combat::SubsystemImpulse;
using Warp = dauntless::combat::SubsystemWarp;
using Repair = dauntless::combat::SubsystemRepair;
using Cloak = dauntless::combat::SubsystemCloak;
// The weapon kinds and parts (C runtime phase 2 Task 11; weapons_native.h).
using Weapon = dauntless::combat::SubsystemWeapon;
using WSys = dauntless::combat::SubsystemWeaponSystem;
using Energy = dauntless::combat::SubsystemEnergyWeapon;
using Pulse = dauntless::combat::SubsystemPulseWeapon;
using Tube = dauntless::combat::SubsystemTube;
using TorpSys = dauntless::combat::SubsystemTorpedoSystem;
using PhaserSys = dauntless::combat::SubsystemPhaserSystem;
using TractorSys = dauntless::combat::SubsystemTractorSystem;

// A method's name as a template argument (C++20 class-type NTTP).
template <std::size_t K>
struct Name {
    char s[K];
    constexpr Name(const char (&a)[K]) {
        for (std::size_t i = 0; i < K; ++i) s[i] = a[i];
    }
};

// ── Shared (subsystems_native.cc) ──────────────────────────────────────────

// `self`'s record for a read: its row, else its parked record, else the
// defaults (a subclass whose __init__ never reached ShipSubsystem's: nothing
// is allocated by a read); nullptr with ValueError for a stale handle.
const Row* rrec(PyObject* self);

// `self`'s record for a write of method `method`: nullptr with an error
// (RuntimeError off the main thread -- checked FIRST, nothing written --,
// THE COMPUTE TRIPWIRE for a row, ValueError for a stale handle,
// MemoryError). `*row`: the record is a row (bump the epoch after).
Row* wrec(PyObject* self, const char* method, bool* row);
void wrote(bool row);
namespace shared {
// THE MAIN-THREAD RULE alone (subsystems_native.h): 0, or -1 with
// RuntimeError naming `method`. A setter calls it before converting.
int main_only(PyObject* self, const char* method);
}  // namespace shared

// float(v) / int(v) (int64; OverflowError past it) / bool(v): 0, or -1.
int to_double(PyObject* v, double* out);
int to_int64(PyObject* v, std::int64_t* out);
int to_truth(PyObject* v, std::int64_t* out);

// A bool from a 0/1 field, a 1/0 int from a truth.
inline PyObject* py_bool(std::int64_t v) { return PyBool_FromLong(v != 0); }
inline PyObject* py_one_if(std::int64_t v) { return PyLong_FromLong(v != 0 ? 1 : 0); }

// ── The record's parts ─────────────────────────────────────────────────────
// A member pointer names its part by its class: the row itself, the
// members every subsystem has (Base), the powered consumer's record or one
// kind record. `get` reads (a part the row does not hold reads its
// defaults); `mut` is the part to write, nullptr with TypeError when the row
// is another kind (a row is one kind).

template <class>
struct member_of;
template <class C, class T>
struct member_of<T C::*> {
    using cls = C;
};
template <auto M>
using class_of = typename member_of<decltype(M)>::cls;

[[noreturn]] void unreachable_part();
int kind_mismatch(const Row& r, dauntless::combat::SubsystemKind want, const char* method);

template <class C>
const C& part_get(const Row& r) {
    if constexpr (std::is_same_v<C, Row>) return r;
    else if constexpr (std::is_same_v<C, Base>) return r.members.base;
    else if constexpr (std::is_same_v<C, Powered>) return r.powered();
    else if constexpr (std::is_same_v<C, Weapon>) return r.weapon();
    else if constexpr (std::is_same_v<C, WSys>) return r.wsys();
    else if constexpr (std::is_same_v<C, Energy>) return r.energy();
    else return r.template kind_get<C>();
}
template <class C>
C* part_mut(Row& r, const char* method) {
    if constexpr (std::is_same_v<C, Row>) {
        return &r;
    } else if constexpr (std::is_same_v<C, Base>) {
        return &r.members.base;
    } else if constexpr (std::is_same_v<C, Powered>) {
        return &r.powered_mut();
    } else if constexpr (std::is_same_v<C, Weapon>) {
        return &r.weapon_mut();
    } else if constexpr (std::is_same_v<C, WSys>) {
        return &r.wsys_mut();
    } else if constexpr (std::is_same_v<C, Energy> || std::is_same_v<C, Pulse>) {
        // An energy weapon's state is a phaser bank's or tractor beam's
        // record, or a pulse cannon's energy part (mirror.h energy_mut /
        // pulse_mut: a pulse write widens an energy record).
        const auto k = r.kind();
        using K = dauntless::combat::SubsystemKind;
        if (k != K::None && k != K::EnergyWeapon && k != K::PulseWeapon) {
            kind_mismatch(r, dauntless::combat::kind_of<C>(), method);
            return nullptr;
        }
        if constexpr (std::is_same_v<C, Energy>) return &r.energy_mut();
        else return &r.pulse_mut();
    } else {
        constexpr auto want = dauntless::combat::kind_of<C>();
        if (r.kind() != dauntless::combat::SubsystemKind::None && r.kind() != want) {
            kind_mismatch(r, want, method);
            return nullptr;
        }
        return &r.template kind_mut<C>();
    }
}
// The epoch moves on a write a kernel may read (every part but Base).
template <class C>
void wrote_part(bool row) {
    if constexpr (!std::is_same_v<C, Base>) wrote(row);
}

// ── Record fields ──────────────────────────────────────────────────────────

// GetX(): the float field.
template <auto M>
PyObject* get_f(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyFloat_FromDouble(part_get<class_of<M>>(*r).*M);
}
// SetX(v): `self._x = float(v)`.
template <auto M, Name N>
PyObject* set_f(PyObject* self, PyObject* v) {
    if (shared::main_only(self, N.s) < 0) return nullptr;
    double d;
    if (to_double(v, &d) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    auto* c = part_mut<class_of<M>>(*r, N.s);
    if (c == nullptr) return nullptr;
    c->*M = d;
    wrote_part<class_of<M>>(row);
    Py_RETURN_NONE;
}
// IsX(): `1 if self._x else 0` (a bool or int field).
template <auto M>
PyObject* get_one_if(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : py_one_if(part_get<class_of<M>>(*r).*M);
}
// GetX(): the int field.
template <auto M>
PyObject* get_i(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyLong_FromLongLong(part_get<class_of<M>>(*r).*M);
}
// SetX(v): `self._x = int(v)`.
template <auto M, Name N>
PyObject* set_i(PyObject* self, PyObject* v) {
    if (shared::main_only(self, N.s) < 0) return nullptr;
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    auto* c = part_mut<class_of<M>>(*r, N.s);
    if (c == nullptr) return nullptr;
    c->*M = x;
    wrote_part<class_of<M>>(row);
    Py_RETURN_NONE;
}
// SetX(v): `self._x = bool(v)`.
template <auto M, Name N>
PyObject* set_b(PyObject* self, PyObject* v) {
    if (shared::main_only(self, N.s) < 0) return nullptr;
    std::int64_t t;
    if (to_truth(v, &t) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    auto* c = part_mut<class_of<M>>(*r, N.s);
    if (c == nullptr) return nullptr;
    c->*M = t;
    wrote_part<class_of<M>>(row);
    Py_RETURN_NONE;
}
// A fixed bool store: TurnOn / TurnOff (`self._x = True / False`).
template <auto M, std::int64_t V, Name N>
PyObject* store_b(PyObject* self, PyObject*) {
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    auto* c = part_mut<class_of<M>>(*r, N.s);
    if (c == nullptr) return nullptr;
    c->*M = V;
    wrote_part<class_of<M>>(row);
    Py_RETURN_NONE;
}

// A constant answer: `return K`.
template <long K>
PyObject* const_i(PyObject*, PyObject*) {
    return PyLong_FromLong(K);
}
inline PyObject* const_one_f(PyObject*, PyObject*) { return PyFloat_FromDouble(1.0); }

}  // namespace dauntless::host::subsystems
