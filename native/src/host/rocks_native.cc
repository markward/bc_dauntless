// native/src/host/rocks_native.cc -- see rocks_native.h.
#include "rocks_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "method_table.h"
#include "callout.h"
#include "objects_native.h"
#include "ships_native.h"
#include "dev_log.h"
#include "store_offmain.h"
#include "countdown_walks.h"
#include "death_native.h"
#include "presentation_rng.h"
#include "frames_rows.h"
#include "rock_ghosts.h"
#include "dauntless/combat/py_math.h"

#include <algorithm>
#include <cstring>
#include <deque>
#include <cmath>
#include <cstdint>
#include <initializer_list>
#include <optional>
#include <string>
#include <vector>

namespace dauntless::host::rocks {
namespace {

namespace mt = dauntless::host::method_table;
namespace cb = dauntless::combat;

class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// `module.attr`, NEW, read at each call (callout.h).
using callout::mod_attr;

// `module.fn(*args)`, the result dropped: 0, or -1.
int call_mod_void(const char* module, const char* fn, std::initializer_list<PyObject*> args) {
    Ref f(mod_attr(module, fn));
    if (!f) return -1;
    Ref r(PyObject_Vectorcall(f.get(), const_cast<PyObject**>(args.begin()), args.size(),
                              nullptr));
    return r ? 0 : -1;
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (THE RULE). NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return mt::call_native(obj, name, pyname.get(), args.begin(),
                           static_cast<Py_ssize_t>(args.size()));
}

// `self.__dict__.setdefault(key, value)`: 0, or -1.
int dict_setdefault(PyObject* self, const char* key, PyObject* value) {
    if (value == nullptr) return -1;
    Ref d(PyObject_GenericGetDict(self, nullptr));
    if (!d) return -1;
    Ref k(PyUnicode_InternFromString(key));
    if (!k) return -1;
    PyObject* got = PyDict_SetDefault(d.get(), k.get(), value);
    return got != nullptr ? 0 : -1;
}

// BECOME (the deleted RockClass._become_rock).
int become(PyObject* ship) {
    if (dict_setdefault(ship, "_model_override", Py_None) < 0) return -1;
    // (The family and generation are the record's members, their defaults
    // the deleted setdefaults' "silicate" / 0: THE ROCK MEMBERS, no write.)
    Ref kind(PyUnicode_FromString("rock"));
    // object_init(ship, "rock"), its C body (objects_native.h; checkpoint A
    // sweep A8c-3, H8: a patch of the binding is not called).
    if (!kind ||
        cxx_errors::call_direct([&] { return objects::object_init(ship, kind.get()); }) < 0)
        return -1;
    if (ships::detach_ai(ship) < 0) return -1;
    Ref shields(ncall(ship, "GetShields", {}));
    if (!shields) return -1;
    if (shields.get() == Py_None) return 0;
    Ref count(PyObject_GetAttrString(shields.get(), "NUM_SHIELDS"));
    if (!count) return -1;
    const Py_ssize_t n = PyNumber_AsSsize_t(count.get(), PyExc_OverflowError);
    if (n == -1 && PyErr_Occurred()) return -1;
    Ref fzero(PyFloat_FromDouble(0.0));
    if (!fzero) return -1;
    for (Py_ssize_t face = 0; face < n; ++face) {
        Ref f(PyLong_FromSsize_t(face));
        if (!f) return -1;
        Ref a(ncall(shields.get(), "SetMaxShields", {f.get(), fzero.get()}));
        if (!a) return -1;
        Ref b(ncall(shields.get(), "SetCurrentShields", {f.get(), fzero.get()}));
        if (!b) return -1;
    }
    return 0;
}

// ── THE PLAN AND THE DEBRIS (the deleted breakup.plan, death.debris_specs) ──

// The plan's constants (the deleted engine/rocks/breakup.py's; their home is
// here, the module binds them).
constexpr double kMajorMinRadiusGU = 1.0;
constexpr double kChunkMinRadiusGU = 0.08;
constexpr double kRemnantFrac = 0.30;
constexpr long kSmallMaxCount = 12;
constexpr double kSmallRadiusMinGU = 0.5;
constexpr double kSmallRadiusMaxGU = 1.5;
constexpr double kSmallVolumeFrac = 0.70;
constexpr long kSmallMaxDraws = 48;
constexpr double kTinySmallRadiusMinFrac = 0.3;
constexpr double kTinySmallRadiusMaxFrac = 0.9;
constexpr long kMaxMajorGeneration = 1;
constexpr double kSeparationSpeedGU = 0.8;
constexpr long kSpreadCandidates = 64;
constexpr double kPi = 3.141592653589793;  // math.pi

// zlib.crc32(s.encode("utf-8")): the crc32 name hashes rocks seed from.
std::uint32_t crc32(const char* p, Py_ssize_t n) {
    static std::uint32_t table[256];
    static bool made = false;
    if (!made) {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int k = 0; k < 8; ++k) c = (c & 1) ? 0xEDB88320U ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
        made = true;
    }
    std::uint32_t c = 0xFFFFFFFFU;
    for (Py_ssize_t i = 0; i < n; ++i)
        c = table[(c ^ static_cast<unsigned char>(p[i])) & 0xFFU] ^ (c >> 8);
    return c ^ 0xFFFFFFFFU;
}

// crc32 of a str: 0 with *out, or -1 (an unencodable str).
int crc_of(PyObject* str, std::uint32_t* out) {
    Py_ssize_t n = 0;
    const char* p = PyUnicode_AsUTF8AndSize(str, &n);
    if (p == nullptr) return -1;
    *out = crc32(p, n);
    return 0;
}

// A private generator: CPython's random.Random(seed) for a seed below 2**32
// (init_by_array of the one 32-bit word), its random() and uniform(a, b).
class PyRandom {
public:
    explicit PyRandom(std::uint32_t seed) {
        init_genrand(19650218U);
        int i = 1;
        for (int k = kN; k; --k) {
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1664525U)) + seed;
            if (++i >= kN) {
                mt_[0] = mt_[kN - 1];
                i = 1;
            }
        }
        for (int k = kN - 1; k; --k) {
            mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1566083941U)) -
                     static_cast<std::uint32_t>(i);
            if (++i >= kN) {
                mt_[0] = mt_[kN - 1];
                i = 1;
            }
        }
        mt_[0] = 0x80000000U;
    }
    double random() {
        const std::uint32_t a = next() >> 5, b = next() >> 6;
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
    }
    double uniform(double a, double b) { return a + (b - a) * random(); }

private:
    static constexpr int kN = 624, kM = 397;
    void init_genrand(std::uint32_t s) {
        mt_[0] = s;
        for (mti_ = 1; mti_ < kN; ++mti_)
            mt_[mti_] = 1812433253U * (mt_[mti_ - 1] ^ (mt_[mti_ - 1] >> 30)) +
                        static_cast<std::uint32_t>(mti_);
    }
    std::uint32_t next() {
        static const std::uint32_t mag01[2] = {0x0U, 0x9908b0dfU};
        std::uint32_t y;
        if (mti_ >= kN) {
            int kk = 0;
            for (; kk < kN - kM; ++kk) {
                y = (mt_[kk] & 0x80000000U) | (mt_[kk + 1] & 0x7fffffffU);
                mt_[kk] = mt_[kk + kM] ^ (y >> 1) ^ mag01[y & 0x1U];
            }
            for (; kk < kN - 1; ++kk) {
                y = (mt_[kk] & 0x80000000U) | (mt_[kk + 1] & 0x7fffffffU);
                mt_[kk] = mt_[kk + (kM - kN)] ^ (y >> 1) ^ mag01[y & 0x1U];
            }
            y = (mt_[kN - 1] & 0x80000000U) | (mt_[0] & 0x7fffffffU);
            mt_[kN - 1] = mt_[kM - 1] ^ (y >> 1) ^ mag01[y & 0x1U];
            mti_ = 0;
        }
        y = mt_[mti_++];
        y ^= (y >> 11);
        y ^= (y << 7) & 0x9d2c5680U;
        y ^= (y << 15) & 0xefc60000U;
        y ^= (y >> 18);
        return y;
    }
    std::uint32_t mt_[kN];
    int mti_ = kN + 1;
};

struct V3 {
    double x, y, z;
};

// libm's sin and cos called apart, as math.sin / math.cos call them: the
// compiler must not fuse the pair into one sincos (on Darwin __sincos_stret
// differs from sin() in the last bit), so they are called through volatile
// pointers it cannot see through.
double (*volatile g_sin)(double) = &::sin;
double (*volatile g_cos)(double) = &::cos;

// The deleted breakup._unit(rng).
V3 unit(PyRandom& rng) {
    const double z = rng.uniform(-1.0, 1.0);
    const double t = rng.uniform(0.0, 2.0 * kPi);
    const double s = std::sqrt(std::max(0.0, 1.0 - z * z));
    const double c = g_cos(t);
    const double sn = g_sin(t);
    return V3{s * c, s * sn, z};
}

