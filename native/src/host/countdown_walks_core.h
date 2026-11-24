// native/src/host/countdown_walks_core.h
//
// The three countdown walks' tables and rules, Python-free (native App
// layer Stage 9+10 Task C2; spec docs/superpowers/specs/2026-11-19-native-
// app-stage9-10-design.md §6.1, §6.2 C2). The behavioural contract is R6
// (tests/fixtures/death_schedule_vectors.json.gz, recorded from the deleted
// Python bodies object_lifetime.register / advance, subsystem_cascade.
// schedule / advance and rocks.death's `_dying` countdown in advance /
// _remove_entries); native/tests/host/countdown_walks_test.cc pins each
// re-entrancy quirk here. The CPython side (the owned references, the
// lifetime field's read and write, the C calls) is countdown_walks.cc.
//
//   LifetimeTable  object_lifetime's `_timed`: the objects themselves.
//   CascadeTable   subsystem_cascade's `_active`: {"ship", "time_left"}.
//   RockTable      rocks.death's `_dying`: {"rock", "time_left"}.
//
// RE-ENTRANCY (our design, each Python list's semantics kept; no reference
// or index into a table is held across a hook):
//   - lifetime and cascade walk the LIVE list (`for x in _list:` re-reads
//     the list and its length at every step): an entry a hook adds is
//     visited in the same walk, a hook's reset ends the walk; then
//     `_list[:] = survivors` (only what the walk kept, so an object whose
//     re-registration a hook made while it was still listed is dropped).
//   - rocks.death walks a SNAPSHOT (`for e in list(_dying)`) of shared
//     entries (a dict a reset drops is still walked and decremented) and
//     then removes what it processed BY IDENTITY, so an entry a hook adds
//     survives, unvisited.
// A hook returning -1 (a Python exception) aborts the walk where Python's
// loop would have propagated: nothing after it runs (no survivors write, no
// removal). Entries are released (S destroyed, which may run Python in the
// binding) only after the table's own mutation is complete.
//
// FLOAT RULES (copied as they were: this header compiles in the exact-FP
// countdown_walks.cc): `time_left -= dt`, `> 0.0`. The lifetime field's
// arithmetic is the binding's (its value may be any Python number).
#pragma once

#include <cstddef>
#include <memory>
#include <utility>
#include <vector>

