// native/src/host/presentation_rng_core.h
//
// The presentation generator P's Python-free core (native App layer Stage
// 9+10 Task D1; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
// design.md §7.2 D1). Decision 3 (Mark, 2026-11-18): P is RE-SEQUENCED with
// a simple native generator, not a bit-exact MT19937 port; P is presentation
// only, so no gameplay draw moves. Tested without Python by
// native/tests/host/presentation_rng_test.cc; presentation_rng.{h,cc} wrap
// it with the Python bindings, the one process-wide instance and the
// test-only draw log.
//
//   seed(s)        splitmix64 from `s` fills the xoshiro256** state (our
//                  design); clears the gauss cache; a script restarts at its
//                  first value (ScriptedP.seed's `i = 0`)
//   below(n)       an unbiased draw in [0, n), n > 0 (rejection: the low
//                  2^64 mod n outputs are redrawn; our design)
//   rand(n)        GetRandomNumber's semantics: 0 for n <= 0 (no draw), else
//                  below(n)
//   random()       53 bits in [0, 1)
//   uniform(a, b)  a + (b - a) * random()   (Python's formula)
//   gauss(mu, s)   Python's Random.gauss: Box-Muller with the second value
//                  cached (the formula, not the stream)
//   randrange(...) Python 3.11's argument rules on int64 operands (the
//                  binding converts and raises the Range codes as Python's
//                  errors); the draw is below(count)
//
// THE SCRIPT (test-only): while set, each draw takes the next value of a
// fixed cycle instead of the generator, mapped exactly as
// tests/helpers/hit_present_corpus.ScriptedP maps it (the R9 / R10 vectors
// were recorded with that class: the mapping IS the contract):
//   rand(n) / randrange(n)    v mod n         (Python's floor modulo)
//   randrange(a, b, s)        a + (v mod count) * s
//   random()                  (v mod 1000) / 1000.0
//   uniform(a, b)             a + (b - a) * ((v mod 1000) / 1000.0)
//   gauss(mu, sigma)          mu + sigma * ((v mod 1000) / 500.0 - 1.0)
// gauss takes ONE value and leaves the cache alone (ScriptedP has none).
//
// The arithmetic must round as Python's does (the script's outcomes are
// compared with ScriptedP's): presentation_rng.cc is on the exact-FP list
// (no contracted multiply-add); here the clang pragma holds it for any other
// includer (the gtest).
#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <utility>
#include <vector>

namespace dauntless::host::presrng {

// randrange's outcome: kOk, or which of Python's errors it raises.
enum class Range {
    kOk,
    kMissingStop,     // TypeError  'Missing a non-None stop argument'
    kEmptyNoStop,     // ValueError 'empty range for randrange()'   (n <= 0)
    kEmptyUnitStep,   // ValueError 'empty range for randrange() (a, b, w)'
    kZeroStep,        // ValueError 'zero step for randrange()'
    kEmpty,           // ValueError 'empty range for randrange()'   (count <= 0)
};

// "Did it move" (state()): the generator words, the gauss cache, and the
// script position (-1 with no script).
struct State {
    std::array<std::uint64_t, 4> s{};
    bool gauss_valid = false;
    std::uint64_t gauss_bits = 0;
    std::int64_t script_pos = -1;
    bool operator==(const State&) const = default;
};

class Generator {
public:
    static constexpr std::uint64_t kDefaultSeed = 0x9E5E17;  // PRESENTATION_SEED

    explicit Generator(std::uint64_t seed_value = kDefaultSeed) { seed(seed_value); }

    void seed(std::uint64_t x) {
        for (std::uint64_t& w : s_) {
            x += 0x9E3779B97F4A7C15ull;
            std::uint64_t z = x;
            z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
            z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
            w = z ^ (z >> 31);
        }
        gauss_valid_ = false;
        gauss_next_ = 0.0;
        script_pos_ = 0;
    }

    std::uint64_t next_u64() {
        const std::uint64_t result = rotl(s_[1] * 5, 7) * 9;
        const std::uint64_t t = s_[1] << 17;
        s_[2] ^= s_[0];
        s_[3] ^= s_[1];
        s_[1] ^= s_[2];
        s_[0] ^= s_[3];
        s_[2] ^= t;
        s_[3] = rotl(s_[3], 45);
        return result;
    }

    std::uint64_t below(std::uint64_t n) {
        const std::uint64_t threshold = (0 - n) % n;   // 2^64 mod n
        for (;;) {
            const std::uint64_t r = next_u64();
            if (r >= threshold) return r % n;
        }
    }

    std::int64_t rand(std::int64_t n) {
        if (n <= 0) return 0;
        if (scripted()) return static_cast<std::int64_t>(fmod(next_value(), static_cast<std::uint64_t>(n)));
        return static_cast<std::int64_t>(below(static_cast<std::uint64_t>(n)));
    }

