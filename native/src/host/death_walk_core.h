// native/src/host/death_walk_core.h
//
// The ship death walk's table and rules, Python-free (native App layer
// Stage 9+10 Task C1; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §6.1, §6.2 C1). The behavioural contract is R6
// (tests/fixtures/death_schedule_vectors.json.gz, recorded from the deleted
// Python bodies ship_death.advance / _evict_excess_hulks / forget and
// death_cascade.advance / _sound_due); native/tests/host/death_walk_test.cc
// pins each re-entrancy quirk here. The CPython side (the owned ship
// references, the callouts, _mark_dead's sequence, the lock scan) is
// death_walk.cc.
//
//   Entry      one `_active` dict: the ship (S, opaque: the binding's is an
//              owned PyObject reference), the phase, time_left, and the
//              cascade (death_cascade's state dict; null = None).
//   Table      `_active`: a vector of shared entries. An entry is SHARED so
//              that, as with the dicts, the running walk's `entry` and its
//              `survivors` keep an entry that a forget compacted away (the
//              survivors write then brings it back).
//   advance()  ship_death.advance, statement for statement.
//   forget()   `_active[:] = [e for e in _active if e["ship"] is not ship]`.
//
// RE-ENTRANCY (our design, the Python list's semantics kept): the walk
// holds no reference or index into `live` across a hook: it re-reads
// `live[i]` and `live.size()` at every step, as the list iterator did, so
// an entry appended by a hook is visited in the same walk and a forget's
// in-place compaction moves the walk's position over the new contents. A
// hook's nested advance / forget / reset are therefore all as in Python.
//
// OWNERSHIP. Entries are released (S destroyed, which may run Python in the
// binding) only after the table's own mutation is complete: a removed
// entry is moved out of `live` first. A hook returning -1 (a Python
// exception) aborts the walk where Python's loop would have propagated:
// nothing after it runs (no survivors write, no eviction).
//
// FLOAT RULES (copied as they were: this header compiles in the exact-FP
// death_walk.cc): `elapsed += dt`, `time_left -= dt`, `> 0.0`, `<=`,
// `>=`, `max(0.0, final_at)` (the first argument unless the second is
// strictly greater), `blast_time - last <= kSoundMinGap`.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <utility>
#include <vector>

