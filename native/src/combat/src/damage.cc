// The native hit and condition chain -- see damage.h. Each function ports the
// Python function named in its comment, statement by statement: keep them in
// step. DM = docs/reference/engine/native-combat/damage-map.md (§2 the walk,
// §7 the hazards H1-H15).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/damage.h"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <initializer_list>
#include <vector>

#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/weapon_geometry.h"
#include "geometry_internal.h"

namespace dauntless::combat {

namespace {

using detail::fall_back;
using detail::obj;
using detail::sub;
using detail::xform;

// The threshold states of the disabled/destroyed/operational event machine.
constexpr int64_t kOperational = 0, kDisabled = 1, kDestroyed = 2;
constexpr int kNumShields = 6;  // ShieldSubsystem.NUM_SHIELDS

DamageOperand handle_op(int64_t h) {
    DamageOperand o;
    o.type = DamageOperand::Type::Handle;
    o.handle = h;
    return o;
}
DamageOperand held_op(int64_t h) {
    DamageOperand o;
    o.type = DamageOperand::Type::Held;
    o.handle = h;
    return o;
}
DamageOperand num_op(double v) {
    DamageOperand o;
    o.type = DamageOperand::Type::Number;
    o.number = v;
    return o;
}
DamageOperand int_op(int64_t v) {
    DamageOperand o;
    o.type = DamageOperand::Type::Int;
    o.integer = v;
    return o;
}
DamageOperand bool_op(bool v) {
    DamageOperand o;
    o.type = DamageOperand::Type::Bool;
    o.boolean = v;
    return o;
}

// One call's writes: the mirror is written at once (later steps read it, as
// the Python reads its own writes), each old value kept so a fallback can
// restore it (damage.h, FALLBACK). The row OWNS every value the chain
// writes -- `_condition`, `_threshold_state`, a condition watcher's value
// (native App layer Stage 3d) and a face (Stage 3a; all our design) -- so
// the mirror write is the whole write: nothing is delivered to Python.
class Session {
public:
    Session(Mirror& m, DamageOut& out)
        : m_(m), out_(out), entries0_(out.entries.size()),
          undo0_(out.undo.size()) {}

    Mirror& m() { return m_; }

    void put_f(int64_t h, Field f, double v) {
        out_.undo.push_back({h, f, false, 0, m_.get_f(h, f), 0});
        m_.set_f(h, f, v);
    }
    void put_i(int64_t h, Field f, int64_t v) {
        out_.undo.push_back({h, f, false, 0, 0.0, m_.get_i(h, f)});
        m_.set_i(h, f, v);
    }
    // A face: the row OWNS `_current_shields` (native App layer Stage 3a;
    // our design), so the mirror write is the whole write -- undone on a
    // fallback like any other, never logged for Python.
    void put_face(int64_t shields, size_t index, double v) {
        const SubsystemRow& s = sub(m_, shields);
        out_.undo.push_back({shields, Field::_current_shields, true, index,
                             s.shields()._current_shields.at(index), 0});
        m_.set_float_at(shields, Field::_current_shields, index, v);
    }

    void emit(DamageKind kind, std::initializer_list<DamageOperand> ops) {
        DamageEntry e;
        e.kind = kind;
        for (const DamageOperand& o : ops) e.ops[e.count++] = o;
        out_.entries.push_back(e);
    }
    void emit(const DamageEntry& e) { out_.entries.push_back(e); }

