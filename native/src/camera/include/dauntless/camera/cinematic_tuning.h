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

inline constexpr double kCombatGu = 1500.0;       // a live target closer than this means combat (spike ctx.combat)
inline constexpr double kParkedSpeedRadii = 0.3;  // parked: speed under this x radius and no combat
inline constexpr double kTorpCutMinShotAgeS = 2.5;// torpedo cut only once the current shot has run this long
inline constexpr double kFireCutMinShotAgeS = 1.5;// phaser cut only once the current shot has run this long
inline constexpr double kWatchdogMinShotAgeS = 0.4;// the watchdog leaves a shot this young alone
inline constexpr double kMaxStepS = 0.1;          // the director's step is clamped to this (hitch guard)
inline constexpr int kMaxShotAttempts = 4;        // shots tried in one frame before falling back to orbit

// --- shot weights: cruise (spec 4.2) ---------------------------------------
inline constexpr double kCruiseWFlyby = 2.5;      // cruise: flyby
inline constexpr double kCruiseWNearMiss = 2.0;   // cruise: near_miss
inline constexpr double kCruiseWDrone = 2.0;      // cruise: drone
inline constexpr double kCruiseWUnderpass = 1.2;  // cruise: underpass
inline constexpr double kCruiseWGlide = 2.0;      // cruise: glide
inline constexpr double kCruiseWBystander = 1.5;  // cruise: bystander
inline constexpr double kCruiseWOrbit = 0.8;      // cruise: orbit
inline constexpr double kCruiseWChase = 1.0;      // cruise: chase

// --- shot weights: combat, a live target (spec 4.2) ------------------------
inline constexpr double kCombatWDrone = 3.0;      // combat: drone
inline constexpr double kCombatWCrossfire = 3.0;  // combat: crossfire
inline constexpr double kCombatWBystander = 2.5;  // combat: bystander
inline constexpr double kCombatWNearMiss = 2.0;   // combat: near_miss
inline constexpr double kCombatWEstablishing = 1.2;// combat: establishing
inline constexpr double kCombatWOts = 2.0;        // combat: ots
inline constexpr double kCombatWReverse = 2.0;    // combat: reverse
inline constexpr double kCombatWGunner = 1.0;     // combat: gunner
inline constexpr double kCombatWChase = 1.0;      // combat: chase
inline constexpr double kCombatWFlyby = 1.0;      // combat: flyby
inline constexpr double kCombatWUnderpass = 0.5;  // combat: underpass

// --- shot weights: parked, no combat (spec 4.2 kinds; weights the spike's) -
inline constexpr double kParkedWOrbit = 2.0;      // parked: orbit
inline constexpr double kParkedWGlide = 3.0;      // parked: glide
inline constexpr double kParkedWFlyby = 1.5;      // parked: flyby
inline constexpr double kParkedWUnderpass = 1.0;  // parked: underpass

// --- letterbox -------------------------------------------------------------
inline constexpr double kLetterboxAspect = 2.39;      // cinema frame
inline constexpr double kLetterboxMin = 0.08;         // thin bars even on displays wider than 2.39:1
// Cover the shots were signed off at (Mark's 3840x1200, 2026-12-04): every display shows that
// framing in its visible band.
inline constexpr double kLookCoverRef = kLetterboxMin;
inline constexpr double kLetterboxTransitionS = 0.8;  // bars slide in/out

// --- explosion jolt --------------------------------------------------------
inline constexpr double kBoomMaxDeg = 1.6;        // jolt at full strength
inline constexpr double kBoomTauS = 0.45;         // jolt decay
inline constexpr double kBoomReachRadii = 10.0;   // a blast jolts the lens within this many radii

