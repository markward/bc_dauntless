// The rock-field strength port -- see field_strength.h. Each function below
// ports the Python function named in its comment, statement by statement and
// in the same order: keep them in step.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/field_strength.h"

#include <cmath>

namespace dauntless::combat {

namespace {

// CPython 3.11 float_pow(x, 2.0) (Objects/floatobject.c): NaN, an infinity
// and a zero are answered before libm (NaN, +inf, +0.0, which libm's pow
// gives too); a negative base is raised as its magnitude (2.0 is even, so
// the result keeps its sign); a result libm overflows to infinity is
// OverflowError (_Py_ADJUST_ERANGE1).
double py_sq(double x) {
    if (std::isnan(x) || std::isinf(x)) return py_pow(x, 2.0);
    if (x == 0.0) return 0.0;
    const double r = py_pow(std::fabs(x), 2.0);
    if (std::isinf(r)) throw FieldRaises(FieldRaises::Kind::Overflow);
    return r;
}

// Python's float `a / b`: ZeroDivisionError for b == 0.0 (either sign),
// whatever a is.
double py_div(double a, double b) {
    if (b == 0.0) throw FieldRaises(FieldRaises::Kind::ZeroDivision);
    return a / b;
}

// `sum(x ** 2 for x in three)`: builtin sum from the int 0. The first item
// is added to that 0 as a float (int + float), then CPython 3.11 adds the
// rest left to right, and 3.12 with Neumaier's compensation, the
// compensation added at the end only when it is non-zero and finite
// (Python/bltinmodule.c builtin_sum_impl).
double py_sum3(double x0, double x1, double x2, SumRule rule) {
    double f = 0.0 + x0;
    if (rule == SumRule::Py311) {
        f += x1;
        f += x2;
        return f;
    }
    double c = 0.0;
    for (double x : {x1, x2}) {
        const double t = f + x;
        if (std::fabs(f) >= std::fabs(x)) {
            c += (f - t) + x;
        } else {
            c += (x - t) + f;
        }
        f = t;
    }
    if (c != 0.0 && std::isfinite(c)) f += c;
    return f;
}

}  // namespace

// density.table_a (density.py:61)
double table_a(const FieldSource& s, double rho) {
    const auto& t = s.table;
    if (t.empty()) return 0.0;
    if (rho <= t[0][0]) return t[0][1];
    for (std::size_t i = 1; i < t.size(); ++i) {
        if (rho <= t[i][0]) {
            const double span = t[i][0] - t[i - 1][0];
            const double u = span > 0.0 ? (rho - t[i - 1][0]) / span : 1.0;
            return t[i - 1][1] + (t[i][1] - t[i - 1][1]) * u;
        }
    }
    if (!(s.outer_fade_gu > 0.0)) return 0.0;
    const double u = (rho - t.back()[0]) / s.outer_fade_gu;
    return u >= 1.0 ? 0.0 : t.back()[1] * (1.0 - u);
}

// density.evaluate (density.py:82)
double evaluate(const FieldSource& s, const double p[3]) {
    const double dx = p[0] - s.cx, dy = p[1] - s.cy, dz = p[2] - s.cz;
    const double z = dx * s.nx + dy * s.ny + dz * s.nz;
    const double a = py_sq(dx - s.nx * z);
    const double b = py_sq(dy - s.ny * z);
    const double sum_ab = a + b;
    const double c = py_sq(dz - s.nz * z);
    const double rho = std::sqrt(sum_ab + c);
    const double h = py_max(s.scale_height_frac * rho, s.scale_height_min_gu);
    const double hh = h * h;
    // hh == 0: a belt with no thickness, table_a on the plane, 0 off it.
    if (hh == 0.0) return z == 0.0 ? table_a(s, rho) : 0.0;
    const double ta = table_a(s, rho);
    return ta * std::exp(py_div(-0.5 * z * z, hh));
}

// far_tier.source_strength (far_tier.py:404)
double source_strength(const FieldSource& s, const double p[3], const double anchor[3],
                       SumRule sum_rule) {
    if (s.sphere) {
        // sum((p - c) ** 2 for p, c in zip(point_view, centre_gu)) ** 0.5
        const double x0 = py_sq(p[0] - s.cx);
        const double x1 = py_sq(p[1] - s.cy);
        const double x2 = py_sq(p[2] - s.cz);
        const double d = py_pow(py_sum3(x0, x1, x2, sum_rule), 0.5);
        const double R = s.radius;
        if (R <= 0.0 || d >= R) return 0.0;
        const double inner = R * (1.0 - py_min(1.0, py_max(0.0, s.edge_frac)));
        return d <= inner ? 1.0 : py_div(R - d, R - inner);
    }
    const double sys_pt[3] = {anchor[0] + p[0], anchor[1] + p[1], anchor[2] + p[2]};
    return py_min(1.0, py_max(0.0, evaluate(s, sys_pt)));
}

// field_strength_at's `for s in ...: best = max(best, source_strength(...))`
double fold_strength(double best, std::span<const FieldSource> sources, const double p[3],
                     const double anchor[3], SumRule sum_rule) {
    for (const FieldSource& s : sources) best = py_max(best, source_strength(s, p, anchor, sum_rule));
    return best;
}

// field_strength_at (far_tier.py:460-469): best = 0.0, the tiles, the belt.
double field_strength(std::span<const FieldSource> tiles, std::span<const FieldSource> belt,
                      const double p[3], const double anchor[3], SumRule sum_rule) {
    double best = 0.0;
    best = fold_strength(best, tiles, p, anchor, sum_rule);
    return fold_strength(best, belt, p, anchor, sum_rule);
}

// field_strength_at (far_tier.py:455-458): off = offset_between(view, pset)
// = tuple(b - a for a, b in zip(view anchor, set anchor)); then
// p = tuple(a + b for a, b in zip(p, off)).
void field_view_point(const double p[3], const double view_anchor[3], const double set_anchor[3],
                      double out[3]) {
    for (int i = 0; i < 3; ++i) {
        const double off = set_anchor[i] - view_anchor[i];
        out[i] = p[i] + off;
    }
}

}  // namespace dauntless::combat
