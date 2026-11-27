#pragma once

// THE IN-SYSTEM WARP PLANNER (C runtime phase 2 Task 15; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §3 "Pulled in"; the in-system-warp spec 2026-09-25 section 1 "Path",
// "Speed policy", "Body drop-out", "Tunables").
//
// A bit-exact port of the deleted engine/systems/warp_path.py (frozen as
// tests/helpers/warp_path_oracle.py for the differential
// tests/unit/test_warp_path_native.py): plain math on system-space points,
// no engine state. Every float is computed as CPython 3.11 computed it
// (py_math.h: math.hypot, `%`, math.atan2, math.sin/cos alone; Python's
// min/max; left-associative sums; -ffp-contract=off). The path design is the
// Python's, documented there and kept here in brief:
//
//   * the straight line when it keeps every body's COMFORT keep-out;
//   * else, without an arrival direction, ONE smooth cubic Bezier for the
//     whole trip (the least-bend candidate of a fixed family that clears
//     every body), comfort margin first, then the hard clearance; a re-plan
//     may pin its first tangent (start_dir);
//   * else the routed planner: tangent segments and arcs between the
//     inflated bodies' disks in one plane, by Dijkstra (heapq order: cost,
//     then push counter), with the fallback order plan_path names;
//   * the finished path re-measured in 3D; it never silently enters a body.
//
// A CPython raise (a zero-length Bezier velocity in SmoothPath's table) is
// thrown as PyError; the binding raises the same exception.
#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::combat::warp_path {

using V3 = std::array<double, 3>;
using V2 = std::array<double, 2>;

// --- Tunables (warp_path.py "Tunables"; each named in one place) ----------
inline constexpr double kDashTripS = 10.0;
inline constexpr double kDashMinGups = 2000.0;
inline constexpr double kDashMaxGups = 100000.0;
inline constexpr double kHeadingDashGups = 10000.0;
inline constexpr double kDropLookaheadS = 2.0;
inline constexpr double kClearanceFraction = 0.25;
inline constexpr double kClearanceMinGu = 2000.0;
inline constexpr double kComfortMarginMinGu = 4000.0;

enum class Raise : int32_t { ZeroDivision = 1 };
struct PyError {
    Raise raised;
};

struct Obstacle {
    std::string name;
    V3 center{0.0, 0.0, 0.0};
    double radius_gu = 0.0;
};

// A piece: a line ("line", p0, u, length) or an arc ("arc", c, a, b, r,
// length) whose point at arc length s is c + r(cos(s/r) a + sin(s/r) b).
struct Piece {
    bool arc = false;
    V3 p0{0.0, 0.0, 0.0};  // line start, or the arc's centre
    V3 u{0.0, 0.0, 0.0};   // line direction, or the arc's `a`
    V3 b{0.0, 0.0, 0.0};   // the arc's `b`
    double r = 0.0;
    double length = 0.0;
};

// WarpPath, or (smooth) SmoothPath.
struct Path {
    V3 start{0.0, 0.0, 0.0};
    V3 end{0.0, 0.0, 0.0};
    std::vector<Piece> pieces;
    std::vector<double> starts;
    double length_gu = 0.0;
    V3 fallback_dir{0.0, 1.0, 0.0};
    bool clearance_kept = true;
    bool end_dir_honoured = true;
    bool enters_body = false;
    bool comfort_kept = false;
    bool smooth = false;
    // SmoothPath: the control points and the arc-length table.
    std::array<V3, 4> ctrl{};
    std::vector<double> t_tab, s_tab, rate;

    V3 point_at(double s) const;
    V3 tangent_at(double s) const;
};

double clearance_gu(double radius_gu);
double comfort_gu(double radius_gu);
// keep_out_gu: nullopt is the Python's None (an endpoint inside the body).
std::optional<double> keep_out_gu(double radius_gu, double near_gu,
                                  bool comfort);

// line_clear(p, q, obstacles, comfort, hold).
bool line_clear(const V3& p, const V3& q, const std::vector<Obstacle>& obstacles,
                bool comfort, bool hold);

// plan_path(start, end, obstacles, end_dir, start_dir).
Path plan_path(const V3& start, const V3& end,
               const std::vector<Obstacle>& obstacles,
               const std::optional<V3>& end_dir,
               const std::optional<V3>& start_dir);

double set_course_speed(double length_gu);

// drop_out(pos, direction, speed, obstacles, standoff_of): the standoff of
// obstacle i is standoffs[i] (standoff_of(obstacles[i]); the Python called
// it only for bodies on the ray, and it is pure, so every value is given).
std::optional<V3> drop_out(const V3& pos, const V3& direction, double speed_gups,
                           const std::vector<Obstacle>& obstacles,
                           const std::vector<double>& standoffs);

}  // namespace dauntless::combat::warp_path
