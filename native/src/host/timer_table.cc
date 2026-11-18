// native/src/host/timer_table.cc
//
// TGTimer._advance (tests/helpers/timer_oracle.py), bit for bit: see
// timer_table.h. On DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "timer_table.h"

namespace dauntless::host::timers {

bool advance(TimerState& s, double abs_time) {
    if (s.done) return false;
    bool fired = false;
    while (abs_time >= s.next_fire) {
        fired = true;
        if (s.delay <= 0) {
            s.done = true;
            return true;
        }
        s.next_fire += s.delay;
    }
    if (s.duration > 0 && abs_time >= s.duration) s.done = true;
    return fired;
}

}  // namespace dauntless::host::timers