inline constexpr double kBlastDyingScale = 0.6;   // a ship starting to die jolts at this strength
inline constexpr double kBlastDeadScale = 1.0;    // ...its final blast at this
inline constexpr double kTorpBlastRadiusGu = 2.0; // a torpedo impact counts as a blast this big (spike)
inline constexpr double kTorpBlastScale = 0.5;    // ...at this strength
inline constexpr double kJoltPhaseMaxS = 100.0;   // the jolt waveform starts at a random phase in [0, this)
inline constexpr double kJoltYawFreq[3] = {17.0, 9.3, 3.1};   // jolt yaw: sine frequencies (rad/s)
inline constexpr double kJoltYawPhase[3] = {0.0, 1.3, 0.4};   // jolt yaw: sine phases
inline constexpr double kJoltYawGain[3] = {0.5, 0.35, 0.15};  // jolt yaw: sine weights
inline constexpr double kJoltPitchFreq[3] = {15.1, 8.1, 2.7}; // jolt pitch: sine frequencies (rad/s)
inline constexpr double kJoltPitchPhase[3] = {2.1, 0.2, 2.9}; // jolt pitch: sine phases
inline constexpr double kJoltPitchGain[3] = {0.5, 0.35, 0.15};// jolt pitch: sine weights
inline constexpr double kFovMinDeg = 1.5;         // finished lens never tighter than this
inline constexpr double kFovMaxDeg = 100.0;       // ...nor wider than this

// --- scene queries ---------------------------------------------------------
inline constexpr double kActionGu = 150.0;        // establishing/crossfire: ships closer than this
inline constexpr double kNearbyGu = 900.0;        // ships considered "nearby"
inline constexpr double kBystanderGu = 400.0;     // bystander candidates within this
inline constexpr double kHullClearance = 1.02;    // eye pushed out to this x radius of nearby hulls
inline constexpr double kMinShipRadiusGu = 0.3;   // radius floor for clearance and the watchdog (spike)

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
inline constexpr double kDofMinFocusGu = 0.5;     // a subject nearer than this is no subject (dof.py MIN_FOCUS_GU)
inline constexpr double kDofBlendEpsilon = 1e-3;  // a releasing blend below this snaps to 0 (dof.py)

// --- per-shot fit margins, FOV limits (deg), validity (spec §4.1) ----------
inline constexpr double kFlybyFitMargin = 1.3; // flyby: framing margin around the subject
inline constexpr double kFlybyFovLoDeg = 4.0; // flyby: tightest lens
inline constexpr double kFlybyFovHiDeg = 75.0; // flyby: widest lens

inline constexpr double kOtsFitMargin = 2.6; // ots: framing margin around the subject
inline constexpr double kOtsFovLoDeg = 6.0; // ots: tightest lens
inline constexpr double kOtsFovHiDeg = 55.0; // ots: widest lens
inline constexpr double kOtsMinDistRadii = 4.0;     // valid when 4r < target dist
inline constexpr double kOtsMaxDistRadii = 25.0;    // ... < 25(r + r_t)
inline constexpr double kOtsBackLo = 1.5; // eye behind the player, x r, lowest
inline constexpr double kOtsBackHi = 2.1; // eye behind the player, x r, highest
inline constexpr double kOtsLatLo = 0.9; // eye off to the side, x r, lowest
inline constexpr double kOtsLatHi = 1.3; // eye off to the side, x r, highest
inline constexpr double kOtsHighLo = 0.3; // eye above the player, x r, lowest
inline constexpr double kOtsHighHi = 0.6; // eye above the player, x r, highest
inline constexpr double kOtsDutchLoDeg = 3.0; // dutch roll, lowest
inline constexpr double kOtsDutchHiDeg = 9.0; // dutch roll, highest
inline constexpr double kOtsLookBlend = 0.8;        // look point: player -> target at this fraction
inline constexpr double kOtsEyeTauS = 0.25;         // eye smoothing

inline constexpr double kReverseFitMargin = 2.0; // reverse: framing margin around the subject
inline constexpr double kReverseFovLoDeg = 3.0; // reverse: tightest lens
inline constexpr double kReverseFovHiDeg = 45.0; // reverse: widest lens
inline constexpr double kReverseMinDistRadii = 5.0;  // valid when target dist > 5r
inline constexpr double kReverseBehindTargetR = 1.6; // eye this many target radii behind the target
inline constexpr double kReverseLatLo = 0.9; // eye side offset, x target radius, lowest
inline constexpr double kReverseLatHi = 1.4; // eye side offset, x target radius, highest
inline constexpr double kReverseHighLo = 0.2; // eye height above the target, x target radius, lowest
inline constexpr double kReverseHighHi = 0.7; // eye height above the target, x target radius, highest
inline constexpr double kReverseDutchLoDeg = 2.0; // dutch roll, lowest
inline constexpr double kReverseDutchHiDeg = 7.0; // dutch roll, highest
inline constexpr double kReverseEyeTauS = 0.2; // eye smoothing
inline constexpr double kReverseFovTauS = 0.6; // lens smoothing

