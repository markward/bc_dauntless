// native/src/host/proximity_pass_core.h
//
// The proximity pass's reported-row loop (native App layer Stage 8c, Task
// 8c.3; spec docs/superpowers/specs/2026-11-18-native-app-stage8-timers-
// timeslice-proximity-design.md section 2.4 P3; our design), as a template
// over four callables so it is testable without Python
// (native/tests/host/proximity_pass_core_test.cc). The host pass
// (proximity_pass.cc) instantiates it with the transform store's pair test
// and the Python `_run` / `_finish_old_way` of engine/appc/proximity_table.py.
//
//   report(start, out) -> bool   append the rows >= start that could fire,
//                                 in order (false: an error is set)
//   run(k)             -> int    row k through Python: 1 a handler may have
//                                 run, 0 none did, -1 an error
//   epoch()            -> uint64 the proximity epoch now
//   finish(k)          -> bool   the rest of the pass the old way, from row
//                                 k (false: an error)
//
// Row k runs; if no handler can have run, the next reported row follows.
// If one may have, and the epoch moved since the build (`built`), the pass
// finishes the old way from k and stops; otherwise the rest is re-tested
// from k + 1 (whatever the handler moved or re-armed) and the pass goes on
// from that report. Exactly engine/appc/proximity_table.py's former
// `evaluate` loop (its frozen copy, retired at Stage 8.end, lives on as
// tests/fixtures/proximity_pass_vectors.json.gz).
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace dauntless::host::proxpass {

enum class PassResult {
    kDone,      // every reported row ran
    kFinished,  // the epoch moved: finished the old way
    kError,     // a callable failed; the pass stopped there
};

template <class Report, class Run, class Epoch, class Finish>
PassResult run_pass(std::uint64_t built, Report&& report, Run&& run,
                    Epoch&& epoch, Finish&& finish) {
    std::vector<std::uint32_t> todo;
    if (!report(std::size_t{0}, todo)) return PassResult::kError;
    std::size_t i = 0;
    while (i < todo.size()) {
        const std::uint32_t k = todo[i++];
        const int ran = run(k);
        if (ran < 0) return PassResult::kError;
        if (ran == 0) continue;
        if (epoch() != built)
            return finish(k) ? PassResult::kFinished : PassResult::kError;
        // A handler ran: whatever it moved or re-armed, test the rest again.
        todo.clear();
        if (!report(static_cast<std::size_t>(k) + 1, todo))
            return PassResult::kError;
        i = 0;
    }
    return PassResult::kDone;
}

}  // namespace dauntless::host::proxpass
