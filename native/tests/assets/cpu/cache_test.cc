#include <gtest/gtest.h>
#include <assets/cache.h>
#include <nif/file.h>

#include <filesystem>
#include "support/content_root.h"

#include <assets/mesh_fix.h>
#include <algorithm>
#include <fstream>
#include <sstream>
#include <string>

namespace fs = std::filesystem;

namespace {

fs::path galaxy_path() {
    return test_support::game_root() / "data/Models/Ships/Galaxy/Galaxy.nif";
}
fs::path fed_high_path() {
    return test_support::game_root() / "data/Models/SharedTextures/FedShips/High";
}
fs::path fed_medium_path() {
    return test_support::game_root() / "data/Models/SharedTextures/FedShips/Medium";
}
fs::path dauntless_tga_path() {
    return test_support::game_root() / "data/Models/SharedTextures/FedShips/High/Dauntless.tga";
}
fs::path venture_tga_path() {
    return test_support::game_root() / "data/Models/SharedTextures/FedShips/High/Venture.tga";
}
fs::path dbridge_path() {
    return test_support::game_root() / "data/Models/Sets/DBridge/Dbridge.NIF";
}
fs::path dbridge_tex_path() {
    return test_support::game_root() / "data/Models/Sets/DBridge/High";
}
bool game_data_present() {
    return fs::exists(galaxy_path());
}

assets::AssetCache::Config stub_config() {
    assets::AssetCache::Config cfg;
    cfg.texture_uploader = [](const assets::Image&, bool) {
        return assets::Texture(/*id=*/0, 1, 1, false);
    };
    cfg.mesh_uploader = [](assets::MeshCpu cpu) {
        return assets::Mesh(0, 0, 0,
            static_cast<std::uint32_t>(cpu.indices.size()),
            cpu.material_index, cpu.node_index);
    };
    return cfg;
}

}  // namespace

TEST(AssetCacheTest, LoadSamePathReturnsSameHandle) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";

    assets::AssetCache cache(stub_config());
    auto a = cache.load(galaxy_path(), fed_high_path());
    auto b = cache.load(galaxy_path(), fed_high_path());
    EXPECT_EQ(a.get(), b.get());
}

TEST(AssetCacheTest, DifferentSearchPathThrows) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";

    assets::AssetCache cache(stub_config());
    cache.load(galaxy_path(), fed_high_path());
    EXPECT_THROW(
        cache.load(galaxy_path(), fed_medium_path()),
        assets::AssetError);
}

TEST(AssetCacheTest, EvictDropsCachePin) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";

    assets::AssetCache cache(stub_config());
    auto handle = cache.load(galaxy_path(), fed_high_path());
    cache.evict(galaxy_path());
    // Outstanding handle still keeps the model alive.
    EXPECT_TRUE(handle != nullptr);
}

// --- Federation registry / hull-name variants (BC ReplaceTexture) -----------

// A registry replacement yields a DISTINCT model from the plain load, and swaps
// exactly one texture (the matched registry glow) -> one appended texture.
TEST(AssetCacheTest, RegistryReplacementProducesDistinctVariant) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dauntless_tga_path()))
        GTEST_SKIP() << "Dauntless.tga not installed";

    assets::AssetCache cache(stub_config());
    auto plain = cache.load(galaxy_path(), fed_high_path());
    std::vector<assets::TextureReplacement> reps{
        {"ID", dauntless_tga_path().string()}};
    auto variant = cache.load(galaxy_path(), {fed_high_path()}, reps);

    EXPECT_NE(plain.get(), variant.get());
    EXPECT_EQ(variant->textures.size(), plain->textures.size() + 1);
}

// interior load flag: a distinct cached variant, same shape as geosphere.
TEST(AssetCacheTest, InteriorLoadIsADistinctCachedVariant) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dbridge_path())) GTEST_SKIP() << "DBridge not installed";

    assets::AssetCache cache(stub_config());
    auto plain    = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false);
    auto interior = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false, true);
    auto again    = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false, true);
    EXPECT_NE(plain.get(), interior.get());
    EXPECT_EQ(interior.get(), again.get());
}

