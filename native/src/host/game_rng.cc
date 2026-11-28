// native/src/host/game_rng.cc -- see game_rng.h.
#include "game_rng.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <cstring>
#include <random>

#include "gil_guard.h"
#include "presentation_rng.h"
#include "store_offmain.h"  // the main-thread test

namespace dauntless::rng {

std::vector<unsigned char> Stream::state() const {
    std::vector<unsigned char> out(kStateBytes);
    unsigned char* p = out.data();
    auto put32 = [&p](std::uint32_t v) {
        for (int b = 0; b < 4; ++b) *p++ = static_cast<unsigned char>(v >> (8 * b));
    };
    for (const std::uint32_t w : mt_) put32(w);
    put32(static_cast<std::uint32_t>(index_));
    *p++ = gauss_valid_ ? 1 : 0;
    // No cached value reads 0.0 (random.Random's gauss_next None), so two
    // streams in the same state give the same bytes.
    const double g = gauss_valid_ ? gauss_next_ : 0.0;
    std::uint64_t bits;
    std::memcpy(&bits, &g, sizeof bits);
    for (int b = 0; b < 8; ++b) *p++ = static_cast<unsigned char>(bits >> (8 * b));
    return out;
}

bool Stream::set_state(const unsigned char* p, std::size_t n) {
    if (n != kStateBytes) return false;
    auto get32 = [&p]() {
        std::uint32_t v = 0;
        for (int b = 0; b < 4; ++b) v |= static_cast<std::uint32_t>(*p++) << (8 * b);
        return v;
    };
    std::array<std::uint32_t, kN> mt;
    for (std::uint32_t& w : mt) w = get32();
    const std::uint32_t index = get32();
    const unsigned char valid = *p++;
    std::uint64_t bits = 0;
    for (int b = 0; b < 8; ++b) bits |= static_cast<std::uint64_t>(*p++) << (8 * b);
    if (index > static_cast<std::uint32_t>(kN) || valid > 1) return false;
    mt_ = mt;
    index_ = static_cast<int>(index);
    gauss_valid_ = valid == 1;
    std::memcpy(&gauss_next_, &bits, sizeof bits);
    return true;
}

// CPython 3.11 random_setstate + Random.setstate (Lib/random.py): the
// version first, then the internal tuple, then gauss_next. Built into a
// snapshot first, so a bad state leaves the stream as it was.
int Stream::set_getstate(PyObject* state) {
    if (!PyTuple_Check(state) || PyTuple_GET_SIZE(state) != 3) {
        PyErr_SetString(PyExc_TypeError,
                        "set_getstate(state): a random.Random.getstate() 3-tuple");
        return -1;
    }
    PyObject* version = PyTuple_GET_ITEM(state, 0);
    const long v = PyLong_Check(version) ? PyLong_AsLong(version) : -1;
    if (v == -1 && PyErr_Occurred()) return -1;
    if (v != 3) {
        PyErr_Format(PyExc_ValueError,
                     "state with version %R passed to Random.setstate() of version 3", version);
        return -1;
    }
    PyObject* internal = PyTuple_GET_ITEM(state, 1);
    if (!PyTuple_Check(internal)) {
        PyErr_SetString(PyExc_TypeError, "state vector must be a tuple");
        return -1;
    }
    if (PyTuple_GET_SIZE(internal) != kN + 1) {
        PyErr_SetString(PyExc_ValueError, "state vector is the wrong size");
        return -1;
    }
    std::array<std::uint32_t, kN> mt;
    for (int i = 0; i < kN; ++i) {
        const unsigned long w = PyLong_AsUnsignedLong(PyTuple_GET_ITEM(internal, i));
        if (w == static_cast<unsigned long>(-1) && PyErr_Occurred()) return -1;
        mt[static_cast<std::size_t>(i)] = static_cast<std::uint32_t>(w);
    }
    const Py_ssize_t index = PyLong_AsSsize_t(PyTuple_GET_ITEM(internal, kN));
    if (index == -1 && PyErr_Occurred()) return -1;
    if (index < 0 || index > kN) {
        PyErr_SetString(PyExc_ValueError, "invalid state");
        return -1;
    }
    PyObject* gauss = PyTuple_GET_ITEM(state, 2);
    double g = 0.0;
    if (gauss != Py_None) {
        g = PyFloat_AsDouble(gauss);
        if (g == -1.0 && PyErr_Occurred()) return -1;
    }
    mt_ = mt;
    index_ = static_cast<int>(index);
    gauss_valid_ = gauss != Py_None;
    gauss_next_ = g;
    return 0;
}

void seed_from_entropy(Stream& s) {
    std::random_device dev;
    std::vector<std::uint32_t> key(Stream::kN);
    for (std::uint32_t& w : key) w = static_cast<std::uint32_t>(dev());
    s.seed_words(key);
}

namespace {
namespace cxx_errors = ::dauntless::host::cxx_errors;  // THE GUARD (cxx_errors.h)

// A new reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_;
};

PyObject* g_zero = nullptr;

int intern() {
    if (g_zero != nullptr) return 0;
    g_zero = PyLong_FromLong(0);
    return g_zero == nullptr ? -1 : 0;
}

// A positive Python int as a uint64 (1 <= n < 2**64); OverflowError beyond
// (our bound: CPython draws any size).
int positive_u64(PyObject* i, const char* who, std::uint64_t* out) {
    const unsigned long long v = PyLong_AsUnsignedLongLong(i);
    if (v == static_cast<unsigned long long>(-1) && PyErr_Occurred()) {
        if (PyErr_ExceptionMatches(PyExc_OverflowError)) {
            PyErr_Format(PyExc_OverflowError, "%s: n beyond 2**64", who);
        }
        return -1;
    }
    *out = static_cast<std::uint64_t>(v);
    return 0;
}

// randrange(i) for a Python int i: _randbelow(i) for i > 0, else Python's
// ValueError.
PyObject* randrange_int(PyObject* i) {
    const int pos = PyObject_RichCompareBool(i, g_zero, Py_GT);
    if (pos < 0) return nullptr;
    if (!pos) {
        PyErr_SetString(PyExc_ValueError, "empty range for randrange()");
        return nullptr;
    }
    std::uint64_t n;
    if (positive_u64(i, "randrange", &n) < 0) return nullptr;
    return PyLong_FromUnsignedLongLong(game_stream().randbelow(n));
}

// THE MAIN-THREAD RULE for a door (CPA-53; the hygiene phase's slice 1.1):
// the first statement, before its arity check and any conversion. False
// with RuntimeError "<door>: off the main thread (the main thread)" off it.
// GetRandomNumber and SetRandomSeed are bound into App.py, so a mod's
// thread reaches them: an off-main draw would silently shift the seeded
// game stream. The C callers (randrange_object, gauss_object,
// get_random_number) are not doors and keep no check of their own.
bool main_first(const char* door) {
    const int main = ::dauntless::host::store_offmain::on_main_thread();
    if (main < 0) return false;
    if (main == 0) {
        PyErr_Format(PyExc_RuntimeError, "%s: off the main thread (the main thread)", door);
        return false;
    }
    return true;
}

PyObject* get_random_number_fn(PyObject*, PyObject* n) {
    if (!main_first("rng_get_random_number")) return nullptr;
    return get_random_number(n);
}

// randrange(n), Python 3.11's argument rules for one argument: index, else
// int() with its deprecation warning (or ValueError for a non-integral).
PyObject* randrange_draw(PyObject* n) {
    if (intern() < 0) return nullptr;
    PyObject* i = PyNumber_Index(n);
    if (i == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError)) return nullptr;
        PyErr_Clear();
        i = PyNumber_Long(n);
        if (i == nullptr) return nullptr;
        Ref held(i);
        const int ne = PyObject_RichCompareBool(i, n, Py_NE);
        if (ne < 0) return nullptr;
        if (ne) {
            if (PyErr_WarnEx(PyExc_DeprecationWarning,
                             "randrange() will raise TypeError in the future", 1) < 0) {
                return nullptr;
            }
            PyErr_SetString(PyExc_ValueError, "non-integer arg 1 for randrange()");
            return nullptr;
        }
        if (PyErr_WarnEx(PyExc_DeprecationWarning,
                         "non-integer arguments to randrange() have been deprecated "
                         "since Python 3.10 and will be removed in a subsequent version",
                         1) < 0) {
            return nullptr;
        }
        return randrange_int(i);
    }
    Ref held(i);
    return randrange_int(i);
}

