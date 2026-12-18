// The native warp-state step -- see warp_in_step.h. A port of
// WarpEngineSubsystem.step_dewarp_drive / _hold_ship / _end_dewarp_drive /
// tick_transition (the deleted frozen copy's runs are recorded test vectors,
// tests/fixtures/environment_step_vectors.json.gz), each step
// naming the Python line it stands for. Every float is computed as CPython
// computes it: double, left-associative, no fused multiply-add (this source
// is in DAUNTLESS_COMBAT_SOURCES: -ffp-contract=off, plus the pragma).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/warp_in_step.h"

#include <array>
#include <limits>
#include <stdexcept>
#include <vector>

#include "dauntless/combat/weapon_geometry.h"

namespace dauntless::combat::warp_in {

namespace {

struct Refuse {
    WarpRefusal reason;
    int64_t not_stock;
};

[[noreturn]] void refuse(WarpRefusal r, int64_t not_stock = -1) {
    throw Refuse{r, not_stock};
}

// What one warp engine's step will write, decided before anything is.
struct Plan {
    // The slide (step_dewarp_drive).
    bool drive_write = false;      // a new elapsed: _dewarp_drive[15]
    double elapsed = 0.0;
    bool hold = false;             // _hold_ship(ship, pos)
    int64_t ship = -1;             // the parent (the hold, the arriving)
    uint32_t xi = 0, xg = 0;
    double pos[3] = {0.0, 0.0, 0.0};
    std::array<double, 9> rot{};
    bool end = false;              // _end_dewarp_drive()
    // The transition (tick_transition).
    bool trans_write = false;
    bool land = false;             // _warp_state 0, remaining None
    double remaining = 0.0;
};

const SubsystemRow& warp_engine(const Mirror& m, int64_t sub) {
    const SubsystemRow* s = sub < 0 ? nullptr : m.subsystem(sub);
    if (!s) refuse(WarpRefusal::NoRow);
    if (s->warp_in_kind != kStockWarpEngine)
        refuse(WarpRefusal::NotStock, sub);
    return *s;
}

// GetParentShip(): `_parent_ship` when set, else the climb
// (ShipSubsystem._climb_to_ship, which reads each ancestor's field). A ref
// the mirror cannot name, or whose row is gone, is DroppedRef.
int64_t parent_ship(const Mirror& m, int64_t sub) {
    try {
        return climb_to_ship_of(m, sub);
    } catch (const std::invalid_argument&) {
        refuse(WarpRefusal::DroppedRef);
    }
}

// DamageableObject.IsDying (objects.py): `_dying` or a life time below
// DYING_THRESHOLD.
bool dying(const ObjectRow& o) {
    return o._dying != 0 || o._life_time < kDyingThreshold;
}

// The slide ends with a parent: its push_arriving re-reads the parent's own
// warp engine, so a slot the mirror cannot read (-2, a freed row) is
// DroppedRef, decided before anything is written.
void end_with_parent(const Mirror& m, const ObjectRow& o, Plan& p) {
    const int64_t own = o._warp_engine_subsystem;
    if (own == kRefUnrepresentable || (own >= 0 && !m.subsystem(own)))
        refuse(WarpRefusal::DroppedRef);
    p.end = true;
}

// step_dewarp_drive (subsystems.py), planned.
void plan_drive(const Mirror& m, const TransformStore& store, int64_t sub,
                const SubsystemRow& s, double dt, Plan& p) {
    // `drive = self._dewarp_drive; if drive is None: return`
    const std::vector<double>& d = s.warp()._dewarp_drive;
    if (d.empty()) return;
    if (d.size() != kDriveLen) refuse(WarpRefusal::Unrepresentable);
    // `ship = self.GetParentShip()`
    const int64_t ship = parent_ship(m, sub);
    if (ship == -1) {                       // `ship is None`
        p.end = true;
        return;
    }
    const ObjectRow& o = *m.object(ship);   // climb_to_ship_of checked it
    // The parent's class flag isinstance(ship, ShipClass): the row's
    // is_ship_class (the deleted warp_hold_stock held the same fact: T20
    // slice 20-G5b). A parent of another class is not stock.
    if (o.is_ship_class != 1) refuse(WarpRefusal::NotStock, ship);
    p.ship = ship;
    // `if (ship is None or ship.IsDead() or ship.IsDying()
    //         or ship.GetContainingSet() is None)`, in that order: a dead or
    // dying ship's set is not read.
    if (o._dead != 0 || dying(o)) {
        end_with_parent(m, o, p);
        return;
    }
    // GetContainingSet() is None: -1. A set the mirror cannot name (-2) or
    // a freed row is DroppedRef (our design: Python would read a set).
    const int64_t cs = o._containing_set;
    if (cs == kRefUnrepresentable || (cs >= 0 && !m.set(cs)))
        refuse(WarpRefusal::DroppedRef);
    if (cs == -1) {
        end_with_parent(m, o, p);
        return;
    }
    if (o.xform_index < 0 || o.xform_gen < 0 ||
        o.xform_index > std::numeric_limits<uint32_t>::max() ||
        o.xform_gen > std::numeric_limits<uint32_t>::max() ||
        !store.valid(static_cast<uint32_t>(o.xform_index),
                     static_cast<uint32_t>(o.xform_gen)))
        refuse(WarpRefusal::BadTransform);
    p.xi = static_cast<uint32_t>(o.xform_index);
    p.xg = static_cast<uint32_t>(o.xform_gen);
    for (size_t i = 0; i < 9; ++i) p.rot[i] = d[kRot + i];
    p.hold = true;
    // `drive.elapsed += float(dt)`
    const double elapsed = d[kElapsed] + dt;
    // `t = drive.elapsed / self.DEWARP_DRIVE_SECONDS`
    const double t = elapsed / kDriveSeconds;
    // `if drive.elapsed >= self.DEWARP_DRIVE_SECONDS - self._LAND_EPSILON:
    //      self._hold_ship(ship, drive.end); self._end_dewarp_drive()`
    if (elapsed >= kDriveSeconds - kLandEpsilon) {
        p.pos[0] = d[kEnd];
        p.pos[1] = d[kEnd + 1];
        p.pos[2] = d[kEnd + 2];
        end_with_parent(m, o, p);
        return;
    }
    // `k = t * t * (3.0 - 2.0 * t)`; `a.x + (b.x - a.x) * k` per axis.
    const double k = t * t * (3.0 - 2.0 * t);
    for (size_t i = 0; i < 3; ++i) {
        const double a = d[kStart + i], b = d[kEnd + i];
        p.pos[i] = a + (b - a) * k;
    }
    p.drive_write = true;
    p.elapsed = elapsed;
}

// tick_transition (subsystems.py), planned. An absent remaining (only a
// `del` makes one; Python would raise reading it) is read as None (our
// design: nothing to do).
void plan_transition(const SubsystemRow& s, double dt, Plan& p) {
    // `remaining = self._transition_remaining; if remaining is None: return`
    const std::vector<double>& r = s.warp()._transition_remaining;
    if (r.empty()) return;
    if (r.size() != 1) refuse(WarpRefusal::Unrepresentable);
    // `remaining -= float(dt)`
    const double remaining = r[0] - dt;
    p.trans_write = true;
    // `if remaining <= self._LAND_EPSILON:`
    p.land = remaining <= kLandEpsilon;
    p.remaining = remaining;
}

// _arriving_flag(ship) after the clear: the parent's own warp engine (a
// WarpEngineSubsystem, of any class) has a slide.
int64_t arriving_flag(const Mirror& m, const ObjectRow& o) {
    const int64_t own = o._warp_engine_subsystem;
    if (own < 0) return 0;
    const SubsystemRow* w = m.subsystem(own);
    return (w && w->warp_in_kind != kNotWarpEngine && !w->warp()._dewarp_drive.empty())
               ? 1
               : 0;
}

// The slide's writes (step_dewarp_drive's).
void commit_drive(Mirror& m, TransformStore& store, int64_t sub,
                  const Plan& p) {
    if (p.hold) {
        // _hold_ship: SetTranslate, SetMatrixRotation, SetVelocity(zero),
        // SetAngularVelocity(zero) (the spin and its frame, WORLD),
        // `_current_speed = 0.0`, `_current_angular_velocity = (0, 0, 0)`.
        store.set_position(p.xi, p.xg, p.pos[0], p.pos[1], p.pos[2]);
        store.set_rotation(p.xi, p.xg, p.rot);
        m.set_fv(p.ship, Field::_velocity, {0.0, 0.0, 0.0});
        m.set_fv(p.ship, Field::_angular_velocity, {0.0, 0.0, 0.0});
        // set_i, never a raw write: it makes the frame present (Task 4).
        m.set_i(p.ship, Field::_angular_space, kWorldSpace);
        m.set_f(p.ship, Field::_current_speed, 0.0);
        m.set_fv(p.ship, Field::_current_angular_velocity, {0.0, 0.0, 0.0});
    }
    if (p.drive_write)
        m.set_float_at(sub, Field::_dewarp_drive, kElapsed, p.elapsed);
    if (p.end) {
        // _end_dewarp_drive: `self._dewarp_drive = None; self._placement =
        // None; native_combat.push_arriving(self.GetParentShip())`.
        m.set_floats(sub, Field::_dewarp_drive, {});
        m.set_ref(sub, Field::_placement, -1);
        if (p.ship != -1)
            m.set_i(p.ship, Field::arriving,
                    arriving_flag(m, *m.object(p.ship)));
    }
}

// The transition's writes (tick_transition's).
void commit_transition(Mirror& m, int64_t sub, const Plan& p) {
    if (p.trans_write) {
        if (p.land) {
            m.set_i(sub, Field::_warp_state, kNotWarping);
            m.set_floats(sub, Field::_transition_remaining, {});
        } else {
            m.set_floats(sub, Field::_transition_remaining, {p.remaining});
        }
    }
}

template <class F>
WarpStepResult run(F&& plan_and_commit) {
    try {
        plan_and_commit();
    } catch (const Refuse& r) {
        return WarpStepResult{r.reason, r.not_stock};
    }
    return WarpStepResult{};
}

}  // namespace

const char* warp_refusal_name(WarpRefusal r) {
    switch (r) {
        case WarpRefusal::None: return "none";
        case WarpRefusal::NoRow: return "no_row";
        case WarpRefusal::DroppedRef: return "dropped_ref";
        case WarpRefusal::BadTransform: return "bad_transform";
        case WarpRefusal::NotStock: return "not_stock";
        case WarpRefusal::Unrepresentable: return "unrepresentable";
        case WarpRefusal::kCount: break;
    }
    return "?";
}

WarpStepResult warp_in_step(Mirror& m, TransformStore& store, int64_t ship,
                            double dt) {
    return run([&] {
        const ObjectRow* o = ship < 0 ? nullptr : m.object(ship);
        if (!o) refuse(WarpRefusal::NoRow);
        // `sub = ship.GetWarpEngineSubsystem()`, stock (R5).
        const int64_t sub = o->_warp_engine_subsystem;
        if (sub == -1) return;                     // `sub is None`
        if (sub == kRefUnrepresentable) refuse(WarpRefusal::DroppedRef);
        const SubsystemRow* s = m.subsystem(sub);
        if (!s) refuse(WarpRefusal::DroppedRef);
        // `isinstance(sub, WarpEngineSubsystem)`
        if (s->warp_in_kind == kNotWarpEngine) return;
        Plan p;
        plan_drive(m, store, sub, *s, dt, p);
        plan_transition(*s, dt, p);
        commit_drive(m, store, sub, p);
        commit_transition(m, sub, p);
    });
}

std::vector<WarpStepRefused> warp_in_step_all(
    Mirror& m, TransformStore& store, const std::vector<int64_t>& handles,
    double dt) {
    std::vector<WarpStepRefused> refused;
    for (const int64_t h : handles) {
        const WarpStepResult r = warp_in_step(m, store, h, dt);
        if (r.refusal != WarpRefusal::None)
            refused.push_back(WarpStepRefused{h, r.refusal, r.not_stock});
    }
    return refused;
}

WarpStepResult dewarp_drive_step(Mirror& m, TransformStore& store,
                                 int64_t sub, double dt) {
    return run([&] {
        const SubsystemRow& s = warp_engine(m, sub);
        Plan p;
        plan_drive(m, store, sub, s, dt, p);
        commit_drive(m, store, sub, p);
    });
}

WarpStepResult transition_step(Mirror& m, int64_t sub, double dt) {
    return run([&] {
        const SubsystemRow& s = warp_engine(m, sub);
        Plan p;
        plan_transition(s, dt, p);
        commit_transition(m, sub, p);
    });
}

}  // namespace dauntless::combat::warp_in