// Bridge-editor shape identity (spec 2026-10-08-bridge-emitters §4): an
// interior load carries the NIF's content hash -- the SAME fnv1a64 of the raw
// file bytes the mesh-fix lookup uses -- and every other load leaves it empty.
TEST(AssetCacheTest, InteriorLoadCarriesTheNifContentHash) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dbridge_path())) GTEST_SKIP() << "DBridge not installed";

    assets::AssetCache cache(stub_config());
    auto plain    = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false);
    auto interior = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false, true);

    std::ifstream in(dbridge_path(), std::ios::binary);
    std::ostringstream ss;
    ss << in.rdbuf();
    EXPECT_EQ(interior->content_hash, assets::fnv1a64_hex(ss.str()));
    EXPECT_EQ(interior->content_hash.size(), 16u);
    EXPECT_TRUE(plain->content_hash.empty());
}

// The sibling-overlay directory list (spec 2026-10-09-bridge-pbr §9.2/§9.3)
// is folded into the cache key like scale/geosphere/interior: two interior
// loads of the same NIF that differ only in sibling_overlay_dirs must be
// distinct cached entries.
TEST(AssetCacheTest, OverlayDirsAreAPartOfTheInteriorCacheKey) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dbridge_path())) GTEST_SKIP() << "DBridge not installed";

    assets::AssetCache cache(stub_config());
    auto a = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false, true, {});
    auto b = cache.load(dbridge_path(), {dbridge_tex_path()}, {}, {}, 1.0f, false, true,
                        {fs::temp_directory_path()});
    EXPECT_NE(a.get(), b.get());
}

// Regression: BC's ReplaceTexture path OMITS the LOD subdir
// ("FedShips/Dauntless.tga" when the real file is FedShips/High/Dauntless.tga).
// The replacement must still resolve by basename against the search dirs — a
// direct open of the literal path would fail and silently skip the swap.
TEST(AssetCacheTest, RegistryReplacementResolvesBcStyleLodPath) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dauntless_tga_path()))
        GTEST_SKIP() << "Dauntless.tga not installed";

    assets::AssetCache cache(stub_config());
    auto plain = cache.load(galaxy_path(), fed_high_path());
    std::vector<assets::TextureReplacement> reps{
        {"ID", "Data/Models/SharedTextures/FedShips/Dauntless.tga"}};  // no /High
    auto variant = cache.load(galaxy_path(), {fed_high_path()}, reps);

    EXPECT_NE(plain.get(), variant.get());
    EXPECT_EQ(variant->textures.size(), plain->textures.size() + 1);
}

// Same NIF + same registry dedupes to one handle; a DIFFERENT registry is a
// separate handle.
TEST(AssetCacheTest, SameRegistrySharesDifferentRegistryDistinct) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    if (!fs::exists(dauntless_tga_path()) || !fs::exists(venture_tga_path()))
        GTEST_SKIP() << "shared registry textures not installed";

    assets::AssetCache cache(stub_config());
    std::vector<assets::TextureReplacement> dauntless{
        {"ID", dauntless_tga_path().string()}};
    std::vector<assets::TextureReplacement> venture{
        {"ID", venture_tga_path().string()}};

    auto a = cache.load(galaxy_path(), {fed_high_path()}, dauntless);
    auto b = cache.load(galaxy_path(), {fed_high_path()}, dauntless);
    auto c = cache.load(galaxy_path(), {fed_high_path()}, venture);

    EXPECT_EQ(a.get(), b.get());   // same registry -> shared
    EXPECT_NE(a.get(), c.get());   // different registry -> distinct
}

// --- Mesh fixes (hull name-cut fix) -----------------------------------------

namespace {
std::string file_bytes(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    std::ostringstream ss; ss << in.rdbuf(); return ss.str();
}
fs::path temp_fix_dir(const char* tag) {
    auto d = fs::temp_directory_path() / (std::string("dauntless_mesh_fix_") + tag);
    fs::remove_all(d); fs::create_directories(d); return d;
}
}  // namespace

TEST(AssetCacheMeshFix, EmptyFixFileAppliesAndChangesCacheKey) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    auto dir = temp_fix_dir("empty");
    std::ofstream(dir / (assets::fnv1a64_hex(file_bytes(galaxy_path())) + ".json"))
        << R"({"format":1,"merges":[]})";

    assets::AssetCache plain(stub_config());
    auto cfg = stub_config();
    cfg.mesh_fix_dir = [dir] { return dir; };
    assets::AssetCache fixed(cfg);
    auto a = plain.load(galaxy_path(), fed_high_path());
    auto b = fixed.load(galaxy_path(), fed_high_path());
    // An empty merge list changes nothing visible...
    EXPECT_EQ(a->meshes.size(), b->meshes.size());
    // ...and two loads through the fixed cache share one entry.
    EXPECT_EQ(b.get(), fixed.load(galaxy_path(), fed_high_path()).get());
}