PyObject* randrange_fn(PyObject*, PyObject* n) {
    if (!main_first("rng_randrange")) return nullptr;
    return randrange_draw(n);
}

PyObject* choice_index_fn(PyObject*, PyObject* n) {
    if (!main_first("rng_choice_index")) return nullptr;
    const Py_ssize_t len = PyNumber_AsSsize_t(n, PyExc_OverflowError);
    if (len == -1 && PyErr_Occurred()) return nullptr;
    if (len <= 0) {
        PyErr_SetString(PyExc_IndexError, "Cannot choose from an empty sequence");
        return nullptr;
    }
    return PyLong_FromUnsignedLongLong(game_stream().randbelow(static_cast<std::uint64_t>(len)));
}

int two_doubles(const char* name, PyObject* const* args, Py_ssize_t nargs, double* a,
                double* b) {
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError, "%s() takes exactly 2 arguments (%zd given)", name, nargs);
        return -1;
    }
    *a = PyFloat_AsDouble(args[0]);
    if (*a == -1.0 && PyErr_Occurred()) return -1;
    *b = PyFloat_AsDouble(args[1]);
    if (*b == -1.0 && PyErr_Occurred()) return -1;
    return 0;
}

PyObject* uniform_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!main_first("rng_uniform")) return nullptr;
    double a, b;
    if (two_doubles("rng_uniform", args, nargs, &a, &b) < 0) return nullptr;
    return PyFloat_FromDouble(game_stream().uniform(a, b));
}

