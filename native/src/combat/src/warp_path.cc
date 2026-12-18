// The in-system warp planner -- see warp_path.h.
//
// Each function names the deleted Python it ports (engine/systems/
// warp_path.py; its answers are tests/fixtures/warp_path_vectors.json.gz);
// operand order, branch order and the Python min/max/sum semantics are
// kept exactly.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/warp_path.h"

#include "dauntless/combat/py_math.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <queue>
#include <set>
#include <tuple>

namespace dauntless::combat::warp_path {
namespace {

constexpr double kRouteEpsGu = 1e-3;
constexpr double kMinTurnGu = 250.0;
constexpr double kEps = 1e-9;
constexpr double kPi = 3.14159265358979323846;  // math.pi
constexpr double kDegToRad = kPi / 180.0;       // math.radians

// _CURVE_* (warp_path.py "the whole-trip smooth curve").
constexpr std::array<std::pair<double, double>, 12> kCurveShapes{{
    {1.0, 1.0}, {1.0, 0.6}, {0.6, 1.0}, {1.0, 0.3}, {0.3, 1.0}, {1.0, 0.0},
    {0.0, 1.0}, {1.0, -1.0}, {1.0, -0.5}, {0.5, -1.0}, {1.0, -0.25},
    {0.25, -1.0}}};
constexpr std::array<double, 5> kCurveTiltsDeg{30.0, 150.0, 60.0, 120.0, 90.0};
constexpr double kCurveMaxOffset = 1.0;
constexpr int kCurveWindowSamples = 16;
constexpr double kCurvePad = 0.004;
constexpr double kCurvePadGu = 2.0;
constexpr double kCurveCheckTolGu = 0.25;
constexpr int kCurveTable = 128;
constexpr double kPinMinCos = 0.25;
constexpr double kHoldSlackGu = 0.5;

// --- small vector helpers ---------------------------------------------------
V3 add(const V3& a, const V3& b) { return {a[0] + b[0], a[1] + b[1], a[2] + b[2]}; }
V3 sub(const V3& a, const V3& b) { return {a[0] - b[0], a[1] - b[1], a[2] - b[2]}; }
V3 mul(const V3& a, double k) { return {a[0] * k, a[1] * k, a[2] * k}; }
double dot(const V3& a, const V3& b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
V3 cross(const V3& a, const V3& b) {
    return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]};
}
double norm(const V3& a) { return std::sqrt(dot(a, a)); }
std::optional<V3> unit(const V3& a) {
    const double n = norm(a);
    if (n > kEps) return mul(a, 1.0 / n);
    return std::nullopt;
}
V2 left2(const V2& u) { return {-u[1], u[0]}; }

// `x or y` for two _unit results.
V3 unit_or(const V3& a, const V3& b) {
    if (auto u = unit(a)) return *u;
    return *unit(b);
}

// Python max over a sequence: the first maximal (later items replace only
// when strictly greater).
double tol(double r) { return 1e-9 * py_max(1.0, r); }

}  // namespace

// --- margins -------------------------------------------------------------------

double clearance_gu(double radius_gu) {
    return py_max(kClearanceFraction * radius_gu, kClearanceMinGu);
}

double comfort_gu(double radius_gu) { return py_max(radius_gu, kComfortMarginMinGu); }

std::optional<double> keep_out_gu(double radius_gu, double near_gu, bool comfort) {
    const double r = radius_gu;
    if (near_gu <= r) return std::nullopt;
    const double halfway = r + 0.5 * (near_gu - r);
    double hard = r + clearance_gu(r);
    if (near_gu < hard + kRouteEpsGu) hard = halfway;
    if (!comfort) return hard;
    double soft = r + comfort_gu(r);
    if (near_gu < soft + kRouteEpsGu) soft = halfway;
    return py_max(hard, soft);
}

// --- the path ----------------------------------------------------------------