inline constexpr double kGunnerFitMargin = 1.6; // gunner: framing margin around the subject
inline constexpr double kGunnerFovLoDeg = 1.5; // gunner: tightest lens
inline constexpr double kGunnerFovHiDeg = 30.0; // gunner: widest lens
inline constexpr double kGunnerMinDistRadii = 6.0;   // valid when target dist > 6 r_t
inline constexpr double kGunnerLenLoS = 3.5; // shot length, shortest
inline constexpr double kGunnerLenHiS = 5.5; // shot length, longest
inline constexpr double kGunnerLatLo = 0.3; // eye off centre, x r, lowest
inline constexpr double kGunnerLatHi = 0.7; // eye off centre, x r, highest
inline constexpr double kGunnerDutchHiDeg = 5.0; // gunner: largest dutch roll
inline constexpr double kGunnerEyeUp = 0.75; // eye above the player's centre (up axis), x r
inline constexpr double kGunnerEyeFwd = 0.2; // eye ahead of the player's centre (forward axis), x r
inline constexpr double kGunnerWideMaxDeg = 65.0;    // crash zoom opens at most this wide...
inline constexpr double kGunnerWideMult = 4.0;       // ...or this many times the tight lens
inline constexpr double kGunnerZoomDelayS = 0.15;    // crash zoom starts after this
inline constexpr double kGunnerZoomS = 0.45;         // ...and takes this long

inline constexpr double kKillDist0Vr = 7.0;         // dolly zoom start distance, x v*r
inline constexpr double kKillDist1Vr = 2.4;         // dolly zoom end distance, x v*r
inline constexpr double kKillFov0Deg = 18.0; // kill: dolly zoom start lens
inline constexpr double kKillLengthS = 5.0;         // kill shot length
inline constexpr double kKillDollyS = 4.2;          // the dolly zoom takes this long
inline constexpr double kKillMinRadius = 0.5;       // victim radius floor, GU
inline constexpr double kKillSwing = 0.9;           // eye swung off the player->victim line, x side
inline constexpr double kKillLift = 0.35;           // eye lifted above the line
inline constexpr double kKillRollDeg = 6.0;         // roll reached at the end of the dolly, x side
inline constexpr double kKillSlowmoInS = 0.25;      // time scale falls to the slow-motion floor this fast
inline constexpr double kKillSlowmoHoldUntilS = 2.6;// ...stays there until this time
inline constexpr double kKillSlowmoOutS = 1.2;      // ...and climbs back to 1 over this long

inline constexpr double kTorpLengthS = 30.0;        // OUR safety cap on the ride (the spike has none); never cuts the impact hold
inline constexpr double kTorpOffLo = 0.6;           // eye off the flight line, GU, x side, lowest
inline constexpr double kTorpOffHi = 1.2;           // eye off the flight line, GU, x side, highest
inline constexpr double kTorpRideBaseGu = 3.0;      // eye this far behind the torpedo at first
inline constexpr double kTorpRideGrowGups = 1.5;    // ...easing back at this rate
inline constexpr double kTorpRideGrowMaxS = 3.0;    // ...for at most this long
inline constexpr double kTorpEyeUpGu = 0.6;         // eye above the flight line
inline constexpr double kTorpLookTarget = 0.25;     // look leans this far from the torpedo toward the target
inline constexpr double kTorpLookAheadGu = 15.0;    // look this far ahead when there is no target
inline constexpr double kTorpFovDeg = 52.0;         // lens while riding
inline constexpr double kTorpHoldFovDeg = 42.0;     // lens while holding the impact

inline constexpr double kDroneFitMargin = 1.25; // drone: framing margin around the subject
inline constexpr double kDroneFovLoDeg = 8.0; // drone: tightest lens
inline constexpr double kDroneFovHiDeg = 75.0; // drone: widest lens
inline constexpr double kDroneBothMaxRadii = 30.0;  // fit both if dist < 30(r + r_t)

