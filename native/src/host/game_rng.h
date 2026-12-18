// native/src/host/game_rng.h
//
// THE game random-number generator: one C stream behind the SDK's
// App.g_kSystemWrapper.GetRandomNumber, drawn by every engine draw in code
// that moves to C (C runtime phase 2, Task 4; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §6 and §10 "C RNG algorithm").
//
// The algorithm is CPython 3.11's random.Random, so GetRandomNumber's own
// sequence for a seed is bit-identical to random.Random(seed).randrange(n):
//   MT19937             Modules/_randommodule.c genrand_uint32
//   seeding             init_by_array over abs(int seed) split into 32-bit
//                       words from the right (random_seed); entropy (624
//                       words) when unseeded, as random.Random() is
//   getrandbits(k)      one word >> (32 - k) for k <= 32; else words least
//                       significant first, the last one shifted (k <= 64
//                       here: our bound, operands beyond 2**64 raise)
//   randbelow(n)        _randbelow_with_getrandbits: k = n.bit_length(),
//                       redraw while r >= n
//   random()            (a * 67108864.0 + b) / 2**53, a = word >> 5,
//                       b = word >> 6
//   uniform(a, b)       a + (b - a) * random()
//   gauss(mu, sigma)    Random.gauss: Box-Muller, the second value cached
//                       (reseeding and setstate clear / restore it)
// The float maths must round as Python's: game_rng.cc is on the exact-FP
// list in CMakeLists.txt (-ffp-contract=off) and the clang pragma below
// holds it for any other includer.
//
// ONE process-wide Stream (game_stream()), used with the GIL held, by any
// thread holding it (as random.Random was); game_stream() and
// get_random_number() check it in Debug (DAUNTLESS_REQUIRE_GIL, gil_guard.h). The presentation generator P
// (presentation_rng.h) stays separate: inside a presentation scope (its
// depth is per thread, in C) get_random_number answers from P.
//
// Python bindings (install). Every one but rng_state refuses off the main
// thread FIRST, before its argument's conversion: RuntimeError "<binding>:
// off the main thread; nothing was written" (CPA-53; the hygiene phase's slice
// 1.1): GetRandomNumber and SetRandomSeed are App.py's, so a mod's thread
// reaches them, and an off-main draw would shift the seeded stream. The C
// callers below keep no check of their own.
//   rng_get_random_number(n)  GetRandomNumber (App._SystemWrapper's method
//                             IS this builtin): in a P scope P's rand(n);
//                             n <= 0 -> 0 (no draw); else randrange(int(n))
//   rng_randrange(n)          random.Random.randrange(n), one int argument
//   rng_choice_index(n)       the index random.Random.choice draws for a
//                             sequence of length n (IndexError for n <= 0)
//   rng_uniform(a, b)         random.Random.uniform
//   rng_gauss(mu, sigma)      random.Random.gauss
//   rng_seed(seed)            None (entropy) or an int; SetRandomSeed maps
//                             random.seed's other seed types to these
//   rng_state() -> bytes      an opaque snapshot (tests: did it move)
//   rng_setstate(bytes)       restore a snapshot (ValueError if malformed)
#pragma once

#include <Python.h>

#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace dauntless::rng {

class Stream {
public:
    static constexpr int kN = 624;
    static constexpr int kM = 397;

    Stream() { seed_words({0u}); }