namespace {

// WarpPath._locate: (piece index or -1, ds).
std::pair<int, double> locate(const Path& p, double s) {
    s = py_min(py_max(s, 0.0), p.length_gu);
    if (p.pieces.empty()) return {-1, 0.0};
    const auto it = std::upper_bound(p.starts.begin(), p.starts.end(), s);
    const std::ptrdiff_t i0 = (it - p.starts.begin()) - 1;
    const std::size_t i = static_cast<std::size_t>(i0 > 0 ? i0 : 0);
    return {static_cast<int>(i), s - p.starts[i]};
}

V3 bezier(const Path& p, double t) {
    const V3& p0 = p.ctrl[0];
    const V3& p1 = p.ctrl[1];
    const V3& p2 = p.ctrl[2];
    const V3& p3 = p.ctrl[3];
    const double u = 1.0 - t;
    const double a = u * u * u, b = 3.0 * u * u * t, c = 3.0 * u * t * t, d = t * t * t;
    V3 out;
    for (int i = 0; i < 3; ++i) out[i] = a * p0[i] + b * p1[i] + c * p2[i] + d * p3[i];
    return out;
}

V3 velocity(const Path& p, double t) {
    const V3& p0 = p.ctrl[0];
    const V3& p1 = p.ctrl[1];
    const V3& p2 = p.ctrl[2];
    const V3& p3 = p.ctrl[3];
    const double u = 1.0 - t;
    const double a = 3.0 * u * u, b = 6.0 * u * t, c = 3.0 * t * t;
    V3 out;
    for (int i = 0; i < 3; ++i)
        out[i] = a * (p1[i] - p0[i]) + b * (p2[i] - p1[i]) + c * (p3[i] - p2[i]);
    return out;
}

// SmoothPath._param.
double param(const Path& p, double s) {
    s = py_min(py_max(s, 0.0), p.length_gu);
    const auto it = std::upper_bound(p.s_tab.begin(), p.s_tab.end(), s);
    std::ptrdiff_t i0 = (it - p.s_tab.begin()) - 1;
    if (i0 < 0) i0 = 0;
    if (i0 > kCurveTable - 1) i0 = kCurveTable - 1;
    const std::size_t i = static_cast<std::size_t>(i0);
    const double s0 = p.s_tab[i], s1 = p.s_tab[i + 1];
    const double h = s1 - s0;
    if (h <= 0.0) return p.t_tab[i];
    const double u = (s - s0) / h;
    const double u2 = u * u, u3 = u * u * u;
    return ((2.0 * u3 - 3.0 * u2 + 1.0) * p.t_tab[i] + (u3 - 2.0 * u2 + u) * h * p.rate[i] +
            (-2.0 * u3 + 3.0 * u2) * p.t_tab[i + 1] + (u3 - u2) * h * p.rate[i + 1]);
}

// `1.0 / x`, raising where CPython raised.
double recip(double x) {
    if (x == 0.0) throw PyError{Raise::ZeroDivision};
    return 1.0 / x;
}

Path make_path(const V3& start, const V3& end, std::vector<Piece> pieces,
               const V3& fallback_dir) {
    Path p;
    p.start = start;
    p.end = end;
    p.pieces = std::move(pieces);
    double total = 0.0;
    for (const Piece& piece : p.pieces) {
        p.starts.push_back(total);
        total += piece.length;
    }
    p.length_gu = total;
    p.fallback_dir = fallback_dir;
    return p;
}

// SmoothPath(start, end, p1, p2, comfort_kept=comfort).
Path make_smooth(const V3& start, const V3& end, const V3& p1, const V3& p2,
                 bool comfort) {
    Path p = make_path(start, end, {}, unit(sub(end, start)).value_or(V3{0.0, 1.0, 0.0}));
    p.smooth = true;
    p.comfort_kept = comfort;
    p.ctrl = {start, p1, p2, end};
    for (int i = 0; i <= kCurveTable; ++i) p.t_tab.push_back(static_cast<double>(i) / kCurveTable);
    p.s_tab.push_back(0.0);
    p.rate.push_back(recip(norm(velocity(p, 0.0))));
    V3 prev = start;
    for (std::size_t k = 1; k < p.t_tab.size(); ++k) {
        const double t = p.t_tab[k];
        const V3 q = bezier(p, t);
        p.s_tab.push_back(p.s_tab.back() + norm(sub(q, prev)));
        p.rate.push_back(recip(norm(velocity(p, t))));
        prev = q;
    }
    p.length_gu = p.s_tab.back();
    return p;
}

}  // namespace

V3 Path::point_at(double s) const {
    if (s >= length_gu) return end;
    if (s <= 0.0) return start;
    if (smooth) return bezier(*this, param(*this, s));
    const auto [i, ds] = locate(*this, s);
    if (i < 0) return start;
    const Piece& pc = pieces[static_cast<std::size_t>(i)];
    if (!pc.arc) return add(pc.p0, mul(pc.u, ds));
    const double phi = ds / pc.r;
    return add(pc.p0, add(mul(pc.u, pc.r * py_cos(phi)), mul(pc.b, pc.r * py_sin(phi))));
}

V3 Path::tangent_at(double s) const {
    if (smooth) return unit(velocity(*this, param(*this, s))).value_or(fallback_dir);
    const auto [i, ds] = locate(*this, s);
    if (i < 0) return fallback_dir;
    const Piece& pc = pieces[static_cast<std::size_t>(i)];
    if (!pc.arc) return pc.u;
    const double phi = ds / pc.r;
    return add(mul(pc.u, -py_sin(phi)), mul(pc.b, py_cos(phi)));
}

// --- the whole-trip smooth curve ------------------------------------------