    double random() {
        if (scripted()) return mapped_unit(next_value());
        return static_cast<double>(next_u64() >> 11) * (1.0 / 9007199254740992.0);
    }

    double uniform(double a, double b) {
#if defined(__clang__)
#pragma clang fp contract(off)
#endif
        return a + (b - a) * random();
    }

    double gauss(double mu, double sigma) {
#if defined(__clang__)
#pragma clang fp contract(off)
#endif
        if (scripted()) {
            const double u = static_cast<double>(fmod(next_value(), 1000));
            return mu + sigma * (u / 500.0 - 1.0);
        }
        double z;
        if (gauss_valid_) {
            z = gauss_next_;
            gauss_valid_ = false;
        } else {
            const double x2pi = random() * 6.283185307179586;  // TWOPI
            const double g2rad = std::sqrt(-2.0 * std::log(1.0 - random()));
            z = std::cos(x2pi) * g2rad;
            gauss_next_ = std::sin(x2pi) * g2rad;
            gauss_valid_ = true;
        }
        return mu + z * sigma;
    }

    // Python's Random.randrange(start[, stop[, step]]) on int64 operands.
    // `has_stop` false: randrange(start) (stop None); `step_default`: the
    // step argument absent (or the int 1 object: Python's `is _ONE`).
    Range randrange(std::int64_t start, bool has_stop, std::int64_t stop,
                    bool step_default, std::int64_t* out, std::int64_t step = 1) {
        if (!has_stop) {
            if (!step_default) return Range::kMissingStop;
            if (start <= 0) return Range::kEmptyNoStop;
            *out = rand(start);
            return Range::kOk;
        }
        if (step_default) step = 1;
        // count = len(range(start, stop, step)), exact in uint64 (the true
        // width is below 2^64 for int64 operands)
        std::uint64_t count;
        if (step == 1) {
            if (stop <= start) return Range::kEmptyUnitStep;
            count = static_cast<std::uint64_t>(stop) - static_cast<std::uint64_t>(start);
        } else if (step > 0) {
            if (stop <= start) return Range::kEmpty;
            const std::uint64_t width =
                static_cast<std::uint64_t>(stop) - static_cast<std::uint64_t>(start);
            count = (width - 1) / static_cast<std::uint64_t>(step) + 1;
        } else if (step < 0) {
            if (stop >= start) return Range::kEmpty;
            const std::uint64_t width =
                static_cast<std::uint64_t>(start) - static_cast<std::uint64_t>(stop);
            const std::uint64_t mag = static_cast<std::uint64_t>(-(step + 1)) + 1;
            count = (width - 1) / mag + 1;
        } else {
            return Range::kZeroStep;
        }
        const std::uint64_t k = scripted() ? fmod(next_value(), count) : below(count);
        // start + step * k, in range by construction: wrapping uint64 sums
        *out = static_cast<std::int64_t>(static_cast<std::uint64_t>(start) +
                                         static_cast<std::uint64_t>(step) * k);
        return Range::kOk;
    }

    // The test-only script (the header). `values` must not be empty.
    void set_script(std::vector<std::int64_t> values) {
        script_ = std::move(values);
        script_pos_ = 0;
    }
    void clear_script() {
        script_.clear();
        script_pos_ = 0;
    }
    bool scripted() const { return !script_.empty(); }
    const std::vector<std::int64_t>& script() const { return script_; }

    State state() const {
        State st;
        st.s = s_;
        st.gauss_valid = gauss_valid_;
        std::uint64_t bits = 0;
        static_assert(sizeof(bits) == sizeof(gauss_next_));
        std::memcpy(&bits, &gauss_next_, sizeof(bits));
        st.gauss_bits = gauss_valid_ ? bits : 0;
        st.script_pos = scripted() ? static_cast<std::int64_t>(script_pos_) : -1;
        return st;
    }

private:
    static std::uint64_t rotl(std::uint64_t x, int k) { return (x << k) | (x >> (64 - k)); }

    // Python's v % n for n > 0 (floor modulo: never negative).
    static std::uint64_t fmod(std::int64_t v, std::uint64_t n) {
        if (v >= 0) return static_cast<std::uint64_t>(v) % n;
        const std::uint64_t k = static_cast<std::uint64_t>(-(v + 1));   // -v - 1 >= 0
        return n - 1 - (k % n);
    }

    static double mapped_unit(std::int64_t v) {
        return static_cast<double>(fmod(v, 1000)) / 1000.0;
    }

    std::int64_t next_value() {
        const std::int64_t v = script_[script_pos_ % script_.size()];
        ++script_pos_;
        return v;
    }

    std::array<std::uint64_t, 4> s_{};
    bool gauss_valid_ = false;
    double gauss_next_ = 0.0;
    std::vector<std::int64_t> script_;
    std::size_t script_pos_ = 0;
};

}  // namespace dauntless::host::presrng
