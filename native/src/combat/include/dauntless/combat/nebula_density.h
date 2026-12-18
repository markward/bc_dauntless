#pragma once

#include <cstddef>
#include <stdexcept>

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
// Defined OUT OF LINE in nebula_density.cc, a native/src/combat source, so
// its one definition is compiled with the directory-wide -ffp-contract=off
// (/fp:precise on MSVC) whoever calls it (platform: an inline body in a
// header every mirror.h user includes would compile under each caller's
// flags, and a contracted COMDAT copy could be the one the linker keeps).
bool point_in_spheres(const Sphere* spheres, std::size_t n, double px,
                      double py, double pz);

// A non-finite value reached the noise lattice, where Python's math.floor
// RAISES (ruling R5): ValueError for a NaN, OverflowError for an infinity
// (`nan` tells them apart). A std::invalid_argument, so every caller that
// treats the kernel's invalid_argument as one class still does; the public
// sensor entries (native/src/host/sensor_queries.cc) catch this one first
// and raise as the Python did, never a silent answer.
struct NonFiniteNoise : std::invalid_argument {
    bool nan;
    NonFiniteNoise(const char* what, bool is_nan)
        : std::invalid_argument(what), nan(is_nan) {}
};

// nebula_density.fbm: 5 octaves of value noise, lacunarity 2.02, gain 0.5.
// Throws NonFiniteNoise where Python's math.floor raises: a non-finite
// value reaching the noise lattice.
double fbm(double x, double y, double z);

// nebula_density.seed_for: a nebula's seed from its first sphere's centre
// (MetaNebula.GetSeed derives it lazily).
void seed_for(double cx, double cy, double cz, double out[3]);

// nebula_density.density: the sphere-union falloff times the saturated fbm.
// `seed` is the nebula's (sx, sy, sz); `floor` is the Python's density_floor.
// Throws NonFiniteNoise (see fbm) when the point is inside a sphere
// and a non-finite drift_t, freq or seed reaches the noise.
double density(double px, double py, double pz, const Sphere* spheres,
               std::size_t n, const double seed[3], double freq, double gain,
               double floor, double drift_t);

}  // namespace dauntless::combat
