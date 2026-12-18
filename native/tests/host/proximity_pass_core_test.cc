// native/tests/host/proximity_pass_core_test.cc
//
// The proximity pass loop (native App layer Stage 8c, Task 8c.3; spec
// 2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
// sections 2.4 P3 and 3.3): proxpass::run_pass over fake report / run /
// epoch / finish callables. No Python here: the four callables stand in
// for the transform store's pair test and the Python `_run` /
// `_finish_old_way` the host pass calls.
#include <gtest/gtest.h>

#include "proximity_pass_core.h"

#include <cstdint>
#include <set>
#include <string>
#include <vector>

namespace {

using dauntless::host::proxpass::PassResult;
using dauntless::host::proxpass::run_pass;

// A scripted pass: `reported` is what the store reports (rows >= start, in
// order); `handlers` the rows whose run "may have run a handler";
// `touch_at` the row whose handler moves the epoch.
struct Fake {
    std::set<std::uint32_t> reported;
    std::set<std::uint32_t> handlers;
    std::int64_t touch_at = -1;
    std::int64_t fail_run_at = -1;
    bool fail_report = false;
    bool fail_finish = false;
    std::uint64_t epoch = 7;
    std::vector<std::string> log;

    PassResult go(std::uint64_t built = 7) {
        return run_pass(
            built,
            [this](std::size_t start, std::vector<std::uint32_t>& out) {
                log.push_back("report " + std::to_string(start));
                if (fail_report) return false;
                for (std::uint32_t k : reported)
                    if (k >= start) out.push_back(k);
                return true;
            },
            [this](std::uint32_t k) {
                log.push_back("run " + std::to_string(k));
                if (static_cast<std::int64_t>(k) == fail_run_at) return -1;
                if (static_cast<std::int64_t>(k) == touch_at) ++epoch;
                return handlers.count(k) ? 1 : 0;
            },
            [this] { return epoch; },
            [this](std::uint32_t k) {
                log.push_back("finish " + std::to_string(k));
                return !fail_finish;
            });
    }
};

using Log = std::vector<std::string>;

}  // namespace

TEST(ProximityPassCore, NothingReportedMeansNoCallback) {
    Fake f;
    EXPECT_EQ(f.go(), PassResult::kDone);
    EXPECT_EQ(f.log, (Log{"report 0"}));
}

TEST(ProximityPassCore, ARowThatRanNoHandlerIsNotReReported) {
    Fake f;
    f.reported = {2, 5, 9};
    EXPECT_EQ(f.go(), PassResult::kDone);
    EXPECT_EQ(f.log, (Log{"report 0", "run 2", "run 5", "run 9"}));
}

TEST(ProximityPassCore, ReReportsFromKPlusOneAfterAHandlerRan) {
    Fake f;
    f.reported = {2, 5, 9};
    f.handlers = {5};
    EXPECT_EQ(f.go(), PassResult::kDone);
    // Row 5 ran a handler: the rest is re-tested from 6, never from 5 (it
    // would run twice) or 7 (row 6 could have been moved inside).
    EXPECT_EQ(f.log, (Log{"report 0", "run 2", "run 5", "report 6",
                          "run 9"}));
}

TEST(ProximityPassCore, TheReReportReplacesTheRestOfTheList) {
    Fake f;
    // Row 1's handler moves row 4 inside and row 3 out: the re-report is
    // what runs next.
    Fake* p = &f;
    PassResult r = run_pass(
        7,
        [p](std::size_t start, std::vector<std::uint32_t>& out) {
            p->log.push_back("report " + std::to_string(start));
            const std::vector<std::uint32_t> rows =
                start == 0 ? std::vector<std::uint32_t>{1, 3}
                           : std::vector<std::uint32_t>{4};
            for (std::uint32_t k : rows) out.push_back(k);
            return true;
        },
        [p](std::uint32_t k) {
            p->log.push_back("run " + std::to_string(k));
            return k == 1 ? 1 : 0;
        },
        [p] { return p->epoch; },
        [p](std::uint32_t k) {
            p->log.push_back("finish " + std::to_string(k));
            return true;
        });
    EXPECT_EQ(r, PassResult::kDone);
    EXPECT_EQ(f.log, (Log{"report 0", "run 1", "report 2", "run 4"}));
}

TEST(ProximityPassCore, AnEpochMoveFinishesFromThatRowAndStops) {
    Fake f;
    f.reported = {2, 5, 9};
    f.handlers = {5};
    f.touch_at = 5;
    EXPECT_EQ(f.go(), PassResult::kFinished);
    EXPECT_EQ(f.log, (Log{"report 0", "run 2", "run 5", "finish 5"}));
}

TEST(ProximityPassCore, AnEpochMoveWithoutAHandlerIsNotSeenUntilOne) {
    // `run` says no handler ran: the epoch is not read (the Python loop's
    // `continue`), so the next row runs from the same report.
    Fake f;
    f.reported = {2, 5};
    f.touch_at = 2;
    f.handlers = {5};
    EXPECT_EQ(f.go(), PassResult::kFinished);
    EXPECT_EQ(f.log, (Log{"report 0", "run 2", "run 5", "finish 5"}));
}

TEST(ProximityPassCore, TheEpochIsComparedWithTheBuiltOne) {
    Fake f;
    f.reported = {3};
    f.handlers = {3};
    f.epoch = 9;            // already moved past the build's 7
    EXPECT_EQ(f.go(7), PassResult::kFinished);
    EXPECT_EQ(f.log, (Log{"report 0", "run 3", "finish 3"}));
}

TEST(ProximityPassCore, ARunErrorStopsThePass) {
    Fake f;
    f.reported = {2, 5};
    f.fail_run_at = 2;
    EXPECT_EQ(f.go(), PassResult::kError);
    EXPECT_EQ(f.log, (Log{"report 0", "run 2"}));
}

TEST(ProximityPassCore, AReportErrorStopsThePass) {
    Fake f;
    f.fail_report = true;
    EXPECT_EQ(f.go(), PassResult::kError);
    EXPECT_EQ(f.log, (Log{"report 0"}));
}

TEST(ProximityPassCore, AFinishErrorIsAnError) {
    Fake f;
    f.reported = {4};
    f.handlers = {4};
    f.touch_at = 4;
    f.fail_finish = true;
    EXPECT_EQ(f.go(), PassResult::kError);
    EXPECT_EQ(f.log, (Log{"report 0", "run 4", "finish 4"}));
}