    // The fallback: every mirror value back, `out` as it was at entry.
    void rollback() {
        undo_damage(m_, out_.undo, undo0_);
        out_.undo.resize(undo0_);
        out_.entries.resize(entries0_);
    }

private:
    Mirror& m_;
    DamageOut& out_;
    size_t entries0_, undo0_;
};

// Runs `body` in a Session; a throw rolls the session back first.
template <class Body>
void run(Mirror& m, DamageOut& out, Body&& body) {
    Session s(m, out);
    try {
        body(s);
    } catch (...) {
        s.rollback();
        throw;
    }
}

// ShipSubsystem.GetMaxCondition (subsystems.py): the property template's
// MaxCondition when set and > 0, else _max_condition. A MaxCondition the
// row could not hold (MaxCondition_ok 0; Stage 3e, our design) falls back
// as an unnamed _property does: the caller's Python body answers.
double max_condition(const Mirror& m, const SubsystemRow& s) {
    if (s._property != -1) {
        if (s._property == kRefUnrepresentable) fall_back("_property");
        const PropertyRecord* p = m.property(s._property);
        if (!p) fall_back("_property");
        if (p->MaxCondition_ok != 1) fall_back("_property MaxCondition");
        if (p->MaxCondition_set && p->MaxCondition > 0.0) return p->MaxCondition;
    }
    return s._max_condition;
}

// ShipSubsystem.GetConditionPercentage: max(0.0, min(1.0, cond / mx)).
double condition_percentage(const Mirror& m, const SubsystemRow& s) {
    const double mx = max_condition(m, s);
    if (mx <= 0) return 0.0;
    return py_max(0.0, py_min(1.0, s._condition / mx));
}

// ShipSubsystem.IsDisabled / IsDestroyed (reading _max_condition, not
// GetMaxCondition).
bool leaf_disabled(const SubsystemRow& s) {
    if (s._max_condition <= 0.0) return false;
    const double threshold = s._disabled_percentage * s._max_condition;
    return s._condition <= threshold;
}
bool leaf_destroyed(const SubsystemRow& s) {
    if (s._destroyed) return true;
    if (s._max_condition > 0.0 && s._condition <= 0.0) return true;
    return false;
}

constexpr int kMaxDepth = 32;  // a cyclic child chain recurses forever

// WeaponSystem.IsDisabled / IsDestroyed (weapon_subsystems.py): a system
// with no children uses the ShipSubsystem rule, else ALL children -- each
// by its own class's rule.
bool is_disabled(const Mirror& m, const SubsystemRow& s, int depth = 0) {
    if (depth > kMaxDepth) fall_back("child chain too deep");
    if (s.dmg_class != kDmgAggregate || s._children.empty())
        return leaf_disabled(s);
    for (const int64_t c : s._children) {
        if (!m.subsystem(c)) fall_back("child row");
        if (!is_disabled(m, sub(m, c), depth + 1)) return false;
    }
    return true;
}
bool is_destroyed(const Mirror& m, const SubsystemRow& s, int depth = 0) {
    if (depth > kMaxDepth) fall_back("child chain too deep");
    if (s.dmg_class != kDmgAggregate || s._children.empty())
        return leaf_destroyed(s);
    if (s._destroyed) return true;
    for (const int64_t c : s._children) {
        if (!m.subsystem(c)) fall_back("child row");
        if (!is_destroyed(m, sub(m, c), depth + 1)) return false;
    }
    return true;
}

// ShipSubsystem._threshold_state_now.
int64_t threshold_now(const Mirror& m, const SubsystemRow& s) {
    if (is_destroyed(m, s)) return kDestroyed;
    if (is_disabled(m, s)) return kDisabled;
    return kOperational;
}

// ShipSubsystem._owning_ship: `_parent_ship`, else up `_parent_subsystem`,
// at most 16 hops; -1 for None.
int64_t owning_ship(const Mirror& m, int64_t h) {
    int64_t node = h;
    for (int hops = 0; node != -1 && hops < 16; ++hops) {
        const SubsystemRow& s = sub(m, node);
        const int64_t ship = s._parent_ship;
        if (ship != -1) {
            if (ship == kRefUnrepresentable || !m.object(ship))
                fall_back("_parent_ship");
            return ship;
        }
        node = s._parent_subsystem;
        if (node == kRefUnrepresentable ||
            (node != -1 && !m.subsystem(node)))
            fall_back("_parent_subsystem");
    }
    return -1;
}

// The subsystem's condition watcher `which`'s value push (the deleted
// FloatRangeWatcher._update_queued; the deleted
// ShipSubsystem._condition_changed's order: combined, then condition).
void update_watcher(Session& S, int64_t h, int64_t which, double pct) {
    const SubsystemRow& s = sub(S.m(), h);
    const bool combined = which == kWatchCombined;
    const int64_t checks = combined ? s.comb_watch_checks : s.cond_watch_checks;
    if (checks == kWatchNone) return;  // never handed out: None
    const double old = combined ? s.comb_watch_value : s.cond_watch_value;
    // The row owns the watcher's value (Stage 3d): the watcher reads it
    // there (host watcher_native.h, an adopted watcher's value).
    S.put_f(h, combined ? Field::comb_watch_value : Field::cond_watch_value,
            pct);
    if (checks > 0)
        S.emit(DamageKind::COND_WATCH,
               {handle_op(h), int_op(which), num_op(old), num_op(pct)});
}

// The deleted ShipSubsystem._condition_changed (C runtime phase 2 Task 9:
// this is the only body).
void condition_changed(Session& S, int64_t h) {
    Mirror& m = S.m();
    {
        const SubsystemRow& s = sub(m, h);
        if (s.comb_watch_checks != kWatchNone ||
            s.cond_watch_checks != kWatchNone) {
            const double pct = condition_percentage(m, s);
            update_watcher(S, h, kWatchCombined, pct);
            update_watcher(S, h, kWatchCondition, pct);
        }
    }
    const SubsystemRow& s = sub(m, h);
    const int64_t new_state = threshold_now(m, s);
    const int64_t old_state = s._threshold_state;
    if (new_state == old_state) return;
    S.put_i(h, Field::_threshold_state, new_state);
    if (new_state == kDestroyed)
        S.emit(DamageKind::SUBSYS_EVENT,
               {handle_op(h), int_op(kSubsysDestroyed)});
    else if (new_state == kDisabled && old_state == kOperational)
        S.emit(DamageKind::SUBSYS_EVENT,
               {handle_op(h), int_op(kSubsysDisabled)});
    else if (new_state == kOperational)
        S.emit(DamageKind::SUBSYS_EVENT,
               {handle_op(h), int_op(kSubsysOperational)});
    // destroyed -> disabled (partial repair from zero) is silent.
}

// ShipSubsystem._set_condition(value, killer, ship), NOTE_WRITE (the deleted
// death_check.note_write; host death_native.h)
// included.
void set_condition_in(Session& S, int64_t h, double value, int64_t killer,
                      int64_t ship) {
    Mirror& m = S.m();
    if (ship == kRefUnrepresentable || (ship != -1 && !m.object(ship)))
        fall_back("the charged ship");
    const double before = sub(m, h)._condition;
    S.put_f(h, Field::_condition, py_max(0.0, value));
    condition_changed(S, h);
    const SubsystemRow& s = sub(m, h);
    if (!s._in_repair_queue && s._condition < max_condition(m, s))
        S.emit(DamageKind::REPAIR_ADD, {handle_op(h)});
    if (s._condition <= 0.0) {
        const int64_t charged = ship != -1 ? ship : owning_ship(m, h);
        // NOTE_WRITE
        if (charged == -1) return;
        const double after = sub(m, h)._condition;
        if (after > 0.0) return;
        const bool crossed = before > 0.0;
        if (!crossed && !sub(m, h)._critical) return;
        S.emit(DamageKind::ZERO_CROSS,
               {handle_op(charged), handle_op(h), bool_op(crossed),
                held_op(killer)});
    }
}

// ShipSubsystem.SetMaxCondition(value), past `v = float(value)`.
void set_max_condition_in(Session& S, int64_t h, double v) {
    {
        const SubsystemRow& s = sub(S.m(), h);
        if (s._condition == s._max_condition)
            S.put_f(h, Field::_condition, v);
    }
    S.put_f(h, Field::_max_condition, v);
    condition_changed(S, h);
}

// DamageableObject.DamageSystem(subsystem, amount, source).
void damage_system_in(Session& S, int64_t ship, int64_t h, double amount,
                      int64_t killer) {
    if (h == -1) return;
    const double amt = amount;
    if (amt <= 0.0) return;
    const double cur = sub(S.m(), h)._condition;
    set_condition_in(S, h, py_max(0.0, cur - amt), killer, ship);
}

// ShieldSubsystem.ApplyDamage(face, amount): what reaches the hull.
double apply_damage(Session& S, int64_t shields, int face, double amt) {
    const SubsystemRow& sh = sub(S.m(), shields);
    if (sh.shields()._current_shields.size() != kNumShields ||
        sh.shields()._max_shields.size() != kNumShields ||
        sh.shields()._ramp_fraction.size() != kNumShields ||
        sh.shields()._ramp_set.size() != kNumShields)
        fall_back("shield face lists");
    const double cur = sh.shields()._current_shields[face];
    const double mx = sh.shields()._max_shields[face];
    if (mx <= 0.0 || cur <= 0.0) return amt;
    // `_ramp_fraction[f]`, None (no charge tick yet) -> the face live.
    const double frac =
        sh.shields()._ramp_set[face] != 0.0 ? sh.shields()._ramp_fraction[face] : cur / mx;
    if (frac <= 0.1) return amt;  // bypassed entirely
    double b;
    if (frac >= 0.6)
        b = 0.0;
    else
        b = 0.6 * (1.0 - 2.0 * (frac - 0.1));
    const double nw = cur - (1.0 - b) * amt;
    if (nw >= 0.0) {
        S.put_face(shields, static_cast<size_t>(face), nw);
        return b * amt;
    }
    S.put_face(shields, static_cast<size_t>(face), 0.0);
    return b * amt - nw;
}

// The deleted combat._splash_weight (DM H3).
double splash_weight(double r_sub, double r_hit, double d) {
    if (r_hit <= 0.0) return 0.0;
    const double raw = (r_sub + r_hit - d) / r_hit;
    if (raw <= 0.0) return 0.0;
    if (raw >= 1.0) return 1.0;
    return raw;
}

struct StateFlags {
    bool disabled, destroyed;
};

// combat._subsystem_state_flags (IsDamaged is read and ignored).
StateFlags state_flags(const Mirror& m, int64_t h) {
    const SubsystemRow& s = sub(m, h);
    return {is_disabled(m, s), is_destroyed(m, s)};
}

// combat._diff_state.
int64_t diff_state(const StateFlags& b, const StateFlags& a) {
    if (a.destroyed && !b.destroyed) return kTransitionDestroyed;
    if (a.disabled && !b.disabled) return kTransitionDisabled;
    return kTransitionNone;
}

void push_point(DamageEntry& e, const Vec3& p) {
    for (double c : p) e.ops[e.count++] = num_op(c);
}

}  // namespace

void undo_damage(Mirror& m, const std::vector<DamageUndo>& undo, size_t from) {
    for (size_t k = undo.size(); k > from; --k) {
        const DamageUndo& u = undo[k - 1];
        if (u.face)
            m.set_float_at(u.h, u.f, u.index, u.d);
        else if (field_type(u.f) == FieldType::F)
            m.set_f(u.h, u.f, u.d);
        else
            m.set_i(u.h, u.f, u.i);
    }
}

// ── Representability (damage.h dmg_target_representable) ───────────────────

// The conditions host_bindings' per-tick clean scan (dmg_clean_one) used to
// check, minus its instance-dict probes. A mirror row exists only while its
// object is registered (native/src/host/row_register.h), so a live row also
// answers the scan's registry lookup.
bool dmg_target_representable(const Mirror& m, int64_t ship) {
    // object() answers nullptr for a freed handle or one of another kind.
    const ObjectRow* row = ship < 0 ? nullptr : m.object(ship);
    if (row == nullptr) return false;
    auto live = [&m](int64_t h) {
        return h == -1 || (h >= 0 && m.subsystem(h) != nullptr);
    };
    for (const int64_t h : row->mount_order)
        if (!live(h)) return false;
    return live(row->_hull) && live(row->_shield_subsystem);
}

bool dmg_target_unnamed_shields_only(const Mirror& m, int64_t ship) {
    const ObjectRow* row = ship < 0 ? nullptr : m.object(ship);
    if (row == nullptr || row->_shield_subsystem != kRefUnrepresentable)
        return false;
    auto live = [&m](int64_t h) {
        return h == -1 || (h >= 0 && m.subsystem(h) != nullptr);
    };
    for (const int64_t h : row->mount_order)
        if (!live(h)) return false;
    return live(row->_hull);
}

// ── THE FACE RULE: which shield face a hit belongs to (DM H5) ───────────────
//
// THE AUTHORITY for the face choice (CLAUDE.md "Shield face + impact
// splash"). The Python combat._shield_face_from_hit_point this ports was
// deleted from engine/ by C runtime phase 2 Task 12 fix round 1; its frozen
// copy's answers are the recorded vectors (tests/fixtures/
// fight_damage_vectors.json.gz, apply_hit_vectors.json.gz). Read through
// the binding combat_test_shield_face (tests).
//
// Hull-box dominant-axis selection in the body frame. Face indices follow
// the ShieldSubsystem class constants: FRONT/REAR <-> +/-body-Y, TOP/BOTTOM
// <-> +/-body-Z, LEFT/RIGHT <-> -/+body-X, per CLAUDE.md's column-vector
// rotation convention (GetCol(0) = ship-right, GetCol(1) = ship-forward,
// GetCol(2) = ship-up).
//
// The delta is measured from the hull AABB CENTRE and normalised by the hull
// HALF-EXTENTS before the dominant-axis compare: the hull box is mapped to a
// unit cube, where "largest component" and "which face of the box" are the
// same question. Comparing raw components instead applies a 45 degree cone
// to a hull that is 4-8x longer than it is tall: on a Galaxy that labels
// only 6.6% of the dorsal surface TOP (Sovereign 4.2%, Keldon 5.7%), billing
// every other dorsal hit to FRONT/REAR/LEFT/RIGHT -- and on hulls whose model
// origin sits off the AABB centre (Sovereign -0.07 in Z, Keldon +0.14) it
// inverts the dorsal/ventral call outright for hits near the mid-plane. The
// cached box is stored at GetScale() == 1; the current scale multiplies its
// centre and half-extents, so a rescaled ship's centre offset stays in step
// with its instance matrix.
//
// The normalisation is OUR design. Checked against the clean-room reference
// 2026-08-11 -- what it settles, and what it does not:
//
// * CONFIRMED, and it is why this approach is sound: ShieldClass holds NO
//   geometry at all. Its object model (sizeof 0x15C, reviewed-not-tested) is
//   six per-facing scalars -- m_curShields[6], m_fraction[6], m_breached[6]
//   -- plus a seventh "combined" fraction and a FloatRangeWatcher[7]; the
//   caps live on the companion ShieldProperty. No extents, offsets, normals
//   or bounding box anywhere in the class, so BC's facing decision is
//   necessarily made from hull geometry held elsewhere, exactly as here.
// * CONFIRMED: the facing set and order are front, rear, top, bottom, left,
//   right, with GetNumShields() a fixed 6 -- matching ShieldSubsystem's
//   constants -- and the seventh combined watcher slot matches our
//   _shield_watchers array of NUM_SHIELDS + 1.
// * CONFIRMED: of the 20 scripted ShieldClass_ entries, every facing-taking
//   one takes an ALREADY-RESOLVED index. No scripted entry applies damage to
//   a shield or maps a point or direction to a facing. The chooser is
//   engine-internal and was never script-visible, so this rule fills a
//   genuine engine gap rather than duplicating SDK surface.
// * SETTLED 2026-08-16 -- stbc_reference spec/ShieldFacingDamage.md
//   (reviewed-not-tested; the routines are unreconstructed -- read from the
//   original, never executed). The chooser is ShipClass::TestHit
//   (0x005AE730), NOT ShieldClass, and it runs at collision-detection time.
//   The bubble lives on ShipClass (+0x24C..+0x254 semi-axes, +0x258..+0x260
//   centre), built from the MODEL bound half-extents x sqrt(3). The
//   normalisation here is VINDICATED: dividing by the semi-axes rather than
//   the raw half-extents differs only by uniform scalars (sqrt(3) and two
//   node scales), which cannot change which axis dominates. The axis -> index
//   table and the y -> z -> x tie order both match the binary exactly.
//
// CLOSED 2026-08-19 -- the input matches too. BC takes the dominant axis not
// of the impact point but of the point where the shot's SEGMENT ENTERS the
// ellipsoid. The damage entry (apply_hit below) passes that entry point
// (`shield_point`, from beam_geometry.h shield_bubble_entry, which mirrors
// ShieldFacingDamage.md section 2.3 steps 4-6) instead of the hull impact,
// falling back to the hull point for callers with no segment. Measured
// impact: sampling 400k shots at a Galaxy, entry and impact chose different
// facings on 6.0% of them. (A note this replaced once said closing it "needs
// the segment plumbed", which went stale: re-check what the callers already
// pass before believing a comment about what is missing.)
//
// Ships with no cached box (not yet realized, headless, a box of a zero or
// negative extent) fall back to the raw-component compare, which is exact
// for an isotropic hull.

int shield_face(const Mirror& m, int64_t ship, const Vec3& p) {
    const ObjectRow& o = obj(m, ship);
    const auto& tr = xform(m, o);
    const double* R = tr.rot;
    // _body_frame_delta: dot with GetCol(i) = (R[i], R[3+i], R[6+i]).
    const double dxw = p[0] - tr.pos[0];
    const double dyw = p[1] - tr.pos[1];
    const double dzw = p[2] - tr.pos[2];
    double bx = dxw * R[0] + dyw * R[3] + dzw * R[6];
    double by = dxw * R[1] + dyw * R[4] + dzw * R[7];
    double bz = dxw * R[2] + dyw * R[5] + dzw * R[8];
    // _hull_box_for: no box, or a degenerate raw extent -> None. Python
    // rejects `hx <= 0.0`, so a NaN half-extent keeps the box.
    const Vec3& hh = o._shield_hull_box_half;
    if (o.hull_box_set && !(hh[0] <= 0.0) && !(hh[1] <= 0.0) &&
        !(hh[2] <= 0.0)) {
        const Vec3& hc = o._shield_hull_box_center;
        double scale = o._scale;
        if (scale <= 0.0) scale = 1.0;  // NaN passes
        const double cx = hc[0] * scale, cy = hc[1] * scale,
                     cz = hc[2] * scale;
        const double hx = hh[0] * scale, hy = hh[1] * scale,
                     hz = hh[2] * scale;
        if (hx == 0.0 || hy == 0.0 || hz == 0.0)
            fall_back("zero hull-box axis (Python raises)");
        bx = (bx - cx) / hx;
        by = (by - cy) / hy;
        bz = (bz - cz) / hz;
    }
    const double ax = std::fabs(bx), ay = std::fabs(by), az = std::fabs(bz);
    if (ay >= ax && ay >= az) return by >= 0 ? 0 : 1;
    if (az >= ax) return bz >= 0 ? 2 : 3;
    return bx <= 0 ? 4 : 5;
}

// ── objects.py DamageableObject.DamageSystem ────────────────────────────────

void damage_system(Mirror& m, int64_t ship, int64_t subsystem, double amount,
                   int64_t killer, DamageOut& out) {
    run(m, out, [&](Session& S) {
        damage_system_in(S, ship, subsystem, amount, killer);
    });
}

// ── subsystems.py ShipSubsystem._set_condition ──────────────────────────────

void set_condition(Mirror& m, int64_t subsystem, double value, int64_t killer,
                   int64_t ship, DamageOut& out) {
    run(m, out, [&](Session& S) {
        set_condition_in(S, subsystem, value, killer, ship);
    });
}

// ── subsystems.py ShipSubsystem.SetMaxCondition ────────────────────────────

void set_max_condition(Mirror& m, int64_t subsystem, double value,
                       DamageOut& out) {
    run(m, out, [&](Session& S) { set_max_condition_in(S, subsystem, value); });
}

// ── combat.py _apply_hit (DM §2) ────────────────────────────────────────────

namespace {

// The hit's report, steps 4 and 5 of combat._apply_hit: HIT_PRESENT
// then WEAPON_HIT (the layouts of tests/helpers/effect_operands.py
// hit_present_operands / weapon_hit_operands),
// `target` the hit's R operand (a row's handle, or Target: the row-less
// target the caller holds).
void emit_report(Session& S, DamageOperand target, const HitInput& in,
                 double damage, int64_t primary, double absorbed_shields,
                 double absorbed_subsystem_total, double absorbed_hull,
                 int64_t primary_transition, double r_hit, bool commit,
                 double post_shield) {
    // 4. HIT_PRESENT (tests/helpers/effect_operands.py's layout).
    DamageEntry p;
    p.kind = DamageKind::HIT_PRESENT;
    p.ops[p.count++] = target;
    p.ops[p.count++] = held_op(in.source);
    p.ops[p.count++] = bool_op(in.has_instances);
    push_point(p, in.point);
    p.ops[p.count++] = bool_op(in.has_normal);
    push_point(p, in.has_normal ? in.normal : Vec3{0.0, 0.0, 0.0});
    p.ops[p.count++] = num_op(damage);
    p.ops[p.count++] = handle_op(primary);
    p.ops[p.count++] = num_op(absorbed_shields);
    p.ops[p.count++] = num_op(absorbed_subsystem_total);
    p.ops[p.count++] = num_op(absorbed_hull);
    p.ops[p.count++] = int_op(primary_transition);
    p.ops[p.count++] = int_op(in.hit_weapon);
    p.ops[p.count++] = num_op(r_hit);
    p.ops[p.count++] = bool_op(commit);
    p.ops[p.count++] = bool_op(in.damage_hull);
    p.ops[p.count++] = bool_op(in.has_shield_point);
    p.ops[p.count++] =
        bool_op(in.has_shield_point && in.shield_point_is_point);
    push_point(p, in.has_shield_point ? in.shield_point
                                      : Vec3{0.0, 0.0, 0.0});
    p.ops[p.count++] = bool_op(in.has_tangent);
    push_point(p, in.has_tangent ? in.tangent : Vec3{0.0, 0.0, 0.0});
    p.ops[p.count++] = bool_op(in.has_decal_radius);
    p.ops[p.count++] = num_op(in.has_decal_radius ? in.decal_radius : 0.0);
    p.ops[p.count++] = num_op(in.decal_dent);
    p.ops[p.count++] = bool_op(in.single_impact);
    p.ops[p.count++] = bool_op(in.has_shield_radius);
    p.ops[p.count++] =
        num_op(in.has_shield_radius ? in.shield_radius : 0.0);
    S.emit(p);

    // 5. WEAPON_HIT (tests/helpers/effect_operands.py's layout).
    DamageEntry h;
    h.kind = DamageKind::WEAPON_HIT;
    h.ops[h.count++] = target;
    h.ops[h.count++] = held_op(in.source);
    h.ops[h.count++] = num_op(damage);
    push_point(h, in.point);
    h.ops[h.count++] = bool_op(in.has_normal);
    push_point(h, in.has_normal ? in.normal : Vec3{0.0, 0.0, 0.0});
    h.ops[h.count++] = num_op(r_hit);
    h.ops[h.count++] = handle_op(primary);
    h.ops[h.count++] = int_op(in.weapon_hit_type);
    h.ops[h.count++] = bool_op(post_shield > 0.0);
    S.emit(h);
}

}  // namespace


void apply_hit(Mirror& m, const HitInput& in, const DamageContext& ctx,
               DamageOut& out) {
    run(m, out, [&](Session& S) {
        const int64_t ship = in.ship;
        const ObjectRow& o = obj(m, ship);
        // THE SHIP RULES are a ShipClass's: GetShields, GetHull,
        // GetSubsystems and IsImmuneToDamage are its methods alone, so an
        // Object row of any other class (a plain DamageableObject, a planet)
        // has no shields, no hull, no subsystem walk and is never immune --
        // the deleted Python body's hasattr / implements answers.
        const bool ship_rules = o.is_ship_class != 0;
        const double r_hit = in.r_hit;
        const bool target_is_player = ctx.player != -1 && ship == ctx.player;
        const bool source_is_player =
            ctx.player != -1 && in.source == ctx.player;
        double damage = in.damage;
        if (ctx.double_damage && source_is_player) damage = damage * 2.0;
        // IsImmuneToDamage: SetHurtable(0) (ruling M1).
        const bool ship_immune = ship_rules && !o._hurtable;
        const bool commit = !((ctx.god_mode && target_is_player) || ship_immune);

        // 1. The shields take the first bite.
        double remaining = damage;
        double absorbed_shields = 0.0;
        // bypass_shields first: the native shields_block is pure, so asking
        // it only when the hit does not bypass changes no answer (and a
        // generator the mirror cannot name is never asked: THE DAMAGE
        // ENTRY decided it, damage_bindings.cc hit_entry).
        const bool shields_online =
            ship_rules && !in.bypass_shields &&
            shields_block(m, ship, ctx.npc_shields_off, ctx.player);
        if (shields_online) {
            const int64_t shields = o._shield_subsystem;
            const SubsystemRow& sh = sub(m, shields);
            const int face =
                shield_face(m, ship, in.has_shield_point ? in.shield_point
                                                         : in.point);
            const double before = remaining;
            if (commit) {
                remaining = apply_damage(S, shields, face, remaining);
            } else {
                // God mode: the overflow, the face untouched.
                if (sh.shields()._current_shields.size() != kNumShields)
                    fall_back("shield face lists");
                const double cur = sh.shields()._current_shields[face];
                remaining = py_max(0.0, remaining - cur);
            }
            absorbed_shields = before - remaining;
        }

        const double post_shield = remaining;
        double absorbed_hull = 0.0;
        double absorbed_subsystem_total = 0.0;
        int64_t primary = -1;
        double best = 0.0;
        int64_t primary_transition = kTransitionNone;
        const int64_t hull = ship_rules ? o._hull : -1;
        if (hull == kRefUnrepresentable || (hull != -1 && !m.subsystem(hull)))
            fall_back("_hull");

        if (post_shield > 0.0) {
            // 2. The hull takes the full post-shield damage (damage_hull).
            if (hull != -1) {
                if (commit && in.damage_hull)
                    damage_system_in(S, ship, hull, post_shield, in.source);
                absorbed_hull = post_shield;
            }
            // 3. Every overlapping subsystem is offered the full post-shield
            // damage, in combat._iter_subsystems order (mount_order).
            static const std::vector<int64_t> kNone;
            const std::vector<int64_t> order =
                ship_rules ? obj(m, ship).mount_order : kNone;
            for (const int64_t h : order) {
                if (h == kRefUnrepresentable || !m.subsystem(h))
                    fall_back("mount order");
                const double r_sub = sub(m, h)._radius;
                const Vec3 hw = subsystem_world_position(m, h, ship, false);
                const double dx = in.point[0] - hw[0];
                const double dy = in.point[1] - hw[1];
                const double dz = in.point[2] - hw[2];
                const double d = py_pow(dx * dx + dy * dy + dz * dz, 0.5);
                if (d >= r_sub + r_hit) continue;
                const double w = splash_weight(r_sub, r_hit, d);
                if (w <= 0.0) continue;
                if (w > best) {  // _pick_primary_subsystem_for_dispatch
                    best = w;
                    primary = h;
                }
                const double amount = post_shield;
                const bool sub_immune = sub(m, h)._invincible != 0;
                const StateFlags before = state_flags(m, h);
                if (commit && !sub_immune)
                    damage_system_in(S, ship, h, amount, in.source);
                absorbed_subsystem_total += amount;
                const StateFlags after = state_flags(m, h);
                const int64_t transition = diff_state(before, after);
                if (transition != kTransitionNone &&
                    primary_transition == kTransitionNone)
                    primary_transition = transition;
            }
        }

        emit_report(S, handle_op(ship), in, damage, primary, absorbed_shields,
                    absorbed_subsystem_total, absorbed_hull,
                    primary_transition, r_hit, commit, post_shield);
    });
}

// A row-less target (a debris chunk, a torpedo): the deleted body's walk
// with nothing to walk -- no GetShields, GetHull, GetSubsystems or
// IsImmuneToDamage -- so only the 2x cheat (the player as the SOURCE) and
// the report remain. A row-less target is never the player (the player has
// a row), so the hit commits: persist_decal True.
void apply_hit_rowless(Mirror& m, const HitInput& in,
                       const DamageContext& ctx, DamageOut& out) {
    run(m, out, [&](Session& S) {
        const bool source_is_player =
            ctx.player != -1 && in.source == ctx.player;
        double damage = in.damage;
        if (ctx.double_damage && source_is_player) damage = damage * 2.0;
        DamageOperand target;
        target.type = DamageOperand::Type::Target;
        emit_report(S, target, in, damage, -1, 0.0, 0.0, 0.0, kTransitionNone,
                    in.r_hit, true, damage);
    });
}

double splash_falloff(double r_sub, double r_hit, double d) {
    return splash_weight(r_sub, r_hit, d);
}

}  // namespace dauntless::combat
