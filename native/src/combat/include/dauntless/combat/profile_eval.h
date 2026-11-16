#pragma once

#include <cstddef>

// engine/systems/profile.py `evaluate`, one column at a time, bit for bit:
// the radial system profile's `sensors` (sensor_detection.concealment_at) and
// `radiation` (the native radiation driver, radiation_step.h) at distance r
// from the star.

namespace dauntless::combat {

// One profile row: its distance from the star and the columns the native
// side reads.
struct ProfileRow {
    double distance_gu;
    double sensors;
    double radiation = 0.0;
};

// A column at radius r. Rows are sorted by distance_gu (as the Python's
// are). No rows is clear space (0.0). At or inside the first row: the first
// row's value. An exact breakpoint returns that row's stored value (never a
// t = 1.0 lerp). Between rows: a + (b - a) * t. Past the last row, and for a
// NaN r (every compare False): the last row's value. Both columns share one
// body (profile_eval.cc).
double evaluate_sensors(const ProfileRow* rows, std::size_t n, double r);
double evaluate_radiation(const ProfileRow* rows, std::size_t n, double r);

}  // namespace dauntless::combat
