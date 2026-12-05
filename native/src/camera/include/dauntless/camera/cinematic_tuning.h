#pragma once
// Every cinematic-director tuning value (spec §4), once. Spike values from
// engine/cameras/cinematic_director.py; Mark's feedback noted where it set one.

namespace dauntless::camera {

// --- pacing and interrupts -------------------------------------------------
inline constexpr double kShotMinS = 4.5;          // shortest shot
inline constexpr double kShotMaxS = 8.0;          // longest shot
inline constexpr double kTorpCutChance = 0.25;    // Mark: torpedo cam came up too often (was 0.65)
inline constexpr double kTorpCooldownS = 25.0;    // min gap between torpedo cuts (was 7.0)
inline constexpr double kFireCutChance = 0.45;    // chance a phaser volley forces a combat cut
inline constexpr double kKillRangeGu = 900.0;     // a dying ship this close gets the kill shot
inline constexpr double kSlowmoScale = 0.28;      // game time scale at the bottom of the kill ramp

// --- letterbox -------------------------------------------------------------
inline constexpr double kLetterboxAspect = 2.39;      // cinema frame
inline constexpr double kLetterboxMin = 0.08;         // thin bars even on displays wider than 2.39:1
inline constexpr double kLetterboxTransitionS = 0.8;  // bars slide in/out

// --- explosion jolt --------------------------------------------------------
inline constexpr double kBoomMaxDeg = 1.6;        // jolt at full strength
inline constexpr double kBoomTauS = 0.45;         // jolt decay
inline constexpr double kBoomReachRadii = 10.0;   // a blast jolts the lens within this many radii

// --- scene queries ---------------------------------------------------------
inline constexpr double kActionGu = 150.0;        // establishing/crossfire: ships closer than this
inline constexpr double kNearbyGu = 900.0;        // ships considered "nearby"
inline constexpr double kBystanderGu = 400.0;     // bystander candidates within this
inline constexpr double kHullClearance = 1.02;    // eye pushed out to this x radius of nearby hulls

// --- subject watchdog and torpedo ------------------------------------------
inline constexpr double kWatchdogS = 0.6;         // subject out of frame this long forces a cut
inline constexpr double kWatchdogMinFill = 0.035; // ...or under this fraction of frame height
inline constexpr double kTorpHoldS = 1.8;         // torpedo shot holds the impact this long

// --- star scale and depth of field -----------------------------------------
inline constexpr double kStarScaleRefDeg = 30.0;  // FOV at which star size is unscaled
inline constexpr double kDofFocusTauS = 0.35;     // focus pull smoothing
inline constexpr double kDofRampS = 0.25;         // DOF fade in/out
inline constexpr double kDofNearStrength = 1.0;   // near-field blur strength
inline constexpr double kDofMaxRadiusFrac = 0.006;// max blur radius, fraction of frame height
inline constexpr double kDofNearSharpFrac = 0.5;  // near blur starts at this fraction of focus dist
inline constexpr double kDofNearFullFrac = 0.2;   // near blur is full at this fraction

// --- per-shot fit margins, FOV limits (deg), validity (spec §4.1) ----------
inline constexpr double kFlybyFitMargin = 1.3;
inline constexpr double kFlybyFovLoDeg = 4.0;
inline constexpr double kFlybyFovHiDeg = 75.0;

inline constexpr double kOtsFitMargin = 2.6;
inline constexpr double kOtsFovLoDeg = 6.0;
inline constexpr double kOtsFovHiDeg = 55.0;
inline constexpr double kOtsMinDistRadii = 4.0;     // valid when 4r < target dist
inline constexpr double kOtsMaxDistRadii = 25.0;    // ... < 25(r + r_t)
inline constexpr double kOtsBackLo = 1.5, kOtsBackHi = 2.1;    // eye behind the player, x r
inline constexpr double kOtsLatLo = 0.9, kOtsLatHi = 1.3;       // eye off to the side, x r
inline constexpr double kOtsHighLo = 0.3, kOtsHighHi = 0.6;     // eye above the player, x r
inline constexpr double kOtsDutchLoDeg = 3.0, kOtsDutchHiDeg = 9.0;
inline constexpr double kOtsLookBlend = 0.8;        // look point: player -> target at this fraction
inline constexpr double kOtsEyeTauS = 0.25;         // eye smoothing

inline constexpr double kReverseFitMargin = 2.0;
inline constexpr double kReverseFovLoDeg = 3.0;
inline constexpr double kReverseFovHiDeg = 45.0;
inline constexpr double kReverseMinDistRadii = 5.0;  // valid when target dist > 5r
inline constexpr double kReverseBehindTargetR = 1.6; // eye this many target radii behind the target
inline constexpr double kReverseLatLo = 0.9, kReverseLatHi = 1.4;    // x target radius
inline constexpr double kReverseHighLo = 0.2, kReverseHighHi = 0.7;  // x target radius
inline constexpr double kReverseDutchLoDeg = 2.0, kReverseDutchHiDeg = 7.0;
inline constexpr double kReverseEyeTauS = 0.2;
inline constexpr double kReverseFovTauS = 0.6;

inline constexpr double kGunnerFitMargin = 1.6;
inline constexpr double kGunnerFovLoDeg = 1.5;
inline constexpr double kGunnerFovHiDeg = 30.0;
inline constexpr double kGunnerMinDistRadii = 6.0;   // valid when target dist > 6 r_t
inline constexpr double kGunnerLenLoS = 3.5, kGunnerLenHiS = 5.5;    // shot length
inline constexpr double kGunnerLatLo = 0.3, kGunnerLatHi = 0.7;      // eye off centre, x r
inline constexpr double kGunnerDutchHiDeg = 5.0;
inline constexpr double kGunnerEyeUp = 0.75, kGunnerEyeFwd = 0.2;    // eye on the player's hull, x r
inline constexpr double kGunnerWideMaxDeg = 65.0;    // crash zoom opens at most this wide...
inline constexpr double kGunnerWideMult = 4.0;       // ...or this many times the tight lens
inline constexpr double kGunnerZoomDelayS = 0.15;    // crash zoom starts after this
inline constexpr double kGunnerZoomS = 0.45;         // ...and takes this long

inline constexpr double kKillDist0Vr = 7.0;         // dolly zoom start distance, x v*r
inline constexpr double kKillDist1Vr = 2.4;         // dolly zoom end distance, x v*r
inline constexpr double kKillFov0Deg = 18.0;

inline constexpr double kDroneFitMargin = 1.25;
inline constexpr double kDroneFovLoDeg = 8.0;
inline constexpr double kDroneFovHiDeg = 75.0;
inline constexpr double kDroneBothMaxRadii = 30.0;  // fit both if dist < 30(r + r_t)

inline constexpr double kCrossfireFitMargin = 1.12;
inline constexpr double kCrossfireFovLoDeg = 15.0;
inline constexpr double kCrossfireFovHiDeg = 95.0;
inline constexpr double kCrossfireHeightLo = 0.14;
inline constexpr double kCrossfireHeightHi = 0.22;
inline constexpr double kCrossfireMaxDistRadii = 25.0;  // valid dist < 25(r + r_t)
inline constexpr double kCrossfireMinDistRadii = 4.0;   // valid when 4r < dist
inline constexpr double kCrossfireLenLoS = 5.0, kCrossfireLenHiS = 7.5;
inline constexpr double kCrossfireULo = 0.35, kCrossfireUHi = 0.6;    // eye position along the line
inline constexpr double kCrossfireTiltRad = 0.6;     // eye angle around the line, +-
inline constexpr double kCrossfireDriftPerS = 0.03; // slide along the line, +- per second
inline constexpr double kCrossfireUMin = 0.2, kCrossfireUMax = 0.8;
inline constexpr double kCrossfireDutchDeg = 10.0;   // +-
inline constexpr double kCrossfireOmega = 1.4, kCrossfireZeta = 0.8;  // camera spring

inline constexpr double kBystanderFitMargin = 1.4;
inline constexpr double kBystanderFovLoDeg = 3.0;
inline constexpr double kBystanderFovHiDeg = 55.0;
inline constexpr int kBystanderCandidates = 3;      // pick among the nearest this many
inline constexpr double kBystanderBehindR = 1.3;    // eye behind the bystander, x its radius
inline constexpr double kBystanderLatLo = 1.0, kBystanderLatHi = 1.5;
inline constexpr double kBystanderHighLo = 0.2, kBystanderHighHi = 0.7;
inline constexpr double kBystanderDutchDeg = 6.0;   // +-
inline constexpr double kBystanderTargetLook = 0.2; // look leans this far toward our target
inline constexpr double kBystanderOmega = 2.0, kBystanderZeta = 0.9;  // camera spring
inline constexpr double kBystanderFovTauS = 0.6;

inline constexpr double kUnderpassFovFloorDeg = 38.0;  // underpass never goes tighter than this
inline constexpr double kChaseFovBaseDeg = 48.0;       // chase lens at rest
inline constexpr double kChaseFovSpeedDeg = 14.0;      // ...widened by this at full speed
inline constexpr double kChaseFullSpeedGups = 6.0;     // speed (GU/s) that counts as full
inline constexpr double kGlideFovLoDeg = 50.0;         // glide lens is drawn from this...
inline constexpr double kGlideFovHiDeg = 62.0;         // ...to this
inline constexpr double kOrbitFovDeg = 40.0;           // orbit lens

inline constexpr double kNearMissFitMargin = 1.15;
inline constexpr double kNearMissFovLoDeg = 6.0;
inline constexpr double kNearMissFovHiDeg = 85.0;

inline constexpr double kEstablishingFitMargin = 1.12;
inline constexpr double kEstablishingFovLoDeg = 12.0;
inline constexpr double kEstablishingFovHiDeg = 85.0;
inline constexpr int kEstablishingMinShips = 3;     // n >= 3, spread < kActionGu

}  // namespace dauntless::camera