namespace {

double shape_y(double t, double al, double be) {
    const double u = 1.0 - t;
    return 3.0 * t * u * (u * al + t * be);
}

double shape_dy(double t, double al, double be) {
    const double u = 1.0 - t;
    return 3.0 * al * (u * u - 2.0 * t * u) + 3.0 * be * (2.0 * t * u - t * t);
}

double shape_ddy(double t, double al, double be) {
    const double u = 1.0 - t;
    return 3.0 * al * (2.0 * t - 4.0 * u) + 3.0 * be * (2.0 * u - 4.0 * t);
}

using Span = std::pair<double, double>;

// _first_free: nullopt is None.
std::optional<double> first_free(const std::vector<Span>& intervals, double sign,
                                 double cap) {
    std::vector<Span> spans;
    spans.reserve(intervals.size());
    for (const auto& [lo, hi] : intervals)
        spans.push_back(sign > 0 ? Span{lo, hi} : Span{-hi, -lo});
    std::stable_sort(spans.begin(), spans.end());
    double cur = 0.0;
    for (const auto& [lo, hi] : spans) {
        if (hi <= cur) continue;
        if (lo >= cur) break;
        cur = hi;
    }
    if (cur <= cap) return sign * cur;
    return std::nullopt;
}

// Simpson over 17 stations: speeds[0] + speeds[-1] + sum(...).
double simpson(const std::vector<double>& speeds) {
    const std::size_t n = speeds.size() - 1;
    double s = 0.0;
    for (std::size_t i = 1; i < n; ++i) s += (i % 2 ? 4.0 : 2.0) * speeds[i];
    return speeds[0] + speeds[n] + s;
}

std::pair<double, double> rank(double al, double be, double h, double dist) {
    double kappa = 0.0;
    std::vector<double> speeds;
    for (int k = 0; k <= 16; ++k) {
        const double t = k / 16.0;
        const double dy = h * shape_dy(t, al, be) / dist;
        const double ddy = h * shape_ddy(t, al, be) / (dist * dist);
        const double g = 1.0 + dy * dy;
        kappa = py_max(kappa, std::fabs(ddy) / (g * std::sqrt(g)));
        speeds.push_back(std::sqrt(g));
    }
    const double n = static_cast<double>(speeds.size() - 1);
    const double length = simpson(speeds);
    return {kappa, dist * length / (3.0 * n)};
}

struct Body {
    double x_c, wy, wz, need;
};

// lateral(t) of a candidate.
struct Lateral {
    bool pinned = false;
    double al = 0, be = 0, h = 0;
    V2 n2{0, 0}, pin{0, 0};
    V2 at(double t) const {
        if (!pinned) {
            const double y = h * shape_y(t, al, be);
            return {y * n2[0], y * n2[1]};
        }
        const double a = shape_y(t, 1.0, 0.0), b = shape_y(t, 0.0, 1.0) * h;
        return {a * pin[0] + b * n2[0], a * pin[1] + b * n2[1]};
    }
};

bool curve_clear(double dist, const Lateral& lateral, double sag,
                 const std::vector<Body>& bodies) {
    const double step = sag > kEps ? std::sqrt(8.0 * kCurveCheckTolGu / sag) : 1.0;
    auto at = [&](double t) {
        const V2 l = lateral.at(t);
        return V3{dist * t, l[0], l[1]};
    };
    for (const Body& bd : bodies) {
        const double t0 = py_max((bd.x_c - bd.need) / dist, 0.0);
        const double t1 = py_min((bd.x_c + bd.need) / dist, 1.0);
        if (t1 <= t0) continue;
        const V3 q{bd.x_c, bd.wy, bd.wz};
        const double c = std::ceil((t1 - t0) / step);
        const long long count = std::max<long long>(1, static_cast<long long>(c));
        V3 a = at(t0);
        for (long long i = 1; i <= count; ++i) {
            const V3 b = at(t0 + (t1 - t0) * static_cast<double>(i) / static_cast<double>(count));
            const V3 seg = sub(b, a);
            const double l2 = dot(seg, seg);
            const double k =
                l2 <= kEps ? 0.0 : py_min(py_max(dot(sub(q, a), seg) / l2, 0.0), 1.0);
            if (norm(sub(q, add(a, mul(seg, k)))) - kCurveCheckTolGu < bd.need) return false;
            a = b;
        }
    }
    return true;
}

std::pair<double, double> rank_pinned(double dist, const V2& pin, double b, const V2& n2) {
    double kappa = 0.0;
    std::vector<double> speeds;
    for (int k = 0; k <= 16; ++k) {
        const double t = k / 16.0;
        const double da = shape_dy(t, 1.0, 0.0), db = shape_dy(t, 0.0, 1.0);
        const double dda = shape_ddy(t, 1.0, 0.0), ddb = shape_ddy(t, 0.0, 1.0);
        const V2 l1{da * pin[0] + db * b * n2[0], da * pin[1] + db * b * n2[1]};
        const V2 m1{dda * pin[0] + ddb * b * n2[0], dda * pin[1] + ddb * b * n2[1]};
        const V3 cr{l1[0] * m1[1] - l1[1] * m1[0], -dist * m1[1], dist * m1[0]};
        const double speed = std::sqrt(dist * dist + l1[0] * l1[0] + l1[1] * l1[1]);
        kappa = py_max(kappa, norm(cr) / py_pow(speed, 3.0));
        speeds.push_back(speed);
    }
    const double n = static_cast<double>(speeds.size() - 1);
    const double length = simpson(speeds);
    return {kappa, length / (3.0 * n)};
}

struct Sphere {
    V3 centre;
    double need, reach;
};

struct Ctrl {
    V3 p1, p2;
};

std::optional<Ctrl> smooth_curve(const V3& start, const V3& end,
                                 const std::vector<Sphere>& spheres,
                                 const std::optional<V3>& start_dir) {
    const V3 chord = sub(end, start);
    const double dist = norm(chord);
    if (dist <= kEps) return std::nullopt;
    const V3 ex = mul(chord, 1.0 / dist);
    const V3 ey = unit_or(cross({0.0, 0.0, 1.0}, ex), cross({1.0, 0.0, 0.0}, ex));
    const V3 ez = cross(ex, ey);
    std::vector<Body> bodies;
    for (const Sphere& sp : spheres) {
        const V3 d = sub(sp.centre, start);
        const double x_c = dot(d, ex);
        if (x_c + sp.need <= 0.0 || x_c - sp.need >= dist) continue;
        bodies.push_back({x_c, dot(d, ey), dot(d, ez), sp.need});
    }
    std::optional<V2> pin;
    if (start_dir) {
        const double c = dot(*start_dir, ex);
        const double k = dist / (3.0 * c);
        pin = V2{k * dot(*start_dir, ey), k * dot(*start_dir, ez)};
    } else if (bodies.empty()) {
        return std::nullopt;
    }
    struct Window {
        double t, dx2, wy, wz, padded;
    };
    std::vector<Window> windows;
    for (const Body& bd : bodies) {
        const double t0 = py_max((bd.x_c - bd.need) / dist, 0.0);
        const double t1 = py_min((bd.x_c + bd.need) / dist, 1.0);
        const double padded = bd.need * (1.0 + kCurvePad) + kCurvePadGu;
        for (int i = 0; i <= kCurveWindowSamples; ++i) {
            const double t = t0 + (t1 - t0) * i / kCurveWindowSamples;
            if (t <= 0.0 || t >= 1.0) continue;
            double wy_t, wz_t;
            if (pin) {
                const double a = shape_y(t, 1.0, 0.0);
                wy_t = bd.wy - a * (*pin)[0];
                wz_t = bd.wz - a * (*pin)[1];
            } else {
                wy_t = bd.wy;
                wz_t = bd.wz;
            }
            windows.push_back({t, py_pow(dist * t - bd.x_c, 2.0), wy_t, wz_t, padded});
        }
    }
    const double cap = kCurveMaxOffset * dist;
    std::vector<std::pair<double, double>> shapes;
    if (pin)
        shapes.push_back({0.0, 1.0});
    else
        shapes.assign(kCurveShapes.begin(), kCurveShapes.end());

    struct Found {
        double kappa, length;
        int ti, si, gi;
        V2 n2;
        double h;
    };
    auto search = [&](const std::vector<double>& tilts) -> std::optional<Ctrl> {
        std::vector<Found> found;
        for (std::size_t ti = 0; ti < tilts.size(); ++ti) {
            const double rad = tilts[ti] * kDegToRad;
            const double c0 = py_cos(rad);
            const V2 n2{c0, py_sin(rad)};
            struct Band {
                double t, lo, hi;
            };
            std::vector<Band> bands;
            for (const Window& w : windows) {
                const double c_n = w.wy * n2[0] + w.wz * n2[1];
                const double perp2 = w.wy * w.wy + w.wz * w.wz - c_n * c_n;
                const double disc = w.padded * w.padded - w.dx2 - perp2;
                if (disc > 0.0) {
                    const double r = std::sqrt(disc);
                    bands.push_back({w.t, c_n - r, c_n + r});
                }
            }
            for (std::size_t si = 0; si < shapes.size(); ++si) {
                const double al = shapes[si].first, be = shapes[si].second;
                std::vector<Span> spans;
                bool broke = false;
                for (const Band& bn : bands) {
                    const double y = shape_y(bn.t, al, be);
                    if (std::fabs(y) < 1e-12) {
                        if (bn.lo < 0.0 && 0.0 < bn.hi) {
                            broke = true;
                            break;
                        }
                        continue;
                    }
                    spans.push_back(y > 0.0 ? Span{bn.lo / y, bn.hi / y}
                                            : Span{bn.hi / y, bn.lo / y});
                }
                if (broke) continue;
                std::vector<std::optional<double>> hs = {first_free(spans, 1.0, cap),
                                                         first_free(spans, -1.0, cap)};
                if (pin) {
                    const double size = py_hypot2((*pin)[0], (*pin)[1]);
                    for (double f : {0.0, 0.5, -0.5, 1.0, -1.0}) {
                        bool inside = false;
                        for (const auto& [lo, hi] : spans) {
                            const double v = f * size;
                            if (lo < v && v < hi) {
                                inside = true;
                                break;
                            }
                        }
                        if (!inside) hs.push_back(f * size);
                    }
                }
                for (std::size_t gi = 0; gi < hs.size(); ++gi) {
                    if (!hs[gi]) continue;
                    const double h = *hs[gi];
                    const auto [kappa, length] =
                        pin ? rank_pinned(dist, *pin, h, n2) : rank(al, be, h, dist);
                    found.push_back({kappa, length, static_cast<int>(ti),
                                     static_cast<int>(si), static_cast<int>(gi), n2, h});
                }
            }
        }
        std::stable_sort(found.begin(), found.end(), [](const Found& a, const Found& b) {
            return std::tie(a.kappa, a.length, a.ti, a.si, a.gi) <
                   std::tie(b.kappa, b.length, b.ti, b.si, b.gi);
        });
        for (const Found& f : found) {
            const double al = shapes[static_cast<std::size_t>(f.si)].first;
            const double be = shapes[static_cast<std::size_t>(f.si)].second;
            Lateral lat;
            double sag;
            V2 a_lat;
            if (!pin) {
                lat.al = al;
                lat.be = be;
                lat.h = f.h;
                lat.n2 = f.n2;
                sag = std::fabs(f.h) *
                      py_max(std::fabs(shape_ddy(0.0, al, be)), std::fabs(shape_ddy(1.0, al, be)));
                a_lat = {f.h * al * f.n2[0], f.h * al * f.n2[1]};
            } else {
                lat.pinned = true;
                lat.h = f.h;
                lat.n2 = f.n2;
                lat.pin = *pin;
                const double hp = py_hypot2((*pin)[0], (*pin)[1]);
                const double s0 =
                    std::fabs(shape_ddy(0.0, 1.0, 0.0)) * hp + std::fabs(shape_ddy(0.0, 0.0, 1.0) * f.h);
                const double s1 =
                    std::fabs(shape_ddy(1.0, 1.0, 0.0)) * hp + std::fabs(shape_ddy(1.0, 0.0, 1.0) * f.h);
                sag = py_max(s0, s1);
                a_lat = *pin;
            }
            if (curve_clear(dist, lat, sag, bodies)) {
                const V3 p1 = add(mul(ey, a_lat[0]), mul(ez, a_lat[1]));
                const V3 p2 = add(mul(ey, f.h * be * f.n2[0]), mul(ez, f.h * be * f.n2[1]));
                return Ctrl{add(start, add(mul(ex, dist / 3.0), p1)),
                            add(start, add(mul(ex, 2.0 * dist / 3.0), p2))};
            }
        }
        return std::nullopt;
    };
    if (auto c = search({0.0})) return c;
    return search(std::vector<double>(kCurveTiltsDeg.begin(), kCurveTiltsDeg.end()));
}

// --- planar routing -----------------------------------------------------------

struct Circle {
    V2 c;
    double r;
    int orient;
    int disk;  // -1: None
};

struct Disk {
    V2 c;
    double r;
};

V2 touch(const Circle& node, const V2& u) {
    const V2 l = left2(u);
    const double s = static_cast<double>(node.orient);
    return {node.c[0] - s * node.r * l[0], node.c[1] - s * node.r * l[1]};
}

std::optional<V2> tangent(const Circle& n1, const Circle& n2) {
    const double dx = n2.c[0] - n1.c[0], dy = n2.c[1] - n1.c[1];
    const double d2 = dx * dx + dy * dy;
    const double k = static_cast<double>(n2.orient) * n2.r - static_cast<double>(n1.orient) * n1.r;
    if (d2 <= k * k + kEps) return std::nullopt;
    const double t = std::sqrt(d2 - k * k);
    const double lx = -dy, ly = dx;
    return V2{(t * dx - k * lx) / d2, (t * dy - k * ly) / d2};
}

double sweep(int orient, const V2& u_in, const V2& u_out) {
    double ang = py_atan2(u_out[1], u_out[0]) - py_atan2(u_in[1], u_in[0]);
    ang *= static_cast<double>(orient);
    ang = py_mod(ang, 2.0 * kPi);
    return ang > 2.0 * kPi - 1e-12 ? 0.0 : ang;
}

bool seg_clear(const V2& p, const V2& q, const std::vector<Disk>& disks,
               const std::set<int>& skip = {}) {
    const double ux = q[0] - p[0], uy = q[1] - p[1];
    const double l2 = ux * ux + uy * uy;
    for (std::size_t j = 0; j < disks.size(); ++j) {
        if (skip.count(static_cast<int>(j))) continue;
        const Disk& dk = disks[j];
        const double wx = dk.c[0] - p[0], wy = dk.c[1] - p[1];
        const double t = l2 <= kEps ? 0.0 : py_min(py_max((wx * ux + wy * uy) / l2, 0.0), 1.0);
        const double cx = p[0] + t * ux - dk.c[0], cy = p[1] + t * uy - dk.c[1];
        if (py_hypot2(cx, cy) < dk.r - tol(dk.r)) return false;
    }
    return true;
}

bool arc_clear(const Circle& node, const V2& u_in, double ang, const std::vector<Disk>& disks,
               int skip = -1) {
    const double cx = node.c[0], cy = node.c[1], r = node.r;
    const double orient = static_cast<double>(node.orient);
    if (r <= kEps || ang <= 0.0) return true;
    const V2 p0 = touch(node, u_in);
    const double a0 = py_atan2(p0[1] - cy, p0[0] - cx);
    const double a1 = a0 + orient * ang;
    const V2 p1{cx + r * py_cos(a1), cy + r * py_sin(a1)};
    for (std::size_t j = 0; j < disks.size(); ++j) {
        if (static_cast<int>(j) == skip) continue;
        const Disk& dk = disks[j];
        const double qx = dk.c[0] - cx, qy = dk.c[1] - cy;
        const double dq = py_hypot2(qx, qy);
        const bool within = py_mod(orient * (py_atan2(qy, qx) - a0), 2.0 * kPi) <= ang;
        double nearest;
        if (within || dq <= kEps)
            nearest = std::fabs(dq - r);
        else
            nearest = py_min(py_hypot2(dk.c[0] - p0[0], dk.c[1] - p0[1]),
                             py_hypot2(dk.c[0] - p1[0], dk.c[1] - p1[1]));
        if (nearest < dk.r - tol(dk.r)) return false;
    }
    return true;
}

struct Routed {
    std::vector<Circle> nodes;
    std::vector<V2> dirs;
};

std::optional<Routed> shortest(const V2& start2, const Circle& goal_in,
                               const std::optional<V2>& exit_dir, double final_len,
                               const std::vector<Disk>& disks) {
    std::vector<Circle> circles{{start2, 0.0, 1, -1}};
    for (std::size_t j = 0; j < disks.size(); ++j) {
        if (disks[j].r <= kEps) continue;
        circles.push_back({disks[j].c, disks[j].r, 1, static_cast<int>(j)});
        circles.push_back({disks[j].c, disks[j].r, -1, static_cast<int>(j)});
    }
    circles.push_back({goal_in.c, goal_in.r, goal_in.orient, -1});
    const int gi = static_cast<int>(circles.size()) - 1;

    struct Seg {
        int from, to;
        V2 u;
        double length;
    };
    std::vector<Seg> segs;
    std::vector<std::vector<int>> out(static_cast<std::size_t>(gi + 1));
    for (int a = 0; a < gi; ++a) {
        for (int b = 1; b <= gi; ++b) {
            const Circle& ca = circles[static_cast<std::size_t>(a)];
            const Circle& cb_ = circles[static_cast<std::size_t>(b)];
            if (a == b || (ca.disk >= 0 && ca.disk == cb_.disk)) continue;
            const auto u = tangent(ca, cb_);
            if (!u) continue;
            const V2 p = touch(ca, *u), q = touch(cb_, *u);
            std::set<int> skip;
            if (ca.disk >= 0) skip.insert(ca.disk);
            if (cb_.disk >= 0) skip.insert(cb_.disk);
            if (!seg_clear(p, q, disks, skip)) continue;
            out[static_cast<std::size_t>(a)].push_back(static_cast<int>(segs.size()));
            segs.push_back({a, b, *u, py_hypot2(q[0] - p[0], q[1] - p[1])});
        }
    }

    // (cost, counter, k): k -1 is "goal". The counters are unique, so the
    // order is total and the pops are heapq's.
    using Entry = std::tuple<double, long long, int>;
    auto later = [](const Entry& x, const Entry& y) {
        return std::tie(std::get<0>(x), std::get<1>(x)) > std::tie(std::get<0>(y), std::get<1>(y));
    };
    std::priority_queue<Entry, std::vector<Entry>, decltype(later)> heap(later);
    long long counter = 0;
    for (int k : out[0]) {
        heap.push({segs[static_cast<std::size_t>(k)].length, counter, k});
        ++counter;
    }
    std::set<int> done;
    // prev[k + 1]: k -1 ("goal") at 0.
    std::vector<std::vector<Entry>> prev(segs.size() + 1);
    auto prev_of = [&](int k) -> std::vector<Entry>& { return prev[static_cast<std::size_t>(k + 1)]; };
    bool reached = false;
    while (!heap.empty()) {
        const auto [cost, seq, k] = heap.top();
        (void)seq;
        heap.pop();
        if (k == -1) {
            reached = true;
            break;
        }
        if (done.count(k)) continue;
        done.insert(k);
        const Seg& sk = segs[static_cast<std::size_t>(k)];
        const int c = sk.to;
        const Circle& node = circles[static_cast<std::size_t>(c)];
        const V2 u_in = sk.u;
        if (c == gi) {
            if (!exit_dir) {
                heap.push({cost, counter, -1});
                prev_of(-1).push_back({cost, counter, k});
            } else {
                const double ang = sweep(node.orient, u_in, *exit_dir);
                if (arc_clear(node, u_in, ang, disks)) {
                    const double total = cost + node.r * ang + final_len;
                    heap.push({total, counter, -1});
                    prev_of(-1).push_back({total, counter, k});
                }
            }
            ++counter;
            continue;
        }
        for (int k2 : out[static_cast<std::size_t>(c)]) {
            if (done.count(k2)) continue;
            const Seg& s2 = segs[static_cast<std::size_t>(k2)];
            const double ang = sweep(node.orient, u_in, s2.u);
            if (!arc_clear(node, u_in, ang, disks, node.disk)) continue;
            const double total = cost + node.r * ang + s2.length;
            heap.push({total, counter, k2});
            prev_of(k2).push_back({total, counter, k});
            ++counter;
        }
    }
    if (!reached) return std::nullopt;

    auto best_prev = [&](int k) {
        const std::vector<Entry>& v = prev_of(k);
        std::size_t best = 0;
        for (std::size_t i = 1; i < v.size(); ++i)
            if (std::tie(std::get<0>(v[i]), std::get<1>(v[i])) <
                std::tie(std::get<0>(v[best]), std::get<1>(v[best])))
                best = i;
        return std::get<2>(v[best]);
    };
    std::vector<int> chain;
    int k = best_prev(-1);
    for (;;) {
        chain.push_back(k);
        if (segs[static_cast<std::size_t>(k)].from == 0) break;
        k = best_prev(k);
    }
    std::reverse(chain.begin(), chain.end());
    Routed r;
    r.nodes.push_back(circles[static_cast<std::size_t>(segs[static_cast<std::size_t>(chain[0])].from)]);
    for (int kk : chain) r.nodes.push_back(circles[static_cast<std::size_t>(segs[static_cast<std::size_t>(kk)].to)]);
    for (int kk : chain) r.dirs.push_back(segs[static_cast<std::size_t>(kk)].u);
    return r;
}

double piece_min_dist(const Piece& pc, const V3& q) {
    if (!pc.arc) {
        const double t = py_min(py_max(dot(sub(q, pc.p0), pc.u), 0.0), pc.length);
        return norm(sub(q, add(pc.p0, mul(pc.u, t))));
    }
    const V3& c = pc.p0;
    const V3& a = pc.u;
    const V3& b = pc.b;
    const double r = pc.r;
    const V3 w = sub(q, c);
    const double x = dot(w, a), y = dot(w, b);
    const double h2 = py_max(dot(w, w) - x * x - y * y, 0.0);
    const double sw = pc.length / r;
    const double rho = py_hypot2(x, y);
    if (rho <= kEps || py_mod(py_atan2(y, x), 2.0 * kPi) <= sw)
        return std::sqrt(h2 + py_pow(rho - r, 2.0));
    const V3 e = add(c, add(mul(a, r * py_cos(sw)), mul(b, r * py_sin(sw))));
    return py_min(norm(sub(q, add(c, mul(a, r)))), norm(sub(q, e)));
}

double min_dist(const std::vector<Piece>& pieces, const V3& q) {
    if (pieces.empty()) return std::numeric_limits<double>::infinity();
    double m = piece_min_dist(pieces[0], q);
    for (std::size_t i = 1; i < pieces.size(); ++i) m = py_min(m, piece_min_dist(pieces[i], q));
    return m;
}

enum class Level { Comfort, Hard, Bodies };

std::vector<Sphere> keep_outs(const V3& start, const V3& end,
                              const std::vector<Obstacle>& obstacles, Level level,
                              bool hold) {
    std::vector<Sphere> spheres;
    for (const Obstacle& o : obstacles) {
        const V3 centre = o.center;
        const double r = o.radius_gu;
        const double ns = norm(sub(start, centre)), ne = norm(sub(end, centre));
        const double near = py_min(ns, ne);
        if (near <= r) continue;
        double need;
        if (level == Level::Bodies) {
            need = r;
            if (near < need + kRouteEpsGu) need = r + 0.5 * (near - r);
        } else {
            need = *keep_out_gu(r, near, level == Level::Comfort);
            if (hold) {
                const double hard = r + clearance_gu(r);
                double floor = py_min(hard, ns - kHoldSlackGu);
                if (ne < hard + kRouteEpsGu) floor = py_min(floor, r + 0.5 * (ne - r));
                need = py_max(need, floor);
            }
        }
        if (near < need + kRouteEpsGu)
            spheres.push_back({centre, need, need});
        else
            spheres.push_back({centre, need, need + kRouteEpsGu});
    }
    return spheres;
}

bool valid(const std::vector<Piece>& pieces, const std::vector<Sphere>& spheres) {
    for (const Sphere& s : spheres)
        if (!(min_dist(pieces, s.centre) >= s.need - tol(s.need))) return false;
    return true;
}

Piece line_piece(const V3& p0, const V3& u, double length) {
    Piece pc;
    pc.p0 = p0;
    pc.u = u;
    pc.length = length;
    return pc;
}

}  // namespace

