#pragma once
// Last steps of every frame: hull clearance, roll, explosion jolt (spike _finish).
#include "dauntless/camera/camera_pose.h"
#include "dauntless/camera/scene_view.h"

namespace dauntless::camera {

// Push the eye out to kHullClearance * radius of the player and every live hull
// (dying and dead ones are skipped; radii floored at kMinShipRadiusGu).
void clear_hulls(Vec3& eye, const SceneView& s);
// Rotate up about (look - eye) by p.roll.
void apply_roll(CameraPose& p);

// Lens jolt from a nearby blast; decays with kBoomTauS.
class BlastBoom {
public:
    // `scale` is the blast strength (spike: 0.6 a ship starting to die, 1.0 its final blast).
    void kick(const Vec3& at, double radius, const Vec3& eye, double scale = 1.0);
    void step(double dt);
    double angle_rad() const;
    void reset() { boom_ = 0.0; }

private:
    double boom_ = 0.0;
};

}  // namespace dauntless::camera