TEST(AssetCacheMeshFix, RefusedFixLoadsUnpatched) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    auto dir = temp_fix_dir("refused");
    std::ofstream(dir / (assets::fnv1a64_hex(file_bytes(galaxy_path())) + ".json"))
        << R"({"format":1,"merges":[{"patch":{"block":0,"name":"nope"},
              "target":{"block":1,"name":"nope"},"uvs":[],"weld":[],"normals":null}]})";
    assets::AssetCache plain(stub_config());
    auto cfg = stub_config();
    cfg.mesh_fix_dir = [dir] { return dir; };
    assets::AssetCache fixed(cfg);
    EXPECT_EQ(plain.load(galaxy_path(), fed_high_path())->meshes.size(),
              fixed.load(galaxy_path(), fed_high_path())->meshes.size());
}

TEST(AssetCacheMeshFix, MalformedFixFileLoadsUnpatched) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    auto dir = temp_fix_dir("malformed");
    std::ofstream(dir / (assets::fnv1a64_hex(file_bytes(galaxy_path())) + ".json")) << "{ nope";
    auto cfg = stub_config();
    cfg.mesh_fix_dir = [dir] { return dir; };
    assets::AssetCache fixed(cfg);
    EXPECT_NO_THROW(fixed.load(galaxy_path(), fed_high_path()));
}

TEST(AssetCacheMeshFix, NoFixDirConfiguredIsTodayBehaviour) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    auto cfg = stub_config();
    cfg.mesh_fix_dir = [] { return fs::path(); };
    assets::AssetCache c(cfg);
    EXPECT_NO_THROW(c.load(galaxy_path(), fed_high_path()));
}

// Ruling 1: one cache, with a mutable mesh_fix_dir, keys fixed and unfixed
// loads of the SAME nif_path apart. The two-cache tests above can't show
// this -- they prove each cache is internally consistent, not that a single
// cache's key changes when the fix directory's contents change underneath
// it.
TEST(AssetCacheMeshFix, OneCacheKeysFixedAndUnfixedLoadsApart) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    auto dir = std::make_shared<fs::path>();  // empty => no fix dir configured

    auto cfg = stub_config();
    cfg.mesh_fix_dir = [dir] { return *dir; };
    assets::AssetCache cache(cfg);

    auto a = cache.load(galaxy_path(), fed_high_path());  // handle A: unfixed

    auto fix_dir = temp_fix_dir("one_cache");
    std::ofstream(fix_dir / (assets::fnv1a64_hex(file_bytes(galaxy_path())) + ".json"))
        << R"({"format":1,"merges":[]})";
    *dir = fix_dir;

    auto b = cache.load(galaxy_path(), fed_high_path());  // handle B: fixed
    EXPECT_NE(a.get(), b.get());

    auto c = cache.load(galaxy_path(), fed_high_path());  // same fix dir again
    EXPECT_EQ(b.get(), c.get());
}

// Real-asset proof: the committed Galaxy fix (Task 5) actually merges the ID
// patch shape into the saucer -- one fewer mesh, one fewer material, and
// fewer total vertices than the welded seam once had (welding removes the
// duplicate seam verts the patch and target used to carry separately).
TEST(AssetCacheMeshFix, RealGalaxyLosesItsIdPatch) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";
    const fs::path fixes = fs::path(OPEN_STBC_PROJECT_ROOT) / "native/assets/mesh_fixes";
    ASSERT_TRUE(fs::exists(fixes / (assets::fnv1a64_hex(file_bytes(galaxy_path())) + ".json")))
        << "committed Galaxy fix missing";
    auto cfg = stub_config();
    cfg.keep_cpu_data = true;
    assets::AssetCache plain(cfg);
    cfg.mesh_fix_dir = [fixes] { return fixes; };
    assets::AssetCache fixed(cfg);
    auto a = plain.load(galaxy_path(), fed_high_path());
    auto b = fixed.load(galaxy_path(), fed_high_path());

    // One mesh fewer: the ID patch shape is hidden and skipped.
    EXPECT_EQ(b->meshes.size() + 1, a->meshes.size());
    // No surviving texture was loaded from an "ID" source. Use the model's
    // texture-source bookkeeping if it exposes one; otherwise count materials
    // (the patch's material is gone).
    EXPECT_EQ(b->materials.size() + 1, a->materials.size());
    // Total vertices = old total − welded seam vertices.
    auto verts = [](const assets::Model& m) {
        std::size_t n = 0;
        for (const auto& mesh : m.meshes) if (auto c = mesh.cpu_data()) n += c->vertices.size();
        return n;
    };
    EXPECT_LT(verts(*b), verts(*a));
}

