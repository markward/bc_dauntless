// native/src/host/damage_queues_core.h
//
// The damage-system queues' tables and walks, Python-free (native App layer
// Stage 9+10 Task C3; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §6.1, §6.2 C3). The behavioural contract is R7
// (tests/fixtures/damage_queue_vectors.json.gz, recorded from the deleted
// Python bodies of engine/appc/warp_core_breach.py, visible_damage.py and
// internal_blast.py); native/tests/host/damage_queues_test.cc pins each
// queue's quirk here. The per-entry bodies (the record laying, the callouts)
// are damage_queues.cc's hooks.
//
//   BreachTable   warp_core_breach's `_armed` (FIFO), `_breached` (the
//                 ships, identity) and `_growing` ({"ship", "age", "next"}).
//   VisibleTable  visible_damage's `_pending` ({"ship", "kind", "pt", ...,
//                 "age"}).
//   BlastTable    internal_blast's `_pending` ({"ship", "sub", "radius",
//                 "age"}), capped at MAX_PENDING.
//
// EACH QUEUE'S QUIRK (the deleted list's, kept; our design otherwise):
//   - breach: `_grow` walks the LIVE wound list (`for entry in _growing`),
//     then `_growing[:] = survivors`; the armed queue drains `pop(0)` FIFO
//     in a while loop that sees arms made by a detonation in the same tick,
//     `_breached` (added BEFORE the detonation) ending a chain.
//   - visible damage: the LIVE pending list in queue order under a budget:
//     a realised entry met once one realised entry was processed and the
//     clock reads `>= budget_ms` since the walk's first read is KEPT
//     untouched (it does not age); every other entry is processed; then
//     `_pending[:] = survivors`.
//   - internal blast: the cap evicts the OLDEST entry (`pop(0)`) before the
//     append; the walk is LIVE, an unrealised entry ages and is kept while
//     `age < MAX_PENDING_AGE`, a realised one is dropped after its blast;
//     then `_pending[:] = survivors`.
// A hook's reset mid-walk ends a live walk and the survivors write brings
// back what was already walked (the Python list's `[:] =` after a clear()).
// ABORTS (Track C review M4). A hook aborts the walk where Python's loop
// would have propagated (a Python exception no `except` caught): nothing
// after it runs, no survivors write. Two ways, the same outcome:
//   - THROWING: what the bindings' hooks do (damage_queues.cc lets a
//     py::error_already_set unwind through these templates). The templates
//     hold only RAII locals and shared entries, so an unwind leaves each
//     table as the -1 return would.
//   - returning -1: the C-API convention (the death and countdown cores'
//     hooks use it end to end), kept here for the gtests.
// The gtests pin both (damage_queues_test.cc, the *Throw* and *Abort*
// cases). A step that must run on abort cannot be guarded by the -1 branch
// alone: production never takes it.
// Entries are shared (std::shared_ptr) so a reset never frees one a walk is
// visiting; no reference or index into a table is held across a hook.
//
// FLOAT RULES (copied as they were; this header compiles in the exact-FP
// damage_queues.cc): `age += dt`, `age < MAX_PENDING_AGE`,
// `(clock() - start) * 1000.0 >= budget_ms`.
#pragma once

#include <array>
#include <cstddef>
#include <memory>
#include <utility>
#include <vector>

