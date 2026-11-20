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
//   the observer's set (observer.GetContainingSet()) not a SetClass: the
//   tuple passed;
//   else, the observer's position (`_get_xyz`: its GetTranslate; the
//   transform store's position where the call reaches the stock fixed
//   getter (method_getters' verdict), else perception's `_get_xyz` called,
//   counted `python_positions`: the §12 rule), then per record IN ORDER:
//     its ship a member of the set's contact view (the DISTINCT live ships,
//     first-entry order: native_roster.h contact_ships), positions read from
//     the transform store by `_xform` as contact_index.ship_positions_in
//     reads them (never through an overriding GetWorldLocation): a NEW
//     record, built as dataclasses.replace builds it (Contact.__new__, the
//     fields' __dict__ copied, surface_gu replaced: Contact has no
//     __post_init__, InitVar or init=False field; the guard test is
//     tests/unit/test_contacts_refresh_native.py), with
//       surface_gu = d - r if d > r else 0.0,  d = (dx*dx + dy*dy + dz*dz)
//       ** 0.5 (pow, as Python's float power calls it), r = the ship's
//       GetRadius() when its class implements it, else 0.0 (the stock
//       getter's body where the call reaches it; a class or instance with
//       its own is called by attribute, counted `python_radii`);
//     any other record (a planet: ship_positions_in lists ships only; a
//     ship of another set; one that left the set): the SAME record object.
//   The result is a new tuple (the same objects where kept).
//
// This TU is on DAUNTLESS_HOST_EXACT_FP_SOURCES (no contraction), so the
// arithmetic rounds as Python's did.
//
// Holds no Python object between calls: no table, nothing for the mission
// resets (only the two counts, zeroed by contacts_refresh_reset_counts).
//
// Bindings (install):
//   contacts_refresh(contacts, observer) -> tuple
//   contacts_refresh_counts() -> dict      python_positions, python_radii
//   contacts_refresh_reset_counts()
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::contacts_refresh {

void install(pybind11::module_& m);

}  // namespace dauntless::host::contacts_refresh
