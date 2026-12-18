// native/src/host/contacts_refresh.h
//
// THE CONTACT DISTANCE REFRESH (native App layer Stage 11+12 Task E2; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §8.1
// E2, §12; our design).
//
// engine/appc/perception.py `refresh_distances(contacts, observer)` in C,
// the deleted Python's order and arithmetic exactly:
//
//   no observer or no records: the tuple passed, as is;
//   the observer's set (an ObjectClass: its record's, GetContainingSet's C
//   body, never an instance or patched GetContainingSet; anything else:
//   observer.GetContainingSet() by attribute) not a SetClass: the tuple
//   passed;
//   else, the observer's position (`_get_xyz`: an ObjectClass's is the
//   transform store's, GetTranslate's C body, never an instance, overriding
//   or patched GetTranslate; anything else (fallback: not an ObjectClass)
//   subsystems._get_xyz called by name, counted `python_positions`), then
//   per record IN ORDER:
//     its ship a member of the set's contact view (the DISTINCT live ships,
//     first-entry order: native_roster.h contact_ships), positions read from
//     the transform store by `_xform` as _h.set_index_ship_positions
//     reads them (never through an overriding GetWorldLocation): a NEW
//     record, built as dataclasses.replace builds it (Contact.__new__, the
//     dataclass fields copied, surface_gu replaced: Contact has no
//     __post_init__, InitVar or init=False field; the guard test is
//     tests/unit/test_contacts_refresh_native.py; the field names are
//     dataclasses.fields()'s, read from the type's __dataclass_fields__ in
//     C, no Python frame), with
//       surface_gu = d - r if d > r else 0.0,  d = (dx*dx + dy*dy + dz*dz)
//       ** 0.5 (pow, as Python's float power calls it), r = an
//       ObjectClass's record radius (GetRadius's C body: a patch or an
//       instance GetRadius changes Python callers only); anything else
//       (fallback: not an ObjectClass) its GetRadius() by attribute when
//       its class implements it, else 0.0;
//     any other record (a planet: the set's positions list ships only; a
//     ship of another set; one that left the set): the SAME record object.
//   The result is a new tuple (the same objects where kept).
//
// This TU is on DAUNTLESS_HOST_EXACT_FP_SOURCES (no contraction), so the
// arithmetic rounds as Python's did.
//
// Holds no Python object between calls: no table, nothing for the mission
// resets (only the one count, zeroed by contacts_refresh_reset_counts).
//
// Bindings (install):
//   contacts_refresh(contacts, observer) -> tuple
//   contacts_refresh_counts() -> dict      python_positions
//   contacts_refresh_reset_counts()
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::contacts_refresh {

void install(pybind11::module_& m);

// THE ONE BODY EACH, for perception's verdicts (perception_native.cc; C
// runtime phase 2 T19b part B slice S5). The GIL held; no C++ exception
// leaves either; -1 has the Python error set.

// `ship`'s transform-store position, as _h.set_index_ship_positions
// reads it (`_xform`, then the store). A stale handle raises
// StaleHandleError here (the binding raises a plain RuntimeError).
int position_of(PyObject* ship, double out[3]);

// perception._surface_gu(dist_sq, ship): `d - r if d > r else 0.0`, d =
// dist_sq ** 0.5 (pow), r the radius as described above (an ObjectClass's
// record; anything else its GetRadius by attribute when its class
// implements it, else 0.0).
int surface_gu_of(double dist_sq, PyObject* ship, double* out);

}  // namespace dauntless::host::contacts_refresh
