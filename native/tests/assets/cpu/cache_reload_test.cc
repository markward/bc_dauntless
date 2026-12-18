// AssetCache::reload -- the Bridge Editor's Refresh (spec
// docs/superpowers/specs/2026-12-14-bridge-editor-refresh-design.md): an
// interior model is built again from the files on disk. Uses the committed
// cube fixture (one material, a four-frame flipbook of 001..004_glow.tga)
// copied into a temp directory, so no BC install is needed.
#include <gtest/gtest.h>
#include <assets/cache.h>
#include <assets/gpu_names.h>
#include <assets/mesh_fix.h>
#include <assets/path_resolver.h>
#include <assets/texture.h>
#include <nif/file.h>

#include "support/content_root.h"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <variant>
#include <vector>
#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#endif

namespace fs = std::filesystem;
using S = assets::Material::StageSlot;

namespace {

int pid() {
#ifdef _WIN32
    return _getpid();
#else
    return static_cast<int>(getpid());
#endif
}

// A valid `width`x1 24-bit uncompressed TGA: files are told apart by the
// width of the texture they become.
void write_tga(const fs::path& p, std::uint8_t width) {
    std::vector<std::uint8_t> bytes = {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                       width, 0, 1, 0, 24, 0};
    bytes.resize(bytes.size() + 3u * width, 0x80);
    std::ofstream out(p, std::ios::binary | std::ios::trunc);
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
}

// What a half-written export looks like to the decoder.
void write_garbage(const fs::path& p) {
    std::ofstream out(p, std::ios::binary | std::ios::trunc);
    const std::uint8_t garbage[] = {0xDE, 0xAD, 0xBE, 0xEF, 0x01, 0x02};
    out.write(reinterpret_cast<const char*>(garbage), sizeof(garbage));
}

std::string file_bytes(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

class CacheReload : public ::testing::Test {
protected:
    fs::path root, mod, stock, fixes, nif;

    void SetUp() override {
        root = fs::temp_directory_path() /
               ("dauntless-cache-reload-" + std::to_string(pid()) + "-" +
                ::testing::UnitTest::GetInstance()->current_test_info()->name());
        fs::remove_all(root);
        mod = root / "mod";      // the albedos live here, so siblings do too
        stock = root / "stock";  // the last search path: empty
        fixes = root / "fixes";
        fs::create_directories(mod);
        fs::create_directories(stock);
        fs::create_directories(fixes);
        const fs::path src = test_support::project_root() / "native" / "tests" /
                             "assets" / "fixtures" / "animate_test_cube";
        nif = mod / "AnimateTest.nif";
        fs::copy_file(src / "AnimateTest.nif", nif);
        for (int i = 1; i <= 4; ++i)
            write_tga(mod / ("00" + std::to_string(i) + "_glow.tga"),
                      static_cast<std::uint8_t>(10 + i));
    }
    void TearDown() override {
        std::error_code ec;
        fs::remove_all(root, ec);
    }

    assets::AssetCache::Config config() {
        assets::AssetCache::Config cfg;
        cfg.texture_uploader = [](const assets::Image& img, bool) {
            return assets::Texture(/*id=*/0, img.width, img.height, false);
        };
        cfg.mesh_uploader = [](assets::MeshCpu cpu) {
            return assets::Mesh(0, 0, 0, static_cast<std::uint32_t>(cpu.indices.size()),
                                cpu.material_index, cpu.node_index);
        };
        cfg.mesh_fix_dir = [d = fixes] { return d; };
        return cfg;
    }
    assets::ModelHandle load(assets::AssetCache& c) {
        return c.load(nif, {mod, stock}, {}, {}, 1.0f, false, /*interior=*/true, {});
    }
    assets::ModelHandle reload(assets::AssetCache& c, assets::ReloadReport* r = nullptr) {
        return c.reload(nif, {mod, stock}, {}, {}, 1.0f, false, /*interior=*/true, {}, r);
    }

    // The cube's one textured material (animated, unless a Lottie file took
    // the flipbook's place).
    static const assets::Material& material(const assets::Model& m) {
        for (const auto& mat : m.materials)
            if (mat.stages[static_cast<std::size_t>(S::Base)].texture_index >= 0) return mat;
        ADD_FAILURE() << "the cube has no textured material";
        return m.materials.at(0);
    }
    static const assets::Texture* stage(const assets::Model& m, S slot) {
        const int idx = material(m).stages[static_cast<std::size_t>(slot)].texture_index;
        return idx < 0 ? nullptr : &m.textures[static_cast<std::size_t>(idx)];
    }
    static std::uint32_t width(const assets::Model& m, S slot) {
        const auto* t = stage(m, slot);
        return t ? t->width() : 0u;
    }
    static std::uint32_t frame_width(const assets::Model& m, std::size_t frame) {
        const auto& anim = m.texture_animations.at(
            static_cast<std::size_t>(material(m).animation_index));
        return m.textures[static_cast<std::size_t>(anim.texture_indices.at(frame))].width();
    }
};

}  // namespace

TEST_F(CacheReload, RereadsAlbedosSiblingsAndFlipbookFrames) {
    write_tga(mod / "001_normal.tga", 20);
    write_tga(mod / "001_emissive.tga", 21);
    assets::AssetCache cache(config());
    auto before = load(cache);
    ASSERT_EQ(width(*before, S::Base), 11u);
    ASSERT_EQ(width(*before, S::Bump), 20u);
    ASSERT_EQ(width(*before, S::Emissive), 21u);
    ASSERT_EQ(width(*before, S::Orm), 0u) << "no _orm on disk yet";
    ASSERT_EQ(frame_width(*before, 1), 12u);

    write_tga(mod / "001_glow.tga", 31);    // the albedo, rewritten
    write_tga(mod / "001_normal.tga", 32);  // an existing sibling, rewritten
    write_tga(mod / "001_orm.tga", 33);     // a NEW sibling
    fs::remove(mod / "001_emissive.tga");   // a sibling deleted
    write_tga(mod / "002_glow.tga", 34);    // a flipbook frame, rewritten

    assets::ReloadReport report;
    auto after = reload(cache, &report);

    ASSERT_NE(after.get(), before.get()) << "a reload never returns the cached model";
    EXPECT_EQ(width(*after, S::Base), 31u);
    EXPECT_EQ(width(*after, S::Bump), 32u);
    EXPECT_EQ(width(*after, S::Orm), 33u) << "a sibling created after the load must appear";
    EXPECT_EQ(stage(*after, S::Emissive), nullptr) << "a deleted sibling must stop being used";
    EXPECT_EQ(frame_width(*after, 1), 34u);
    EXPECT_EQ(frame_width(*after, 2), 13u);
    EXPECT_TRUE(report.failed_files.empty());
    // Same geometry: everything keyed by mesh index stays valid.
    EXPECT_EQ(after->meshes.size(), before->meshes.size());
    EXPECT_EQ(after->content_hash, before->content_hash);
    // The model a holder still draws is untouched.
    EXPECT_EQ(width(*before, S::Base), 11u);
    EXPECT_EQ(width(*before, S::Emissive), 21u);
}

TEST_F(CacheReload, TheReloadedModelBecomesTheCachedOne) {
    assets::AssetCache cache(config());
    auto before = load(cache);
    auto after = reload(cache);
    EXPECT_NE(after.get(), before.get());
    EXPECT_EQ(load(cache).get(), after.get());
    // Pressed many times, nothing piles up: the cache keeps only the newest.
    std::weak_ptr<const assets::Model> old = before;
    before.reset();
    EXPECT_TRUE(old.expired());
}

TEST_F(CacheReload, AFileThatDoesNotDecodeKeepsThePreviousTextureAndIsReported) {
    write_tga(mod / "001_normal.tga", 20);
    assets::AssetCache cache(config());
    auto before = load(cache);

    write_garbage(mod / "001_glow.tga");     // albedo half-written
    write_garbage(mod / "001_normal.tga");   // sibling half-written
    write_tga(mod / "001_orm.tga", 33);      // a good file in the same refresh

    assets::ReloadReport report;
    auto after = reload(cache, &report);

    ASSERT_NE(after.get(), before.get());
    ASSERT_NE(stage(*after, S::Base), nullptr);
    ASSERT_NE(stage(*after, S::Bump), nullptr);
    EXPECT_EQ(width(*after, S::Base), 11u) << "not the checkerboard";
    EXPECT_EQ(stage(*after, S::Base)->gpu_names(), stage(*before, S::Base)->gpu_names())
        << "the previous GL texture is kept for the slot";
    EXPECT_EQ(stage(*after, S::Bump)->gpu_names(), stage(*before, S::Bump)->gpu_names());
    EXPECT_EQ(width(*after, S::Orm), 33u) << "the files that do decode still refresh";
    auto failed = report.failed_files;
    std::sort(failed.begin(), failed.end());
    EXPECT_EQ(failed, (std::vector<std::string>{"001_glow.tga", "001_normal.tga"}));

    // Fixed on disk: the next refresh reads it.
    write_tga(mod / "001_glow.tga", 40);
    write_tga(mod / "001_normal.tga", 41);
    assets::ReloadReport second;
    auto fixed = reload(cache, &second);
    EXPECT_EQ(width(*fixed, S::Base), 40u);
    EXPECT_EQ(width(*fixed, S::Bump), 41u);
    EXPECT_TRUE(second.failed_files.empty());
}

TEST_F(CacheReload, AKeptTextureSurvivesTwoRefreshesOfABrokenFile) {
    assets::AssetCache cache(config());
    auto first = load(cache);
    const auto names = stage(*first, S::Base)->gpu_names();
    write_garbage(mod / "001_glow.tga");
    auto second = reload(cache);
    first.reset();
    auto third = reload(cache);
    ASSERT_NE(stage(*third, S::Base), nullptr);
    EXPECT_EQ(stage(*third, S::Base)->gpu_names(), names);
    EXPECT_EQ(width(*third, S::Base), 11u);
}

TEST_F(CacheReload, ABrokenSiblingWithNothingToKeepIsSkippedAndReported) {
    assets::AssetCache cache(config());
    auto before = load(cache);
    write_garbage(mod / "001_orm.tga");   // the first _orm, half-written
    assets::ReloadReport report;
    auto after = reload(cache, &report);
    EXPECT_EQ(stage(*after, S::Orm), nullptr);
    EXPECT_EQ(width(*after, S::Base), 11u);
    EXPECT_EQ(report.failed_files, (std::vector<std::string>{"001_orm.tga"}));
}

TEST_F(CacheReload, AMissingFileIsNotAFailure) {
    assets::AssetCache cache(config());
    auto before = load(cache);
    fs::remove(mod / "003_glow.tga");
    assets::ReloadReport report;
    auto after = reload(cache, &report);
    EXPECT_TRUE(report.failed_files.empty());
    EXPECT_NE(frame_width(*after, 2), 13u) << "the deleted frame is the usual fallback";
}

TEST_F(CacheReload, PicksUpAMeshFixTextureSwapWrittenSinceTheLoad) {
    assets::AssetCache cache(config());
    auto before = load(cache);
    ASSERT_EQ(width(*before, S::Base), 11u);

    // A mesh fix naming a new albedo for the cube's shape, written after load.
    const nif::File f = nif::load(nif);
    int shape_block = -1;
    for (std::size_t i = 0; i < f.blocks.size(); ++i)
        if (std::holds_alternative<nif::NiTriShape>(f.blocks[i])) {
            shape_block = static_cast<int>(i);
            break;
        }
    ASSERT_GE(shape_block, 0);
    write_tga(mod / "swap.tga", 50);
    std::ofstream(fixes / (assets::fnv1a64_hex(file_bytes(nif)) + ".json"))
        << R"({"format":1,"textures":[{"block":)" << shape_block
        << R"(,"albedo":"swap.tga"}]})";

    // The holder names the model it replaces: the fix changes the cache key.
    auto after = cache.reload(nif, {mod, stock}, {}, {}, 1.0f, false, true, {},
                              nullptr, before);
    // The fix's image is loaded: the fix file was read again. (Which property
    // a shape draws with is the build's business, pinned by the mesh-fix
    // texture tests; the cube's own flipbook property keeps its Base.)
    const auto has_swap = [](const assets::Model& m) {
        return std::any_of(m.textures.begin(), m.textures.end(),
                           [](const assets::Texture& t) { return t.width() == 50u; });
    };
    EXPECT_FALSE(has_swap(*before));
    EXPECT_TRUE(has_swap(*after)) << "the reload reads the mesh fix again";
    EXPECT_EQ(load(cache).get(), after.get());
    // The cache lets go of the replaced model although its key differs.
    std::weak_ptr<const assets::Model> old = before;
    before.reset();
    EXPECT_TRUE(old.expired());
}

TEST_F(CacheReload, ANewLottieFileSetsAsideTheEmissiveMapLikeAFreshLoad) {
    write_tga(mod / "001_emissive.tga", 21);
    assets::AssetCache cache(config());
    auto before = load(cache);
    ASSERT_EQ(width(*before, S::Emissive), 21u);
    std::ofstream(mod / "001_glow.json") << "{}";
    auto after = reload(cache);
    EXPECT_EQ(stage(*after, S::Emissive), nullptr);
}

// ---- PathResolver::forget_listings ----------------------------------------

TEST(PathResolverForget, ADeletedFileIsNoLongerResolved) {
    const fs::path dir = fs::temp_directory_path() /
                         ("dauntless-resolver-forget-" + std::to_string(pid()));
    fs::remove_all(dir);
    fs::create_directories(dir);
    write_tga(dir / "a_orm.tga", 2);
    assets::PathResolver r;
    EXPECT_EQ(r.resolve("a_orm.tga", dir), dir / "a_orm.tga");
    fs::remove(dir / "a_orm.tga");
    r.forget_listings();
    EXPECT_THROW(r.resolve("a_orm.tga", dir), assets::TextureNotFound);
    fs::remove_all(dir);
}

// ---- Texture::share -------------------------------------------------------

namespace {
struct ReleaseCounter {
    int count = 0;
    ReleaseCounter() {
        // The queued work is dropped, never run: no GL context here.
        assets::set_gl_release_hook([this](assets::GlWork) { ++count; });
    }
    ~ReleaseCounter() { assets::set_gl_release_hook({}); }
};
}  // namespace

TEST(TextureShare, SharesTheNamesAndTheSize) {
    ReleaseCounter releases;
    assets::Texture a(/*id=*/7, 4, 2, true);
    assets::Texture b = a.share();
    EXPECT_EQ(b.gpu_names(), a.gpu_names());
    EXPECT_EQ(b.width(), 4u);
    EXPECT_EQ(b.height(), 2u);
    EXPECT_TRUE(b.has_mipmaps());
}

TEST(TextureShare, TheGlTextureIsReleasedOnlyByTheLastOwner) {
    ReleaseCounter releases;
    {
        assets::Texture a(/*id=*/7, 4, 2, true);
        {
            assets::Texture b = a.share();
            assets::Texture c = b.share();
        }
        EXPECT_EQ(releases.count, 0) << "the first owner still draws it";
    }
    EXPECT_EQ(releases.count, 1);
}

TEST(TextureShare, AnUnsharedTextureIsReleasedAsBefore) {
    ReleaseCounter releases;
    { assets::Texture a(/*id=*/7, 4, 2, true); }
    EXPECT_EQ(releases.count, 1);
}

TEST(TextureShare, SharingAnEmptyTextureIsEmpty) {
    assets::Texture none;
    assets::Texture b = none.share();
    EXPECT_EQ(b.gpu_names(), nullptr);
}
