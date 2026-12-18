// native/src/host/startfire.h
//
// STARTFIRING'S READERS (`startfire`, k1_session_bindings.cc "StartFiring";
// C runtime phase 2 hygiene, Task 3 slices 3.10, 3.6 and 3.8; Ruling H-30: the
// K1 session family owns them). What another file's family calls is
// declared here: the field strength family (field_strength_bindings.cc)
// and FireScript's Update (`fire`, fire_script_bindings.cc). Kind and Host
// are defined here whole, and reads_of (K0_INLINE: an inline function is
// defined where it is called; its one table, as an inline function's
// static is one object), moved unchanged. File-private in host_bindings.cc
// before Task 3 (an earlier slice of the split made it global there, then
// slice 3.8 moved it here); external, on purpose: another file uses each
// name declared here (Task 5 slice 5O made the family's other names
// file-private).
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <optional>

#include "pyhelp.h"      // K0_INLINE
#include "typefacts.h"   // typefacts::tag_for, plain_dict (the AI memo family)
#include "dauntless/combat/mirror.h"   // Mirror, ObjectRow, Kind

namespace startfire {

namespace cb = dauntless::combat;

enum class Kind : int { Base, Held, Torpedo, Tractor };

// The interned names and module state StartFiring reads (k1_session_bindings.cc).
struct Host {
    PyObject* ws_d;     // weapon_subsystems' globals (the old body's)
    PyObject *s_is_on, *s_is_offline, *s_cloak_blocks, *s_dewarp_blocks;
    PyObject *s_target_undetectable, *s_can_engage, *s_GetParentShip;
    PyObject *s_GetCurrentAmmoType, *s_GetAvailable;
    PyObject *s_getattribute;
    PyObject* object_getattribute;  // object.__getattribute__ (borrowed: static)
    PyObject *zero, *one, *float_zero;
};

Host& host();

// `o`, or py::error_already_set when it is nullptr.
PyObject* need(PyObject* o);

// The row's transform slot is a live one in the mirror's store.
bool xform_ok(const cb::Mirror& m, const cb::ObjectRow& o);

// The row handle `obj` carries (native_base.h) naming a row of `kind`: its
// handle, else -1.
std::int64_t row_of(Host&, PyObject* obj, cb::Kind kind);

// The generic read, decided per type and re-decided when its version tag
// moves (Task 5's TypeMemo, for any name): `plain` -- its __getattribute__
// is object's and its `__dict__` is the instance slot (typefacts::
// plain_dict), so `o.<name>` is the instance dict's value whenever the
// type's own attribute is absent or has no __get__ (NativeField has none).
struct ReadSlot {
    PyTypeObject* type = nullptr;
    unsigned int tag = 0;
    bool plain = false;
};
constexpr std::size_t kReadSlots = 64;

K0_INLINE const ReadSlot& reads_of(PyTypeObject* t) {
    static auto* table = new ReadSlot[kReadSlots];
    ReadSlot& e = table[(reinterpret_cast<std::uintptr_t>(t) >> 4) % kReadSlots];
    const unsigned int tag = typefacts::tag_for(t);
    if (e.type != t || e.tag != tag || tag == 0) {
        e.type = t;
        e.tag = tag;
        e.plain = tag != 0 &&
                  _PyType_Lookup(t, host().s_getattribute) == host().object_getattribute &&
                  typefacts::plain_dict(t);
    }
    return e;
}

// The kind fire::update runs for a system of type `t`: isinstance against
// the installed classes, TractorBeamSystem, TorpedoSystem,
// _HeldFireWeaponSystem, WeaponSystem in that order; nullopt for none.
std::optional<Kind> kind_of(PyTypeObject* t);

// The one start-firing body, of `kind` (B1).
void start_firing(PyObject* sys, PyObject* target, PyObject* offset, Kind kind);

}  // namespace startfire
