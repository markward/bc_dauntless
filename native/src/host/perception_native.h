// native/src/host/perception_native.h
//
// THE PERCEPTION VERDICTS IN C (C runtime phase 2 T19b part B slice S5;
// Rulings T19b-1, T20k-1 B-7 / B-8, CPA-49 NB-2, CPA-53, CPA-55).
// engine/appc/perception.py's docstring is the authority for WHAT a record
// means; that module keeps the `Contact` dataclass and binds its functions
// to the entries installed here: perceived_by, _identity_verdict,
// target_verdict, _surface_gu, measure_surface_gu_to, contacts_for
// (refresh_distances is contacts_refresh.h). The answers of the Python they
// replaced are recorded in tests/fixtures/sensor_vectors.json.gz, the
// reference of tests/unit/test_perception_native.py's differential.
//
// perceived_by(observer), statement for statement:
//   no observer: (); the observer's set (GetContainingSet's C function)
//   not a SetClass: ();
//   the observer's effective sensor range (ONE query, before the walk), its
//   position (subsystems._get_xyz's C body), the contest switch
//   (sensor_detection.ENHANCED_SENSOR_CONTEST, the module attribute, read
//   ONCE per call), its sensor array (the C GetSensorSubsystem; None for
//   what is no ship);
//   the set's ships (the contact view: distinct, live, first-entry order)
//   and each one's transform-store position, all read BEFORE the walk and
//   held (strong references): the walk is over the ships the set held when
//   it began;
//   per ship other than the observer, in that order:
//     dist_sq = dx*dx + dy*dy + dz*dz (left to right; this TU is on
//     DAUNTLESS_HOST_EXACT_FP_SOURCES);
//     known = the sensors' C IsObjectKnown (no sensors: not known);
//     the local concealment sampled ONCE, only when the switch is on or the
//     contact is known, and handed to both readers below;
//     (identified, subsystems_targetable) = the identity verdict;
//     perceivable = range > 0.0 and can_detect(observer, ship, dist_sq_gu=,
//     apply_concealment=the switch, concealment=the sample);
//     alive_or_wreck = not out of action (death_native.h) or a targetable
//     wreck (death_walk.h): asked for every contact;
//     surface_gu (contacts_refresh.h surface_gu_of: the one body);
//     targetable = perceivable and alive_or_wreck and the C IsTargetable
//     (asked only then);
//     perception.Contact(ship=, surface_gu=, perceivable=, targetable=,
//     subsystems_targetable=, identified=) called BY NAME, with keywords.
//   The result is a tuple, in walk order.
//
// THE IDENTITY VERDICT (ship, sensors, known, conceal):
//   identified = known and shows_identity(ship, sensors=sensors,
//   concealment=conceal) (the contact manager's C body,
//   sensor_contacts_native.h); subsystems_targetable = identified and not
//   sensor_media.subsystems_hidden(ship, concealment=conceal) (engine
//   Python that stays: BY NAME at each call). A falsy `known` /
//   `identified` is handed on as the object it is, as `and` does.
//
// target_verdict(observer, target): the observer's sensors, known, the
// sample only when known, then the identity verdict. It runs every frame
// (host_loop._pump_contacts): at most one by-name read per call
// (sensor_media.subsystems_hidden, with what shows_identity itself reads).
//
// measure_surface_gu_to(ship, observer): the two positions (the observer's
// first), then surface_gu. None is what the Python read for it: the origin,
// radius 0.
//
// REAL TYPES (Ruling CPA-49 NB-2; never isinstance, never an attribute
// probe): an observer, or a measured object, that is no ObjectClass is
// REFUSED (RuntimeError "...: no native record (<type>)"): no production
// caller and no test passes one (probed at this slice). A set is a SetClass
// by PyObject_TypeCheck against engine.appc.sets.SetClass, read by name.
// `_surface_gu` alone keeps contacts_refresh.h's named fallback for a ship
// that is no ObjectClass (its GetRadius by attribute).
//
// THREADS (Ruling CPA-53): perceived_by, contacts_for, target_verdict and
// measure_surface_gu_to check the main thread FIRST, before any argument is
// read: their sensor queries count and write the detection latch, a
// refusal writes the swallow log, and so does a position read that raised.
//
// CALLS: the App methods by their C functions (method_table's fixed
// entries, Ruling CPA-55: a patch, an override or an instance attribute is
// never consulted); the sensor queries are the C bodies of sensor_queries.h
// (counted there); the death state is death_native.h / death_walk.h; the
// positions and the surface distance are subsystems_native.h object_xyz
// and contacts_refresh.h. By name at each call (callout.h): perception.
// Contact, sensor_media.subsystems_hidden, sensor_detection.
// ENHANCED_SENSOR_CONTEST, engine.appc.sets.SetClass.
//
// NOTHING IS HELD ACROSS PYTHON: no row, no record pointer. The by-name
// callouts run Python mid-walk; every step after one asks its objects
// again (the queries resolve rows from the objects each time).
//
// Holds no state between calls. Every function: the GIL held; no C++
// exception leaves it; nullptr has the Python error set.
#pragma once

#include <Python.h>

namespace dauntless::host::perception {

// Adds the perception_* functions to `module`: 0, or -1.
int install(PyObject* module);

}  // namespace dauntless::host::perception