// Extracts a top-level `"source": "..."` string field from raw fix-file
// JSON text without pulling nlohmann into this test binary (parse_mesh_fix
// itself ignores the field). Good enough for the fixed, generator-written
// shape of every committed fix file.
namespace {
std::string mesh_fix_source_field(const std::string& text) {
    auto key = text.find("\"source\"");
    if (key == std::string::npos) return {};
    auto colon = text.find(':', key);
    if (colon == std::string::npos) return {};
    auto q1 = text.find('"', colon + 1);
    if (q1 == std::string::npos) return {};
    auto q2 = text.find('"', q1 + 1);
    if (q2 == std::string::npos) return {};
    return text.substr(q1 + 1, q2 - q1 - 1);
}
}  // namespace

// Gate: every committed fix file in native/assets/mesh_fixes must actually
// apply cleanly against the real stock NIF it names, and its filename stem
// must be that NIF's own content hash (so it will ever be found at
// runtime). Catches a fix that silently stopped applying (a hull edit
// upstream, a stray hand-edit) without needing a per-ship named test.
TEST(AssetCacheMeshFix, EveryCommittedFixApplies) {
    if (!game_data_present()) GTEST_SKIP() << "game/ not installed";

    const fs::path fixes = fs::path(OPEN_STBC_PROJECT_ROOT) / "native/assets/mesh_fixes";
    std::vector<fs::path> fix_files;
    for (const auto& entry : fs::directory_iterator(fixes))
        if (entry.path().extension() == ".json") fix_files.push_back(entry.path());
    std::sort(fix_files.begin(), fix_files.end());

    auto cfg = stub_config();
    assets::AssetCache plain(cfg);
    cfg.mesh_fix_dir = [fixes] { return fixes; };
    assets::AssetCache fixed(cfg);

    std::size_t merge_fixes = 0;
    for (const auto& fix_path : fix_files) {
        SCOPED_TRACE(fix_path.string());
        const auto text = file_bytes(fix_path);
        const auto rel = mesh_fix_source_field(text);
        ASSERT_FALSE(rel.empty()) << "fix file has no \"source\" field";

        const fs::path nif_path = test_support::game_root() / rel;
        if (!fs::exists(nif_path)) {
            GTEST_SKIP() << "content missing: " << nif_path.string();
        }

        const auto nif_bytes = file_bytes(nif_path);
        EXPECT_EQ(assets::fnv1a64_hex(nif_bytes), fix_path.stem().string())
            << "fix filename does not match the content hash of " << rel;

        auto file = nif::load(nif_path);
        std::string parse_error;
        auto fix = assets::parse_mesh_fix(text, &parse_error);
        ASSERT_TRUE(fix.has_value()) << "parse failed: " << parse_error;
        EXPECT_EQ(assets::apply_mesh_fix(file, *fix), "")
            << "committed fix was refused";
        if (!fix->merges.empty()) ++merge_fixes;

        std::vector<fs::path> search{nif_path.parent_path() / "High", fed_high_path()};
        auto a = plain.load(nif_path, search);
        auto b = fixed.load(nif_path, search);
        const std::size_t hidden = fix->merges.size();   // one hidden patch per merge
        EXPECT_EQ(b->meshes.size() + hidden, a->meshes.size() + fix->added_shapes.size())
            << "fixed model should lose exactly one mesh per merge (the hidden patch) "
               "and gain one per added shape";
    }
    EXPECT_EQ(merge_fixes, 5u) << "expected exactly 5 committed hull merge fixes (High LOD only)";
}
