// engine/systems/profile.py `evaluate`, a column, bit for bit -- see
// profile_eval.h. Mirrors the Python line for line; keep them in step.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/profile_eval.h"

namespace dauntless::combat {

namespace {

double evaluate_column(const ProfileRow* rows, std::size_t n, double r,
                       double ProfileRow::*col) {
    if (n == 0) {
        return 0.0;                                    // CLEAR
    }
    if (r <= rows[0].distance_gu) {
        return rows[0].*col;
    }
    for (std::size_t i = 0; i + 1 < n; ++i) {
        const ProfileRow& a = rows[i];
        const ProfileRow& b = rows[i + 1];
        if (r == b.distance_gu) {
            // An exact breakpoint is the row's stored value: a t = 1.0 lerp
            // is not bit-exact in IEEE754.
            return b.*col;
        }
        if (r <= b.distance_gu) {
            const double span = b.distance_gu - a.distance_gu;
            const double t = (span <= 0.0) ? 0.0 : (r - a.distance_gu) / span;
            return a.*col + (b.*col - a.*col) * t;
        }
    }
    return rows[n - 1].*col;                           // also the NaN-r path
}

}  // namespace

double evaluate_sensors(const ProfileRow* rows, std::size_t n, double r) {
    return evaluate_column(rows, n, r, &ProfileRow::sensors);
}

double evaluate_radiation(const ProfileRow* rows, std::size_t n, double r) {
    return evaluate_column(rows, n, r, &ProfileRow::radiation);
}

}  // namespace dauntless::combat