namespace dauntless::host::deathwalk {

// ship_death.MAX_HULKS: dead hulls kept in the world (oldest evicted).
constexpr int kMaxHulks = 8;
// death_cascade.SOUND_MIN_GAP: one death-explosion sound per 0.4 s.
constexpr double kSoundMinGap = 0.4;
// death_cascade.FINAL_BARRAGE_LEAD: the finish at duration - 2.5.
constexpr double kFinalBarrageLead = 2.5;

enum class Phase : int { Throes = 0, Hulk = 1 };

template <class S>
struct Cascade {
    double duration = 0.0;
    double elapsed = 0.0;
    std::vector<double> blasts;
    std::size_t next_index = 0;
    bool sound_set = false;      // False: `last_sound_at` None
    double last_sound_at = 0.0;
    bool final_fired = false;
    S rand{};                    // the plan's stream (the binding's: None)
};

template <class S>
struct Entry {
    S ship{};
    Phase phase = Phase::Throes;
    double time_left = 0.0;
    std::shared_ptr<Cascade<S>> cascade;
};

template <class S>
using EntryPtr = std::shared_ptr<Entry<S>>;

template <class S>
struct Table {
    std::vector<EntryPtr<S>> live;
};

// `_active.append({"ship", "phase": "throes", "time_left": duration,
// "cascade": death_cascade.begin(...)})` with the plan already made.
template <class S>
void begin(Table<S>& t, S ship, double duration, std::vector<double> blasts, S rand) {
    auto c = std::make_shared<Cascade<S>>();
    c->duration = duration;
    c->blasts = std::move(blasts);
    c->rand = std::move(rand);
    auto e = std::make_shared<Entry<S>>();
    e->ship = std::move(ship);
    e->time_left = duration;
    e->cascade = std::move(c);
    t.live.push_back(std::move(e));
}

// Replace `t.live` with `next`; the old entries are released after the
// table holds its new contents (a release may re-enter).
template <class S>
void replace_live(Table<S>& t, std::vector<EntryPtr<S>>&& next) {
    std::vector<EntryPtr<S>> old;
    old.swap(t.live);
    t.live.swap(next);
}  // `old` (and `next`, now empty) released here

// forget(): keep every entry whose ship is not `ship` (`same(a, b)` is the
// binding's identity test), in order.
template <class S, class Same>
void forget(Table<S>& t, const S& ship, Same&& same) {
    std::vector<EntryPtr<S>> keep;
    keep.reserve(t.live.size());
    for (const auto& e : t.live)
        if (!same(e->ship, ship)) keep.push_back(e);
    replace_live(t, std::move(keep));
}

template <class S>
void forget(Table<S>& t, const S& ship) {
    forget(t, ship, [](const S& a, const S& b) { return a == b; });
}

// `_active.clear()`.
template <class S>
void reset(Table<S>& t) {
    replace_live(t, {});
}

// death_cascade._sound_due.
template <class S>
bool sound_due(Cascade<S>& c, double blast_time) {
    if (c.sound_set && blast_time - c.last_sound_at <= kSoundMinGap) return false;
    c.sound_set = true;
    c.last_sound_at = blast_time;
    return true;
}

// death_cascade.advance(state, dt): `c` is pinned by the caller (Python's
// `state` local). 0, or -1 (a hook failed).
template <class S, class Hooks>
int cascade_advance(const Entry<S>& e, const std::shared_ptr<Cascade<S>>& c, double dt,
                    Hooks& h) {
    c->elapsed += dt;
    const double now = c->elapsed;
    while (c->next_index < c->blasts.size() && c->blasts[c->next_index] <= now) {
        const bool sound_ok = sound_due(*c, c->blasts[c->next_index]);
        if (h.fire_blast(e, sound_ok, c->rand) < 0) return -1;
        c->next_index += 1;
    }
    if (!c->final_fired) {
        const double final_at = c->duration - kFinalBarrageLead;
        const double at = final_at > 0.0 ? final_at : 0.0;  // max(0.0, final_at)
        if (now >= at) {
            if (h.fire_final(e) < 0) return -1;
            c->final_fired = true;
        }
    }
    return 0;
}

// `_active.remove(entry)`: the first element equal to `entry` by the
// deleted dicts' `==` (keys ship, phase, time_left, cascade, in that
// order: the ship by the binding's `ship_equal`, which may run Python, so
// `live` is re-read at every step, as list.remove re-reads its size).
// Identity is equality (list.remove's shortcut). Two different entries can
// only be equal as hulks (the phase is compared before the cascade, and a
// hulk's is always None), so a cascade compares equal only when both are
// null. 0, or -1 (ship_equal failed, or `not_in_list` when none is equal).
template <class S, class Hooks>
int list_remove(Table<S>& t, const EntryPtr<S>& entry, Hooks& h) {
    for (std::size_t j = 0; j < t.live.size(); ++j) {
        const EntryPtr<S> cand = t.live[j];  // held across ship_equal
        bool eq = cand == entry;
        if (!eq) {
            const int r = h.ship_equal(cand->ship, entry->ship);
            if (r < 0) return -1;
            eq = r > 0 && cand->phase == entry->phase &&
                 cand->time_left == entry->time_left && cand->cascade == nullptr &&
                 entry->cascade == nullptr;
        }
        if (!eq) continue;
        // list.remove deletes whatever index j holds NOW (an __eq__ may
        // have shrunk the list: past its end it deletes nothing).
        if (j >= t.live.size()) return 0;
        EntryPtr<S> out = std::move(t.live[j]);
        t.live.erase(t.live.begin() + static_cast<std::ptrdiff_t>(j));
        return 0;  // `out` released after the erase
    }
    return h.not_in_list();
}

// ship_death._evict_excess_hulks.
template <class S, class Hooks>
int evict_excess_hulks(Table<S>& t, Hooks& h) {
    std::vector<EntryPtr<S>> hulks;
    for (const auto& e : t.live)
        if (e->phase == Phase::Hulk) hulks.push_back(e);
    const std::ptrdiff_t excess =
        static_cast<std::ptrdiff_t>(hulks.size()) - static_cast<std::ptrdiff_t>(kMaxHulks);
    if (excess <= 0) return 0;
    for (std::ptrdiff_t k = 0; k < excess; ++k) {
        const EntryPtr<S>& entry = hulks[static_cast<std::size_t>(k)];
        if (h.remove(entry->ship) < 0) return -1;
        if (list_remove(t, entry, h) < 0) return -1;
    }
    return 0;
}

// ship_death.advance(dt). Hooks (each 0, or -1 to abort):
//   fire_blast(entry, sound_ok, rand)  death_cascade._fire_blast
//   fire_final(entry)                  the C final barrage (death_native.h)
//   mark_dead(ship)                    _mark_dead's sequence
//   clear_locks(ship)                  the lock scan
//   remove(ship)                       ship_death._remove
//   ship_equal(a, b)                   1 / 0 / -1 (list.remove's ==)
//   not_in_list()                      list.remove's ValueError; -1
template <class S, class Hooks>
int advance(Table<S>& t, double dt, Hooks& h) {
    if (t.live.empty()) return 0;
    std::vector<EntryPtr<S>> survivors;
    EntryPtr<S> entry;
    for (std::size_t i = 0; i < t.live.size();) {
        entry = t.live[i++];
        if (entry->phase == Phase::Hulk) {
            survivors.push_back(entry);  // a hulk waits for the cap
            continue;
        }
        if (entry->phase == Phase::Throes && entry->cascade != nullptr) {
            const std::shared_ptr<Cascade<S>> c = entry->cascade;
            if (cascade_advance(*entry, c, dt, h) < 0) return -1;
        }
        entry->time_left -= dt;
        if (entry->time_left > 0.0) {
            survivors.push_back(entry);
            continue;
        }
        if (entry->phase == Phase::Throes) {
            if (h.mark_dead(entry->ship) < 0) return -1;
            entry->cascade.reset();  // stop carving; the ship is dead
            if (h.clear_locks(entry->ship) < 0) return -1;
            entry->phase = Phase::Hulk;
            survivors.push_back(entry);
        }
    }
    replace_live(t, std::move(survivors));
    return evict_excess_hulks(t, h);
}  // `entry` (the last walked) released here, after the eviction

}  // namespace dauntless::host::deathwalk
