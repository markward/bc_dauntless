#pragma once

#include <cstddef>

// engine/appc/nebula_density.py in C++, bit for bit: the fbm density field a
// MetaNebula conceals a ship with (sensor_detection._local_concealment).
// Operand order and NaN branches follow the Python exactly; see py_math.h.

namespace dauntless::combat {

// One nebula sphere, as MetaNebula.GetNebulaSpheres() hands it: centre + radius.
struct Sphere {
    double x, y, z, r;
};

// MetaNebula.IsObjectInNebula (nebula.py) on a point: inside (or on) any of
// the spheres, in sphere order. The ONE native twin: the sensor kernel
// (sensor_detect.cc) and the nebula tracker (nebula_track.cc) both call it.
// Inline in a header every mirror.h user includes, so it pins its own
// contraction off (platform: clang may fuse a*b + c into an FMA outside
// native/src/combat's directory-wide -ffp-contract=off).
inline bool point_in_spheres(const Sphere* spheres, std::size_t n, double px,
                             double py, double pz) {
#if defined(__clang__)
#pragma clang fp contract(off)
#endif
    for (std::size_t i = 0; i < n; ++i) {
        const Sphere& s = spheres[i];
        const double dx = px - s.x, dy = py - s.y, dz = pz - s.z;
        if (dx * dx + dy * dy + dz * dz <= s.r * s.r) return true;
    }
    return false;
}

// nebula_density.fbm: 5 octaves of value noise, lacunarity 2.02, gain 0.5.
// Throws std::invalid_argument where Python's math.floor raises: a non-finite
// value reaching the noise lattice.
double fbm(double x, double y, double z);

// nebula_density.seed_for: a nebula's seed from its first sphere's centre
// (MetaNebula.GetSeed derives it lazily).
void seed_for(double cx, double cy, double cz, double out[3]);

// nebula_density.density: the sphere-union falloff times the saturated fbm.
// `seed` is the nebula's (sx, sy, sz); `floor` is the Python's density_floor.
// Throws std::invalid_argument (see fbm) when the point is inside a sphere
// and a non-finite drift_t, freq or seed reaches the noise.
double density(double px, double py, double pz, const Sphere* spheres,
               std::size_t n, const double seed[3], double freq, double gain,
               double floor, double drift_t);

}  // namespace dauntless::combat