    // init_by_array (CPython's, key words least significant first).
    void seed_words(const std::vector<std::uint32_t>& key) {
        init_genrand(19650218u);
        std::size_t i = 1, j = 0;
        const std::size_t len = key.empty() ? 1 : key.size();
        for (std::size_t k = (kN > len ? kN : len); k; --k) {
            const std::uint32_t kj = key.empty() ? 0u : key[j];
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1664525u)) + kj +
                     static_cast<std::uint32_t>(j);
            ++i;
            ++j;
            if (i >= kN) {
                mt_[0] = mt_[kN - 1];
                i = 1;
            }
            if (j >= len) j = 0;
        }
        for (std::size_t k = kN - 1; k; --k) {
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1566083941u)) -
                     static_cast<std::uint32_t>(i);
            ++i;
            if (i >= kN) {
                mt_[0] = mt_[kN - 1];
                i = 1;
            }
        }
        mt_[0] = 0x80000000u;
        gauss_valid_ = false;
        gauss_next_ = 0.0;
    }

    std::uint32_t next_u32() {
        static constexpr std::uint32_t kMag01[2] = {0x0u, 0x9908b0dfu};
        constexpr std::uint32_t kUpper = 0x80000000u, kLower = 0x7fffffffu;
        std::uint32_t y;
        if (index_ >= kN) {
            int kk = 0;
            for (; kk < kN - kM; ++kk) {
                y = (mt_[kk] & kUpper) | (mt_[kk + 1] & kLower);
                mt_[kk] = mt_[kk + kM] ^ (y >> 1) ^ kMag01[y & 0x1u];
            }
            for (; kk < kN - 1; ++kk) {
                y = (mt_[kk] & kUpper) | (mt_[kk + 1] & kLower);
                mt_[kk] = mt_[kk + (kM - kN)] ^ (y >> 1) ^ kMag01[y & 0x1u];
            }
            y = (mt_[kN - 1] & kUpper) | (mt_[0] & kLower);
            mt_[kN - 1] = mt_[kM - 1] ^ (y >> 1) ^ kMag01[y & 0x1u];
            index_ = 0;
        }
        y = mt_[index_++];
        y ^= (y >> 11);
        y ^= (y << 7) & 0x9d2c5680u;
        y ^= (y << 15) & 0xefc60000u;
        y ^= (y >> 18);
        return y;
    }

    // getrandbits(k), 1 <= k <= 64.
    std::uint64_t getrandbits(int k) {
        if (k <= 32) return next_u32() >> (32 - k);
        const std::uint64_t lo = next_u32();
        const std::uint64_t hi = next_u32() >> (64 - k);
        return lo | (hi << 32);
    }

    // _randbelow_with_getrandbits(n), n > 0.
    std::uint64_t randbelow(std::uint64_t n) {
        int k = 0;
        for (std::uint64_t v = n; v; v >>= 1) ++k;
        std::uint64_t r = getrandbits(k);
        while (r >= n) r = getrandbits(k);
        return r;
    }

    double random() {
        const std::uint32_t a = next_u32() >> 5, b = next_u32() >> 6;
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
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
        double z;
        if (gauss_valid_) {
            z = gauss_next_;
            gauss_valid_ = false;
        } else {
            const double x2pi = random() * (2.0 * 3.141592653589793);
            const double g2rad = std::sqrt(-2.0 * std::log(1.0 - random()));
            // Python's math.cos and math.sin are two separate libm calls;
            // clang fuses cos(x) and sin(x) of one x into one sincos call
            // (__sincos_stret) at -O2. Reading x through a volatile keeps
            // them two calls. Guard: test_game_rng.py's
            // test_state_is_cpythons_state_draw_for_draw and
            // test_uniform_gauss_and_choice_are_cpython_interleaved.
            const volatile double x = x2pi;
            z = std::cos(x) * g2rad;
            gauss_next_ = std::sin(x) * g2rad;
            gauss_valid_ = true;
        }
        return mu + z * sigma;
    }

    // The snapshot (rng_state's bytes): 624 words, the index, the gauss
    // cache, little-endian.
    static constexpr std::size_t kStateBytes = kN * 4 + 4 + 1 + 8;
    std::vector<unsigned char> state() const;
    bool set_state(const unsigned char* p, std::size_t n);
    // random.Random.setstate(state) for a getstate() value: (3, the 624
    // words and the index as a 625-tuple of ints, gauss_next or None).
    // 0, or -1 with CPython's error (ValueError: another version, the wrong
    // size, an index outside 0..624; TypeError: not a tuple) and the stream
    // unchanged. A word is truncated to 32 bits, as CPython's is. (The
    // shuttle service's private stream copies a random.Random this way:
    // shuttle_native.h.)
    int set_getstate(PyObject* state);

private:
    void init_genrand(std::uint32_t s) {
        mt_[0] = s;
        for (int i = 1; i < kN; ++i) {
            mt_[i] = 1812433253u * (mt_[i - 1] ^ (mt_[i - 1] >> 30)) +
                     static_cast<std::uint32_t>(i);
        }
        index_ = kN;
    }

    std::array<std::uint32_t, kN> mt_{};
    int index_ = kN;
    bool gauss_valid_ = false;
    double gauss_next_ = 0.0;
};

// The one game stream (entropy-seeded on first use).
Stream& game_stream();

// random.Random() / seed(None): 624 words of entropy into init_by_array
// (a private stream seeded as an unseeded random.Random is: shuttle_native).
void seed_from_entropy(Stream& s);

// GetRandomNumber for native callers (the native FireScript pick): the
// binding rng_get_random_number(n) without its main-thread check. A new
// reference, or null with a Python error.
PyObject* get_random_number(PyObject* n);

// rng_randrange(n) and rng_gauss(mu, sigma) for native callers
// (ObjectClass.GetRandomPointOnModel; checkpoint A sweep A8c-3, H4): the
// bindings' bodies, argument rules and errors included (not their
// main-thread check). A new reference, or null with a Python error.
PyObject* randrange_object(PyObject* n);
PyObject* gauss_object(PyObject* const* args, Py_ssize_t nargs);

// Add the bindings to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::rng
