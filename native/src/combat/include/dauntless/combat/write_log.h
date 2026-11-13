#pragma once

#include <cstdint>
#include <string_view>
#include <variant>
#include <vector>

// The write representations the combat library shares. Plain C++: no
// Python here.
//
// LoggedWrite: (handle, Python attribute name, value), the native damage
// chain's writes (damage.h DamageOut::writes), which the host's applier
// applies to Python objects (native/src/host/combat_write_apply.h) until
// Stage 3d. Since Stage 3b (spec 2026-11-13 §3.2) the kernels K0, K1 and
// K2 deliver no write to Python: they write the mirror rows, which own
// every weapon field. The name is a std::string_view of storage that
// outlives every log: a string literal, or the applier's never-freed name
// pool for a parsed Python log. The value is None, a bool, an int, a float
// or a WatcherWrite (`obj.<field>._value = value`, `field` the attribute
// holding the FloatRangeWatcher: a condition watcher).
//
// K1WalkOffset and SlotWrite are the kernels' TRACE values (THE TRACE,
// k1_fire_control.h): a traced K1 session's record keeps its writes in
// order for the tests, a walk's offset stamp as the marker and a tube's
// slot element as a SlotWrite. Neither reaches Python.

namespace dauntless::combat {

// A traced K1 offset stamp: the walk that made it (the K1 session's walk
// number) and its system (k1_fire_control.h, THE WALK OFFSET).
struct K1WalkOffset {
    int64_t walk = -1;
    int64_t system = -1;
    bool operator==(const K1WalkOffset& o) const {
        return walk == o.walk && system == o.system;
    }
};

// A slot or watcher value: None, bool, int or float.
using WriteScalar = std::variant<std::monostate, bool, int64_t, double>;

struct SlotWrite {
    int64_t index = 0;
    WriteScalar value;
};

struct WatcherWrite {
    WriteScalar value;
};

// A damage write's value.
using LoggedValue =
    std::variant<std::monostate, bool, int64_t, double, WatcherWrite>;

struct LoggedWrite {
    int64_t handle = -1;
    std::string_view field;  // the Python attribute name (see above)
    LoggedValue value;
};

}  // namespace dauntless::combat