bool line_clear(const V3& a, const V3& b, const std::vector<Obstacle>& obstacles,
                bool comfort, bool hold) {
    const double d = norm(sub(b, a));
    if (d <= kEps) return true;
    const std::vector<Piece> line{line_piece(a, mul(sub(b, a), 1.0 / d), d)};
    return valid(line, keep_outs(a, b, obstacles, comfort ? Level::Comfort : Level::Hard, hold));
}

Path plan_path(const V3& s3, const V3& e3, const std::vector<Obstacle>& obstacles,
               const std::optional<V3>& end_dir, const std::optional<V3>& start_dir) {
    const std::optional<V3> ed = end_dir ? unit(*end_dir) : std::nullopt;
    const V3 chord = sub(e3, s3);
    const double dist = norm(chord);
    if (dist <= kEps) return make_path(s3, e3, {}, ed.value_or(V3{0.0, 1.0, 0.0}));

    const V3 ex = mul(chord, 1.0 / dist);
    std::optional<V3> ey_o;
    if (ed) ey_o = unit(sub(*ed, mul(ex, dot(*ed, ex))));
    const V3 ey = ey_o ? *ey_o : unit_or(cross({0.0, 0.0, 1.0}, ex), cross({1.0, 0.0, 0.0}, ex));
    const V3 ez = cross(ex, ey);

    auto to2 = [&](const V3& p) {
        const V3 d = sub(p, s3);
        return V2{dot(d, ex), dot(d, ey)};
    };
    auto to3 = [&](const V2& p) { return add(s3, add(mul(ex, p[0]), mul(ey, p[1]))); };
    auto dir3 = [&](const V2& u) { return add(mul(ex, u[0]), mul(ey, u[1])); };

    std::vector<Obstacle> ordered(obstacles);
    std::stable_sort(ordered.begin(), ordered.end(), [](const Obstacle& a, const Obstacle& b) {
        return std::tie(a.name, a.center, a.radius_gu) < std::tie(b.name, b.center, b.radius_gu);
    });
    double largest = 0.0;
    for (std::size_t i = 0; i < ordered.size(); ++i)
        largest = i == 0 ? ordered[i].radius_gu : py_max(largest, ordered[i].radius_gu);

    std::optional<V3> sd = start_dir ? unit(*start_dir) : std::nullopt;
    const bool hold = start_dir.has_value();
    if (sd && dot(*sd, ex) < kPinMinCos) sd.reset();

    auto keep = [&](bool full_clearance, bool comfort) {
        const Level level =
            full_clearance ? (comfort ? Level::Comfort : Level::Hard) : Level::Bodies;
        return keep_outs(s3, e3, ordered, level, hold);
    };

    if (!ed) {
        const std::vector<Piece> line{line_piece(s3, ex, dist)};
        std::vector<std::optional<V3>> pins;
        if (sd) pins.push_back(sd);
        pins.push_back(std::nullopt);
        for (const auto& pin : pins) {
            for (bool comfort : {true, false}) {
                const std::vector<Sphere> spheres = keep(true, comfort);
                if ((!pin || dot(*pin, ex) >= 1.0 - 1e-12) && valid(line, spheres)) {
                    Path p = make_path(s3, e3, line, ex);
                    p.comfort_kept = comfort;
                    return p;
                }
                if (auto ctrl = smooth_curve(s3, e3, spheres, pin))
                    return make_smooth(s3, e3, ctrl->p1, ctrl->p2, comfort);
            }
        }
    }

    auto disks_of = [&](const std::vector<Sphere>& spheres) {
        std::vector<Disk> disks;
        for (const Sphere& s : spheres) {
            const double h = dot(sub(s.centre, s3), ez);
            if (std::fabs(h) < s.reach)
                disks.push_back({to2(s.centre), std::sqrt(s.reach * s.reach - h * h)});
            else
                disks.push_back({{0.0, 0.0}, 0.0});
        }
        return disks;
    };

    const V2 s2{0.0, 0.0};
    const V2 e2 = to2(e3);

    auto build = [&](const Routed& routed, const std::optional<std::pair<V2, V2>>& exit_point) {
        std::vector<Piece> pieces;
        auto add_line = [&](const V2& p, const V2& q) {
            const V2 seg{q[0] - p[0], q[1] - p[1]};
            const double length = py_hypot2(seg[0], seg[1]);
            if (length > kEps)
                pieces.push_back(line_piece(to3(p), dir3({seg[0] / length, seg[1] / length}), length));
        };
        auto add_arc = [&](const Circle& node, const V2& u_in, const V2& u_out) {
            const double ang = sweep(node.orient, u_in, u_out);
            if (node.r <= kEps || ang <= 0.0) return;
            const V2 p = touch(node, u_in);
            const V2 a{(p[0] - node.c[0]) / node.r, (p[1] - node.c[1]) / node.r};
            Piece pc;
            pc.arc = true;
            pc.p0 = to3(node.c);
            pc.u = dir3(a);
            pc.b = dir3(u_in);
            pc.r = node.r;
            pc.length = node.r * ang;
            pieces.push_back(pc);
        };
        const auto& nodes = routed.nodes;
        const auto& dirs = routed.dirs;
        for (std::size_t i = 0; i < dirs.size(); ++i) {
            if (i > 0) add_arc(nodes[i], dirs[i - 1], dirs[i]);
            add_line(touch(nodes[i], dirs[i]), touch(nodes[i + 1], dirs[i]));
        }
        if (exit_point) {
            add_arc(nodes.back(), dirs.back(), exit_point->second);
            add_line(exit_point->first, e2);
        }
        return pieces;
    };

    auto route_to_point = [&](const std::vector<Sphere>& spheres,
                              const std::vector<Disk>& disks) -> std::optional<std::vector<Piece>> {
        const auto routed = shortest(s2, Circle{e2, 0.0, 1, -1}, std::nullopt, 0.0, disks);
        if (!routed) return std::nullopt;
        std::vector<Piece> pieces = build(*routed, std::nullopt);
        if (valid(pieces, spheres)) return pieces;
        return std::nullopt;
    };

    auto route_along_end_dir = [&](const std::vector<Sphere>& spheres,
                                   const std::vector<Disk>& disks) -> std::optional<std::vector<Piece>> {
        const V2 e_dir2{dot(*ed, ex), dot(*ed, ey)};
        const V2 lft = left2(e_dir2);
        const double l0 = py_min(clearance_gu(largest), dist);
        std::set<std::pair<double, double>> tried;
        for (double final_len : {l0, 0.5 * l0, 0.25 * l0, 0.0}) {
            const V2 a2{e2[0] - e_dir2[0] * final_len, e2[1] - e_dir2[1] * final_len};
            if (!seg_clear(a2, e2, disks)) continue;
            const double lateral = (s2[0] - a2[0]) * lft[0] + (s2[1] - a2[1]) * lft[1];
            const int first = lateral >= 0.0 ? 1 : -1;
            for (double scale : {1.0, 0.5, 0.25, 0.125}) {
                const double rho = py_max(l0 * scale, kMinTurnGu);
                if (tried.count({final_len, rho})) continue;
                tried.insert({final_len, rho});
                std::optional<std::pair<double, std::vector<Piece>>> best;
                for (int orient : {first, -first}) {
                    const double o = static_cast<double>(orient);
                    const Circle goal{{a2[0] + o * rho * lft[0], a2[1] + o * rho * lft[1]}, rho, orient, -1};
                    const auto routed = shortest(s2, goal, e_dir2, final_len, disks);
                    if (!routed) continue;
                    std::vector<Piece> pieces = build(*routed, std::make_pair(a2, e_dir2));
                    if (!valid(pieces, spheres)) continue;
                    double length = 0.0;
                    for (const Piece& pc : pieces) length += pc.length;
                    if (!best || length < best->first) best = std::make_pair(length, std::move(pieces));
                }
                if (best) return best->second;
            }
        }
        return std::nullopt;
    };

    const V3 fallback = ed ? *ed : ex;
    for (bool full_clearance : {true, false}) {
        const std::vector<Sphere> spheres = keep(full_clearance, false);
        const std::vector<Disk> disks = disks_of(spheres);
        if (!ed && seg_clear(s2, e2, disks)) {
            Path p = make_path(s3, e3, {line_piece(s3, ex, dist)}, fallback);
            p.clearance_kept = full_clearance;
            return p;
        }
        if (ed) {
            if (auto pieces = route_along_end_dir(spheres, disks)) {
                Path p = make_path(s3, e3, std::move(*pieces), fallback);
                p.clearance_kept = full_clearance;
                p.end_dir_honoured = true;
                return p;
            }
        }
        if (auto pieces = route_to_point(spheres, disks)) {
            Path p = make_path(s3, e3, std::move(*pieces), fallback);
            p.clearance_kept = full_clearance;
            p.end_dir_honoured = !ed.has_value();
            return p;
        }
    }
    const std::vector<Piece> line{line_piece(s3, ex, dist)};
    Path p = make_path(s3, e3, line, fallback);
    p.clearance_kept = false;
    p.end_dir_honoured = !ed.has_value();
    p.enters_body = !valid(line, keep(false, false));
    return p;
}

