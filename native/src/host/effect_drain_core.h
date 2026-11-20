// native/src/host/effect_drain_core.h
//
// The combat effect drain's state and rules, Python-free (native App layer
// Stage 9+10 Task D4; spec docs/superpowers/specs/2026-11-19-native-app-
// stage9-10-design.md §7.2 D4). The behavioural contract is R8
// (tests/fixtures/effect_drain_vectors.json.gz, recorded from the deleted
// Python bodies effect_queue.deferring / _close / _end_session /
// session_ended / reset / flush / _drain); native/tests/host/
// effect_drain_test.cc pins each rule here over fakes. The CPython side
// (taking and resolving a batch, the gone rule's reads, the delivery call
// under the "delivery" native context, the error capture and report) is
// effect_drain.cc.
//
// THE STATE (the deleted module globals, one for one): depth (open
// scopes), sessions (open native-session deferrals), draining (a flush is
// delivering), boundary (the delivering flush is a boundary), held (damage
// entries a non-boundary flush set aside), errors (the outermost flush's
// delivery Exceptions), epoch (bumped by reset: a scope or session opened
// before it is gone), counts.
//
// THE DRAIN (`_drain`): take a batch -- its kernel handles resolved before
// any delivery -- and per entry, in order:
//   epoch moved (a delivery reset the queue)  -> return: the rest of the
//                                                batch is dropped
//   resolve failed (a freed row)              -> skipped_gone
//   a damage kind on a non-boundary flush     -> held
//   a damage kind whose subject is gone       -> skipped_gone, else damage
//                                                counted
//   a stage, radiation or cloak kind whose    -> skipped_gone
//   subject is gone
//   delivered counted; the delivery: an Exception it raises is collected
//   (failed counted) and the drain goes on; anything else (a
//   BaseException, or an error the binding could not capture) returns at
//   once, the rest of the batch dropped.
// until a take comes back empty. The previous batch is released only once
// the next has been taken and resolved (Python reassigned its list then).
//
// THE FLUSH (`flush`): inside a delivery (draining) a nested drain --
// what was appended since the outer drain took its batch, delivered there
// and then, its errors the outer flush's. Otherwise the outermost: draining
// set, boundary as asked, errors emptied; drain; then always (Python's
// finally) draining cleared, boundary back to true, the errors and the
// held taken, the held put back in order if the epoch did not move; a
// drain error propagates (the collected errors dropped), else any
// collected errors are reported (strict: the first raised with the rest
// noted; else logged) by the binding. An empty queue outside a delivery is
// a no-op (it would deliver nothing and hold nothing).
//
// No reference into the state or a batch is held across a hook that can
// run Python: the batch is the drain's local; held and errors are moved out
// before anything is re-posted or reported. Ops and Err are value types
// (the binding's own references; the tests' labels): releasing one may run
// Python in the binding, and happens only where the deleted Python released
// it, or later.
#pragma once

#include <cstdint>
#include <utility>
#include <vector>

#include "combat_effect_queue.h"

