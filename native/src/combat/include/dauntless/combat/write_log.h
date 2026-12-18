#pragma once

#include <cstdint>
#include <string_view>
#include <variant>
#include <vector>

// The write representations the kernels' traces share. Plain C++: no
// Python here.
//
// K1WalkOffset and SlotWrite are the kernels' TRACE values (THE TRACE,
// k1_fire_control.h): a traced K1 session's record keeps its writes in
// order for the tests, a walk's offset stamp as the marker and a tube's
// slot element as a SlotWrite. Neither reaches Python: since Stage 3b the
// kernels K0, K1 and K2 deliver no write to Python, and since Stage 3d
// (spec 2026-11-14 §4.1) the native damage chain delivers none either (the
// rows own every value it writes).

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

// A slot value: None, bool, int or float.
using WriteScalar = std::variant<std::monostate, bool, int64_t, double>;

struct SlotWrite {
    int64_t index = 0;
    WriteScalar value;
};

}  // namespace dauntless::combat