// math.dist(a, b), as CPython 3.11's vector_norm computes it (the scaled,
// compensated sum and its differential correction; Dekker's exact product).
struct DL {
    double hi, lo;
};
DL dl_split(double x) {
    const double c = 134217729.0 * x;
    const double hi = c - (c - x);
    return DL{hi, x - hi};
}
DL dl_mul(double x, double y) {
    const DL a = dl_split(x), b = dl_split(y);
    const double p = a.hi * b.hi;
    const double q = a.hi * b.lo + a.lo * b.hi;
    const double z = p + q;
    return DL{z, p - z + q + a.lo * b.lo};
}
DL dl_fast_sum(double a, double b) {
    const double x = a + b;
    const double z = x - a;
    return DL{x, b - z};
}
double dist(const V3& a, const V3& b) {
    const double v[3] = {std::fabs(a.x - b.x), std::fabs(a.y - b.y), std::fabs(a.z - b.z)};
    double mx = 0.0;
    for (double x : v)
        if (x > mx) mx = x;
    if (mx == 0.0) return mx;
    int e = 0;
    std::frexp(mx, &e);
    const double scale = std::ldexp(1.0, -e);
    double csum = 1.0, frac1 = 0.0, frac2 = 0.0;
    for (double x : v) {
        x *= scale;
        const DL pr = dl_mul(x, x);
        const DL sm = dl_fast_sum(csum, pr.hi);
        csum = sm.hi;
        frac1 += pr.lo;
        frac2 += sm.lo;
    }
    double h = std::sqrt(csum - 1.0 + (frac1 + frac2));
    const DL pr = dl_mul(-h, h);
    const DL sm = dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
    const double x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);
    return h / scale;
}

// The deleted breakup._spread_unit: the first candidate whose nearest placed
// direction is farthest (max with a key keeps the first maximum).
V3 spread_unit(PyRandom& rng, const std::vector<V3>& placed) {
    if (placed.empty()) return unit(rng);
    V3 best{0.0, 0.0, 0.0};
    double best_key = 0.0;
    for (long i = 0; i < kSpreadCandidates; ++i) {
        const V3 c = unit(rng);
        double key = 0.0;
        for (std::size_t j = 0; j < placed.size(); ++j) {
            const double d = dist(c, placed[j]);
            if (j == 0 || d < key) key = d;
        }
        if (i == 0 || best_key < key) {
            best = c;
            best_key = key;
        }
    }
    return best;
}

const char* tier_of(double r) {
    if (r < kChunkMinRadiusGU) return "dust";
    if (r >= kMajorMinRadiusGU) return "major";
    return "chunk";
}

PyObject* vec_tuple(const V3& v) { return Py_BuildValue("(ddd)", v.x, v.y, v.z); }

// THE PLAN (the deleted breakup.plan). NEW list of breakup.PieceSpec.
PyObject* plan(PyObject* parent_name, PyObject* parent_radius, PyObject* generation) {
    Ref name(PyObject_Str(parent_name));
    if (!name) return nullptr;
    std::uint32_t seed = 0;
    if (crc_of(name.get(), &seed) < 0) return nullptr;
    PyRandom rng(seed);
    const double R = PyFloat_AsDouble(parent_radius);
    if (R == -1.0 && PyErr_Occurred()) return nullptr;
    const double remnant_r = R * std::pow(kRemnantFrac, 1.0 / 3.0);
    struct Sized {
        const char* rank;
        double r, v;
    };
    std::vector<Sized> sized{{"remnant", remnant_r, kRemnantFrac}};
    if (R > 0.0) {
        double lo = kSmallRadiusMinGU, hi = kSmallRadiusMaxGU;
        if (remnant_r < kSmallRadiusMinGU) {
            lo = kTinySmallRadiusMinFrac * remnant_r;
            hi = kTinySmallRadiusMaxFrac * remnant_r;
        }
        std::vector<double> out;
        double took = 0.0;
        for (long d = 0; d < kSmallMaxDraws; ++d) {
            if (static_cast<long>(out.size()) >= kSmallMaxCount) break;
            const double u = rng.uniform(lo, hi);
            const double r = remnant_r < u ? remnant_r : u;  // min(u, remnant_r)
            const double v = std::pow(r / R, 3.0);
            if (took + v > kSmallVolumeFrac) continue;
            took += v;
            out.push_back(r);
        }
        for (double r : out) sized.push_back({"small", r, std::pow(r / R, 3.0)});
    }
    Ref one(PyLong_FromLong(kMaxMajorGeneration));
    const int capped = one ? PyObject_RichCompareBool(generation, one.get(), Py_GE) : -1;
    if (capped < 0) return nullptr;
    Ref spec(mod_attr("engine.rocks.breakup", "PieceSpec"));
    Ref kw(spec ? Py_BuildValue("(sssss)", "radius_gu", "offset", "v_ratio", "tier", "rank")
                : nullptr);
    Ref list(kw ? PyList_New(0) : nullptr);
    if (!list) return nullptr;
    std::vector<V3> spread;
    for (const Sized& s : sized) {
        const char* tier = tier_of(s.r);
        V3 offset;
        if (std::strcmp(tier, "major") == 0) {
            offset = spread_unit(rng, spread);
            spread.push_back(offset);
        } else {
            offset = unit(rng);
        }
        if (capped && std::strcmp(tier, "major") == 0) tier = "chunk";
        Ref r(PyFloat_FromDouble(s.r));
        Ref off(vec_tuple(offset));
        Ref v(PyFloat_FromDouble(s.v));
        Ref t(PyUnicode_FromString(tier));
        Ref rk(PyUnicode_FromString(s.rank));
        if (!r || !off || !v || !t || !rk) return nullptr;
        PyObject* argv[5] = {r.get(), off.get(), v.get(), t.get(), rk.get()};
        Ref piece(PyObject_Vectorcall(spec.get(), argv, 0, kw.get()));
        if (!piece || PyList_Append(list.get(), piece.get()) < 0) return nullptr;
    }
    return list.release();
}