inline constexpr double kCrossfireFitMargin = 1.12; // crossfire: framing margin around the subject
inline constexpr double kCrossfireFovLoDeg = 15.0; // crossfire: tightest lens
inline constexpr double kCrossfireFovHiDeg = 95.0; // crossfire: widest lens
inline constexpr double kCrossfireHeightLo = 0.14; // crossfire: subject height, fraction of frame, lowest
inline constexpr double kCrossfireHeightHi = 0.22; // crossfire: subject height, fraction of frame, highest
inline constexpr double kCrossfireMaxDistRadii = 25.0;  // valid dist < 25(r + r_t)
inline constexpr double kCrossfireMinDistRadii = 4.0;   // valid when 4r < dist
inline constexpr double kCrossfireLenLoS = 5.0; // shot length, shortest
inline constexpr double kCrossfireLenHiS = 7.5; // shot length, longest
inline constexpr double kCrossfireULo = 0.35; // eye position along the line, lowest
inline constexpr double kCrossfireUHi = 0.6; // eye position along the line, highest
inline constexpr double kCrossfireTiltRad = 0.6;     // eye angle around the line, +-
inline constexpr double kCrossfireDriftPerS = 0.03; // slide along the line, +- per second
inline constexpr double kCrossfireUMin = 0.2; // eye position along the line, lower clamp
inline constexpr double kCrossfireUMax = 0.8; // eye position along the line, upper clamp
inline constexpr double kCrossfireDutchDeg = 10.0;   // +-
inline constexpr double kCrossfireOmega = 1.4; // camera spring, natural frequency
inline constexpr double kCrossfireZeta = 0.8; // camera spring, damping ratio

inline constexpr double kBystanderFitMargin = 1.4; // bystander: framing margin around the subject
inline constexpr double kBystanderFovLoDeg = 3.0; // bystander: tightest lens
inline constexpr double kBystanderFovHiDeg = 55.0; // bystander: widest lens
inline constexpr int kBystanderCandidates = 3;      // pick among the nearest this many
inline constexpr double kBystanderBehindR = 1.3;    // eye behind the bystander, x its radius
inline constexpr double kBystanderLatLo = 1.0; // eye off to the side, x its radius, lowest
inline constexpr double kBystanderLatHi = 1.5; // eye off to the side, x its radius, highest
inline constexpr double kBystanderHighLo = 0.2; // eye above the bystander, x its radius, lowest
inline constexpr double kBystanderHighHi = 0.7; // eye above the bystander, x its radius, highest
inline constexpr double kBystanderDutchDeg = 6.0;   // +-
inline constexpr double kBystanderTargetLook = 0.2; // look leans this far toward our target
inline constexpr double kBystanderOmega = 2.0; // camera spring, natural frequency
inline constexpr double kBystanderZeta = 0.9; // camera spring, damping ratio
inline constexpr double kBystanderFovTauS = 0.6; // lens smoothing

inline constexpr double kUnderpassFovFloorDeg = 38.0;  // underpass never goes tighter than this
inline constexpr double kChaseFovBaseDeg = 48.0;       // chase lens at rest
inline constexpr double kChaseFovSpeedDeg = 14.0;      // ...widened by this at full speed
inline constexpr double kChaseFullSpeedGups = 6.0;     // speed (GU/s) that counts as full
inline constexpr double kGlideFovLoDeg = 50.0;         // glide lens is drawn from this...
inline constexpr double kGlideFovHiDeg = 62.0;         // ...to this
inline constexpr double kOrbitFovDeg = 40.0;           // orbit lens

inline constexpr double kNearMissFitMargin = 1.15; // nearmiss: framing margin around the subject
inline constexpr double kNearMissFovLoDeg = 6.0; // nearmiss: tightest lens
inline constexpr double kNearMissFovHiDeg = 85.0; // nearmiss: widest lens

inline constexpr double kEstablishingFitMargin = 1.12; // establishing: framing margin around the subject
inline constexpr double kEstablishingFovLoDeg = 12.0; // establishing: tightest lens
inline constexpr double kEstablishingFovHiDeg = 85.0; // establishing: widest lens
inline constexpr int kEstablishingMinShips = 3;     // n >= 3, spread < kActionGu

}  // namespace dauntless::camera