namespace dauntless::host::countdown {

// subsystem_cascade.CASCADE_DELAY: seconds from hull-0 to all-subsystems-0.
constexpr double kCascadeDelay = 1.5;

// Replace `live` with `next`; the old contents are released after the table
// holds its new ones (a release may re-enter).
template <class V>
void replace(V& live, V&& next) {
    V old;
    old.swap(live);
    live.swap(next);
}  // `old` (and `next`, now empty) released here

// ── object_lifetime ─────────────────────────────────────────────────────────

template <class S>
struct LifetimeTable {
    std::vector<S> live;
};

// register(obj): `if any(o is obj for o in _timed): return` then append
// (`same` is the binding's identity test; the None check is the binding's).
template <class S, class Same>
void lifetime_register(LifetimeTable<S>& t, S obj, Same&& same) {
    for (const S& o : t.live)
        if (same(o, obj)) return;
    t.live.push_back(std::move(obj));
}

template <class S>
void lifetime_register(LifetimeTable<S>& t, S obj) {
    lifetime_register(t, std::move(obj), [](const S& a, const S& b) { return a == b; });
}

template <class S>
void lifetime_reset(LifetimeTable<S>& t) {
    replace(t.live, {});
}

// Hooks::step(obj)'s answers: the lifetime read (`getattr(obj,
// "_life_time", None)`), `life -= dt`, the write back and `life > 0.0`.
constexpr int kLifeExpire = 0;  // written, not > 0.0: the expiry
constexpr int kLifeKeep = 1;    // written, > 0.0: a survivor
constexpr int kLifeDrop = 2;    // the field reads None: dropped, unwritten

// object_lifetime.advance(dt). Hooks (each -1 to abort):
//   step(obj)    kLifeExpire / kLifeKeep / kLifeDrop
//   expire(obj)  the expiry (death_native.h expire); 0
template <class S, class Hooks>
int lifetime_advance(LifetimeTable<S>& t, Hooks& h) {
    if (t.live.empty()) return 0;
    std::vector<S> survivors;
    for (std::size_t i = 0; i < t.live.size();) {
        const S obj = t.live[i++];  // held across the hooks
        const int r = h.step(obj);
        if (r < 0) return -1;
        if (r == kLifeDrop) continue;
        if (r == kLifeKeep) {
            survivors.push_back(obj);
            continue;
        }
        if (h.expire(obj) < 0) return -1;
    }
    replace(t.live, std::move(survivors));
    return 0;
}

// ── subsystem_cascade ───────────────────────────────────────────────────────

template <class S>
struct CascadeEntry {
    S ship{};
    double time_left = 0.0;
};

template <class S>
struct CascadeTable {
    std::vector<std::shared_ptr<CascadeEntry<S>>> live;
};

// schedule(ship) after its gate: `for entry in _active: if entry["ship"] is
// ship: return`, then `_active.append({"ship": ship, "time_left": delay})`.
template <class S, class Same>
void cascade_schedule(CascadeTable<S>& t, S ship, double delay, Same&& same) {
    for (const auto& e : t.live)
        if (same(e->ship, ship)) return;
    auto e = std::make_shared<CascadeEntry<S>>();
    e->ship = std::move(ship);
    e->time_left = delay;
    t.live.push_back(std::move(e));
}

template <class S>
void cascade_schedule(CascadeTable<S>& t, S ship, double delay) {
    cascade_schedule(t, std::move(ship), delay, [](const S& a, const S& b) { return a == b; });
}

template <class S>
void cascade_reset(CascadeTable<S>& t) {
    replace(t.live, {});
}

// subsystem_cascade.advance(dt). Hooks: fire(ship) (the C fire,
// subsystem_deliveries.h cascade_fire; 0, or -1 to abort).
template <class S, class Hooks>
int cascade_advance(CascadeTable<S>& t, double dt, Hooks& h) {
    if (t.live.empty()) return 0;
    std::vector<std::shared_ptr<CascadeEntry<S>>> survivors;
    for (std::size_t i = 0; i < t.live.size();) {
        const std::shared_ptr<CascadeEntry<S>> entry = t.live[i++];
        entry->time_left -= dt;
        if (entry->time_left > 0.0) {
            survivors.push_back(entry);
            continue;
        }
        if (h.fire(entry->ship) < 0) return -1;
    }
    replace(t.live, std::move(survivors));
    return 0;
}

// ── rocks.death's countdown ─────────────────────────────────────────────────

template <class S>
struct RockEntry {
    S rock{};
    double time_left = 0.0;
};

template <class S>
struct RockTable {
    std::vector<std::shared_ptr<RockEntry<S>>> live;
};

// begin's `_dying.append({"rock": rock, "time_left": _life(rock)})`.
template <class S>
void rock_begin(RockTable<S>& t, S rock, double life) {
    auto e = std::make_shared<RockEntry<S>>();
    e->rock = std::move(rock);
    e->time_left = life;
    t.live.push_back(std::move(e));
}

// is_dying_rock: `any(e["rock"] is rock for e in _dying)`.
template <class S, class Same>
bool rock_is_dying(const RockTable<S>& t, const S& rock, Same&& same) {
    for (const auto& e : t.live)
        if (same(e->rock, rock)) return true;
    return false;
}

template <class S>
bool rock_is_dying(const RockTable<S>& t, const S& rock) {
    return rock_is_dying(t, rock, [](const S& a, const S& b) { return a == b; });
}

template <class S>
void rock_reset(RockTable<S>& t) {
    replace(t.live, {});
}

// rocks.death.advance's countdown (after the ghosts, which stay Python).
// Hooks (each -1 to abort):
//   skip(rock)    `rock.GetContainingSet() is None or rock.IsDead()`: 1 / 0
//   retire(rock)  ship_death.retire (death_native.h retire); 0
template <class S, class Hooks>
int rock_advance(RockTable<S>& t, double dt, Hooks& h) {
    if (t.live.empty()) return 0;
    const std::vector<std::shared_ptr<RockEntry<S>>> snapshot = t.live;
    std::vector<std::shared_ptr<RockEntry<S>>> done;
    for (const auto& e : snapshot) {
        e->time_left -= dt;
        if (e->time_left > 0.0) continue;
        done.push_back(e);
        const int skip = h.skip(e->rock);
        if (skip < 0) return -1;
        if (skip > 0) continue;
        if (h.retire(e->rock) < 0) return -1;
    }
    // _remove_entries(_dying, done): by identity, in place.
    std::vector<std::shared_ptr<RockEntry<S>>> keep;
    keep.reserve(t.live.size());
    for (const auto& e : t.live) {
        bool gone = false;
        for (const auto& d : done)
            if (e == d) {
                gone = true;
                break;
            }
        if (!gone) keep.push_back(e);
    }
    replace(t.live, std::move(keep));
    return 0;
}  // `snapshot` and `done` released here, after the table's own write

}  // namespace dauntless::host::countdown