double set_course_speed(double length_gu) {
    return py_min(py_max(length_gu / kDashTripS, kDashMinGups), kDashMaxGups);
}

std::optional<V3> drop_out(const V3& p, const V3& direction, double speed_gups,
                           const std::vector<Obstacle>& obstacles,
                           const std::vector<double>& standoffs) {
    const auto d = unit(direction);
    if (!d) return std::nullopt;
    const double reach = speed_gups * kDropLookaheadS;
    std::optional<double> best;
    for (std::size_t i = 0; i < obstacles.size(); ++i) {
        const Obstacle& o = obstacles[i];
        const V3 v = sub(o.center, p);
        const double along = dot(v, *d);
        const double lat2 = py_max(dot(v, v) - along * along, 0.0);
        const double r2 = o.radius_gu * o.radius_gu;
        if (lat2 >= r2) continue;
        const double half = std::sqrt(r2 - lat2);
        if (along + half < 0.0) continue;
        const double sdv = standoffs[i];
        double t = py_min(along - std::sqrt(py_max(sdv * sdv - lat2, 0.0)), along - half);
        t = py_max(t, 0.0);
        if (t > reach) continue;
        if (!best || t < *best) best = t;
    }
    if (!best) return std::nullopt;
    return add(p, mul(*d, *best));
}

}  // namespace dauntless::combat::warp_path
