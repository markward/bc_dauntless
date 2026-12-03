#pragma once

// The rock-field strength at a point, native (native App layer Stage 5b,
// spec B9): a double, statement-for-statement port of
//   engine/rocks/density.py      table_a (:61), evaluate (:82)
//   engine/rocks/far_tier.py     source_strength (:404) and the loops of
//                                field_strength_at (:460-469)
// for the AI's target-subsystem sync (sensor_media.subsystems_hidden). The
// renderer's far::field_density is float and not bit-exact (our design: a
// separate double port, not a shared one).
//
// Floats are Python's (py_math.h): double, Python's operand order,
// py_min/py_max in Python's argument order, py_pow for every `**`,
// std::sqrt/std::exp for math.sqrt/math.exp, every comparison written so a
// NaN takes Python's branch. The library builds with -ffp-contract=off.
//
// A source is what the binding read off a density.DiscSource when far_tier
// pushed it (field_strength_bindings.cc `fieldstr`): every number an exact
// int or float in Python, ints within +-2**53 (so int arithmetic and the double
// arithmetic here round alike); anything else is not pushed as a source.
//
// WHERE PYTHON RAISES. field_strength_at catches every exception and answers
// 0.0 (logging it). Two raises are reachable from these bodies: `x ** 2`
// whose result overflows (OverflowError, errno ERANGE) and a float division
// by zero (ZeroDivisionError: the sphere ramp's `(R - d) / (R - inner)` with
// R == inner; evaluate answers h * h == 0 as a flat belt). Each throws
// FieldRaises at the point Python raises; the binding then answers as the
// `except` does. Every other operation here is total (no math.sqrt of a
// negative, no math.exp overflow: its argument is never positive).
//
// THE SUM. source_strength's sphere distance is `sum((p - c) ** 2 ...)`.
// CPython 3.11's sum() adds floats left to right; 3.12 compensates
// (Neumaier). `sum_rule` picks the interpreter's (the binding passes
// PY_VERSION_HEX's); the default is 3.11's, the project's interpreter.
// Platform-forced (CPython's sum), not our design.

#include <array>
#include <span>
#include <stdexcept>
#include <vector>

#include "dauntless/combat/py_math.h"

namespace dauntless::combat {

// density.DiscSource, as pushed. `sphere` is `shape == "sphere"`; a sphere
// reads cx/cy/cz, radius and edge_frac (float() of sphere_radius_gu and
// sphere_edge_frac), a disc everything else.
struct FieldSource {
    bool sphere = false;
    double cx = 0.0, cy = 0.0, cz = 0.0;   // centre_gu
    double radius = 0.0, edge_frac = 0.0;  // sphere only
    double nx = 0.0, ny = 0.0, nz = 0.0, outer_fade_gu = 0.0, scale_height_frac = 0.0,
           scale_height_min_gu = 0.0;
    std::vector<std::array<double, 2>> table;  // [(r_gu, a)]
};

// Python raised inside the port (see WHERE PYTHON RAISES).
struct FieldRaises : std::runtime_error {
    enum class Kind { ZeroDivision, Overflow };
    explicit FieldRaises(Kind k)
        : std::runtime_error(k == Kind::ZeroDivision ? "float division by zero"
                                                     : "Result too large"),
          kind(k) {}
    Kind kind;
};

enum class SumRule { Py311, Py312 };

// density.table_a
double table_a(const FieldSource& s, double rho);
// density.evaluate (p_sys: the system-frame point)
double evaluate(const FieldSource& s, const double p_sys[3]);
// far_tier.source_strength
double source_strength(const FieldSource& s, const double p_view[3], const double anchor[3],
                       SumRule sum_rule = SumRule::Py311);
// `for s in sources: best = max(best, source_strength(s, p, anchor))`
double fold_strength(double best, std::span<const FieldSource> sources, const double p_view[3],
                     const double anchor[3], SumRule sum_rule = SumRule::Py311);
// field_strength_at's two loops from best = 0.0: the tiles, then the belt.
double field_strength(std::span<const FieldSource> tiles, std::span<const FieldSource> belt,
                      const double p_view[3], const double anchor[3],
                      SumRule sum_rule = SumRule::Py311);
// field_strength_at's `p = tuple(a + b for a, b in zip(p, off))` with
// off = frames.offset_between(view, pset) = set_anchor - view_anchor.
void field_view_point(const double p[3], const double view_anchor[3], const double set_anchor[3],
                      double out[3]);

}  // namespace dauntless::combat
