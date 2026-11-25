// The subsystem stage session (subsystem_step.h).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/subsystem_step.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <limits>
#include <stdexcept>

#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/py_math.h"
#include "dauntless/combat/sensor_detect.h"

namespace dauntless::combat {

const char* subsystem_piece_name(SubsystemPiece p) {
    switch (p) {
        case SubsystemPiece::SHIELD: return "SHIELD";
        case SubsystemPiece::POWER: return "POWER";
        case SubsystemPiece::CLOAK: return "CLOAK";
        case SubsystemPiece::REPAIR: return "REPAIR";
        case SubsystemPiece::ARTICULATION: return "ARTICULATION";
        case SubsystemPiece::kCount: break;
    }
    return "?";
}

const char* subsystem_effect_name(SubsystemEffect e) {
    switch (e) {
        case SubsystemEffect::SHIELD_CROSS: return "SHIELD_CROSS";
        case SubsystemEffect::BATTERY_CROSS: return "BATTERY_CROSS";
        case SubsystemEffect::BREACH: return "BREACH";
        case SubsystemEffect::DECLOAK: return "DECLOAK";
        case SubsystemEffect::CLOAK_DONE: return "CLOAK_DONE";
        case SubsystemEffect::REPAIR_CANNOT: return "REPAIR_CANNOT";
        case SubsystemEffect::REPAIR_DONE: return "REPAIR_DONE";
        case SubsystemEffect::kCount: break;
    }
    return "?";
}

const char* subsystem_skip_name(SubsystemSkip k) {
    switch (k) {
        case SubsystemSkip::NO_ROW: return "NO_ROW";
        case SubsystemSkip::REF: return "REF";
        case SubsystemSkip::SHIELD_UNREADY: return "SHIELD_UNREADY";
        case SubsystemSkip::OFFLINE: return "OFFLINE";
        case SubsystemSkip::PROPERTY: return "PROPERTY";
        case SubsystemSkip::BATTERY_WATCH: return "BATTERY_WATCH";
        case SubsystemSkip::PARENT_SHIP: return "PARENT_SHIP";
        case SubsystemSkip::CONSUMER: return "CONSUMER";
        case SubsystemSkip::QUEUE_MEMBER: return "QUEUE_MEMBER";
        case SubsystemSkip::REPAIR_ITEM: return "REPAIR_ITEM";
        case SubsystemSkip::kCount: break;
    }
    return "?";
}

namespace subsystems {

namespace {

constexpr size_t kFaces = 6;     // ShieldSubsystem.NUM_SHIELDS
constexpr int32_t kWatchers = 7; // the faces, then the combined watcher

// ── The shield piece (subsystem_step.h THE SHIELD PIECE) ─────────────────

// Where each of `n` watchers' checks start in an encoded checks list
// (shield_watch_checks, power_watch_checks: per watcher its count, then its
// (threshold, code) pairs). False: the list is malformed.
bool check_offsets(const std::vector<double>& c, size_t n_watchers,
                   size_t* at) {
    size_t i = 0;
    for (size_t w = 0; w < n_watchers; ++w) {
        if (i >= c.size()) return false;
        at[w] = i;
        const double n = c[i];
        if (!(n >= 0.0) || n != static_cast<double>(static_cast<size_t>(n)))
            return false;
        i += 1 + 2 * static_cast<size_t>(n);
    }
    return i == c.size();
}

// The generator's rows are what the native piece reads: six faces in each
// list, seven adopted stock watchers with well-formed checks.
bool shield_ready(const SubsystemRow& s, std::array<size_t, kWatchers>& at) {
    return s.shields().shield_watch_ok == 1 && s.shields()._max_shields.size() == kFaces &&
           s.shields()._current_shields.size() == kFaces &&
           s.shields()._charge_per_second.size() == kFaces &&
           s.shields()._ramp_fraction.size() == kFaces &&
           s.shields()._ramp_set.size() == kFaces &&
           s.shields().shield_watch_values.size() == static_cast<size_t>(kWatchers) &&
           check_offsets(s.shields().shield_watch_checks, kWatchers, at.data());
}

// ShieldSubsystem.GetSingleShieldPercentage(f) for f in 0..5, and
// GetShieldPercentage() for the combined watcher (6). Its two `sum()`s are
// CPython 3.11's: a plain left-to-right double sum from 0 (int 0 + the
// first float is that float, -0.0 reading 0.0, as 0.0 + -0.0 does here).
// CPython 3.12+ sums floats with compensated (Neumaier) summation, which
// this loop does NOT reproduce: moving the engine past 3.11 changes this.
double watched_value(const SubsystemRow& s, int32_t w) {
    if (w < static_cast<int32_t>(kFaces)) {
        const size_t f = static_cast<size_t>(w);
        const double mx = s.shields()._max_shields[f];
        if (mx == 0.0) return 0.0;
        if (!s.powered()._is_on) return 0.0;
        return s.shields()._current_shields[f] / mx;
    }
    double total_max = 0.0;
    for (double x : s.shields()._max_shields) total_max += x;
    if (total_max <= 0.0) return 1.0;
    if (!s.powered()._is_on) return 0.0;
    double total_cur = 0.0;
    for (double x : s.shields()._current_shields) total_cur += x;
    return total_cur / total_max;
}

// A watcher check's crossing test (the host's watcher_native.cc fire walk,
// the deleted FloatRangeWatcher._crossed); code 1 FRW_ABOVE, 2 FRW_BELOW,
// else either.
bool crossed(double old_v, double new_v, double threshold, double code) {
    const bool downward = old_v >= threshold && threshold > new_v;
    const bool upward = old_v < threshold && threshold <= new_v;
    if (code == 2.0) return downward;
    if (code == 1.0) return upward;
    return downward || upward;
}

bool any_check_crossed(const std::vector<double>& c, size_t at, double old_v,
                       double new_v) {
    const size_t n = static_cast<size_t>(c[at]);
    for (size_t k = 0; k < n; ++k)
        if (crossed(old_v, new_v, c[at + 1 + 2 * k], c[at + 2 + 2 * k]))
            return true;
    return false;
}

void queue_entry(SubsystemSession& s, SubsystemEffect k, int64_t sub,
                 int64_t code = 0, double old_value = 0.0,
                 double new_value = 0.0) {
    s.entries.push_back(SubsystemEntry{k, sub, code, old_value, new_value});
}

// THE SKIPS, process-wide (skip_count). Main-thread only, as the stage is.
uint64_t g_skips[static_cast<size_t>(SubsystemPiece::kCount)]
                [static_cast<size_t>(SubsystemSkip::kCount)] = {};

// Piece `p` of ship i skipped (THE SKIPS): logged in the session, counted.
void skip(SubsystemSession& s, size_t i, SubsystemPiece p, SubsystemSkip why,
          int64_t sub = -1) {
    s.skips.push_back(
        SubsystemSkipRecord{static_cast<int64_t>(i), p, why, sub});
    ++g_skips[static_cast<size_t>(p)][static_cast<size_t>(why)];
}

// The watchers of generator `sh` (THE WATCHERS): each new value written,
// and a crossing queued with its old and new values.
void shield_watchers(SubsystemSession& s, Mirror& m, int64_t sh,
                     const std::array<size_t, kWatchers>& at) {
    const SubsystemRow& row = *m.subsystem(sh);
    for (int32_t w = 0; w < kWatchers; ++w) {
        const size_t k = static_cast<size_t>(w);
        const double v = watched_value(row, w);
        const double old_v = row.shields().shield_watch_values[k];
        m.set_float_at(sh, Field::shield_watch_values, k, v);
        if (any_check_crossed(row.shields().shield_watch_checks, at[k], old_v, v))
            queue_entry(s, SubsystemEffect::SHIELD_CROSS, sh, w, old_v, v);
    }
}

// THE SHIELD PIECE for ship i (a live row).
void shield_piece(SubsystemSession& s, Mirror& m, size_t i) {
    constexpr SubsystemPiece kP = SubsystemPiece::SHIELD;
    const ObjectRow* o = m.object(s.ships[i]);
    // The ship's raw ref: -1 is `_shield_subsystem is None` (no call), a
    // stale handle a row dropped since (the generator lives on: skipped).
    const int64_t sh = o->_shield_subsystem;
    if (sh == -1) return;
    const SubsystemRow* row =
        sh == kRefUnrepresentable ? nullptr : m.subsystem(sh);
    if (row == nullptr) return skip(s, i, kP, SubsystemSkip::REF, sh);
    std::array<size_t, kWatchers> at{};
    if (!shield_ready(*row, at))
        return skip(s, i, kP, SubsystemSkip::SHIELD_UNREADY, sh);
    const double period = m.globals().SHIELD_CHARGE_PERIOD_S;
    // self._charge_accum = self._charge_accum + float(dt)
    const double accum = row->shields()._charge_accum + s.dt;
    if (accum < period) {
        m.set_f(sh, Field::_charge_accum, accum);
        return;
    }
    // _is_offline(self) is asked after the ramp refresh, which none of its
    // inputs read: asked first, so a question the mirror cannot answer
    // skips the whole piece with nothing written.
    bool offline;
    try {
        offline = subsystem_is_offline(m, *row);
    } catch (const std::invalid_argument&) {
        return skip(s, i, kP, SubsystemSkip::OFFLINE, sh);
    }
    const double dt = accum;
    m.set_f(sh, Field::_charge_accum, 0.0);
    for (size_t f = 0; f < kFaces; ++f) {
        const double mx = row->shields()._max_shields[f];
        const double ramp = mx > 0.0 ? row->shields()._current_shields[f] / mx : 0.0;
        // A face never ramped (_ramp_set 0.0) reads None in Python
        // (OwnedRampField); the refresh sets it, so it reads a float from
        // now on, even when the value is 0.0.
        m.set_float_at(sh, Field::_ramp_set, f, 1.0);
        m.set_float_at(sh, Field::_ramp_fraction, f, ramp);
    }
    if (offline) {
        bool any = false;
        for (double x : row->shields()._current_shields) any = any || x != 0.0;
        if (!any) return;
        for (size_t f = 0; f < kFaces; ++f) {
            m.set_float_at(sh, Field::_current_shields, f, 0.0);
        }
    } else {
        for (size_t f = 0; f < kFaces; ++f) {
            const double mx = row->shields()._max_shields[f];
            if (mx == 0.0) continue;
            double v = row->shields()._current_shields[f] + row->shields()._charge_per_second[f] * dt;
            if (v > mx) v = mx;
            m.set_float_at(sh, Field::_current_shields, f, v);
        }
    }
    shield_watchers(s, m, sh, at);
}

// ── The power piece (subsystem_step.h THE POWER PIECE) ───────────────────

constexpr int64_t kPlant = 3;          // native_combat._power_kind
constexpr int64_t kConsumerBase = 0;   // PoweredSubsystem's rules
constexpr int64_t kConsumerTractor = 1;
constexpr int64_t kConsumerCloak = 2;
constexpr int64_t kTractorBeam = 7;    // weapon_kind
constexpr size_t kBatteryWatchers = 2; // main, backup
constexpr int64_t kPsmMainFirst = 0;   // subsystems.PSM_*
constexpr int64_t kPsmBackupFirst = 1;

// The plant's two watchers are adopted stock watchers with well-formed
// checks.
bool battery_watch_ready(const SubsystemRow& p, size_t* at) {
    return p.plant().power_watch_ok == 1 &&
           p.plant().power_watch_values.size() == kBatteryWatchers &&
           check_offsets(p.plant().power_watch_checks, kBatteryWatchers, at);
}

// A consumer the pump can run natively: a live row of a known kind (a
// tractor system's children all live tractor beams, as _any_child_firing
// walks them).
bool consumer_ready(const Mirror& m, int64_t h) {
    if (h < 0) return false;
    const SubsystemRow* c = m.subsystem(h);
    if (c == nullptr) return false;
    if (c->power_kind == kConsumerBase || c->power_kind == kConsumerCloak)
        return true;
    if (c->power_kind != kConsumerTractor) return false;
    for (int64_t ch : c->_children) {
        if (ch < 0) return false;
        const SubsystemRow* b = m.subsystem(ch);
        if (b == nullptr || b->weapon_kind != kTractorBeam) return false;
    }
    return true;
}

// Everything the rest of Update (after the breach) reads is one the mirror
// answers: kCount when it is, else the skip's reason. Asks nothing that
// writes; a throw of the offline question or the condition percentage is
// OFFLINE.
SubsystemSkip power_unready(const Mirror& m, const SubsystemRow& p,
                            double dt) {
    constexpr SubsystemSkip kReady = SubsystemSkip::kCount;
    if (p._property == -1) return kReady;     // the flow is `return`
    if (p._property == kRefUnrepresentable) return SubsystemSkip::PROPERTY;
    const PropertyRecord* prop = m.property(p._property);
    if (prop == nullptr || prop->power_props_ok != 1)
        return SubsystemSkip::PROPERTY;
    size_t at[kBatteryWatchers];
    if (!battery_watch_ready(p, at)) return SubsystemSkip::BATTERY_WATCH;
    // GetParentShip(): `_parent_ship` itself (a ref of -1 would climb).
    if (p._parent_ship < 0) return SubsystemSkip::PARENT_SHIP;
    const ObjectRow* ship = m.object(p._parent_ship);
    if (ship == nullptr || !ship->is_ship_class)
        return SubsystemSkip::PARENT_SHIP;
    // A consumer the pump cannot run is not the plant's readiness: the pump
    // passes over that one consumer (a CONSUMER skip, power_flow).
    if (p.plant()._interval_elapsed + dt >= m.globals().POWER_INTERVAL) {
        try {
            (void)subsystem_is_offline(m, p);
            (void)condition_percentage(m, p);
        } catch (const std::invalid_argument&) {
            return SubsystemSkip::OFFLINE;
        }
    }
    return kReady;
}

// The plant's pools and budgets while the piece runs; `wrote_*`: the
// piece assigns that attribute this tick (only those are written back to
// the row: the former Python plant's assignments, deleted in phase 6
// Task 8).
struct Plant {
    double main, backup, main_conduit, backup_conduit, available, dispensed;
    bool wrote_main = false, wrote_backup = false, wrote_budgets = false,
         wrote_dispensed = false;
    // This tick's share of what is left of the interval's conduit budget
    // (power_flow's pacing): a conduit draw takes at most this much, then
    // lowers it by what it got. Unlimited unless power_flow sets it.
    double allowance = std::numeric_limits<double>::infinity();
};

// One pool's conduit draw: min of three, Python's fold (the former
// PowerSubsystem._draw_main / _draw_backup, deleted in phase 6 Task 8).
double draw_main(Plant& p, double amount) {
    const double take = py_min(py_min(amount, p.main_conduit), p.main);
    if (take <= 0.0) return 0.0;
    p.main_conduit -= take;
    p.main -= take;
    p.wrote_main = p.wrote_budgets = true;
    return take;
}
double draw_backup(Plant& p, double amount) {
    const double take = py_min(py_min(amount, p.backup_conduit), p.backup);
    if (take <= 0.0) return 0.0;
    p.backup_conduit -= take;
    p.backup -= take;
    p.wrote_backup = p.wrote_budgets = true;
    return take;
}

// A conduit draw by POWER_MODE (the former PowerSubsystem._draw, deleted in
// phase 6 Task 8; `amount` > 0 here, as every caller guards).
double draw(Plant& p, double amount, int64_t mode) {
    if (amount <= 0.0) return 0.0;
    // The pacing (power_flow): never more than this tick's allowance. When
    // the tick wants no more than its allowance this is `amount` itself.
    amount = py_min(amount, p.allowance);
    if (amount <= 0.0) return 0.0;
    double got = 0.0;
    if (mode == kPsmMainFirst) {
        double take = amount;
        if (take > p.main_conduit) take = p.main_conduit;
        if (take > p.main) take = p.main;
        if (take > 0.0) {
            p.main_conduit -= take;
            p.main -= take;
            p.wrote_main = p.wrote_budgets = true;
            got = take;
        }
        const double rest = amount - got;
        if (rest > 0.0) {
            take = rest;
            if (take > p.backup_conduit) take = p.backup_conduit;
            if (take > p.backup) take = p.backup;
            if (take > 0.0) {
                p.backup_conduit -= take;
                p.backup -= take;
                p.wrote_backup = p.wrote_budgets = true;
                got += take;
            }
        }
    } else if (mode == kPsmBackupFirst) {
        got += draw_backup(p, amount);
        got += draw_main(p, amount - got);
    } else {  // PSM_BACKUP_ONLY, and PSM_DIRECT_MAIN (3): the final else
        got += draw_backup(p, amount);
    }
    p.dispensed += got;
    p.wrote_dispensed = true;
    p.allowance -= got;
    return got;
}

void write_consumer(Mirror& m, int64_t c, double wanted, double received,
                    double eff, double factor) {
    m.set_f(c, Field::_power_wanted, wanted);
    m.set_f(c, Field::_power_received, received);
    m.set_f(c, Field::_efficiency, eff);
    m.set_f(c, Field::_power_factor, factor);
}

// One consumer's per-tick draw by its power_kind (the former
// _update_power rules, deleted in phase 6 Task 8).
void update_power(SubsystemSession& s, Mirror& m, int64_t h, Plant& p) {
    const double dt = s.dt;
    if (dt <= 0.0) return;
    // Every input is read before this consumer's own row is written (the
    // rows never move: a write reallocates nothing).
    const SubsystemRow& c = *m.subsystem(h);
    if (c.power_kind == kConsumerCloak) {
        // The cloak's rules (draws from the reserve while IsTryingToCloak:
        // its _wants_power).
        const bool wants = c.cloak()._cloak_state == 1 || c.cloak()._cloak_state == 2;
        if (!wants) {
            write_consumer(m, h, 0.0, 0.0, 0.0, 0.0);
        } else {
            const double base = c.cloak().CLOAK_RESERVE_DRAIN_PER_SECOND * dt;
            double received = 0.0;
            if (base > 0.0) {
                // StealPowerFromReserve: take = min(amount, backup).
                received = py_min(base, p.backup);
                p.backup -= received;
                p.wrote_backup = true;
            }
            const double eff = base > 0.0 ? received / base : 1.0;
            write_consumer(m, h, base, received, eff, eff);
        }
        m.set_f(h, Field::_backup_reserve, p.backup);
        return;
    }
    // PoweredSubsystem's rules; the tractor's _wants_power also needs
    // a firing child (IsOn() and _any_child_firing()).
    bool wants = c.powered()._is_on != 0;
    if (wants && c.power_kind == kConsumerTractor) {
        bool firing = false;
        for (int64_t ch : c._children)
            if (m.subsystem(ch)->weapon()._firing) {
                firing = true;
                break;
            }
        wants = firing;
    }
    if (!wants) {
        write_consumer(m, h, 0.0, 0.0, 0.0, 0.0);
        return;
    }
    const double base = c.powered()._normal_power * dt;
    if (base <= 0.0) {  // a free consumer: full function
        write_consumer(m, h, 0.0, 0.0, 1.0, 1.0);
        return;
    }
    if (c.powered().DRAWS_DIRECT_FROM_MAIN) {
        // StealPower(base): take = min(amount, main); not dispensed.
        const double wanted = base * c.powered()._power_percentage_wanted;
        const double received = py_min(base, p.main);
        p.main -= received;
        p.wrote_main = true;
        write_consumer(m, h, wanted, received, received / base,
                       received / base);
        return;
    }
    const double wanted = base * c.powered()._power_percentage_wanted;
    const double received =
        wanted > 0.0 ? draw(p, wanted, c.powered().POWER_MODE) : 0.0;
    write_consumer(m, h, wanted, received,
                   wanted > 0.0 ? received / wanted : 1.0, received / base);
}

// The battery watcher `w` (0 main, 1 backup) of plant `ph` fed `v`:
// written, and queued when it crosses a check (as THE WATCHERS).
void battery_watcher(SubsystemSession& s, Mirror& m, int64_t ph, size_t w,
                     double v) {
    const SubsystemRow& p = *m.subsystem(ph);
    size_t at[kBatteryWatchers];
    // Its result is safe to ignore: power_unready ran this same
    // check_offsets (battery_watch_ready) earlier in the same piece, and
    // nothing between could change the checks list.
    check_offsets(p.plant().power_watch_checks, kBatteryWatchers, at);
    const double old_v = p.plant().power_watch_values[w];
    m.set_float_at(ph, Field::power_watch_values, w, v);
    if (any_check_crossed(p.plant().power_watch_checks, at[w], old_v, v))
        queue_entry(s, SubsystemEffect::BATTERY_CROSS, ph,
                    static_cast<int64_t>(w), old_v, v);
}

// The plant's tick after the breach, on a ready plant `ph`.
void power_flow(SubsystemSession& s, Mirror& m, size_t i, int64_t ph) {
    const SubsystemRow& row = *m.subsystem(ph);
    if (row._property == -1) return;  // `if prop is None: return`
    const PropertyRecord& prop = *m.property(row._property);
    const double dt = s.dt;
    Plant p{row.plant()._main_battery_power,    row.plant()._backup_battery_power,
            row.plant()._main_conduit_current,  row.plant()._backup_conduit_current,
            row.plant()._available_power,       row.plant()._power_dispensed};
    double interval = row.plant()._interval_elapsed + dt;
    if (interval >= m.globals().POWER_INTERVAL) {
        const double elapsed = interval;
        interval = 0.0;     // reset, not subtracted
        p.dispensed = 0.0;
        p.wrote_dispensed = true;
        const double cond = condition_percentage(m, row);
        if (!subsystem_is_offline(m, row)) {
            // The recharge: GetPowerOutput() * elapsed, main first, spill to
            // backup, discard the rest.
            const double amount = (prop.PowerOutput * cond) * elapsed;
            const double main_cap = prop.MainBatteryLimit;
            const double backup_cap = prop.BackupBatteryLimit;
            double room = main_cap - p.main;
            const double take = py_min(amount, py_max(room, 0.0));
            p.main += take;
            const double spill = amount - take;
            room = backup_cap - p.backup;
            p.backup += py_min(spill, py_max(room, 0.0));
            p.wrote_main = p.wrote_backup = true;
        }
        const double main_max = (prop.MainConduitCapacity * cond) * elapsed;
        const double backup_max = prop.BackupConduitCapacity * elapsed;
        p.main_conduit = py_min(p.main, main_max);
        p.backup_conduit = py_min(p.backup, backup_max);
        p.available = p.main_conduit + p.backup_conduit;
        p.wrote_budgets = true;
    }
    // The pacing: the interval's conduit budget is spread over the interval.
    // This tick may spend at most what is left of it x dt / the time left in
    // the interval (this tick included); the interval's last tick may spend
    // all of it. Without it a plant asked for more than its conduits carry
    // spent the whole budget first come, first served, gave every consumer
    // full power until it ran dry (~0.88 s into a 1 s interval for a 12%
    // shortfall) and then nothing for the rest of the interval: the sensors
    // went blind and the player's target dropped every second. Paced, a
    // shortfall reaches the consumers as a steady reduced share each tick, in
    // draw order (the sensor array, then first-registered first), and
    // nothing switches off. A tick that wants no more than its allowance
    // draws exactly as before.
    //
    // Only the budget a battery can still supply counts: a conduit draw
    // takes at most min(conduit, battery), and a main battery emptied
    // outside the conduits (a tractor's direct steal) left its conduit
    // budget standing. Counted anyway, it let the early ticks overdraw the
    // backup conduit, which ran dry before the interval ended, and every
    // consumer got 0 until the reset: the blink again. Wherever the
    // battery covers its conduit this is the conduit itself, bit for bit.
    {
        const double remaining =
            py_min(p.main_conduit, py_max(p.main, 0.0)) +
            py_min(p.backup_conduit, py_max(p.backup, 0.0));
        const double left = m.globals().POWER_INTERVAL - interval;
        p.allowance = left <= dt ? remaining : remaining * (dt / left);
    }
    // The pump: the parent ship's consumers, the sensor array first and the
    // rest in attach order. A consumer
    // the pump cannot run (its row unnamed or freed, an unknown kind, a
    // tractor's beams unreadable) is passed over and counted -- a CONSUMER
    // skip, that consumer only, as the repair walk's QUEUE_MEMBER -- and
    // left out of the wanted total; every other consumer still draws.
    const std::vector<int64_t>& consumers =
        m.object(row._parent_ship)->_powered_consumers;
    bool wrote_total = false;
    double total = 0.0;
    if (!consumers.empty()) {
        std::vector<int64_t> ready;
        ready.reserve(consumers.size());
        for (int64_t c : consumers) {
            if (consumer_ready(m, c)) {
                ready.push_back(c);
            } else {
                skip(s, i, SubsystemPiece::POWER, SubsystemSkip::CONSUMER, c);
            }
        }
        // Draw order: the ship's sensor array first, then every other
        // consumer in attach order. The original serves sensors (and
        // torpedoes) at the budget reset ahead of everything else
        // (stbc-oracle, PR #26), so a starved plant never blinds the ship;
        // in attach order the Galaxy's weapons came first and an 81% short
        // plant gave its sensors a steady 0. The wanted total is still
        // summed in attach order.
        std::vector<int64_t> order = ready;
        const int64_t sensor = m.object(row._parent_ship)->_sensor_subsystem;
        auto first = std::find(order.begin(), order.end(), sensor);
        if (first != order.end())
            std::rotate(order.begin(), first, first + 1);
        for (int64_t c : order) update_power(s, m, c, p);
        for (int64_t c : ready) total += m.subsystem(c)->powered()._power_wanted;
        wrote_total = true;
    }
    m.set_f(ph, Field::_interval_elapsed, interval);
    if (p.wrote_dispensed)
        m.set_f(ph, Field::_power_dispensed, p.dispensed);
    if (p.wrote_main)
        m.set_f(ph, Field::_main_battery_power, p.main);
    if (p.wrote_backup)
        m.set_f(ph, Field::_backup_battery_power, p.backup);
    if (p.wrote_budgets) {
        m.set_f(ph, Field::_main_conduit_current, p.main_conduit);
        m.set_f(ph, Field::_backup_conduit_current, p.backup_conduit);
        m.set_f(ph, Field::_available_power, p.available);
    }
    if (wrote_total)
        m.set_f(ph, Field::_power_wanted_total, total);
    // The watchers, main then backup: both limits and both batteries as
    // they are now (nothing runs between the two).
    const double main_cap = prop.MainBatteryLimit;
    const double backup_cap = prop.BackupBatteryLimit;
    battery_watcher(s, m, ph, 0, main_cap > 0.0 ? p.main / main_cap : 0.0);
    battery_watcher(s, m, ph, 1,
                    backup_cap > 0.0 ? p.backup / backup_cap : 0.0);
}

// THE POWER PIECE for ship i (a live row).
void power_piece(SubsystemSession& s, Mirror& m, size_t i) {
    constexpr SubsystemPiece kP = SubsystemPiece::POWER;
    const ObjectRow* o = m.object(s.ships[i]);
    const int64_t ph = o->_power_subsystem;
    if (ph == -1) return;     // GetPowerSubsystem() is None: no call
    const SubsystemRow* row =
        ph == kRefUnrepresentable ? nullptr : m.subsystem(ph);
    if (row == nullptr || row->power_kind != kPlant)
        return skip(s, i, kP, SubsystemSkip::REF, ph);
    const SubsystemSkip why = power_unready(m, *row, s.dt);
    // The breach first (Update's first line): it reads only the plant's
    // own row, so an unready rest of the plant cannot keep a destroyed one
    // from latching it.
    if (subsystem_is_destroyed(*row) && !row->plant()._breach_fired) {
        m.set_i(ph, Field::_breach_fired, 1);
        queue_entry(s, SubsystemEffect::BREACH, ph);
    }
    if (why != SubsystemSkip::kCount) return skip(s, i, kP, why, ph);
    power_flow(s, m, i, ph);
}

// ── The cloak piece (subsystem_step.h THE CLOAK PIECE) ───────────────────

constexpr int64_t kDecloaked = 0, kCloaking = 1, kCloaked = 2,
                  kDecloaking = 3;   // CloakingSubsystem.CLOAK_*

// A forced decloak (CloakingSubsystem._force_decloak's two writes), then
// DECLOAK queued: its log, contact mark and ET_DECLOAK_COMPLETED (when it
// was CLOAKED) are delivered after the walk.
void force_decloak(SubsystemSession& s, Mirror& m, int64_t ch,
                   int64_t state) {
    m.set_i(ch, Field::_cloak_state, kDecloaked);
    m.set_f(ch, Field::_transition_elapsed, 0.0);
    queue_entry(s, SubsystemEffect::DECLOAK, ch, state == kCloaked ? 1 : 0);
}

// THE CLOAK PIECE for ship i (a live row).
void cloak_piece(SubsystemSession& s, Mirror& m, size_t i) {
    constexpr SubsystemPiece kP = SubsystemPiece::CLOAK;
    const int64_t ch = m.object(s.ships[i])->_cloaking_subsystem;
    if (ch == -1) return;     // GetCloakingSubsystem() is None
    const SubsystemRow* row =
        ch == kRefUnrepresentable ? nullptr : m.subsystem(ch);
    if (row == nullptr || row->power_kind != kConsumerCloak)
        return skip(s, i, kP, SubsystemSkip::REF, ch);
    const int64_t state = row->cloak()._cloak_state;
    const bool trying = state == kCloaking || state == kCloaked;
    // offline = IsDisabled() or IsDestroyed(): _force_decloak, a no-op
    // unless trying to cloak.
    if (subsystem_is_disabled(*row) || subsystem_is_destroyed(*row)) {
        if (trying) force_decloak(s, m, ch, state);
        return;
    }
    if (trying && row->cloak().CLOAK_RESERVE_DRAIN_PER_SECOND > 0.0 &&
        row->cloak()._backup_reserve <= m.globals().MIN_RESERVE_TO_HOLD_CLOAK)
        return force_decloak(s, m, ch, state);
    if (state != kCloaking && state != kDecloaking) return;
    // self._transition_elapsed += float(dt)
    const double elapsed = row->cloak()._transition_elapsed + s.dt;
    m.set_f(ch, Field::_transition_elapsed, elapsed);
    if (elapsed < row->cloak()._transition_duration) return;
    const int64_t done = state == kCloaking ? kCloaked : kDecloaked;
    m.set_i(ch, Field::_cloak_state, done);
    m.set_f(ch, Field::_transition_elapsed, 0.0);
    queue_entry(s, SubsystemEffect::CLOAK_DONE, ch, done == kCloaked ? 1 : 0);
}

// ── The repair piece (subsystem_step.h THE REPAIR PIECE) ─────────────────

constexpr SubsystemPiece kRepair = SubsystemPiece::REPAIR;

bool notified(const SubsystemRow& bay, int64_t h) {
    const std::vector<int64_t>& n = bay.repair()._cannot_complete_notified;
    return std::binary_search(n.begin(), n.end(), h);
}

// `h` into (add) or out of the bay's notified set, in the mirror (set_ids
// keeps it sorted and unique), which owns it.
void set_notified(Mirror& m, int64_t bay, int64_t h, bool add) {
    std::vector<int64_t> n = m.subsystem(bay)->repair()._cannot_complete_notified;
    if (add) {
        n.push_back(h);
    } else {
        n.erase(std::remove(n.begin(), n.end(), h), n.end());
    }
    m.set_ids(bay, Field::_cannot_complete_notified, n);
}

// One worked item's repair, given `per_item` (the repair tick's per-item
// loop): damage.h's set_condition, called directly (spec §3 Part A and the
// Appc contract: a patched damage function, or an instance patch on the
// item, is not honoured by the native stage).
// True when the item is then complete. An item the mirror cannot finish
// throws std::invalid_argument (the caller undoes its writes).
bool repair_item(SubsystemSession& s, Mirror& m, int64_t h,
                 double per_item) {
    const SubsystemRow* it = m.subsystem(h);
    double complexity = it->_repair_complexity;
    if (complexity <= 0.0) complexity = 1.0;
    // sub.Repair(per_item / complexity): ShipSubsystem.Repair.
    const double points = per_item / complexity;
    if (!(points <= 0.0)) {
        const double mx = subsystem_max_condition(m, *it);
        set_condition(m, h, py_min(mx, it->_condition + points), -1, -1,
                      s.dmg);
    }
    it = m.subsystem(h);
    return it->_condition >= subsystem_max_condition(m, *it);
}

// THE REPAIR PIECE for ship i (a live row).
void repair_piece(SubsystemSession& s, Mirror& m, size_t i) {
    const int64_t bh = m.object(s.ships[i])->_repair_subsystem;
    if (bh == -1) return;     // GetRepairSubsystem() is None
    const SubsystemRow* bay =
        bh == kRefUnrepresentable ? nullptr : m.subsystem(bh);
    if (bay == nullptr || bay->is_repair_bay != 1)
        return skip(s, i, kRepair, SubsystemSkip::REF, bh);
    // `if dt is None or dt <= 0.0 or not self._queue: return`
    if (s.dt <= 0.0 || bay->repair()._queue.empty()) return;
    if (bay->_condition <= 0.0) return;
    // GetNumRepairTeams() / GetMaxRepairPoints(): 0 / 0.0 with no property.
    if (bay->_property == -1) return;
    const PropertyRecord* prop = bay->_property == kRefUnrepresentable
                                  ? nullptr
                                  : m.property(bay->_property);
    if (prop == nullptr || prop->repair_props_ok != 1)
        return skip(s, i, kRepair, SubsystemSkip::PROPERTY, bh);
    const int64_t teams = prop->NumRepairTeams;
    const double points = prop->MaxRepairPoints;
    if (teams <= 0 || points <= 0.0) return;
    // The percentage the gains need, answerable before any write (it is
    // read after the walk, as BC's tick reads it there; nothing the walk
    // writes changes it: the bay's notified set only).
    double pct;
    try {
        pct = condition_percentage(m, *bay);
    } catch (const std::invalid_argument&) {
        return skip(s, i, kRepair, SubsystemSkip::OFFLINE, bh);
    }
    // THE WALK, over the queue in order (`for sub in self._queue`).
    std::vector<int64_t> worked;
    for (const int64_t h : bay->repair()._queue) {
        if (static_cast<int64_t>(worked.size()) >= teams) break;
        const SubsystemRow* it = h < 0 ? nullptr : m.subsystem(h);
        if (it == nullptr) {
            // A member the mirror cannot name: passed over (ruling R8-4).
            skip(s, i, kRepair, SubsystemSkip::QUEUE_MEMBER, h);
            continue;
        }
        if (it->_condition <= 0.0) {
            if (!notified(*bay, h)) {
                set_notified(m, bh, h, true);
                queue_entry(s, SubsystemEffect::REPAIR_CANNOT, bh, h);
            }
            continue;
        }
        if (notified(*bay, h)) set_notified(m, bh, h, false);
        worked.push_back(h);
    }
    if (worked.empty()) return;
    // raw = points * self.GetConditionPercentage() * float(dt)
    const double raw = points * pct * s.dt;
    const double per_item = raw / static_cast<double>(worked.size());
    std::vector<int64_t> completed;
    for (const int64_t h : worked) {
        const size_t entries0 = s.dmg.entries.size(),
                     undo0 = s.dmg.undo.size();
        try {
            if (repair_item(s, m, h, per_item)) completed.push_back(h);
        } catch (const std::invalid_argument&) {
            // The item the mirror cannot finish: its own writes undone,
            // passed over and counted (the Appc contract: no Python
            // hand-back; our design, Stage 3a).
            undo_damage(m, s.dmg.undo, undo0);
            s.dmg.undo.resize(undo0);
            s.dmg.entries.resize(entries0);
            skip(s, i, kRepair, SubsystemSkip::REPAIR_ITEM, h);
        }
    }
    for (const int64_t h : completed)
        queue_entry(s, SubsystemEffect::REPAIR_DONE, bh, h);
}

// THE ARTICULATION PIECE for ship i (subsystem_step.h): the native step
// (articulation_step.h), its results recorded for the driver. A ship with no
// row has none: the driver counts it, articulation_refusals no_row (a NO_ROW
// skip; native App layer Stage 3e Task 6, our design: nothing in Python).
void articulation_piece(SubsystemSession& s, Mirror& m, size_t i) {
    const int64_t h = s.ships[i];
    const articulation::ArtStepResult r = articulation::step(m, h, s.dt);
    if (r.refusal >= 0) {
        s.art_refusals.push_back({static_cast<int64_t>(i), r.refusal});
        return;
    }
    if (r.stepped) ++s.art_stepped;
    if (r.moved) s.pose_changed.push_back(h);
    if (r.flag_flipped) s.flag_flipped.push_back(h);
}

}  // namespace

SubsystemSession run(Mirror& m, std::span<const int64_t> ship_handles,
                     double dt, bool articulate) {
    SubsystemSession s;
    s.ships.assign(ship_handles.begin(), ship_handles.end());
    s.dt = dt;
    for (size_t i = 0; i < s.ships.size(); ++i) {
        const int64_t h = s.ships[i];
        if (h < 0 || !m.valid(h)) {
            // No row: its four pieces skipped (NO_ROW, ruling R8-2: there
            // is no Python stage to hand them to).
            for (SubsystemPiece p :
                 {SubsystemPiece::SHIELD, SubsystemPiece::POWER,
                  SubsystemPiece::CLOAK, SubsystemPiece::REPAIR})
                skip(s, i, p, SubsystemSkip::NO_ROW);
            continue;
        }
        shield_piece(s, m, i);
        power_piece(s, m, i);
        cloak_piece(s, m, i);
        repair_piece(s, m, i);
        if (articulate) articulation_piece(s, m, i);
    }
    return s;
}

uint64_t skip_count(SubsystemPiece p, SubsystemSkip why) {
    return g_skips[static_cast<size_t>(p)][static_cast<size_t>(why)];
}

void reset_skip_counts() {
    for (auto& row : g_skips)
        for (auto& n : row) n = 0;
}

}  // namespace subsystems

}  // namespace dauntless::combat
