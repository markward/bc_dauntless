#pragma once
// The camera's own random draws, built from raw mt19937 output only.
// std::uniform_real_distribution / generate_canonical are implementation-defined
// (MSVC differs from libc++), so a seed would not mean the same shots on every
// platform. mt19937's output sequence IS specified, so these are portable.
#include <cstdint>
#include <random>

namespace dauntless::camera {

// [0, 1): two 32-bit draws (low word first), top 53 bits as the mantissa.
inline double uniform01(std::mt19937& rng) {
    const uint64_t lo = rng();
    const uint64_t hi = rng();
    const uint64_t bits = ((hi << 32) | lo) >> 11;
    return double(bits) * (1.0 / 9007199254740992.0);  // 2^-53
}
// random.uniform(lo, hi)
inline double uniform(std::mt19937& rng, double lo, double hi) { return lo + (hi - lo) * uniform01(rng); }
// random.choice((-1, 1)): one draw, below one half is -1.
inline double sign(std::mt19937& rng) { return uniform01(rng) < 0.5 ? -1.0 : 1.0; }

}  // namespace dauntless::camera
