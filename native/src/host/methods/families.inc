// native/src/host/methods/families.inc -- every family's .def, in registry
// order (spec §5.3's tracks). method_table.cc includes this once per table
// it builds, with FAMILY / METHOD / DOC / ENGINE defined for that table; a
// new family is one block here plus its .def.

FAMILY("object")
#define kFam "object"
#include "object.def"
#undef kFam

FAMILY("property")
#define kFam "property"
#include "property.def"
#undef kFam

FAMILY("subsystem")
#define kFam "subsystem"
#include "subsystem.def"
#undef kFam

FAMILY("weapon")
#define kFam "weapon"
#include "weapon.def"
#undef kFam

FAMILY("projectile")
#define kFam "projectile"
#include "projectile.def"
#undef kFam

FAMILY("ship")
#define kFam "ship"
#include "ship.def"
#undef kFam

FAMILY("ai")
#define kFam "ai"
#include "ai.def"
#undef kFam

FAMILY("set")
#define kFam "set"
#include "set.def"
#undef kFam

FAMILY("event")
#define kFam "event"
#include "event.def"
#undef kFam

FAMILY("timer")
#define kFam "timer"
#include "timer.def"
#undef kFam

FAMILY("time_slice")
#define kFam "time_slice"
#include "time_slice.def"
#undef kFam

FAMILY("particle")
#define kFam "particle"
#include "particle.def"
#undef kFam

FAMILY("articulation")
#define kFam "articulation"
#include "articulation.def"
#undef kFam

FAMILY("watcher")
#define kFam "watcher"
#include "watcher.def"
#undef kFam