// Three floats of a sequence: 0, or -1.
int read3(PyObject* seq, double out[3]) {
    for (Py_ssize_t i = 0; i < 3; ++i) {
        Ref item(PySequence_GetItem(seq, i));
        if (!item) return -1;
        out[i] = PyFloat_AsDouble(item.get());
        if (out[i] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// The deleted death._strip_inward on doubles: `vel` with its component
// toward `centre` (seen from `at`) removed; *same when unchanged.
void strip_inward(const double vel[3], const double at[3], const double centre[3],
                  double out[3], bool* same) {
    double dx = centre[0] - at[0], dy = centre[1] - at[1], dz = centre[2] - at[2];
    // `** 0.5` is py_pow (libm pow, as CPython's float_pow): clang folds
    // std::pow(x, 0.5) into a sqrt, which differs from libm's pow by an ulp
    // for some x (T20 slice 20-Xa; 20-R3b concern 5, Ruling CPA-67).
    const double n = cb::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
    *same = true;
    for (int k = 0; k < 3; ++k) out[k] = vel[k];
    if (n < 1e-9) return;
    dx = dx / n;
    dy = dy / n;
    dz = dz / n;
    const double vn = vel[0] * dx + vel[1] * dy + vel[2] * dz;
    if (vn <= 0.0) return;
    *same = false;
    out[0] = vel[0] - vn * dx;
    out[1] = vel[1] - vn * dy;
    out[2] = vel[2] - vn * dz;
}

// `(a[0] - b[0], a[1] - b[1], a[2] - b[2])` on the Python numbers (the
// deleted death._sub). NEW.
PyObject* sub3(PyObject* a, PyObject* b) {
    Ref t(PyTuple_New(3));
    if (!t) return nullptr;
    for (Py_ssize_t i = 0; i < 3; ++i) {
        Ref x(PySequence_GetItem(a, i));
        Ref y(x ? PySequence_GetItem(b, i) : nullptr);
        PyObject* d = y ? PyNumber_Subtract(x.get(), y.get()) : nullptr;
        if (d == nullptr) return nullptr;
        PyTuple_SET_ITEM(t.get(), i, d);
    }
    return t.release();
}

PyObject* dial(const char* name) {
    Ref n(PyUnicode_FromString(name));
    if (!n) return nullptr;
    Ref f(mod_attr("engine.rocks.minor_dials", "get"));
    return f ? PyObject_CallOneArg(f.get(), n.get()) : nullptr;
}

int dial_float(const char* name, double* out) {
    Ref v(dial(name));
    if (!v) return -1;
    *out = PyFloat_AsDouble(v.get());
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

PyObject* debris_entry(PyObject* offset, PyObject* v0, PyObject* radius, std::uint32_t seed) {
    Ref s(PyLong_FromUnsignedLong(seed));
    if (!s) return nullptr;
    return Py_BuildValue("{s:O,s:O,s:O,s:O}", "offset", offset, "v0", v0, "radius", radius,
                         "seed", s.get());
}

// The debris sort's key, `lambda d: -d["radius"]`, as a C function: no
// source compiled per call and nothing written into the builtins module
// (PyRun_String with the builtins dict as its globals inserts
// `__builtins__` there).
PyObject* neg_radius(PyObject*, PyObject* d) {
    static PyObject* key = nullptr;  // interned, held for good
    if (key == nullptr && (key = PyUnicode_InternFromString("radius")) == nullptr)
        return nullptr;
    Ref r(PyObject_GetItem(d, key));
    return r ? PyNumber_Negative(r.get()) : nullptr;
}

PyMethodDef kNegRadiusDef = {"_neg_radius", cxx_errors::meth<&neg_radius>(), METH_O, nullptr};

// The key callable, made once (held for good). Borrowed, or nullptr.
PyObject* neg_radius_key() {
    static PyObject* key = nullptr;
    if (key == nullptr) key = PyCFunction_New(&kNegRadiusDef, nullptr);
    return key;
}

// THE DEBRIS (the deleted death.debris_specs). NEW tuple of dicts.
PyObject* debris_specs(PyObject* const* a, PyObject* centre_obj) {
    PyObject *name_in = a[0], *pieces = a[1], *at = a[2], *loc = a[3], *parent_v = a[4],
             *vels = a[5], *R_in = a[6];
    Ref name(PyObject_Str(name_in));
    Ref out(name ? PyList_New(0) : nullptr);
    if (!out) return nullptr;
    Ref items(PySequence_Fast(pieces, "pieces must be a sequence"));
    if (!items) return nullptr;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(items.get()); ++i) {
        PyObject* p = PySequence_Fast_GET_ITEM(items.get(), i);
        Ref tier(PyObject_GetAttrString(p, "tier"));
        Ref chunk(tier ? PyUnicode_FromString("chunk") : nullptr);
        const int is = chunk ? PyObject_RichCompareBool(tier.get(), chunk.get(), Py_NE) : -1;
        if (is < 0) return nullptr;
        if (is) continue;
        Ref ati(PySequence_GetItem(at, i));
        Ref off(ati ? sub3(ati.get(), loc) : nullptr);
        Ref vi(off ? PySequence_GetItem(vels, i) : nullptr);
        Ref v0(vi ? sub3(vi.get(), parent_v) : nullptr);
        Ref radius(v0 ? PyObject_GetAttrString(p, "radius_gu") : nullptr);
        Ref key(radius ? PyUnicode_FromFormat("%U#%zd", name.get(), i) : nullptr);
        std::uint32_t seed = 0;
        if (!key || crc_of(key.get(), &seed) < 0) return nullptr;
        Ref e(debris_entry(off.get(), v0.get(), radius.get(), seed));
        if (!e || PyList_Append(out.get(), e.get()) < 0) return nullptr;
    }
    const double R = PyFloat_AsDouble(R_in);
    if (R == -1.0 && PyErr_Occurred()) return nullptr;
    Ref gkey(PyUnicode_FromFormat("%U#gravel", name.get()));
    std::uint32_t gseed = 0;
    if (!gkey || crc_of(gkey.get(), &gseed) < 0) return nullptr;
    PyRandom rng(gseed);
    double lo = 0.0, hi = 0.0;
    if (dial_float("debris_gravel_r_min_gu", &lo) < 0 ||
        dial_float("debris_gravel_r_max_gu", &hi) < 0)
        return nullptr;
    Ref per(dial("debris_gravel_per_gu"));
    Ref Rf(per ? PyFloat_FromDouble(R) : nullptr);
    Ref prod(Rf ? PyNumber_Multiply(per.get(), Rf.get()) : nullptr);
    Ref round_fn(prod ? mod_attr("builtins", "round") : nullptr);
    Ref count(round_fn ? PyObject_CallOneArg(round_fn.get(), prod.get()) : nullptr);
    Ref count_i(count ? PyNumber_Long(count.get()) : nullptr);
    if (!count_i) return nullptr;
    const long n = PyLong_AsLong(count_i.get());
    if (n == -1 && PyErr_Occurred()) return nullptr;
    double l[3] = {0, 0, 0}, pv[3] = {0, 0, 0}, c[3] = {0, 0, 0};
    const bool has_centre = centre_obj != Py_None;
    if (n > 0 && has_centre &&
        (read3(loc, l) < 0 || read3(parent_v, pv) < 0 || read3(centre_obj, c) < 0))
        return nullptr;
    for (long j = 0; j < n; ++j) {
        const double r = rng.uniform(lo, hi);
        const V3 u = unit(rng);
        const double reach = R * 0.5 * rng.random();
        const double speed = kSeparationSpeedGU * rng.uniform(0.5, 1.0);
        const double offset[3] = {u.x * reach, u.y * reach, u.z * reach};
        double v0[3] = {u.x * speed, u.y * speed, u.z * speed};
        if (has_centre) {
            const double at_w[3] = {l[0] + offset[0], l[1] + offset[1], l[2] + offset[2]};
            const double vel[3] = {pv[0] + v0[0], pv[1] + v0[1], pv[2] + v0[2]};
            double s[3];
            bool same = true;
            strip_inward(vel, at_w, c, s, &same);
            for (int k = 0; k < 3; ++k) v0[k] = s[k] - pv[k];
        }
        Ref o(Py_BuildValue("(ddd)", offset[0], offset[1], offset[2]));
        Ref v(o ? Py_BuildValue("(ddd)", v0[0], v0[1], v0[2]) : nullptr);
        Ref rr(v ? PyFloat_FromDouble(r) : nullptr);
        Ref key(rr ? PyUnicode_FromFormat("%U#g%ld", name.get(), j) : nullptr);
        std::uint32_t seed = 0;
        if (!key || crc_of(key.get(), &seed) < 0) return nullptr;
        Ref e(debris_entry(o.get(), v.get(), rr.get(), seed));
        if (!e || PyList_Append(out.get(), e.get()) < 0) return nullptr;
    }
    // out.sort(key=lambda d: -d["radius"]): stable, ties keep plan order.
    PyObject* sort_key = neg_radius_key();
    Ref sort_kw(sort_key ? Py_BuildValue("{s:O}", "key", sort_key) : nullptr);
    Ref sort_fn(sort_kw ? PyObject_GetAttrString(out.get(), "sort") : nullptr);
    Ref empty(sort_fn ? PyTuple_New(0) : nullptr);
    Ref sorted(empty ? PyObject_Call(sort_fn.get(), empty.get(), sort_kw.get()) : nullptr);
    if (!sorted) return nullptr;
    Ref cap_v(dial("max_debris_per_death"));
    Ref cap_i(cap_v ? PyNumber_Long(cap_v.get()) : nullptr);
    if (!cap_i) return nullptr;
    const Py_ssize_t cap = PyNumber_AsSsize_t(cap_i.get(), PyExc_OverflowError);
    if (cap == -1 && PyErr_Occurred()) return nullptr;
    Ref kept(PySequence_GetSlice(out.get(), 0, cap));
    return kept ? PySequence_Tuple(kept.get()) : nullptr;
}

// ── Python surface ──────────────────────────────────────────────────────────

PyObject* py_is_rock(PyObject*, PyObject* o) { return PyBool_FromLong(is_rock(o) ? 1 : 0); }

PyObject* py_become(PyObject*, PyObject* ship) {
    if (become_rock(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_maybe_become(PyObject*, PyObject* ship) {
    if (refuse_off_main("ship_maybe_become_rock") < 0) return nullptr;  // first (slice 1.3)
    const int r = maybe_become_rock(ship);
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

PyObject* py_test_set_rock(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "_test_set_rock(obj, flag)");
        return nullptr;
    }
    const int t = PyObject_IsTrue(args[1]);
    if (t < 0) return nullptr;
    if (set_rock(args[0], t != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

// Python's binding of `args` / `kwnames` to the parameters `names` (the
// first `required` without a default): got[i] borrowed, nullptr when not
// given. 0, or -1 with Python's TypeError.
int bind_args(const char* fn, const char* const* names, int count, int required,
              PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames, PyObject** got) {
    for (int i = 0; i < count; ++i) got[i] = nullptr;
    if (nargs > count) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most %d positional arguments (%zd given)",
                     fn, count, nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) got[i] = args[i];
    for (Py_ssize_t k = 0; kwnames && k < PyTuple_GET_SIZE(kwnames); ++k) {
        const char* kn = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        if (kn == nullptr) return -1;
        int idx = -1;
        for (int j = 0; j < count; ++j)
            if (std::strcmp(kn, names[j]) == 0) idx = j;
        if (idx < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%s'", fn, kn);
            return -1;
        }
        if (got[idx] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%s'", fn, kn);
            return -1;
        }
        got[idx] = args[nargs + k];
    }
    for (int i = 0; i < required; ++i)
        if (got[i] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument: '%s'", fn, names[i]);
            return -1;
        }
    return 0;
}

PyObject* py_plan(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kNames[] = {"parent_name", "parent_radius_gu", "generation"};
    PyObject* got[3];
    if (bind_args("plan", kNames, 3, 2, args, nargs, kwnames, got) < 0) return nullptr;
    Ref zero(PyLong_FromLong(0));
    if (!zero) return nullptr;
    return plan(got[0], got[1], got[2] != nullptr ? got[2] : zero.get());
}

PyObject* py_debris_specs(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                          PyObject* kwnames) {
    static const char* const kNames[] = {"name", "pieces", "at", "loc",
                                         "parent_v", "vels", "R", "centre"};
    PyObject* got[8];
    if (bind_args("debris_specs", kNames, 8, 7, args, nargs, kwnames, got) < 0) return nullptr;
    return debris_specs(got, got[7] != nullptr ? got[7] : Py_None);
}

PyObject* py_strip_inward(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "_strip_inward(vel, at, centre)");
        return nullptr;
    }
    double v[3], a[3], c[3], out[3];
    if (read3(args[0], v) < 0 || read3(args[1], a) < 0 || read3(args[2], c) < 0) return nullptr;
    bool same = true;
    strip_inward(v, a, c, out, &same);
    if (same) return Py_NewRef(args[0]);
    return Py_BuildValue("(ddd)", out[0], out[1], out[2]);
}

// ── THE ROCK DEATH (the deleted rocks.death.begin; T20 slice 20-R2) ─────────

constexpr double kRockDeathLife = 0.5;  // rocks.death.kRockDeathLife
bool g_warned_setless = false;          // the set-less warning, once per reset

// `rock.<name>(*args)` as native code calls it: its C function (THE RULE,
// method_table.h). The deleted Python called these by plain attribute, so
// the C call is call_fixed (the App-call observer never saw them; Ruling
// CPA-55). nullptr with no error: no App class declares it (*missing).
PyObject* fixed_call(PyObject* rock, const char* name, PyObject* const* args,
                     Py_ssize_t nargs, bool* missing) {
    *missing = false;
    const mt::Entry* e = mt::resolve_fixed(rock, name);
    if (e == nullptr) {
        *missing = true;
        return nullptr;
    }
    return mt::call_fixed(*e, rock, args, nargs);
}

// fixed_call, a name every ObjectClass rock has: TypeError when missing.
PyObject* rock_call(PyObject* rock, const char* name, std::initializer_list<PyObject*> args) {
    bool missing = false;
    PyObject* r = fixed_call(rock, name, args.begin(), static_cast<Py_ssize_t>(args.size()),
                             &missing);
    if (missing)
        PyErr_Format(PyExc_TypeError, "rock death: no C %s on %.200s", name,
                     Py_TYPE(rock)->tp_name);
    return r;
}

// dev_mode.log_swallowed(what, <the error set>) for an Exception (0), any
// other error left set (-1): the C log (dev_log.h).
int swallow(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    Ref et(t), ev(v), etb(tb);
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    Ref w(PyUnicode_FromString(what));
    const int r = w ? dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return r < 0 ? -1 : 0;
}

// _life: kRockDeathLife unless a lifetime was set (below BC's 1e6 "unset"
// sentinel); an Exception reading it is kRockDeathLife. 0, or -1.
int life_of(PyObject* rock, double* out) {
    *out = kRockDeathLife;
    Ref raw(rock_call(rock, "GetLifeTime", {}));
    Ref f(raw ? PyNumber_Float(raw.get()) : nullptr);
    if (!f) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    const double life = PyFloat_AS_DOUBLE(f.get());
    if (life < death::lifetime_unset()) *out = life;
    return 0;
}

PyObject* py_begin(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);

// ── THE BREAK-UP (the deleted rocks.death._break_up; T20 slice 20-R3a) ──────

int main_first(const char* entry);

// The bodies the TEST-ONLY observers are handed (the bindings, held from
// install), and the plan observer (null in production).
PyObject* g_breakup_body = nullptr;
PyObject* g_ghost_body = nullptr;
PyObject* g_plan_body = nullptr;
PyObject* g_plan_observer = nullptr;
// Frame offsets refused for the killer's centre (a set with no live Set row
// or an unresolved frame: frames_rows.h, T20 slice 20-Xb X-2).
std::int64_t g_rowless_offsets = 0;

// float(o): 0, or -1.
int to_double(PyObject* o, double* out) {
    Ref f(PyNumber_Float(o));
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// A TGPoint3's x, y, z: 0, or -1.
int point3(PyObject* p, double out[3]) {
    static const char* const kN[] = {"x", "y", "z"};
    for (int i = 0; i < 3; ++i) {
        Ref v(PyObject_GetAttrString(p, kN[i]));
        if (!v) return -1;
        out[i] = PyFloat_AsDouble(v.get());
        if (out[i] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// A TGMatrix3's nine floats, row-major: 0, or -1.
int matrix9(PyObject* m, double out[9]) {
    static const char* const kN[] = {"m00", "m01", "m02", "m10", "m11",
                                     "m12", "m20", "m21", "m22"};
    for (int i = 0; i < 9; ++i) {
        Ref v(PyObject_GetAttrString(m, kN[i]));
        if (!v) return -1;
        out[i] = PyFloat_AsDouble(v.get());
        if (out[i] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// TGPoint3(x, y, z): NEW.
PyObject* new_point(const double v[3]) {
    Ref cls(mod_attr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    Ref a(PyFloat_FromDouble(v[0])), b(PyFloat_FromDouble(v[1])), c(PyFloat_FromDouble(v[2]));
    if (!a || !b || !c) return nullptr;
    PyObject* args[] = {a.get(), b.get(), c.get()};
    return PyObject_Vectorcall(cls.get(), args, 3, nullptr);
}

// (x, y, z): NEW.
PyObject* tuple3(const double v[3]) { return Py_BuildValue("(ddd)", v[0], v[1], v[2]); }

// `obj.<name>(*args)` for an object an App class may not declare `name` on
// (a killer, a hull): its C function when one does (call_fixed), else the
// attribute, called (the deleted body's plain attribute call). NEW.
PyObject* any_call(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    if (const mt::Entry* e = mt::resolve_fixed(obj, name))
        return mt::call_fixed(*e, obj, args.begin(), static_cast<Py_ssize_t>(args.size()));
    Ref fn(PyObject_GetAttrString(obj, name));
    if (!fn) return nullptr;
    return PyObject_Vectorcall(fn.get(), const_cast<PyObject**>(args.begin()), args.size(),
                               nullptr);
}

// _is_immovable: a Planet (its REAL type; moons and suns included), or
// anything whose class says it is immobile (its C IsImmobile; a type no App
// class declares it on, probed on its type). 1 / 0, or -1.
int is_immovable(PyObject* obj) {
    Ref planet(mod_attr("engine.appc.planet", "Planet"));
    if (!planet) return -1;
    if (PyType_Check(planet.get()) &&
        PyType_IsSubtype(Py_TYPE(obj), reinterpret_cast<PyTypeObject*>(planet.get())))
        return 1;
    Ref r;
    if (const mt::Entry* e = mt::resolve_fixed(obj, "IsImmobile")) {
        r.reset(mt::call_fixed0(*e, obj));
    } else {
        Ref fn(PyObject_GetAttrString(reinterpret_cast<PyObject*>(Py_TYPE(obj)), "IsImmobile"));
        if (!fn) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();
            return 0;
        }
        if (fn.get() == Py_None) return 0;
        r.reset(PyObject_CallOneArg(fn.get(), obj));
    }
    const int t = r ? PyObject_IsTrue(r.get()) : -1;
    if (t >= 0) return t;
    return swallow("rock killer IsImmobile") < 0 ? -1 : 0;
}

// _killer_centre: the killer's centre in `pset`'s coordinates (1, `out`),
// 0 when its frame is not comparable (it has left, or sits in an unrelated
// set) or an Exception was swallowed ("rock killer centre"), -1.
int killer_centre(PyObject* killer, PyObject* pset, double out[3]) {
    auto body = [&]() -> int {
        Ref k_set;
        if (objects::is_object_class(killer) == 1) {
            k_set.reset(objects::containing_set_of(killer));
        } else {
            Ref fn(mod_attr("engine.systems.frames", "containing_set"));
            k_set.reset(fn ? PyObject_CallOneArg(fn.get(), killer) : nullptr);
        }
        if (!k_set) return -1;
        std::optional<dauntless::combat::Vec3> off;
        try {
            off = frames_rows::offset_between_sets(pset, k_set.get(), g_rowless_offsets);
        } catch (...) {
            cxx_errors::set_from_current();
            return -1;
        }
        if (!off) return 0;
        Ref c(any_call(killer, "GetWorldLocation", {}));
        double p[3];
        if (!c || point3(c.get(), p) < 0) return -1;
        out[0] = p[0] + (*off)[0];
        out[1] = p[1] + (*off)[1];
        out[2] = p[2] + (*off)[2];
        return 1;
    };
    const int r = body();
    if (r >= 0) return r;
    return swallow("rock killer centre") < 0 ? -1 : 0;
}

// effective_radius (engine.rocks.rock): base x GetScale(); base is
// GetBaseRadius() when set, else the hull's radius (0 with no hull). A twin
// of the live Python (change both: tests/unit/test_rock_breakup_twins.py).
int effective_radius(PyObject* rock, double* out) {
    double base;
    Ref b(rock_call(rock, "GetBaseRadius", {}));
    if (!b || to_double(b.get(), &base) < 0) return -1;
    if (base <= 0.0) {
        Ref hull(rock_call(rock, "GetHull", {}));
        if (!hull) return -1;
        base = 0.0;
        if (hull.get() != Py_None) {
            Ref r(any_call(hull.get(), "GetRadius", {}));
            if (!r || to_double(r.get(), &base) < 0) return -1;
        }
    }
    double scale;
    Ref s(rock_call(rock, "GetScale", {}));
    if (!s || to_double(s.get(), &scale) < 0) return -1;
    *out = base * scale;
    return 0;
}

// ── THE ROCK MEMBERS (T20 slice 20-R3b; rocks_native.h) ────────────────────

// `o`'s record for a reader, an ObjectClass by its REAL type: nullptr with
// TypeError for any other object (`what` leads the message), ValueError
// for a stale handle. No Python is run.
const cb::ObjectRow* member_reader(PyObject* o, const char* what) {
    if (objects::is_object_class(o) != 1) {
        PyErr_Format(PyExc_TypeError, "%s: a rock member is an ObjectClass's, not %.200s", what,
                     Py_TYPE(o)->tp_name);
        return nullptr;
    }
    return objects::member_record_read(o);
}

// The family as a str: NEW, or nullptr.
PyObject* family_of(PyObject* o, const char* what) {
    const cb::ObjectRow* r = member_reader(o, what);
    if (r == nullptr) return nullptr;
    const std::string& f = r->members.rock_family;
    return PyUnicode_FromStringAndSize(f.data(), static_cast<Py_ssize_t>(f.size()));
}

// The generation: 0, or -1 with the error.
int generation_of(PyObject* o, const char* what, std::int64_t* out) {
    const cb::ObjectRow* r = member_reader(o, what);
    if (r == nullptr) return -1;
    *out = r->members.rock_generation;
    return 0;
}

// `o`'s record for a writer: THE MAIN-THREAD RULE first (RuntimeError
// "<what>: ..."), then an ObjectClass by its REAL type (TypeError). No
// Python is run between the fetch and the caller's write.
cb::ObjectRow* member_writer(PyObject* o, const char* what) {
    if (main_first(what) < 0) return nullptr;
    if (objects::is_object_class(o) != 1) {
        PyErr_Format(PyExc_TypeError, "%s: a rock member is an ObjectClass's, not %.200s", what,
                     Py_TYPE(o)->tp_name);
        return nullptr;
    }
    return objects::member_record(o, what);
}

int write_generation(PyObject* o, std::int64_t gen, const char* what) {
    cb::ObjectRow* r = member_writer(o, what);
    if (r == nullptr) return -1;
    r->members.rock_generation = gen;
    return 0;
}

// ── THE DEATH VFX RING (T20 slice 20-R3b; rocks_native.h) ──────────────────

// The queued specs, oldest first: strong references.
std::deque<PyObject*> g_vfx;

// Drops every reference in `gone` (taken out of the ring first: a dealloc
// may run Python that pushes or drains again).
void release_all(std::vector<PyObject*>& gone) {
    for (PyObject* p : gone) Py_DECREF(p);
    gone.clear();
}

// The deleted death._enqueue(death._vfx_specs, [spec]): appended, then
// past death.kMaxQueuedSpecs (read at each push) the oldest dropped. The
// caller has checked the thread. 0, or -1 with the error (the spec stays
// queued when the cap cannot be read, as the deleted extend-then-trim).
int vfx_push(PyObject* spec) {
    try {
        g_vfx.push_back(Py_NewRef(spec));
    } catch (const std::bad_alloc&) {
        Py_DECREF(spec);
        PyErr_NoMemory();
        return -1;
    }
    Ref cap_o(mod_attr("engine.rocks.death", "kMaxQueuedSpecs"));
    if (!cap_o) return -1;
    const Py_ssize_t cap = PyNumber_AsSsize_t(cap_o.get(), PyExc_OverflowError);
    if (cap == -1 && PyErr_Occurred()) return -1;
    const Py_ssize_t size = static_cast<Py_ssize_t>(g_vfx.size());
    // `del queue[:over]` for over = len - cap > 0: at most the whole queue.
    const Py_ssize_t over = cap >= size ? 0 : (cap <= 0 ? size : size - cap);
    if (over <= 0) return 0;
    std::vector<PyObject*> gone;
    try {
        gone.reserve(static_cast<std::size_t>(over));
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
    for (Py_ssize_t i = 0; i < over; ++i) {
        gone.push_back(g_vfx.front());
        g_vfx.pop_front();
    }
    release_all(gone);
    return 0;
}

// Every queued spec, oldest first, the ring emptied: a NEW list, or
// nullptr (the ring untouched).
PyObject* vfx_drain() {
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(g_vfx.size()));
    if (out == nullptr) return nullptr;
    Py_ssize_t i = 0;
    for (PyObject* p : g_vfx) PyList_SET_ITEM(out, i++, p);  // the ring's references
    g_vfx.clear();
    return out;
}

// `<module>.<name>` as a float, read at each use.
int module_float(const char* module, const char* name, double* out) {
    Ref v(mod_attr(module, name));
    return v ? to_double(v.get(), out) : -1;
}

// breakup.plan(name, radius, generation=gen) as the break-up makes it: the
// plan observer (TEST-ONLY) first, else the C plan. NEW.
PyObject* plan_call(PyObject* name, PyObject* radius, PyObject* gen);

// The break-up's body, statement for statement (rocks_native.h THE
// BREAK-UP). 0, or -1.
int break_up_body(PyObject* rock, PyObject* pset, PyObject* name, PyObject* killer_in) {
    if (main_first("rock_death_break_up_body") < 0) return -1;  // AB-2
    PyObject* killer = killer_in == rock ? Py_None : killer_in;
    double centre[3] = {0.0, 0.0, 0.0};
    bool have_centre = false;
    if (killer != Py_None) {
        const int imm = is_immovable(killer);
        if (imm < 0) return -1;
        if (imm) {
            const int k = killer_centre(killer, pset, centre);
            if (k < 0) return -1;
            have_centre = k == 1;
        }
    }
    double loc[3], R[9], v[3];
    Ref loc_o(rock_call(rock, "GetWorldLocation", {}));
    if (!loc_o || point3(loc_o.get(), loc) < 0) return -1;
    Ref rot_o(rock_call(rock, "GetWorldRotation", {}));
    if (!rot_o || matrix9(rot_o.get(), R) < 0) return -1;
    Ref v_o(rock_call(rock, "GetVelocityTG", {}));
    if (!v_o || point3(v_o.get(), v) < 0) return -1;
    double radius;
    if (effective_radius(rock, &radius) < 0) return -1;
    Ref hull(rock_call(rock, "GetHull", {}));
    if (!hull) return -1;
    double parent_max;
    if (hull.get() != Py_None) {
        Ref m(any_call(hull.get(), "GetMaxCondition", {}));
        if (!m || to_double(m.get(), &parent_max) < 0) return -1;
    } else {
        // stats.size_hull (a twin: tests/unit/test_rock_breakup_twins.py). `**` is
        // py_pow: clang folds std::pow(x, 2.0) into x * x, and libm's pow (what
        // CPython calls) differs from it by an ulp on some radii (2.4).
        parent_max = 2500.0 * cb::py_pow(radius / 0.8, 2.0);
    }
    double parent_mass;
    Ref mass_o(rock_call(rock, "GetMass", {}));
    if (!mass_o || to_double(mass_o.get(), &parent_mass) < 0) return -1;
    // The rock's family and generation (THE ROCK MEMBERS: its record's).
    Ref family(family_of(rock, "rock death break-up"));
    if (!family) return -1;
    std::int64_t parent_gen_v = 0;
    if (generation_of(rock, "rock death break-up", &parent_gen_v) < 0) return -1;
    const std::int64_t gen = parent_gen_v + 1;
    Ref parent_gen(PyLong_FromLongLong(parent_gen_v));
    Ref zero(parent_gen ? PyLong_FromLong(0) : nullptr);
    Ref radius_o(zero ? PyFloat_FromDouble(radius) : nullptr);
    if (!radius_o) return -1;
    // The death VFX (render-side): death.DeathVfxSpec (read at the call)
    // pushed onto THE DEATH VFX RING.
    {
        Ref loc_t(tuple3(loc));
        Ref spec_cls(loc_t ? mod_attr("engine.rocks.death", "DeathVfxSpec") : nullptr);
        PyObject* a[] = {loc_t.get(), radius_o.get(), pset};
        Ref spec(spec_cls ? PyObject_Vectorcall(spec_cls.get(), a, 3, nullptr) : nullptr);
        if (!spec || vfx_push(spec.get()) < 0) return -1;
    }
    long major_i = 0;
    Ref pieces(PyList_New(0));
    Ref plan_o(pieces ? plan_call(name, radius_o.get(), parent_gen.get()) : nullptr);
    Ref plan_list(plan_o ? PySequence_List(plan_o.get()) : nullptr);
    Ref ats(plan_list ? PyList_New(0) : nullptr);
    Ref vels(ats ? PyList_New(0) : nullptr);
    if (!vels) return -1;
    Ref name_str(PyObject_Str(name));
    if (!name_str) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(plan_list.get()); ++i) {
        PyObject* p = PyList_GET_ITEM(plan_list.get(), i);
        // d = TGPoint3(*p.offset); d.MultMatrixLeft(R): body -> world.
        double d0[3] = {0.0, 0.0, 0.0};
        {
            Ref off(PyObject_GetAttrString(p, "offset"));
            Ref t(off ? PySequence_Tuple(off.get()) : nullptr);
            if (!t) return -1;
            if (PyTuple_GET_SIZE(t.get()) > 3) {
                PyErr_SetString(PyExc_TypeError, "a piece offset has more than 3 items");
                return -1;
            }
            for (Py_ssize_t k = 0; k < PyTuple_GET_SIZE(t.get()); ++k)
                if (to_double(PyTuple_GET_ITEM(t.get(), k), &d0[k]) < 0) return -1;
        }
        const double d[3] = {R[0] * d0[0] + R[1] * d0[1] + R[2] * d0[2],
                             R[3] * d0[0] + R[4] * d0[1] + R[5] * d0[2],
                             R[6] * d0[0] + R[7] * d0[1] + R[8] * d0[2]};
        const double at[3] = {loc[0] + d[0] * radius * 0.5, loc[1] + d[1] * radius * 0.5,
                              loc[2] + d[2] * radius * 0.5};
        double sp;
        if (module_float("engine.rocks.breakup", "kSeparationSpeedGU", &sp) < 0) return -1;
        double vel[3] = {v[0] + d[0] * sp, v[1] + d[1] * sp, v[2] + d[2] * sp};
        if (have_centre) {
            double out[3];
            bool same = true;
            strip_inward(vel, at, centre, out, &same);
            if (!same)
                for (int k = 0; k < 3; ++k) vel[k] = out[k];
        }
        {
            Ref at_t(tuple3(at)), vel_t(tuple3(vel));
            if (!at_t || !vel_t || PyList_Append(ats.get(), at_t.get()) < 0 ||
                PyList_Append(vels.get(), vel_t.get()) < 0)
                return -1;
        }
        double tr;
        if (module_float("engine.rocks.breakup", "kTumbleRate", &tr) < 0) return -1;
        const double ang[3] = {d[1] * tr, d[2] * tr, d[0] * tr};
        Ref tier(PyObject_GetAttrString(p, "tier"));
        if (!tier) return -1;
        const int is_major = PyUnicode_Check(tier.get()) &&
                             PyUnicode_CompareWithASCIIString(tier.get(), "major") == 0;
        if (!is_major) continue;
        Ref rank(PyObject_GetAttrString(p, "rank"));
        if (!rank) return -1;
        const bool remnant = PyUnicode_Check(rank.get()) &&
                             PyUnicode_CompareWithASCIIString(rank.get(), "remnant") == 0;
        Ref piece_name(remnant ? PyUnicode_FromFormat("%U - Remnant", name_str.get())
                               : PyUnicode_FromFormat("%U-%ld", name_str.get(), ++major_i));
        if (!piece_name) return -1;
        {
            Ref taken(rock_call(pset, "GetObject", {piece_name.get()}));
            if (!taken) return -1;
            if (taken.get() != Py_None) {
                // Should not happen -- one remnant per parent, and a remnant
                // never breaks into majors -- but don't clobber whatever
                // already holds that name.
                Ref err(PyObject_CallOneArg(PyExc_RuntimeError, piece_name.get()));
                Ref what(err ? PyUnicode_FromString("rock piece name collision") : nullptr);
                if (!what || dev_log::log_swallowed(what.get(), err.get()) < 0) return -1;
                continue;
            }
        }
        double v_ratio;
        Ref vr(PyObject_GetAttrString(p, "v_ratio"));
        if (!vr || to_double(vr.get(), &v_ratio) < 0) return -1;
        Ref piece_radius(PyObject_GetAttrString(p, "radius_gu"));
        if (!piece_radius) return -1;
        // RockClass_Create (the factory: catalogue model and asset load; a
        // Python callee, read at the call).
        Ref piece;
        {
            Ref create(mod_attr("engine.rocks.rock", "RockClass_Create"));
            Ref fragment(create ? PyUnicode_FromString("fragment") : nullptr);
            Ref hull_v(fragment ? PyFloat_FromDouble(parent_max * cb::py_pow(v_ratio, 2.0 / 3.0))
                                : nullptr);
            Ref mass_v(hull_v ? PyFloat_FromDouble(parent_mass * v_ratio) : nullptr);
            Ref kw(mass_v ? Py_BuildValue("{s:O,s:O,s:O,s:O,s:O,s:O}", "family", family.get(),
                                          "seed", piece_name.get(), "name", piece_name.get(),
                                          "kind", fragment.get(), "hull", hull_v.get(), "mass",
                                          mass_v.get())
                          : nullptr);
            Ref args(kw ? PyTuple_Pack(1, piece_radius.get()) : nullptr);
            piece.reset(args ? PyObject_Call(create.get(), args.get(), kw.get()) : nullptr);
            if (!piece) return -1;
        }
        if (write_generation(piece.get(), gen, "rock death break-up") < 0) return -1;
        for (auto [getter, setter] : {std::pair<const char*, const char*>{"IsTargetable",
                                                                          "SetTargetable"},
                                      {"IsScannable", "SetScannable"},
                                      {"IsHailable", "SetHailable"}}) {
            Ref g(rock_call(rock, getter, {}));
            Ref s(g ? rock_call(piece.get(), setter, {g.get()}) : nullptr);
            if (!s) return -1;
        }
        // Only the remnant may stay targetable, and only at a BUILT radius
        // >= the threshold.
        bool untarget = !remnant;
        if (!untarget) {
            double built, threshold;
            Ref r(rock_call(piece.get(), "GetRadius", {}));
            if (!r || to_double(r.get(), &built) < 0 ||
                module_float("engine.rocks.breakup", "kTargetableMinRadiusGU", &threshold) < 0)
                return -1;
            untarget = built < threshold;
        }
        if (untarget) {
            if (Ref r(rock_call(piece.get(), "SetTargetable", {zero.get()})); !r) return -1;
        }
        {
            Ref x(PyFloat_FromDouble(at[0])), y(PyFloat_FromDouble(at[1])),
                z(PyFloat_FromDouble(at[2]));
            if (!x || !y || !z) return -1;
            if (Ref r(rock_call(piece.get(), "SetTranslateXYZ", {x.get(), y.get(), z.get()})); !r)
                return -1;
        }
        if (Ref r(rock_call(piece.get(), "SetMatrixRotation", {rot_o.get()})); !r) return -1;
        {
            Ref pv(new_point(vel));
            Ref r(pv ? rock_call(piece.get(), "_publish_velocity", {pv.get()}) : nullptr);
            if (!r) return -1;
        }
        {
            Ref pa(new_point(ang));
            Ref r(pa ? rock_call(piece.get(), "SetAngularVelocity", {pa.get()}) : nullptr);
            if (!r) return -1;
        }
        {
            Ref add(PyObject_GetAttrString(pset, "AddObjectToSet"));
            PyObject* a[] = {piece.get(), piece_name.get()};
            Ref r(add ? PyObject_Vectorcall(add.get(), a, 2, nullptr) : nullptr);
            if (!r) return -1;
        }
        if (PyList_Append(pieces.get(), piece.get()) < 0) return -1;
    }
    if (PyList_GET_SIZE(pieces.get()) > 0) {
        Ref objs(PyList_New(0));
        if (!objs || PyList_Append(objs.get(), rock) < 0) return -1;
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(pieces.get()); ++i)
            if (PyList_Append(objs.get(), PyList_GET_ITEM(pieces.get(), i)) < 0) return -1;
        if (killer != Py_None && PyList_Append(objs.get(), killer) < 0) return -1;
        if (call_ghost(objs.get()) < 0) return -1;
    }
    // Last, so nothing here can cost the majors their ghosting.
    Ref p0(tuple3(loc)), v0(tuple3(v));
    if (!p0 || !v0) return -1;
    Ref reg(mod_attr("engine.rocks.minors", "register_free_cloud"));
    Ref spec_cls(reg ? mod_attr("engine.rocks.minors", "FreeCloudSpec") : nullptr);
    if (!spec_cls) return -1;
    // _game_time(): App.g_kUtopiaModule.GetGameTime() (a GLOBAL_CALL).
    Ref t0;
    {
        Ref utopia(mod_attr("App", "g_kUtopiaModule"));
        Ref gt(utopia ? PyObject_CallMethod(utopia.get(), "GetGameTime", nullptr) : nullptr);
        t0.reset(gt ? PyNumber_Float(gt.get()) : nullptr);
        if (!t0) return -1;
    }
    Ref centre_o(have_centre ? tuple3(centre) : Py_NewRef(Py_None));
    if (!centre_o) return -1;
    PyObject* da[] = {name, plan_o.get(), ats.get(), p0.get(), v0.get(),
                      vels.get(), radius_o.get(), centre_o.get()};
    Ref debris(debris_specs(da, centre_o.get()));
    if (!debris) return -1;
    PyObject* sa[] = {name, pset, p0.get(), v0.get(), t0.get(),
                      family.get(), debris.get(), radius_o.get()};
    Ref spec(PyObject_Vectorcall(spec_cls.get(), sa, 8, nullptr));
    Ref r(spec ? PyObject_CallOneArg(reg.get(), spec.get()) : nullptr);
    return r ? 0 : -1;
}

PyObject* py_break_up_body(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    static const char* const kNames[] = {"rock", "pSet", "name", "killer"};
    PyObject* got[4];
    if (bind_args("rock_death_break_up_body", kNames, 4, 3, args, nargs, kwnames, got) < 0)
        return nullptr;
    if (break_up_body(got[0], got[1], got[2], got[3] != nullptr ? got[3] : Py_None) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* plan_call(PyObject* name, PyObject* radius, PyObject* gen) {
    if (g_plan_observer != nullptr) {
        Ref fn(Py_NewRef(g_plan_observer));  // held across the call
        PyObject* a[] = {name, radius, gen, g_plan_body};
        return PyObject_Vectorcall(fn.get(), a, 4, nullptr);
    }
    return plan(name, radius, gen);
}

// ── THE ROCK-DEATH OBSERVERS (TEST-ONLY; T20 slice 20-R0, rocks_native.h) ──

// Null in production. Strong references.
PyObject* g_breakup_observer = nullptr;
PyObject* g_ghost_observer = nullptr;

// The thread first (AB-2): 0, or -1 with RuntimeError off the main thread.
int main_first(const char* entry) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (the main thread); nothing was written",
                 entry);
    return -1;
}

// An observer's setter: fn=None (None, or no argument: off). A non-callable
// is refused here: set, it would raise only at the C call, inside the
// rock death's swallow (a dev-log line, no failure).
PyObject* set_observer(const char* what, PyObject** slot, PyObject* const* args,
                       Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kN[] = {"fn"};
    PyObject* got[1];
    if (bind_args(what, kN, 1, 0, args, nargs, kwnames, got) < 0) return nullptr;
    PyObject* fn = got[0] != nullptr ? got[0] : Py_None;
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_Format(PyExc_TypeError, "%s: %.200s is not callable", what,
                     Py_TYPE(fn)->tp_name);
        return nullptr;
    }
    PyObject* old = *slot;
    *slot = fn == Py_None ? nullptr : Py_NewRef(fn);
    Py_XDECREF(old);
    Py_RETURN_NONE;
}

PyObject* py_set_breakup_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    return set_observer("rock_death_set_breakup_observer", &g_breakup_observer, args, nargs,
                        kwnames);
}

PyObject* py_set_ghost_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                PyObject* kwnames) {
    return set_observer("rock_death_set_ghost_observer", &g_ghost_observer, args, nargs,
                        kwnames);
}

PyObject* py_set_plan_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    return set_observer("rock_death_set_plan_observer", &g_plan_observer, args, nargs,
                        kwnames);
}

// observer(*args, body) when one is set: 1, 0 (none set), or -1. The
// observer is held across the call (it may clear itself).
int observe(PyObject* observer, PyObject* body, std::initializer_list<PyObject*> args) {
    if (observer == nullptr) return 0;
    Ref fn(Py_NewRef(observer));
    std::vector<PyObject*> a(args.begin(), args.end());
    a.push_back(body);
    Ref r(PyObject_Vectorcall(fn.get(), a.data(), a.size(), nullptr));
    return r ? 1 : -1;
}

PyObject* py_break_up(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kNames[] = {"rock", "pSet", "name", "killer"};
    PyObject* got[4];
    if (bind_args("rock_death_break_up", kNames, 4, 3, args, nargs, kwnames, got) < 0)
        return nullptr;
    if (call_break_up(got[0], got[1], got[2], got[3] != nullptr ? got[3] : Py_None) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_begin(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kNames[] = {"rock", "killer"};
    PyObject* got[2];
    if (bind_args("begin", kNames, 2, 1, args, nargs, kwnames, got) < 0) return nullptr;
    if (begin(got[0], got[1] != nullptr ? got[1] : Py_None) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_ghost(PyObject*, PyObject* objs) {
    if (call_ghost(objs) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── THE ROCK MEMBERS' and THE DEATH VFX RING's bindings (T20 slice 20-R3b) ──

PyObject* py_rock_family(PyObject*, PyObject* o) { return family_of(o, "rock_family"); }

PyObject* py_rock_generation(PyObject*, PyObject* o) {
    std::int64_t g = 0;
    if (generation_of(o, "rock_generation", &g) < 0) return nullptr;
    return PyLong_FromLongLong(g);
}

PyObject* py_rock_set_family(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_first("rock_set_family") < 0) return nullptr;  // AB-2: the thread first
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "rock_set_family(obj, family)");
        return nullptr;
    }
    if (!PyUnicode_Check(args[1])) {
        PyErr_Format(PyExc_TypeError, "rock_set_family: a family is a str, not %.200s",
                     Py_TYPE(args[1])->tp_name);
        return nullptr;
    }
    Py_ssize_t n = 0;
    const char* p = PyUnicode_AsUTF8AndSize(args[1], &n);
    if (p == nullptr) return nullptr;
    std::string value;
    try {
        value.assign(p, static_cast<std::size_t>(n));
    } catch (const std::bad_alloc&) {
        return PyErr_NoMemory();
    }
    cb::ObjectRow* r = member_writer(args[0], "rock_set_family");
    if (r == nullptr) return nullptr;
    r->members.rock_family.swap(value);
    Py_RETURN_NONE;
}

PyObject* py_rock_test_set_generation(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_first("rock_test_set_generation") < 0) return nullptr;  // the thread first
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "rock_test_set_generation(obj, generation)");
        return nullptr;
    }
    const long long g = PyLong_AsLongLong(args[1]);
    if (g == -1 && PyErr_Occurred()) return nullptr;
    if (write_generation(args[0], g, "rock_test_set_generation") < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_test_push_vfx(PyObject*, PyObject* spec) {
    if (main_first("rock_death_test_push_vfx") < 0) return nullptr;
    if (vfx_push(spec) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_drain_vfx(PyObject*, PyObject*) {
    if (main_first("rock_death_drain_vfx") < 0) return nullptr;
    return vfx_drain();
}

PyMethodDef kDefs[] = {
    {"rock_breakup_plan",
     cxx_errors::meth<&py_plan>(),
     METH_FASTCALL | METH_KEYWORDS,
     "rock_breakup_plan(parent_name, parent_radius_gu, generation=0): THE PLAN "
     "(rocks_native.h): the list of breakup.PieceSpec. engine.rocks.breakup.plan is this "
     "function."},
    {"rock_debris_specs",
     cxx_errors::meth<&py_debris_specs>(),
     METH_FASTCALL | METH_KEYWORDS,
     "rock_debris_specs(name, pieces, at, loc, parent_v, vels, R, centre=None): THE DEBRIS "
     "(rocks_native.h). engine.rocks.death.debris_specs is this function."},
    {"rock_strip_inward",
     cxx_errors::meth<&py_strip_inward>(),
     METH_FASTCALL,
     "rock_strip_inward(vel, at, centre): vel without its component toward centre seen from "
     "at (vel itself when unchanged). engine.rocks.death._strip_inward is this function."},
    {"object_is_rock", cxx_errors::meth<&py_is_rock>(), METH_O,
     "object_is_rock(obj): the rock flag of obj's record (rocks_native.h THE FLAG); False "
     "for an object with none. engine.rocks.rock.is_rock is this function."},
    {"ship_become_rock", cxx_errors::meth<&py_become>(), METH_O,
     "ship_become_rock(ship): the rock flag, then BECOME (rocks_native.h): RockClass_Create's "
     "rock-making."},
    {"ship_maybe_become_rock", cxx_errors::meth<&py_maybe_become>(), METH_O,
     "ship_maybe_become_rock(ship): SetupProperties' MAYBE BECOME (rocks_native.h): True when "
     "ship is (now) a rock."},
    {"rock_death_set_breakup_observer", cxx_errors::meth<&py_set_breakup_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every rock death's break-up becomes fn(rock, pSet, name, killer, body) in "
     "place of the break-up; body(rock, pSet, name, killer) runs it (None, or no argument: "
     "off; tests/helpers/rock_breakup_seam.py; rocks_native.h THE ROCK-DEATH OBSERVERS)."},
    {"rock_death_set_ghost_observer", cxx_errors::meth<&py_set_ghost_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every break-up's ghosting becomes fn(objs, body) in place of the ghosting; "
     "body(objs) runs it (None, or no argument: off; tests/helpers/rock_breakup_seam.py; "
     "rocks_native.h THE ROCK-DEATH OBSERVERS)."},
    {"rock_death_begin_entry", cxx_errors::meth<&py_begin>(), METH_FASTCALL | METH_KEYWORDS,
     "rock_death_begin_entry(rock, killer=None): THE ROCK DEATH (rocks_native.h). "
     "engine.rocks.death.begin is this function."},
    {"rock_death_set_plan_observer", cxx_errors::meth<&py_set_plan_observer>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST-ONLY: every break-up's plan becomes fn(name, radius, generation, body) in place "
     "of the C plan, its result the plan; body(name, radius, generation=g) runs it (None, or "
     "no argument: off; tests/helpers/rock_breakup_seam.py; rocks_native.h THE BREAK-UP)."},
    {"rock_death_break_up_body", cxx_errors::meth<&py_break_up_body>(),
     METH_FASTCALL | METH_KEYWORDS,
     "rock_death_break_up_body(rock, pSet, name, killer=None): THE BREAK-UP itself "
     "(rocks_native.h), no observer asked."},
    {"rock_death_break_up", cxx_errors::meth<&py_break_up>(), METH_FASTCALL | METH_KEYWORDS,
     "rock_death_break_up(rock, pSet, name, killer=None): the rock death's break-up as its "
     "caller makes it (rocks_native.h THE BREAK-UP CALL)."},
    {"rock_death_ghost", cxx_errors::meth<&py_ghost>(), METH_O,
     "rock_death_ghost(objs): the break-up's ghosting as its caller makes it "
     "(rocks_native.h THE BREAK-UP CALL)."},
    {"rock_family", cxx_errors::meth<&py_rock_family>(), METH_O,
     "rock_family(obj): obj's rock family, its record's (rocks_native.h THE ROCK MEMBERS; "
     "\"silicate\" until written)."},
    {"rock_set_family", cxx_errors::meth<&py_rock_set_family>(), METH_FASTCALL,
     "rock_set_family(obj, family): writes obj's rock family (rocks_native.h THE ROCK "
     "MEMBERS); RockClass_Create's write."},
    {"rock_generation", cxx_errors::meth<&py_rock_generation>(), METH_O,
     "rock_generation(obj): obj's break-up generation, its record's (rocks_native.h THE ROCK "
     "MEMBERS; 0 until written)."},
    {"rock_test_set_generation", cxx_errors::meth<&py_rock_test_set_generation>(),
     METH_FASTCALL,
     "TEST-ONLY: rock_test_set_generation(obj, generation): writes obj's break-up generation "
     "(rocks_native.h THE ROCK MEMBERS; tests/helpers/rock_members.py)."},
    {"rock_death_drain_vfx", cxx_errors::meth<&py_drain_vfx>(), METH_NOARGS,
     "rock_death_drain_vfx(): every queued death VFX spec, oldest first, the ring emptied "
     "(rocks_native.h THE DEATH VFX RING). engine.rocks.death.drain_death_vfx is this "
     "function."},
    {"rock_death_test_push_vfx", cxx_errors::meth<&py_test_push_vfx>(), METH_O,
     "TEST-ONLY: rock_death_test_push_vfx(spec): spec pushed onto THE DEATH VFX RING as the "
     "break-up pushes (the cap read at the push); rock_death_reset empties it."},
    {"_test_set_rock",
     cxx_errors::meth<&py_test_set_rock>(),
     METH_FASTCALL,
     "TEST-ONLY: _test_set_rock(obj, flag): THE FLAG written alone (no BECOME), as the deleted "
     "`__class__` swap did for tests."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

bool is_rock(PyObject* o) {
    const dauntless::combat::ObjectRow* r = objects::record_of(o);
    return r != nullptr && r->is_rock != 0;
}

int set_rock(PyObject* o, bool flag) {
    bool row = false;
    dauntless::combat::ObjectRow* r = objects::record_for_write(o, "SetupProperties", &row);
    if (r == nullptr) {
        if (!PyErr_Occurred())
            PyErr_Format(PyExc_TypeError, "a rock flag needs an ObjectClass, not %R",
                         reinterpret_cast<PyObject*>(Py_TYPE(o)));
        return -1;
    }
    r->is_rock = flag ? 1 : 0;
    if (row) objects::wrote();
    index_set_rock(o, flag);
    return call_mod_void("engine.appc.proximity_cache", "bump", {});
}

int become_rock(PyObject* ship) {
    if (set_rock(ship, true) < 0) return -1;
    return become(ship);
}

int maybe_become_rock(PyObject* ship) {
    if (is_rock(ship)) return become(ship) < 0 ? -1 : 1;
    Ref ship_cls(mod_attr("engine.appc.ships", "ShipClass"));
    if (!ship_cls) return -1;
    if (reinterpret_cast<PyObject*>(Py_TYPE(ship)) != ship_cls.get()) return 0;
    Ref genus(ncall(ship, "GetGenus", {}));
    Ref as_int(genus ? PyNumber_Long(genus.get()) : nullptr);
    if (!as_int) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    Ref asteroid(mod_attr("App", "GENUS_ASTEROID"));
    if (!asteroid) return -1;
    const int eq = PyObject_RichCompareBool(as_int.get(), asteroid.get(), Py_EQ);
    if (eq <= 0) return eq;
    return become_rock(ship) < 0 ? -1 : 1;
}

int begin(PyObject* rock, PyObject* killer) {
    if (main_first("rock_death.begin") < 0) return -1;  // AB-2: the thread first
    if (rock == Py_None) return 0;
    if (objects::is_object_class(rock) != 1) {
        PyErr_Format(PyExc_TypeError, "rock_death.begin: a rock is an ObjectClass, not %.200s",
                     Py_TYPE(rock)->tp_name);
        return -1;
    }
    if (countdown_walks::rock_is_dying(rock)) return 0;
    {
        Ref dead(rock_call(rock, "IsDead", {}));
        const int t = dead ? PyObject_IsTrue(dead.get()) : -1;
        if (t != 0) return t < 0 ? -1 : 0;
    }
    if (Ref r(rock_call(rock, "SetDying", {Py_True})); !r) return -1;
    Ref pset(rock_call(rock, "GetContainingSet", {}));
    if (!pset) return -1;
    Ref name(rock_call(rock, "GetName", {}));
    if (!name) return -1;
    // The death script in the presentation scope, as a ship's (ruling R1);
    // raise-safe. A rock no App class gives RunDeathScript runs none (the
    // deleted call met TGObject's silent stub).
    {
        bool missing = false;
        Ref r;
        {
            presrng::Scope scope;
            r.reset(fixed_call(rock, "RunDeathScript", nullptr, 0, &missing));
        }
        if (!r && !missing && swallow("rock death script") < 0) return -1;
    }
    if (death::broadcast_exploding_entry(rock, killer) < 0) return -1;
    // The parent stops colliding at once (E1M2's authored death script does
    // the same), so the grind path cannot damage the pieces born inside it.
    {
        Ref zero(PyLong_FromLong(0));
        if (!zero) return -1;
        if (Ref r(rock_call(rock, "SetCollisionsOn", {zero.get()})); !r) return -1;
    }
    // The lifetime AFTER the death script: that is where E1M2 sets it.
    double life;
    if (life_of(rock, &life) < 0) return -1;
    countdown_walks::rock_begin(rock, life);
    if (pset.get() != Py_None) {
        if (call_break_up(rock, pset.get(), name.get(), killer) < 0 &&
            swallow("rock breakup") < 0)
            return -1;
        return 0;
    }
    // Pieces need a set to join, so a set-less rock cannot break up, and
    // the countdown drops it without a retire. Say so once, not silently.
    if (!g_warned_setless) {
        g_warned_setless = true;
        Ref text(PyObject_Str(name.get()));
        Ref err(text ? PyObject_CallOneArg(PyExc_RuntimeError, text.get()) : nullptr);
        Ref what(err ? PyUnicode_FromString("set-less dying rock: no breakup") : nullptr);
        if (!what || dev_log::log_swallowed(what.get(), err.get()) < 0) return -1;
    }
    return 0;
}

void reset_setless_warning() { g_warned_setless = false; }

int refuse_off_main(const char* entry) { return main_first(entry); }

void clear_death_vfx() {
    std::vector<PyObject*> gone(g_vfx.begin(), g_vfx.end());
    g_vfx.clear();
    release_all(gone);
}

int call_break_up(PyObject* rock, PyObject* pset, PyObject* name, PyObject* killer) {
    if (main_first("rock death break-up") < 0) return -1;
    const int seen = observe(g_breakup_observer, g_breakup_body, {rock, pset, name, killer});
    if (seen != 0) return seen < 0 ? -1 : 0;
    return break_up_body(rock, pset, name, killer);  // THE BREAK-UP, directly
}

int call_ghost(PyObject* objs) {
    if (main_first("rock death ghost") < 0) return -1;
    const int seen = observe(g_ghost_observer, g_ghost_body, {objs});
    if (seen != 0) return seen < 0 ? -1 : 0;
    return rock_ghosts::ghost(objs);  // THE GHOSTING, directly
}

int log_set_ai_ignored(PyObject* rock) {
    Ref name(ncall(rock, "GetName", {}));
    Ref text(name ? PyObject_Str(name.get()) : nullptr);
    Ref err(text ? PyObject_CallOneArg(PyExc_RuntimeError, text.get()) : nullptr);
    Ref what(err ? PyUnicode_FromString("SetAI on a rock ignored") : nullptr);
    if (!what) return -1;
    return dauntless::host::dev_log::log_swallowed(what.get(), err.get());   // the C log (OVR-1 slice 4f)
}

int install(PyObject* module) {
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(mod_name);
            return -1;
        }
    }
    Py_DECREF(mod_name);
    // The bodies the TEST-ONLY observers are handed (rock_ghosts installs
    // its binding first).
    for (auto [body, name] : {std::pair<PyObject**, const char*>{&g_breakup_body,
                                                                "rock_death_break_up_body"},
                              {&g_ghost_body, "rock_death_ghost_body"},
                              {&g_plan_body, "rock_breakup_plan"}}) {
        Py_CLEAR(*body);
        if ((*body = PyObject_GetAttrString(module, name)) == nullptr) return -1;
    }
    // THE PLAN's constants, bound by engine/rocks/breakup.py.
    PyObject* k = Py_BuildValue(
        "{s:d,s:d,s:d,s:l,s:d,s:d,s:d,s:l,s:d,s:d,s:l,s:d,s:l}", "kMajorMinRadiusGU",
        kMajorMinRadiusGU, "kChunkMinRadiusGU", kChunkMinRadiusGU, "kRemnantFrac", kRemnantFrac,
        "kSmallMaxCount", kSmallMaxCount, "kSmallRadiusMinGU", kSmallRadiusMinGU,
        "kSmallRadiusMaxGU", kSmallRadiusMaxGU, "kSmallVolumeFrac", kSmallVolumeFrac,
        "kSmallMaxDraws", kSmallMaxDraws, "kTinySmallRadiusMinFrac", kTinySmallRadiusMinFrac,
        "kTinySmallRadiusMaxFrac", kTinySmallRadiusMaxFrac, "kMaxMajorGeneration",
        kMaxMajorGeneration, "kSeparationSpeedGU", kSeparationSpeedGU, "kSpreadCandidates",
        kSpreadCandidates);
    if (k == nullptr || PyModule_AddObject(module, "ROCK_BREAKUP", k) < 0) {
        Py_XDECREF(k);
        return -1;
    }
    return 0;
}

}  // namespace dauntless::host::rocks
