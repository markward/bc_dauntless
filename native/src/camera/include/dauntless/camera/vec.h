#pragma once
// Small vector kit for the cinematic camera (the spike's tuple helpers).
#include <array>
#include <cmath>

namespace dauntless::camera {

struct Vec3 {
    double x = 0.0, y = 0.0, z = 0.0;
};

// Rotation as COLUMNS: [0]=right, [1]=forward, [2]=up (v_world = R * v_body).
using Mat3 = std::array<Vec3, 3>;

inline Vec3 operator+(const Vec3& a, const Vec3& b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 operator-(const Vec3& a, const Vec3& b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 operator*(const Vec3& a, double s) { return {a.x * s, a.y * s, a.z * s}; }
inline double dot(const Vec3& a, const Vec3& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline double length(const Vec3& a) { return std::sqrt(dot(a, a)); }
inline Vec3 cross(const Vec3& a, const Vec3& b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
// Unit vector, or `fallback` when `a` is (near) zero length.
inline Vec3 unit(const Vec3& a, const Vec3& fallback = {0.0, 1.0, 0.0}) {
    const double n = length(a);
    return n > 1e-9 ? a * (1.0 / n) : fallback;
}
inline Vec3 lerp(const Vec3& a, const Vec3& b, double t) { return a + (b - a) * t; }
inline double clamp(double x, double lo, double hi) { return x < lo ? lo : (x > hi ? hi : x); }

}  // namespace dauntless::camera