PyObject* gauss_draw(PyObject* const* args, Py_ssize_t nargs) {
    double mu, sigma;
    if (two_doubles("rng_gauss", args, nargs, &mu, &sigma) < 0) return nullptr;
    return PyFloat_FromDouble(game_stream().gauss(mu, sigma));
}

PyObject* gauss_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!main_first("rng_gauss")) return nullptr;
    return gauss_draw(args, nargs);
}

// seed(None | int): random_seed's int path -- abs(seed) split into 32-bit
// words from the right, at least one word.
PyObject* seed_fn(PyObject*, PyObject* seed) {
    if (!main_first("rng_seed")) return nullptr;
    if (seed == Py_None) {
        seed_from_entropy(game_stream());
        Py_RETURN_NONE;
    }
    if (!PyLong_Check(seed)) {
        PyErr_SetString(PyExc_TypeError, "rng_seed(seed): seed must be None or an int");
        return nullptr;
    }
    Ref n(PyNumber_Absolute(seed));
    if (!n) return nullptr;
    Ref nbits(PyObject_CallMethod(n.get(), "bit_length", nullptr));
    if (!nbits) return nullptr;
    const std::size_t bits = PyLong_AsSize_t(nbits.get());
    if (bits == static_cast<std::size_t>(-1) && PyErr_Occurred()) return nullptr;
    const std::size_t words = bits == 0 ? 1 : (bits - 1) / 32 + 1;
    Ref bytes(PyObject_CallMethod(n.get(), "to_bytes", "ns", static_cast<Py_ssize_t>(words * 4),
                                  "little"));
    if (!bytes) return nullptr;
    const auto* p = reinterpret_cast<const unsigned char*>(PyBytes_AS_STRING(bytes.get()));
    std::vector<std::uint32_t> key(words);
    for (std::size_t w = 0; w < words; ++w) {
        std::uint32_t v = 0;
        for (int b = 0; b < 4; ++b) v |= static_cast<std::uint32_t>(p[w * 4 + b]) << (8 * b);
        key[w] = v;
    }
    game_stream().seed_words(key);
    Py_RETURN_NONE;
}