namespace dauntless::host::damage_queues {

using V3 = std::array<double, 3>;

// Replace `live` with `next`; the old contents are released after the table
// holds its new ones (a release may re-enter).
template <class V>
void replace(V& live, V&& next) {
    V old;
    old.swap(live);
    live.swap(next);
}

template <class S, class Same>
bool contains(const std::vector<S>& v, const S& x, Same&& same) {
    for (const S& o : v)
        if (same(o, x)) return true;
    return false;
}

// ── warp_core_breach ────────────────────────────────────────────────────────

template <class S>
struct Wound {
    S ship{};
    double age = 0.0;
    int next = 0;  // index into CORE_RECORDS
};

template <class S>
struct BreachTable {
    std::vector<S> armed;     // FIFO
    std::vector<S> breached;  // a set by identity, in insertion order
    std::vector<std::shared_ptr<Wound<S>>> growing;
};

// arm(ship): `if ship is None or ship in _breached: return`; `if any(s is
// ship for s in _armed): return`; append. (The None check is the binding's.)
template <class S, class Same>
void breach_arm(BreachTable<S>& t, S ship, Same&& same) {
    if (contains(t.breached, ship, same)) return;
    if (contains(t.armed, ship, same)) return;
    t.armed.push_back(std::move(ship));
}

template <class S>
void breach_reset(BreachTable<S>& t) {
    replace(t.armed, {});
    replace(t.breached, {});
    replace(t.growing, {});
}

// advance(dt): _grow(dt), then the drain. Hooks (each throws, or returns -1,
// to abort; ABORTS above):
//   emit_due(wound)  _emit_due under _grow's swallow: 1 keep, 0 drop
//   detonate(ship)   the C detonate, called directly by the binding
//                    (damage_queues.cc; a test-only observer may stand in):
//                    0, or -1 to abort
template <class S, class Same, class Hooks>
int breach_advance(BreachTable<S>& t, double dt, Same&& same, Hooks& h) {
    if (!t.growing.empty()) {
        std::vector<std::shared_ptr<Wound<S>>> survivors;
        for (std::size_t i = 0; i < t.growing.size();) {
            const std::shared_ptr<Wound<S>> e = t.growing[i++];
            e->age += dt;
            const int keep = h.emit_due(*e);
            if (keep < 0) return -1;
            if (keep) survivors.push_back(e);
        }
        replace(t.growing, std::move(survivors));
    }
    while (!t.armed.empty()) {
        S ship = t.armed.front();
        t.armed.erase(t.armed.begin());
        if (contains(t.breached, ship, same)) continue;
        t.breached.push_back(ship);
        if (h.detonate(ship) < 0) return -1;
    }
    return 0;
}

// ── visible_damage ──────────────────────────────────────────────────────────

enum class VdKind : int { kBody = 0, kWorld = 1, kScuff = 2 };

template <class S>
struct VdEntry {
    S ship{};
    VdKind kind = VdKind::kBody;
    V3 pt{0, 0, 0};
    double influ = 0.0, strength = 0.0;           // body / world
    double radius = 0.0, intensity = 0.0;         // scuff
    std::vector<double> tangent;                  // scuff, as given (any length)
    double dent = 0.0;                            // scuff
    double age = 0.0;
};

template <class S>
struct VisibleTable {
    std::vector<std::shared_ptr<VdEntry<S>>> pending;
};

// clear_for(ship): `_pending[:] = [e for e in _pending if e["ship"] is not
// ship]`.
template <class S, class Same>
void vd_clear_for(VisibleTable<S>& t, const S& ship, Same&& same) {
    std::vector<std::shared_ptr<VdEntry<S>>> keep;
    for (const auto& e : t.pending)
        if (!same(e->ship, ship)) keep.push_back(e);
    replace(t.pending, std::move(keep));
}

template <class S>
void vd_reset(VisibleTable<S>& t) {
    replace(t.pending, {});
}

// advance(dt, ship_instances, budget_ms, clock). Hooks (each throws, or
// returns -1, to abort; ABORTS above):
//   realized(entry)        `ship_instances.get(ship) is not None`: 1 / 0
//   clock(double* out)     one read of the budget clock (seconds); 0
//   advance_one(entry)     _advance_one under advance's swallow: 1 keep,
//                          0 drop
template <class S, class Hooks>
int vd_advance(VisibleTable<S>& t, double budget_ms, Hooks& h) {
    if (t.pending.empty()) return 0;
    double start = 0.0;
    if (h.clock(&start) < 0) return -1;
    bool emitted = false;
    std::vector<std::shared_ptr<VdEntry<S>>> survivors;
    for (std::size_t i = 0; i < t.pending.size();) {
        const std::shared_ptr<VdEntry<S>> e = t.pending[i++];
        const int realized = h.realized(*e);
        if (realized < 0) return -1;
        if (realized && emitted) {
            double now = 0.0;
            if (h.clock(&now) < 0) return -1;
            if ((now - start) * 1000.0 >= budget_ms) {
                survivors.push_back(e);
                continue;
            }
        }
        const int keep = h.advance_one(*e);
        if (keep < 0) return -1;
        if (realized) emitted = true;
        if (keep) survivors.push_back(e);
    }
    replace(t.pending, std::move(survivors));
    return 0;
}

// ── internal_blast ──────────────────────────────────────────────────────────

template <class S>
struct BlastEntry {
    S ship{};
    S sub{};
    double radius = 0.0, age = 0.0;
};

template <class S>
struct BlastTable {
    std::vector<std::shared_ptr<BlastEntry<S>>> pending;
};

// queue's append: `if len(_pending) >= MAX_PENDING: _pending.pop(0)`, then
// append (the checks before it are the binding's caller's, in Python).
template <class S>
void ib_queue(BlastTable<S>& t, S ship, S sub, double radius,
              std::size_t max_pending) {
    std::shared_ptr<BlastEntry<S>> evicted;
    if (t.pending.size() >= max_pending && !t.pending.empty()) {
        evicted = t.pending.front();
        t.pending.erase(t.pending.begin());
    }
    auto e = std::make_shared<BlastEntry<S>>();
    e->ship = std::move(ship);
    e->sub = std::move(sub);
    e->radius = radius;
    t.pending.push_back(std::move(e));
}  // `evicted` released here, after the table holds its new entry

template <class S>
void ib_reset(BlastTable<S>& t) {
    replace(t.pending, {});
}

// advance(dt). Hooks (each throws, or returns -1, to abort; ABORTS above):
//   realized(entry)  `ship_instances.get(ship)` is not None: 1 / 0
//   blast(entry)     _blast under advance's swallow; 0
template <class S, class Hooks>
int ib_advance(BlastTable<S>& t, double dt, double max_age, Hooks& h) {
    if (t.pending.empty()) return 0;
    std::vector<std::shared_ptr<BlastEntry<S>>> survivors;
    for (std::size_t i = 0; i < t.pending.size();) {
        const std::shared_ptr<BlastEntry<S>> e = t.pending[i++];
        const int realized = h.realized(*e);
        if (realized < 0) return -1;
        if (!realized) {
            e->age += dt;
            if (e->age < max_age) survivors.push_back(e);
            continue;
        }
        if (h.blast(*e) < 0) return -1;
    }
    replace(t.pending, std::move(survivors));
    return 0;
}

}  // namespace dauntless::host::damage_queues
