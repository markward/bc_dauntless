// dauntless/combat/subsystem_members.h -- a subsystem's typed members that no
// kernel reads (C runtime phase 2 Task 9; spec docs/superpowers/specs/
// 2026-11-21-c-runtime-phase2-native-objects-design.md §5.1, §5.3 "the
// omnibus SubsystemRow becomes per-kind C++ classes").
//
// A ShipSubsystem is a native object: its record is the combat mirror's
// Subsystem row (mirror.h SubsystemRow), written by the subsystem family's
// C methods (native/src/host/subsystems_native.cc, the method table's
// subsystem family). The row's own fields are the values a kernel reads
// (each keeps its Field id: the generic surface, combat_dump and the
// gtests name them); the members below are every OTHER value a C method
// converts on the way in, one struct per kind, each holding exactly the
// state that kind's constructor declares (our design):
//
//   SubsystemBase     every ShipSubsystem: the damage flag, the target /
//                     primary flags, a strip's width, the WeaponsDisplay
//                     icon descriptor and the DamageDisplay placement;
//   PoweredMembers    a PoweredSubsystem: SetPowerPerSecond's value;
//   SensorMembers     a SensorSubsystem: the probe budget and count.
//
// A kind's member is read and written only by the C methods installed on
// that kind's class (a C method descriptor checks its receiver's class), so
// a record default-built holds every kind's defaults. Python-free (the
// combat library never includes Python): what is held as a Python object
// (the name, two of the beam colours, the texture name, the power source,
// each reference's referent) stays in the instance dict, read and written
// there by the C methods.
#pragma once

#include <cstdint>

namespace dauntless::combat {

struct SubsystemBase {
    int64_t damaged = 0;     // SetDamaged: bool(v)
    int64_t targetable = 1;  // SetTargetable: int(v)
    int64_t primary = 0;     // SetPrimary: int(v)
    double width = 0.0;      // a phaser strip's lateral size (SetProperty)
    // The WeaponsDisplay icon descriptor (SetProperty from the property's).
    int64_t icon_num = 0;
    double icon_position_x_px = 0.0, icon_position_y_px = 0.0;
    int64_t icon_above_ship = 0;
    int64_t indicator_icon_num = 0;
    double indicator_icon_position_x_px = 0.0, indicator_icon_position_y_px = 0.0;
    // The DamageDisplay placement (SetProperty from GetPosition2D).
    double position_2d[2] = {0.0, 0.0};
};

struct PoweredMembers {
    double current_power = 0.0;  // SetPowerPerSecond: float(v)
};

struct SensorMembers {
    int64_t max_probes = 0;  // SetMaxProbes: int(v)
    int64_t num_probes = 0;  // SetNumProbes: int(v)
};

struct SubsystemMembers {
    SubsystemBase base;
    PoweredMembers powered;
    SensorMembers sensor;
};

}  // namespace dauntless::combat