PyObject* state_fn(PyObject*, PyObject*) {
    const std::vector<unsigned char> st = game_stream().state();
    return PyBytes_FromStringAndSize(reinterpret_cast<const char*>(st.data()),
                                     static_cast<Py_ssize_t>(st.size()));
}

PyObject* setstate_fn(PyObject*, PyObject* b) {
    if (!main_first("rng_setstate")) return nullptr;
    if (!PyBytes_Check(b)) {
        PyErr_SetString(PyExc_TypeError, "rng_setstate(state): state must be bytes");
        return nullptr;
    }
    const auto* p = reinterpret_cast<const unsigned char*>(PyBytes_AS_STRING(b));
    if (!game_stream().set_state(p, static_cast<std::size_t>(PyBytes_GET_SIZE(b)))) {
        PyErr_SetString(PyExc_ValueError, "rng_setstate(state): not a rng_state() snapshot");
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"rng_get_random_number", cxx_errors::meth<&get_random_number_fn>(), METH_O,
     "GetRandomNumber(n): in a presentation scope P's rand(n); 0 for n <= 0; else "
     "randrange(int(n)) from the game stream (game_rng.h)."},
    {"rng_randrange", cxx_errors::meth<&randrange_fn>(), METH_O,
     "rng_randrange(n): random.Random.randrange(n) on the game stream."},
    {"rng_choice_index", cxx_errors::meth<&choice_index_fn>(), METH_O,
     "rng_choice_index(n): the index random.Random.choice draws for a length-n sequence."},
    {"rng_uniform", cxx_errors::meth<&uniform_fn>(), METH_FASTCALL,
     "rng_uniform(a, b): random.Random.uniform on the game stream."},
    {"rng_gauss", cxx_errors::meth<&gauss_fn>(), METH_FASTCALL,
     "rng_gauss(mu, sigma): random.Random.gauss on the game stream."},
    {"rng_seed", cxx_errors::meth<&seed_fn>(), METH_O,
     "rng_seed(seed): reseed the game stream (None: entropy; an int: random.seed's way)."},
    {"rng_state", cxx_errors::meth<&state_fn>(), METH_NOARGS,
     "rng_state(): an opaque bytes snapshot of the game stream."},
    {"rng_setstate", cxx_errors::meth<&setstate_fn>(), METH_O,
     "rng_setstate(state): restore a rng_state() snapshot."},
};

}  // namespace

Stream& game_stream() {
    DAUNTLESS_REQUIRE_GIL("game_stream");
    static Stream* s = [] {
        auto* st = new Stream();
        seed_from_entropy(*st);
        return st;
    }();
    return *s;
}

PyObject* randrange_object(PyObject* n) { return randrange_draw(n); }

PyObject* gauss_object(PyObject* const* args, Py_ssize_t nargs) {
    return gauss_draw(args, nargs);
}

PyObject* get_random_number(PyObject* n) {
    DAUNTLESS_REQUIRE_GIL("game_rng.get_random_number");
    if (intern() < 0) return nullptr;
    // Inside a presentation scope (an SDK script the engine runs only to
    // present) the draw comes from P, so it never shifts a gameplay roll
    // (engine/appc/presentation_rng.py).
    if (host::presrng::scope_depth() > 0) return host::presrng::rand_object(n);
    // `if upper_exclusive <= 0: return 0`, then randrange(int(n)).
    if (PyLong_CheckExact(n)) {
        int overflow = 0;
        const long long x = PyLong_AsLongLongAndOverflow(n, &overflow);
        if (x == -1 && PyErr_Occurred()) return nullptr;
        if (overflow < 0 || (overflow == 0 && x <= 0)) return PyLong_FromLong(0);
        if (overflow == 0) {
            return PyLong_FromUnsignedLongLong(
                game_stream().randbelow(static_cast<std::uint64_t>(x)));
        }
        return randrange_int(n);
    }
    const int le = PyObject_RichCompareBool(n, g_zero, Py_LE);
    if (le < 0) return nullptr;
    if (le) return PyLong_FromLong(0);
    Ref i(PyNumber_Long(n));
    if (!i) return nullptr;
    return randrange_int(i.get());
}

int install(PyObject* module) {
    if (intern() < 0) return -1;
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::rng