namespace dauntless::host::effectdrain {

// The kind families: effect_queue.py's DAMAGE_KINDS, STAGE_KINDS,
// NEBULA_KINDS, RADIATION_KINDS, CLOAK_KINDS and _SUBSYSTEM_SUBJECT_KINDS
// are read from these (effect_kind_families), never kept twice.
constexpr bool is_damage(EffectKind k) {
    return k >= EffectKind::COND_WATCH && k <= EffectKind::WEAPON_HIT;
}
constexpr bool is_stage(EffectKind k) {
    return k >= EffectKind::SHIELD_CROSS && k <= EffectKind::REPAIR_DONE;
}
constexpr bool is_nebula(EffectKind k) {
    return k >= EffectKind::NEB_ENTER && k <= EffectKind::NEB_RESTORE;
}
constexpr bool is_radiation(EffectKind k) { return k == EffectKind::RAD_ENV; }
constexpr bool is_cloak(EffectKind k) {
    return k >= EffectKind::CLOAK_BEGIN && k <= EffectKind::DEF_LOG;
}
// The kinds THE GONE-OBJECT RULE reads (the nebula and weapon kinds are
// never skipped for a deleted subject).
constexpr bool gone_checked(EffectKind k) {
    return is_damage(k) || is_stage(k) || is_radiation(k) || is_cloak(k);
}
// The kinds whose first operand is a subsystem: the gone rule reads its
// ship.
constexpr bool is_subsystem_subject(EffectKind k) {
    return is_stage(k) || k == EffectKind::COND_WATCH || k == EffectKind::SUBSYS_EVENT ||
           k == EffectKind::REPAIR_ADD || k == EffectKind::CLOAK_BEGIN ||
           k == EffectKind::DECLOAK_BEGIN;
}

struct Counts {
    std::int64_t delivered = 0;
    std::int64_t skipped_gone = 0;
    std::int64_t failed = 0;
    std::int64_t damage = 0;
};

template <class Ops, class Err>
struct State {
    int depth = 0;
    int sessions = 0;
    bool draining = false;
    bool boundary = true;
    std::uint64_t epoch = 0;
    std::vector<std::pair<EffectKind, Ops>> held;
    std::vector<std::pair<EffectKind, Err>> errors;
    Counts counts;
};

// A taken entry: `resolved` false when a kernel handle named no live row.
template <class Ops>
struct Item {
    EffectKind kind = EffectKind::FIRE_SOUND;
    bool resolved = true;
    Ops ops{};
};

// deferring(): a producer appends rather than acts.
template <class O, class E>
bool deferring(const State<O, E>& s) {
    return s.sessions > 0 || (s.depth > 0 && !s.draining);
}

// scope()'s entry: the epoch it opened at.
template <class O, class E>
std::uint64_t scope_enter(State<O, E>& s) {
    const std::uint64_t epoch = s.epoch;
    ++s.depth;
    return epoch;
}

// _close(epoch): true when it was the outermost (a scope a reset closed is
// already gone: false).
template <class O, class E>
bool scope_exit(State<O, E>& s, std::uint64_t epoch) {
    if (epoch != s.epoch) return false;
    --s.depth;
    return s.depth == 0;
}

// session()'s entry (the caller checked that nothing defers).
template <class O, class E>
std::uint64_t session_enter(State<O, E>& s) {
    const std::uint64_t epoch = s.epoch;
    ++s.sessions;
    return epoch;
}

// _end_session(epoch): false when a reset closed it already.
template <class O, class E>
bool session_exit(State<O, E>& s, std::uint64_t epoch) {
    if (epoch != s.epoch) return false;
    --s.sessions;
    return true;
}

// reset(): every scope and session closed, the held dropped, the epoch
// moved, the counts zeroed, the queue cleared (h.clear_queue()). The held
// are released last (a release may run Python in the binding).
template <class O, class E, class H>
void reset(State<O, E>& s, H& h) {
    s.depth = 0;
    s.sessions = 0;
    s.draining = false;
    s.boundary = true;
    std::vector<std::pair<EffectKind, O>> dropped;
    dropped.swap(s.held);
    ++s.epoch;
    s.counts = Counts{};
    h.clear_queue();
}

// _drain: 0, or -1 with the binding's error pending.
//
// Hooks: take(std::vector<Item<O>>&) -> 0 / -1; gone(kind, ops) -> 1 / 0 /
// -1; deliver(kind, ops) -> 0 / -1; catch_exception(E*) -> true when the
// pending error is an Exception (taken into *E), false when it must
// propagate.
template <class O, class E, class H>
int drain(State<O, E>& s, H& h) {
    const std::uint64_t epoch = s.epoch;
    std::vector<Item<O>> batch;
    for (;;) {
        std::vector<Item<O>> next;
        if (h.take(next) < 0) return -1;
        if (next.empty()) return 0;
        batch.swap(next);   // the previous batch released with `next`
        next.clear();
        for (Item<O>& it : batch) {
            if (s.epoch != epoch) return 0;
            if (!it.resolved) {
                ++s.counts.skipped_gone;
                continue;
            }
            const EffectKind k = it.kind;
            if (is_damage(k) && !s.boundary) {
                s.held.emplace_back(k, std::move(it.ops));   // for the next boundary
                continue;
            }
            if (gone_checked(k)) {
                const int g = h.gone(k, it.ops);
                if (g < 0) return -1;
                if (g == 1) {
                    ++s.counts.skipped_gone;
                    continue;
                }
                if (is_damage(k)) ++s.counts.damage;
            }
            ++s.counts.delivered;
            if (h.deliver(k, it.ops) < 0) {
                E err{};
                if (!h.catch_exception(&err)) return -1;
                ++s.counts.failed;
                s.errors.emplace_back(k, std::move(err));
            }
        }
    }
}

// flush(boundary): 0, or -1 with the binding's error pending (a drain
// error, or the report's: h.report(errors) -> 0 / -1, called only with
// errors). Hooks: drain's, queue_empty(), repost(kind, O&&), report.
template <class O, class E, class H>
int flush(State<O, E>& s, H& h, bool boundary) {
    if (s.draining) return drain(s, h);
    // An empty queue is a no-op only with no errors left over: after a
    // reset() inside a delivery (draining cleared) Python's flush was a new
    // outermost one and dropped the outer batch's errors (D4 review Minor 2).
    if (h.queue_empty() && s.errors.empty()) return 0;
    s.draining = true;
    s.boundary = boundary;
    {
        std::vector<std::pair<EffectKind, E>> stale;
        stale.swap(s.errors);
    }
    const std::uint64_t epoch = s.epoch;
    const int rc = drain(s, h);
    // finally
    s.draining = false;
    s.boundary = true;
    std::vector<std::pair<EffectKind, E>> errors;
    errors.swap(s.errors);
    std::vector<std::pair<EffectKind, O>> held;
    held.swap(s.held);
    if (epoch == s.epoch)
        for (auto& [k, ops] : held) h.repost(k, std::move(ops));
    if (rc < 0) return -1;
    if (errors.empty()) return 0;
    return h.report(std::move(errors));
}

// session_ended(): deliver what was appended, now, unless something still
// defers (a non-boundary flush).
template <class O, class E, class H>
int session_ended(State<O, E>& s, H& h) {
    if (deferring(s)) return 0;
    return flush(s, h, false);
}

}  // namespace dauntless::host::effectdrain
