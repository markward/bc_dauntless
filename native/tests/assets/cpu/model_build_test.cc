#include <gtest/gtest.h>
#include "model_build.h"
#include "normal_gen.h"

#include <nif/block.h>

#include "support/content_root.h"

#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>
#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#include "support/content_root.h"
#endif

namespace fs = std::filesystem;

namespace {

// Process id, used to keep concurrent test runs' temp dirs distinct.
// POSIX spells it getpid() in <unistd.h>; MSVC _getpid() in <process.h>.
inline int current_pid() {
#ifdef _WIN32
    return _getpid();
#else
    return ::getpid();
#endif
}

// Stubs return zero IDs so destructors short-circuit (no GL context here).
assets::Texture stub_texture(const assets::Image&, bool) {
    return assets::Texture(/*id=*/0, 1, 1, false);
}
assets::Mesh stub_mesh(assets::MeshCpu cpu) {
    return assets::Mesh(
        /*vao=*/0, /*vbo=*/0, /*ebo=*/0,
        static_cast<std::uint32_t>(cpu.indices.size()),
        cpu.material_index, cpu.node_index);
}

class ModelBuildTest : public ::testing::Test {
protected:
    fs::path tmp_dir;
    assets::PathResolver resolver;

    void SetUp() override {
        auto base = fs::temp_directory_path() / "assets-mb";
        for (int i = 0; ; ++i) {
            auto candidate = base;
            candidate += "-" + std::to_string(current_pid()) + "-" + std::to_string(i);
            if (!fs::exists(candidate)) { tmp_dir = candidate; break; }
        }
        fs::create_directories(tmp_dir);
    }
    void TearDown() override {
        std::error_code ec;
        fs::remove_all(tmp_dir, ec);
    }

    nif::File file_with_property_on_parent_node() {
        nif::File f;
        // Block 0: root NiNode with NO properties; child_link -> mid id 10
        nif::NiNode root;
        root.av.obj.name = "Root";
        root.child_links = {10};
        f.blocks.push_back(root);
        f.block_ids.push_back(0);

        // Block 1: mid NiNode that carries a NiMaterialProperty link.
        // child_link -> NiTriShape (id 20). property_link -> 30.
        nif::NiNode mid;
        mid.av.obj.name = "Mid";
        mid.child_links = {20};
        mid.av.property_links = {30};
        f.blocks.push_back(mid);
        f.block_ids.push_back(10);

        // Block 2: NiTriShape (id 20) with EMPTY property_links —
        // must inherit from Mid.
        nif::NiTriShape tri;
        tri.av.obj.name = "ChildShape";
        tri.data_link = 40;
        f.blocks.push_back(tri);
        f.block_ids.push_back(20);

        // Block 3: NiMaterialProperty (id 30) with distinguishable colors.
        nif::NiMaterialProperty mp;
        mp.diffuse = {0.25f, 0.5f, 0.75f};
        f.blocks.push_back(mp);
        f.block_ids.push_back(30);

        // Block 4: NiTriShapeData (id 40)
        nif::NiTriShapeData d;
        d.num_vertices = 3;
        d.has_vertices = true;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        d.has_uv = true;
        d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
        d.num_triangles = 1;
        d.triangles.push_back({0, 1, 2});
        f.blocks.push_back(d);
        f.block_ids.push_back(40);

        return f;
    }

    nif::File trivial_file_with_one_trishape() {
        nif::File f;
        // Block 0: root NiNode, child_link -> 1
        nif::NiNode root;
        root.av.obj.name = "Root";
        root.child_links = {1};
        f.blocks.push_back(root);
        // Block 1: NiTriShape, data_link -> 2
        nif::NiTriShape tri;
        tri.av.obj.name = "Saucer";
        tri.data_link = 2;
        f.blocks.push_back(tri);
        // Block 2: NiTriShapeData
        nif::NiTriShapeData d;
        d.num_vertices = 3;
        d.has_vertices = true;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        d.has_uv = true;
        d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
        d.num_triangles = 1;
        d.triangles.push_back({0, 1, 2});
        f.blocks.push_back(d);
        return f;
    }

    // Root node with two NiTriShapes: one visible (flags bit0 clear) and one
    // HIDDEN (flags bit0 set, 0x0005 — exactly how BC character NIFs flag their
    // 3ds Max "Biped Object" skeleton-placeholder boxes). The hidden one must
    // never enter the built model.
    nif::File file_with_hidden_and_visible_shapes() {
        nif::File f;
        // Block 0: root NiNode, children -> 1 (visible), 3 (hidden)
        nif::NiNode root;
        root.av.obj.name = "Root";
        root.child_links = {1, 3};
        f.blocks.push_back(root);
        f.block_ids.push_back(0);

        // Block 1: VISIBLE NiTriShape (flags default 0 -> bit0 clear)
        nif::NiTriShape vis;
        vis.av.obj.name = "RealMesh";
        vis.data_link = 2;
        f.blocks.push_back(vis);
        f.block_ids.push_back(1);

        // Block 2: data for the visible shape
        nif::NiTriShapeData dv;
        dv.num_vertices = 3;
        dv.has_vertices = true;
        dv.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        dv.num_triangles = 1;
        dv.triangles.push_back({0, 1, 2});
        f.blocks.push_back(dv);
        f.block_ids.push_back(2);

        // Block 3: HIDDEN NiTriShape ("Biped Object"), flags 0x0005 (bit0 set)
        nif::NiTriShape hid;
        hid.av.obj.name = "Biped Object";
        hid.av.flags = 0x0005;
        hid.data_link = 4;
        f.blocks.push_back(hid);
        f.block_ids.push_back(3);

        // Block 4: data for the hidden shape
        nif::NiTriShapeData dh;
        dh.num_vertices = 3;
        dh.has_vertices = true;
        dh.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        dh.num_triangles = 1;
        dh.triangles.push_back({0, 1, 2});
        f.blocks.push_back(dh);
        f.block_ids.push_back(4);

        return f;
    }

    // Root node -> child node translated to (100, 0, 0) -> a NiTriShape whose
    // verts sit near the CHILD's origin ((0,0,0),(1,0,0),(0,1,0)). The
    // node->model bake must push the sampled surface points to ~(100, *, *),
    // proving they're in MODEL space, not node-local (which would be ~origin).
    nif::File file_with_translated_child_shape() {
        nif::File f;
        // Block 0: root NiNode -> child node (block 1)
        nif::NiNode root;
        root.av.obj.name = "Root";
        root.child_links = {1};
        f.blocks.push_back(root);
        f.block_ids.push_back(0);

        // Block 1: child NiNode translated +100 in X -> shape (block 2)
        nif::NiNode child;
        child.av.obj.name = "Offset";
        child.av.translation = {100.0f, 0.0f, 0.0f};
        child.child_links = {2};
        f.blocks.push_back(child);
        f.block_ids.push_back(1);

        // Block 2: NiTriShape parented to the translated child
        nif::NiTriShape sh;
        sh.av.obj.name = "OffsetMesh";
        sh.data_link = 3;
        f.blocks.push_back(sh);
        f.block_ids.push_back(2);

        // Block 3: data — verts near node origin
        nif::NiTriShapeData d;
        d.num_vertices = 3;
        d.has_vertices = true;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        d.num_triangles = 1;
        d.triangles.push_back({0, 1, 2});
        f.blocks.push_back(d);
        f.block_ids.push_back(3);

        return f;
    }

    // Root -> NiTriShape carrying a NiMaterialProperty + a NiTextureProperty
    // whose external NiImage is `hull_ID.tga` (a registry-style name containing
    // "ID"). The image binds to the material's Base stage. Used to exercise the
    // BC ReplaceTexture swap. Identity link IDs (no block_ids) so links == index.
    nif::File file_with_textured_shape() {
        nif::File f;
        // Block 0: root NiNode -> shape (1)
        nif::NiNode root;
        root.av.obj.name = "Root";
        root.child_links = {1};
        f.blocks.push_back(root);
        // Block 1: NiTriShape, data (2), properties material(3) + texture(4)
        nif::NiTriShape tri;
        tri.av.obj.name = "Saucer";
        tri.data_link = 2;
        tri.av.property_links = {3, 4};
        f.blocks.push_back(tri);
        // Block 2: NiTriShapeData
        nif::NiTriShapeData d;
        d.num_vertices = 3;
        d.has_vertices = true;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        d.has_uv = true;
        d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
        d.num_triangles = 1;
        d.triangles.push_back({0, 1, 2});
        f.blocks.push_back(d);
        // Block 3: NiMaterialProperty
        nif::NiMaterialProperty mp;
        f.blocks.push_back(mp);
        // Block 4: NiTextureProperty -> image (5)
        nif::NiTextureProperty tex;
        tex.image_link = 5;
        f.blocks.push_back(tex);
        // Block 5: external NiImage named with a registry "ID" substring.
        nif::NiImage img;
        img.use_external = 1;
        img.file_name = "hull_ID.tga";
        f.blocks.push_back(img);
        return f;
    }

    // Two textured shapes: "Saucer" bound to `hull_ID.tga` (uppercase registry
    // tag) and "Bridge" bound to `hull_bridge.tga` (lowercase "id" inside
    // "bridge"). A case-sensitive "ID" swap must touch ONLY the saucer; a
    // case-fold would wrongly paint the registry onto the bridge too (the real
    // Galaxy has `Ent-D_topdish_ID_glow.tga` AND `Ent-D_Bridge-n-Stuff_glow.tga`).
    nif::File file_with_id_and_bridge_shapes() {
        return file_with_two_textured_shapes("hull_ID.tga", "hull_bridge.tga");
    }

    // Root -> "Saucer" (blocks 1..5) bound to `first`, "Bridge" (6..10)
    // bound to `second`, each through its own NiImage.
    nif::File file_with_two_textured_shapes(const char* first, const char* second) {
        nif::File f;
        nif::NiNode root;               // block 0
        root.av.obj.name = "Root";
        root.child_links = {1, 6};
        f.blocks.push_back(root);

        auto add_textured_shape = [&](const char* shape_name,
                                      std::uint32_t data, std::uint32_t matp,
                                      std::uint32_t texp, std::uint32_t img,
                                      const char* tga) {
            nif::NiTriShape tri;
            tri.av.obj.name = shape_name;
            tri.data_link = data;
            tri.av.property_links = {matp, texp};
            f.blocks.push_back(tri);
            nif::NiTriShapeData d;
            d.num_vertices = 3;
            d.has_vertices = true;
            d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
            d.has_uv = true;
            d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
            d.num_triangles = 1;
            d.triangles.push_back({0, 1, 2});
            f.blocks.push_back(d);
            f.blocks.push_back(nif::NiMaterialProperty{});
            nif::NiTextureProperty tex;
            tex.image_link = img;
            f.blocks.push_back(tex);
            nif::NiImage im;
            im.use_external = 1;
            im.file_name = tga;
            f.blocks.push_back(im);
        };
        // blocks 1..5 (Saucer) and 6..10 (Bridge), identity link ids.
        add_textured_shape("Saucer", 2, 3, 4, 5, first);
        add_textured_shape("Bridge", 7, 8, 9, 10, second);
        return f;
    }

    // Root -> NiTriShape whose NiTextureProperty (block 4) hangs a
    // NiFlipController (block 6) with three sources: bussard1/2/3 (blocks
    // 5, 7, 8). `own_image` selects the authoring convention:
    //   true  -> property.image_link = bussard1 (block 5) AND controller.
    //            CGSovereign's bussard collectors (3ds Max exporter writes
    //            the static image equal to source 0).
    //   false -> property.image_link = 0; the controller alone supplies the
    //            images. EBridge's LCARS panel.
    // Identity link IDs (no block_ids).
    nif::File file_with_flip_controller(bool own_image) {
        nif::File f;
        nif::NiNode root;                    // 0
        root.av.obj.name = "Root";
        root.child_links = {1};
        f.blocks.push_back(root);
        nif::NiTriShape tri;                 // 1
        tri.av.obj.name = "Bussard";
        tri.data_link = 2;
        tri.av.property_links = {3, 4};
        f.blocks.push_back(tri);
        nif::NiTriShapeData d;               // 2
        d.num_vertices = 3;
        d.has_vertices = true;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
        d.has_uv = true;
        d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
        d.num_triangles = 1;
        d.triangles.push_back({0, 1, 2});
        f.blocks.push_back(d);
        f.blocks.push_back(nif::NiMaterialProperty{});   // 3
        nif::NiTextureProperty tex;          // 4
        tex.image_link = own_image ? 5u : 0u;
        tex.obj.controller_link = 6;
        f.blocks.push_back(tex);
        nif::NiImage b1;                     // 5
        b1.use_external = 1;
        b1.file_name = "bussard1.tga";
        f.blocks.push_back(b1);
        nif::NiFlipController ctrl;          // 6
        ctrl.delta = 0.1111f;
        ctrl.stop_time = 3 * 0.1111f;
        ctrl.num_sources = 3;
        ctrl.image_links = {5, 7, 8};
        f.blocks.push_back(ctrl);
        nif::NiImage b2;                     // 7
        b2.use_external = 1;
        b2.file_name = "bussard2.tga";
        f.blocks.push_back(b2);
        nif::NiImage b3;                     // 8
        b3.use_external = 1;
        b3.file_name = "bussard3.tga";
        f.blocks.push_back(b3);
        return f;
    }

    // Minimal valid 2x1 24-bit uncompressed TGA (see texture_decode_test).
    static std::vector<std::uint8_t> valid_tga() {
        return {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 1, 0, 24, 0,
                0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00};
    }
    void write_tga(const std::string& name) {
        write_tga_at(tmp_dir / name);
    }
    void write_tga_at(const fs::path& full_path) {
        auto bytes = valid_tga();
        std::ofstream out(full_path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
    }
    // A valid `width`x1 24-bit uncompressed TGA: tells two files apart by the
    // size of the texture they bind (with sized_texture as the uploader).
    static void write_tga_wide_at(const fs::path& full_path, std::uint8_t width) {
        std::vector<std::uint8_t> bytes = {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                           width, 0, 1, 0, 24, 0};
        bytes.resize(bytes.size() + 3u * width, 0x80);
        std::ofstream out(full_path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
    }
    // An uploader that keeps the decoded image's size (stub_texture is 1x1).
    static assets::Texture sized_texture(const assets::Image& img, bool) {
        return assets::Texture(/*id=*/0, img.width, img.height, false);
    }
    // Width of the texture bound to `slot` of material 0, or 0 when unbound.
    static std::uint32_t stage_width(const assets::Model& m,
                                     assets::Material::StageSlot slot) {
        const int idx = m.materials[0].stages[static_cast<std::size_t>(slot)].texture_index;
        return idx < 0 ? 0u : m.textures[static_cast<std::size_t>(idx)].width();
    }

    // Index of the sole material's Base-stage texture, or -2 if no material.
    static int base_texture_index(const assets::Model& m) {
        if (m.materials.empty()) return -2;
        return base_index_of(m, 0);
    }
    // Base-stage texture index for material `i` (-2 if out of range).
    static int base_index_of(const assets::Model& m, std::size_t i) {
        if (i >= m.materials.size()) return -2;
        return m.materials[i]
            .stages[static_cast<std::size_t>(
                assets::Material::StageSlot::Base)]
            .texture_index;
    }

    assets::detail::ModelBuildContext make_ctx() {
        assets::detail::ModelBuildContext ctx;
        ctx.resolver = &resolver;
        ctx.texture_search_paths = {tmp_dir};
        ctx.texture_uploader = stub_texture;
        ctx.mesh_uploader = stub_mesh;
        return ctx;
    }
};

}  // namespace

TEST_F(ModelBuildTest, EmptyNifThrowsModelBuildError) {
    nif::File f;
    EXPECT_THROW(
        assets::detail::build_model(f, make_ctx()),
        assets::detail::ModelBuildError);
}

TEST_F(ModelBuildTest, TrivialFileProducesModel) {
    auto f = trivial_file_with_one_trishape();
    auto model = assets::detail::build_model(f, make_ctx());
    EXPECT_FALSE(model.nodes.empty());
    EXPECT_EQ(model.meshes.size(), 1u);
    EXPECT_EQ(model.materials.size(), 1u);
    EXPECT_EQ(model.textures.size(), 0u);
    EXPECT_EQ(model.skeleton.bones.size(), 0u);
    EXPECT_EQ(model.animations.size(), 0u);
    EXPECT_EQ(model.meshes[0].material_index(), 0);
}

TEST_F(ModelBuildTest, NodeAttachmentRecordsMeshIndex) {
    auto f = trivial_file_with_one_trishape();
    auto model = assets::detail::build_model(f, make_ctx());

    // Find the Root node — should have mesh 0 attached
    int root_node = -1;
    for (std::size_t i = 0; i < model.nodes.size(); ++i) {
        if (model.nodes[i].name == "Root") {
            root_node = static_cast<int>(i);
            break;
        }
    }
    ASSERT_NE(root_node, -1);
    ASSERT_EQ(model.nodes[root_node].meshes.size(), 1u);
    EXPECT_EQ(model.nodes[root_node].meshes[0], 0);
}

TEST_F(ModelBuildTest, MeshRecordsItsSourceNifBlock) {
    // trivial_file_with_one_trishape(): block 0 NiNode "Root",
    // block 1 NiTriShape "Saucer", block 2 NiTriShapeData.
    auto f = trivial_file_with_one_trishape();
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.meshes.size(), 1u);
    EXPECT_EQ(model.meshes[0].source_block(), 1);
    EXPECT_EQ(model.meshes[0].shape_name(), "Saucer");
}

// The bridge editor's texture readout comes from the BUILT material: the
// Base-stage texture's source basename, one per shape.
TEST_F(ModelBuildTest, MaterialRecordsItsBaseTextureName) {
    auto f = file_with_id_and_bridge_shapes();
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.meshes.size(), 2u);
    const auto name_of = [&](std::size_t mesh) {
        return model.materials[model.meshes[mesh].material_index()].base_texture_name;
    };
    EXPECT_EQ(name_of(0), "hull_ID.tga");
    EXPECT_EQ(name_of(1), "hull_bridge.tga");
}

// Stock DBridge hangs its NiTextureProperty on parent NiNodes, not on the
// shapes; the name must follow that inheritance, and keep only the basename.
TEST_F(ModelBuildTest, MaterialBaseTextureNameFollowsAnInheritedProperty) {
    nif::File f;
    nif::NiNode root;                           // 0: carries the texture
    root.av.obj.name = "Root";
    root.child_links = {1};
    root.av.property_links = {3};
    f.blocks.push_back(root);
    nif::NiTriShape tri;                        // 1: no properties of its own
    tri.data_link = 2;
    f.blocks.push_back(tri);
    nif::NiTriShapeData d;                      // 2
    d.num_vertices = 3;
    d.has_vertices = true;
    d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
    d.has_uv = true;
    d.uv_sets.push_back({{0, 0}, {1, 0}, {0, 1}});
    d.num_triangles = 1;
    d.triangles.push_back({0, 1, 2});
    f.blocks.push_back(d);
    nif::NiTextureProperty tex;                 // 3
    tex.image_link = 4;
    f.blocks.push_back(tex);
    nif::NiImage img;                           // 4
    img.use_external = 1;
    img.file_name = "data\\Models\\Sets\\DBridge\\High\\Map 3.tga";
    f.blocks.push_back(img);
    f.block_ids = {0, 1, 2, 3, 4};   // the parent walk keys on link ids
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.meshes.size(), 1u);
    EXPECT_EQ(model.materials[model.meshes[0].material_index()].base_texture_name,
              "Map 3.tga");
}

// Root carries a NiMultiTextureProperty (Base + Glow images); Saucer (block 1)
// is stock, Bridge (block 6) is marked as an added shape with its own texture.
TEST_F(ModelBuildTest, AddedShapeIgnoresInheritedTextureStages) {
    auto f = file_with_two_textured_shapes("hull_saucer.tga", "own.tga");
    nif::NiMultiTextureProperty nmt;            // 11
    nmt.elements[0].has_image = true;
    nmt.elements[0].image_link = 12;
    nmt.elements[3].has_image = true;
    nmt.elements[3].image_link = 13;
    f.blocks.push_back(nmt);
    for (const char* n : {"inherited_base.tga", "inherited_glow.tga"}) {
        nif::NiImage im;
        im.use_external = 1;
        im.file_name = n;
        f.blocks.push_back(im);
    }
    std::get<nif::NiNode>(f.blocks[0]).av.property_links = {11};
    f.block_ids = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13};
    f.added_shape_blocks = {6};
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.meshes.size(), 2u);
    using S = assets::Material::StageSlot;
    const auto& added = model.materials[model.meshes[1].material_index()];
    EXPECT_FALSE(model.meshes[0].added());
    EXPECT_TRUE(model.meshes[1].added());
    EXPECT_EQ(added.base_texture_name, "own.tga");
    EXPECT_EQ(added.stages[static_cast<std::size_t>(S::Glow)].texture_index, -1);
}

TEST_F(ModelBuildTest, StockSiblingUnderSameNodeUnchanged) {
    auto f = file_with_two_textured_shapes("hull_saucer.tga", "own.tga");
    nif::NiMultiTextureProperty nmt;            // 11
    nmt.elements[0].has_image = true;
    nmt.elements[0].image_link = 12;
    nmt.elements[3].has_image = true;
    nmt.elements[3].image_link = 13;
    f.blocks.push_back(nmt);
    for (const char* n : {"inherited_base.tga", "inherited_glow.tga"}) {
        nif::NiImage im;
        im.use_external = 1;
        im.file_name = n;
        f.blocks.push_back(im);
    }
    std::get<nif::NiNode>(f.blocks[0]).av.property_links = {11};
    f.block_ids = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13};
    f.added_shape_blocks = {6};
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.meshes.size(), 2u);
    using S = assets::Material::StageSlot;
    const auto& stock = model.materials[model.meshes[0].material_index()];
    EXPECT_EQ(stock.base_texture_name, "inherited_base.tga");
    EXPECT_NE(stock.stages[static_cast<std::size_t>(S::Glow)].texture_index, -1);
}

TEST_F(ModelBuildTest, UntexturedMaterialHasNoBaseTextureName) {
    auto f = trivial_file_with_one_trishape();
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_EQ(model.materials[0].base_texture_name, "");
}

// Per-draw material lookup must never copy: Material holds a std::string
// (base_texture_name), so `idx >= 0 ? materials[idx] : Material{}` would copy
// the whole Material -- a possible heap allocation -- into a temporary on
// every mesh draw. material_or_default returns a reference into
// model.materials or to one shared default, so both arms are lvalues.
static_assert(std::is_same_v<
    decltype(assets::material_or_default(std::declval<const assets::Model&>(), 0)),
    const assets::Material&>);

TEST(MaterialOrDefault, ReturnsAReferenceIntoTheModelsMaterials) {
    assets::Model model;
    model.materials.resize(2);
    model.materials[1].base_texture_name = "Map 3.tga";
    EXPECT_EQ(&assets::material_or_default(model, 1), &model.materials[1]);
    EXPECT_EQ(&assets::material_or_default(model, 0), &model.materials[0]);
}

TEST(MaterialOrDefault, NegativeIndexIsOneSharedDefaultMaterial) {
    assets::Model a, b;
    const assets::Material& d = assets::material_or_default(a, -1);
    EXPECT_EQ(&d, &assets::material_or_default(b, -1));   // shared, not a temporary
    const assets::Material fresh{};
    EXPECT_EQ(d.diffuse, fresh.diffuse);
    EXPECT_EQ(d.alpha, fresh.alpha);
    EXPECT_EQ(d.base_texture_name, "");
    EXPECT_EQ(d.stages[0].texture_index, -1);
}

TEST(MeshDefaults, SourceBlockIsMinusOneWhenNotBuiltFromANif) {
    assets::Mesh mesh;
    EXPECT_EQ(mesh.source_block(), -1);
}

TEST_F(ModelBuildTest, ChildShapeInheritsParentNodeProperty) {
    auto f = file_with_property_on_parent_node();
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].diffuse.x, 0.25f);
    EXPECT_FLOAT_EQ(model.materials[0].diffuse.y, 0.5f);
    EXPECT_FLOAT_EQ(model.materials[0].diffuse.z, 0.75f);
}

// BC character NIFs carry ~30 hidden "Biped Object" skeleton-placeholder shapes
// (NiAVObject flags bit0 = 0x01 set) alongside the real skinned mesh. The stock
// engine never draws hidden shapes; we must skip them at build time, otherwise
// they render as a "lego skeleton" duplicate body. Only the visible shape may
// reach model.meshes / node.meshes / model.materials.
TEST_F(ModelBuildTest, HiddenShapesAreNotBuilt) {
    auto f = file_with_hidden_and_visible_shapes();
    auto model = assets::detail::build_model(f, make_ctx());

    EXPECT_EQ(model.meshes.size(), 1u);      // only the visible RealMesh
    EXPECT_EQ(model.materials.size(), 1u);   // hidden shape's material not built

    std::size_t attached = 0;
    for (const auto& n : model.nodes) attached += n.meshes.size();
    EXPECT_EQ(attached, 1u);                  // no node references the hidden box
}

// Surface points must be a non-empty sample for VFX anchoring, and the hidden
// shape must contribute none (it's skipped before sampling).
TEST_F(ModelBuildTest, SurfacePointsArePopulated) {
    auto f = trivial_file_with_one_trishape();
    auto model = assets::detail::build_model(f, make_ctx());
    EXPECT_FALSE(model.surface_points.empty());
}

// The sampled surface points must be in MODEL space: a shape parented to a node
// translated to (100,0,0) must produce points clustered near x≈100, NOT near
// the node-local origin. This is the regression guard against "all points at
// the origin" (which would re-cluster VFX at the ship core).
TEST_F(ModelBuildTest, SurfacePointsAreModelSpace) {
    auto f = file_with_translated_child_shape();
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_FALSE(model.surface_points.empty());
    // Every sampled vert's model-space X should be in [100, 101] (verts are
    // 0..1 in node-local X, plus the node's +100 translation).
    for (const auto& p : model.surface_points) {
        EXPECT_GE(p.x, 99.5f) << "surface point not pushed by node->model bake";
        EXPECT_LE(p.x, 101.5f);
    }
}

// --- Federation registry / hull-name texture swap (BC ReplaceTexture) -------

// Baseline: with no replacements the textured shape binds its lone image to the
// Base stage (index 0), and exactly one texture is loaded.
TEST_F(ModelBuildTest, NoReplacementBindsOriginalTexture) {
    write_tga("hull_ID.tga");
    auto f = file_with_textured_shape();
    auto model = assets::detail::build_model(f, make_ctx());
    EXPECT_EQ(model.textures.size(), 1u);
    EXPECT_EQ(base_texture_index(model), 0);
}

// A shape's external NiImage that cannot be resolved on disk must NOT abort the
// whole model build. Aborting skips the ship entirely (invisible hull,
// GetRadius()==0, targeting reticle collapsed to a point). Instead a visible
// magenta/black checkerboard is substituted so geometry always renders.
TEST_F(ModelBuildTest, MissingExternalTextureFallsBackToCheckerboard) {
    // Deliberately do NOT write hull_ID.tga to tmp_dir.
    auto f = file_with_textured_shape();
    ASSERT_NO_THROW(assets::detail::build_model(f, make_ctx()));
    auto model = assets::detail::build_model(f, make_ctx());
    // The checkerboard is a real registered texture, bound to the Base stage.
    EXPECT_EQ(model.textures.size(), 1u);
    EXPECT_EQ(base_texture_index(model), 0);
}

// A replacement whose old-substring matches the NIF texture's basename appends
// the new texture and repoints the material stage to it.
TEST_F(ModelBuildTest, MatchingReplacementRepointsStage) {
    write_tga("hull_ID.tga");
    write_tga("Dauntless.tga");
    auto f = file_with_textured_shape();
    auto ctx = make_ctx();
    ctx.texture_replacements.push_back(
        {"ID", (tmp_dir / "Dauntless.tga").string()});
    auto model = assets::detail::build_model(f, ctx);

    // One appended texture; Base stage now points at it (not the original 0).
    ASSERT_EQ(model.textures.size(), 2u);
    EXPECT_EQ(base_texture_index(model), 1);
}

// A replacement matching no texture leaves the model byte-for-byte as if no
// replacement were requested (warn-and-skip, never crash a spawn).
TEST_F(ModelBuildTest, NonMatchingReplacementLeavesModelUntouched) {
    write_tga("hull_ID.tga");
    write_tga("Dauntless.tga");
    auto f = file_with_textured_shape();
    auto ctx = make_ctx();
    ctx.texture_replacements.push_back(
        {"NOPE", (tmp_dir / "Dauntless.tga").string()});
    auto model = assets::detail::build_model(f, ctx);

    EXPECT_EQ(model.textures.size(), 1u);
    EXPECT_EQ(base_texture_index(model), 0);
}

// A matching old-substring but an unloadable replacement path must also leave
// the model untouched rather than throwing.
TEST_F(ModelBuildTest, MissingReplacementFileLeavesModelUntouched) {
    write_tga("hull_ID.tga");
    auto f = file_with_textured_shape();
    auto ctx = make_ctx();
    ctx.texture_replacements.push_back(
        {"ID", (tmp_dir / "does_not_exist.tga").string()});
    auto model = assets::detail::build_model(f, ctx);

    EXPECT_EQ(model.textures.size(), 1u);
    EXPECT_EQ(base_texture_index(model), 0);
}

// The match is CASE-SENSITIVE: a "ID" swap repoints only `hull_ID.tga`
// (uppercase), never `hull_bridge.tga` (lowercase "id" in "bridge"). Guards the
// real-Galaxy bug where a case-fold painted the registry onto the bridge module.
TEST_F(ModelBuildTest, ReplacementMatchIsCaseSensitive) {
    write_tga("hull_ID.tga");
    write_tga("hull_bridge.tga");
    write_tga("Dauntless.tga");
    auto f = file_with_id_and_bridge_shapes();
    auto ctx = make_ctx();
    ctx.texture_replacements.push_back(
        {"ID", (tmp_dir / "Dauntless.tga").string()});
    auto model = assets::detail::build_model(f, ctx);

    ASSERT_EQ(model.materials.size(), 2u);
    // Original textures: hull_ID.tga=0 (Saucer), hull_bridge.tga=1 (Bridge).
    // Dauntless appended at 2; ONLY the Saucer's Base is repointed to it.
    const int saucer_base = base_index_of(model, 0);
    const int bridge_base = base_index_of(model, 1);
    EXPECT_EQ(saucer_base, 2) << "uppercase-ID texture must be swapped";
    EXPECT_EQ(bridge_base, 1) << "lowercase-id 'bridge' texture must be UNTOUCHED";
}

// A sibling `_normal.tga` that exists but fails to decode (truncated/garbage
// bytes) must be SKIPPED, not substituted with the checkerboard the BASE
// texture path uses on failure: a checkerboard bound as a normal map is
// violent garbage lighting, not a legible "missing texture" marker. The hull
// itself must still render from its Base texture.
TEST_F(ModelBuildTest, CorruptNormalSiblingIsSkippedNotCheckerboarded) {
    write_tga("hull_ID.tga");
    {
        std::ofstream out(tmp_dir / "hull_ID_normal.tga", std::ios::binary);
        const std::uint8_t garbage[] = {0xDE, 0xAD, 0xBE, 0xEF, 0x01, 0x02};
        out.write(reinterpret_cast<const char*>(garbage), sizeof(garbage));
    }
    auto f = file_with_textured_shape();
    auto model = assets::detail::build_model(f, make_ctx());

    ASSERT_EQ(model.materials.size(), 1u);
    using S = assets::Material::StageSlot;
    EXPECT_LT(model.materials[0]
                  .stages[static_cast<std::size_t>(S::Bump)]
                  .texture_index,
              0)
        << "corrupt normal map must be skipped, never bound as a checkerboard";
    EXPECT_GE(base_texture_index(model), 0)
        << "hull must still render from its Base texture";
}

// Self-sufficient counterpart to WarbirdBottomWingGetsBumpFromSiblingOnDisk
// below: proves the full probe -> Bump path (load_all_textures' sibling
// probe in model_build.cc + build_material's Bump routing in
// material_build.cc) using only a synthetic NIF + a valid TGA written into
// this fixture's own temp dir -- no BC install required. The Warbird test
// stays, checked against a real 1024x1024 RLE map where the assets exist;
// this is the floor beneath it that runs everywhere, including CI.
TEST_F(ModelBuildTest, SyntheticHullWithNormalSiblingGetsBumpFromDisk) {
    write_tga("hull_ID.tga");
    write_tga("hull_ID_normal.tga");
    auto f = file_with_textured_shape();
    auto model = assets::detail::build_model(f, make_ctx());

    ASSERT_EQ(model.materials.size(), 1u);
    using S = assets::Material::StageSlot;
    EXPECT_GE(model.materials[0]
                  .stages[static_cast<std::size_t>(S::Bump)]
                  .texture_index,
              0)
        << "sibling hull_ID_normal.tga on disk must bind to Bump";
    EXPECT_GE(base_texture_index(model), 0)
        << "hull must still render from its Base texture";
}

TEST(ModelBuildFilenames, SiblingMapAppendsSuffixAndStripsGlow) {
    using assets::detail::sibling_map_filename;
    EXPECT_EQ(sibling_map_filename("Map 3.tga", "_orm"), "Map 3_orm.tga");
    EXPECT_EQ(sibling_map_filename("wall_glow.TGA", "_orm"), "wall_orm.TGA");
    EXPECT_EQ(sibling_map_filename("noext", "_orm"), "noext_orm");
}

TEST_F(ModelBuildTest, OrmSiblingBindsTheOrmStage) {
    write_tga("hull_ID.tga");
    write_tga("hull_ID_orm.tga");
    auto f = file_with_textured_shape();
    auto model = assets::detail::build_model(f, make_ctx());
    using S = assets::Material::StageSlot;
    const auto& m = model.materials[0];
    EXPECT_GE(m.stages[static_cast<size_t>(S::Orm)].texture_index, 0);
}

TEST_F(ModelBuildTest, NoSiblingsLeavesOrmEmpty) {
    write_tga("hull_ID.tga");
    auto f = file_with_textured_shape();
    auto model = assets::detail::build_model(f, make_ctx());
    using S = assets::Material::StageSlot;
    EXPECT_EQ(model.materials[0].stages[static_cast<size_t>(S::Orm)].texture_index, -1);
}

// The separate `_rough` / `_metal` maps the `_orm` map replaced are no longer
// read: with only those beside the albedo, nothing binds and nothing loads.
TEST_F(ModelBuildTest, OldRoughAndMetalSiblingsAreIgnored) {
    write_tga("hull_ID.tga");
    const std::size_t bare_count =
        assets::detail::build_model(file_with_textured_shape(), make_ctx()).textures.size();
    write_tga("hull_ID_rough.tga");
    write_tga("hull_ID_metal.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(), make_ctx());
    using S = assets::Material::StageSlot;
    EXPECT_EQ(model.materials[0].stages[static_cast<size_t>(S::Orm)].texture_index, -1);
    EXPECT_EQ(model.textures.size(), bare_count);
}

// Interior policy (spec §9.2): a STOCK albedo takes siblings only from the
// overlay; a mod albedo only from beside itself.
TEST_F(ModelBuildTest, InteriorStockAlbedoTakesSiblingsOnlyFromTheOverlay) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod", overlay = tmp_dir / "overlay";
    for (const auto& d : {stock, mod, overlay}) fs::create_directories(d);
    write_tga_at(stock / "hull_ID.tga");
    write_tga_wide_at(mod / "hull_ID_orm.tga", 3);      // a mod's map for a STOCK albedo: must be ignored
    write_tga_wide_at(overlay / "hull_ID_orm.tga", 5);  // our overlay map: must be used
    auto ctx = make_ctx();
    ctx.texture_uploader = sized_texture;
    ctx.texture_search_paths = {mod, stock};      // stock dir is LAST, as game_asset_dirs orders it
    ctx.sibling_overlay_dirs = {overlay};
    ctx.interior_sibling_policy = true;
    auto model = assets::detail::build_model(file_with_textured_shape(), ctx);
    EXPECT_EQ(stage_width(model, assets::Material::StageSlot::Orm), 5u);
}

TEST_F(ModelBuildTest, InteriorModAlbedoTakesSiblingsOnlyBesideItself) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod", overlay = tmp_dir / "overlay";
    for (const auto& d : {stock, mod, overlay}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");                  // the mod overrides the albedo
    write_tga_wide_at(overlay / "hull_ID_orm.tga", 3);  // our stock-only map: must be ignored
    write_tga_wide_at(mod / "hull_ID_orm.tga", 5);      // the mod's own map: used
    auto ctx = make_ctx();
    ctx.texture_uploader = sized_texture;
    ctx.texture_search_paths = {mod, stock};
    ctx.sibling_overlay_dirs = {overlay};
    ctx.interior_sibling_policy = true;
    auto model = assets::detail::build_model(file_with_textured_shape(), ctx);
    EXPECT_EQ(stage_width(model, assets::Material::StageSlot::Orm), 5u);
}

TEST_F(ModelBuildTest, ShipLoadsKeepProbingEverySearchPath) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(stock / "hull_ID.tga");
    write_tga_at(mod / "hull_ID_normal.tga");
    auto ctx = make_ctx();
    ctx.texture_search_paths = {mod, stock};      // policy off (default): today's behaviour
    auto model = assets::detail::build_model(file_with_textured_shape(), ctx);
    using S = assets::Material::StageSlot;
    EXPECT_GE(model.materials[0].stages[static_cast<size_t>(S::Bump)].texture_index, 0);
}

// ── Emissive sibling maps (task 17): `<stem>_emissive` (default / green),
// `_emissive_y` (yellow alert), `_emissive_r` (red alert). Interior loads only.
namespace {
// The mod-albedo interior layout: the albedo lives in `mod`, so the policy
// probes its siblings beside it.
assets::detail::ModelBuildContext interior_mod_ctx(
        assets::detail::ModelBuildContext ctx, const fs::path& mod, const fs::path& stock) {
    ctx.texture_search_paths = {mod, stock};
    ctx.interior_sibling_policy = true;
    return ctx;
}
}  // namespace

TEST_F(ModelBuildTest, InteriorEmissiveSiblingsBindAllThreeSlots) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    write_tga_at(mod / "hull_ID_emissive.tga");
    write_tga_at(mod / "hull_ID_emissive_y.tga");
    write_tga_at(mod / "hull_ID_emissive_r.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    const int e = st[static_cast<size_t>(S::Emissive)].texture_index;
    const int y = st[static_cast<size_t>(S::EmissiveYellow)].texture_index;
    const int r = st[static_cast<size_t>(S::EmissiveRed)].texture_index;
    EXPECT_GE(e, 0);
    EXPECT_GE(y, 0);
    EXPECT_GE(r, 0);
    EXPECT_NE(e, y);
    EXPECT_NE(e, r);
    EXPECT_NE(y, r);
    EXPECT_NE(e, base_texture_index(model));
}

TEST_F(ModelBuildTest, InteriorEmissiveWithoutAlertVariantsLeavesThemEmpty) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    write_tga_at(mod / "hull_ID_emissive.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    EXPECT_GE(st[static_cast<size_t>(S::Emissive)].texture_index, 0);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveYellow)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveRed)].texture_index, -1);
}

TEST_F(ModelBuildTest, InteriorEmissiveSpecialSiblingBinds) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    write_tga_at(mod / "hull_ID_emissive.tga");
    write_tga_at(mod / "hull_ID_emissive_s.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    const int s = st[static_cast<size_t>(S::EmissiveSpecial)].texture_index;
    EXPECT_GE(s, 0);
    EXPECT_NE(s, st[static_cast<size_t>(S::Emissive)].texture_index);
}

// A stock albedo takes its emissive siblings from the overlay only, like the
// other interior siblings.
TEST_F(ModelBuildTest, InteriorStockAlbedoTakesEmissiveFromTheOverlay) {
    const fs::path stock = tmp_dir / "stock", overlay = tmp_dir / "overlay";
    for (const auto& d : {stock, overlay}) fs::create_directories(d);
    write_tga_at(stock / "hull_ID.tga");
    write_tga_at(stock / "hull_ID_emissive_y.tga");   // beside a stock albedo: ignored
    write_tga_at(overlay / "hull_ID_emissive_r.tga");
    auto ctx = make_ctx();
    ctx.texture_search_paths = {stock};
    ctx.sibling_overlay_dirs = {overlay};
    ctx.interior_sibling_policy = true;
    auto model = assets::detail::build_model(file_with_textured_shape(), ctx);
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveYellow)].texture_index, -1);
    EXPECT_GE(st[static_cast<size_t>(S::EmissiveRed)].texture_index, 0);
}

// Ship (non-interior) loads never probe for emissive siblings at all.
TEST_F(ModelBuildTest, ShipLoadsNeverProbeEmissiveSiblings) {
    write_tga("hull_ID.tga");
    write_tga("hull_ID_emissive.tga");
    write_tga("hull_ID_emissive_y.tga");
    write_tga("hull_ID_emissive_r.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(), make_ctx());
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    EXPECT_EQ(st[static_cast<size_t>(S::Emissive)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveYellow)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveRed)].texture_index, -1);
    EXPECT_EQ(model.textures.size(), 1u) << "nothing but the albedo may be loaded";
}

// ── Bridge Lottie panels (spec 2026-10-28-bridge-lottie-panels-design.md §4).
// Interior loads record where each albedo lives (Model::panel_sources) and set
// aside the static emissive maps and flipbook of a panel that has a `.json`.
namespace {
void write_text(const fs::path& p) { std::ofstream(p) << "{}"; }
}  // namespace

TEST_F(ModelBuildTest, InteriorLoadRecordsAPanelSourceForEachAlbedo) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    ASSERT_EQ(model.panel_sources.size(), 1u);
    EXPECT_EQ(model.materials[0].panel_index, 0);
    EXPECT_EQ(model.panel_sources[0].base_texture_index, base_texture_index(model));
    EXPECT_EQ(model.panel_sources[0].albedo, mod / "hull_ID.tga");
    EXPECT_FALSE(model.panel_sources[0].probe_dirs.empty());
}

// Two NiImages naming one file (a mesh fix's per-shape albedo op gives every
// shape its own, as DBridge's two conn/ops console tops have) are ONE panel:
// one raster and one upload per tick, both materials drawing it.
TEST_F(ModelBuildTest, ImagesSharingAnAlbedoShareOnePanelSource) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "panel.tga");
    auto model = assets::detail::build_model(
        file_with_two_textured_shapes("panel.tga", "panel.tga"),
        interior_mod_ctx(make_ctx(), mod, stock));
    ASSERT_EQ(model.materials.size(), 2u);
    ASSERT_EQ(model.panel_sources.size(), 1u);
    EXPECT_EQ(model.panel_sources[0].albedo, mod / "panel.tga");
    EXPECT_EQ(model.materials[0].panel_index, 0);
    EXPECT_EQ(model.materials[1].panel_index, 0);
}

TEST_F(ModelBuildTest, DistinctAlbedosKeepTheirOwnPanelSources) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "a.tga");
    write_tga_at(mod / "b.tga");
    auto model = assets::detail::build_model(file_with_two_textured_shapes("a.tga", "b.tga"),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    ASSERT_EQ(model.materials.size(), 2u);
    ASSERT_EQ(model.panel_sources.size(), 2u);
    EXPECT_NE(model.materials[0].panel_index, model.materials[1].panel_index);
    EXPECT_GE(model.materials[0].panel_index, 0);
    EXPECT_GE(model.materials[1].panel_index, 0);
}

TEST_F(ModelBuildTest, ShipLoadRecordsNoPanelSources) {
    write_tga("hull_ID.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(), make_ctx());
    EXPECT_TRUE(model.panel_sources.empty());
    EXPECT_EQ(model.materials[0].panel_index, -1);
}

TEST_F(ModelBuildTest, LottieAtLoadSetsAsideEmissiveSiblings) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    write_text(mod / "hull_ID.json");
    // The ORM map is not an emissive sibling: a Lottie panel keeps it.
    write_tga_at(mod / "hull_ID_orm.tga");
    for (const char* n : {"hull_ID_emissive.tga", "hull_ID_emissive_y.tga",
                          "hull_ID_emissive_r.tga", "hull_ID_emissive_s.tga"})
        write_tga_at(mod / n);
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    using S = assets::Material::StageSlot;
    const auto& st = model.materials[0].stages;
    EXPECT_GE(st[static_cast<size_t>(S::Orm)].texture_index, 0);
    EXPECT_EQ(st[static_cast<size_t>(S::Emissive)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveYellow)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveRed)].texture_index, -1);
    EXPECT_EQ(st[static_cast<size_t>(S::EmissiveSpecial)].texture_index, -1);
    EXPECT_EQ(model.panel_sources.size(), 1u);
    // Set aside means never decoded: only the albedo and the ORM map are
    // textures.
    EXPECT_EQ(model.textures.size(), 2u);
}

TEST_F(ModelBuildTest, EmissiveSiblingsStayWithoutLottie) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    write_tga_at(mod / "hull_ID.tga");
    write_tga_at(mod / "hull_ID_emissive.tga");
    auto model = assets::detail::build_model(file_with_textured_shape(),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    using S = assets::Material::StageSlot;
    EXPECT_GE(model.materials[0].stages[static_cast<size_t>(S::Emissive)].texture_index, 0);
}

TEST_F(ModelBuildTest, LottieAtLoadClearsFlipbook) {
    const fs::path stock = tmp_dir / "stock", mod = tmp_dir / "mod";
    for (const auto& d : {stock, mod}) fs::create_directories(d);
    for (const char* n : {"bussard1.tga", "bussard2.tga", "bussard3.tga"})
        write_tga_at(mod / n);
    // Without the json the flipbook is wired, as ever.
    {
        auto model = assets::detail::build_model(file_with_flip_controller(true),
                                                 interior_mod_ctx(make_ctx(), mod, stock));
        ASSERT_EQ(model.materials.size(), 1u);
        EXPECT_EQ(model.materials[0].animation_index, 0);
    }
    write_text(mod / "bussard1.json");
    auto model = assets::detail::build_model(file_with_flip_controller(true),
                                             interior_mod_ctx(make_ctx(), mod, stock));
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_EQ(model.materials[0].animation_index, -1);
    EXPECT_EQ(model.materials[0].panel_index, 0);
}

// An `_emissive*` file referenced as an image is a derived map: no sibling of
// any kind is probed for it (it would otherwise hunt "<x>_emissive_orm.tga").
TEST_F(ModelBuildTest, EmissiveNamedImagesAreNeverProbedForSiblings) {
    for (const char* name : {"panel_emissive.tga", "panel_emissive_y.tga",
                             "panel_EMISSIVE_R.tga"}) {
        const fs::path stock = tmp_dir / name / "stock", mod = tmp_dir / name / "mod";
        for (const auto& d : {stock, mod}) fs::create_directories(d);
        const std::string stem = fs::path(name).stem().string();
        write_tga_at(mod / name);
        for (const char* suffix : {"_emissive", "_orm", "_normal"})
            write_tga_at(mod / (stem + suffix + ".tga"));
        auto f = file_with_textured_shape();
        std::get<nif::NiImage>(f.blocks[5]).file_name = name;
        auto model = assets::detail::build_model(f, interior_mod_ctx(make_ctx(), mod, stock));
        using S = assets::Material::StageSlot;
        EXPECT_EQ(model.materials[0].stages[static_cast<size_t>(S::Emissive)].texture_index, -1)
            << name;
        EXPECT_EQ(model.textures.size(), 1u) << name;
    }
}

TEST(ModelBuildFilenames, EmissivePredicateMatchesAllThreeForms) {
    using assets::detail::filename_is_emissive;
    EXPECT_TRUE (filename_is_emissive("Map 22a_emissive.tga"));
    EXPECT_TRUE (filename_is_emissive("Map 22a_emissive_y.tga"));
    EXPECT_TRUE (filename_is_emissive("Map 22a_emissive_r.tga"));
    EXPECT_TRUE (filename_is_emissive("PANEL_EMISSIVE_R.TGA"));   // case-insensitive
    EXPECT_FALSE(filename_is_emissive("Map 22a.tga"));
    EXPECT_FALSE(filename_is_emissive("emissive.tga"));
    EXPECT_FALSE(filename_is_emissive("Map 22a_emissive_g.tga"));
    EXPECT_FALSE(filename_is_emissive("Map 22a red_emissive_x.tga"));
}

TEST(ModelBuildFilenames, EmissiveSiblingNamesFollowTheSharedStemRule) {
    using assets::detail::sibling_map_filename;
    EXPECT_EQ(sibling_map_filename("Map 22a.tga", "_emissive_y"), "Map 22a_emissive_y.tga");
    EXPECT_EQ(sibling_map_filename("wall_glow.TGA", "_emissive"), "wall_emissive.TGA");
}

TEST(ModelBuildFilenames, NormalPredicateMatchesLongAndShortForms) {
    using assets::detail::filename_is_normal;
    EXPECT_TRUE (filename_is_normal("Hull_normal.tga"));
    EXPECT_TRUE (filename_is_normal("Hull_norm.tga"));
    EXPECT_TRUE (filename_is_normal("HULL_NORMAL.TGA"));   // case-insensitive
    EXPECT_TRUE (filename_is_normal("WarBirdBottomWing_normal.tga"));
    EXPECT_FALSE(filename_is_normal("Hull.tga"));
    EXPECT_FALSE(filename_is_normal("Hull_specular.tga"));
    EXPECT_FALSE(filename_is_normal("Hull_glow.tga"));
    EXPECT_FALSE(filename_is_normal("normal.tga"))
        << "a bare 'normal' stem has no _normal suffix and must not match";
}

TEST(ModelBuildFilenames, SiblingNormalAppendsAndStripsGlow) {
    using assets::detail::sibling_normal_filename;
    EXPECT_EQ(sibling_normal_filename("Hull.tga"), "Hull_normal.tga");
    EXPECT_EQ(sibling_normal_filename("WarBirdBottomWing.tga"),
              "WarBirdBottomWing_normal.tga");
    // A _glow map and its hull diffuse must resolve to the SAME normal map,
    // exactly as sibling_specular_filename does for spec masks.
    EXPECT_EQ(sibling_normal_filename("CardGalor01_glow.tga"),
              "CardGalor01_normal.tga");
    EXPECT_EQ(sibling_normal_filename("CardGalor01_GLOW.tga"),
              "CardGalor01_normal.tga");
}

TEST(ModelBuildNormalDiscovery, WarbirdBottomWingGetsBumpFromSiblingOnDisk) {
    // game/ is gitignored; skip cleanly when the BC install is absent.
    const fs::path game = test_support::game_root();
    const fs::path nif  = game / "data/Models/Ships/Warbird/Warbird.nif";
    const fs::path tex  = game / "data/Models/Ships/Warbird/High";
    const fs::path map  = tex / "WarBirdBottomWing_normal.tga";
    if (!fs::is_regular_file(nif)) GTEST_SKIP() << "asset missing: " << nif;
    if (!fs::is_regular_file(map)) GTEST_SKIP() << "asset missing: " << map;

    nif::File f = nif::load(nif);

    assets::PathResolver resolver;
    assets::detail::ModelBuildContext ctx;
    ctx.resolver = &resolver;
    ctx.texture_search_paths = {tex, game / "data/Models/Ships/Warbird"};
    ctx.texture_uploader = stub_texture;
    ctx.mesh_uploader = stub_mesh;

    auto model = assets::detail::build_model(f, ctx);

    using S = assets::Material::StageSlot;
    int bumped = 0;
    for (const auto& m : model.materials) {
        if (m.stages[static_cast<std::size_t>(S::Bump)].texture_index >= 0) ++bumped;
    }
    EXPECT_GT(bumped, 0)
        << "no material picked up WarBirdBottomWing_normal.tga from disk";
}

TEST(ModelBuildNormalDiscovery, ShipWithoutNormalSiblingsLeavesEveryBumpEmpty) {
    // The Galaxy ships no _normal maps. Every material must leave Bump at -1
    // so frame.cc writes u_normal_enabled = 0 and shading is unchanged.
    const fs::path game = test_support::game_root();
    const fs::path nif  = game / "data/Models/Ships/Galaxy/Galaxy.nif";
    const fs::path tex  = game / "data/Models/SharedTextures/FedShips/High";
    if (!fs::is_regular_file(nif)) GTEST_SKIP() << "asset missing: " << nif;

    nif::File f = nif::load(nif);

    assets::PathResolver resolver;
    assets::detail::ModelBuildContext ctx;
    ctx.resolver = &resolver;
    ctx.texture_search_paths = {tex};
    ctx.texture_uploader = stub_texture;
    ctx.mesh_uploader = stub_mesh;

    auto model = assets::detail::build_model(f, ctx);

    ASSERT_FALSE(model.materials.empty())
        << "Galaxy.nif produced no materials; the loop below would assert nothing";
    using S = assets::Material::StageSlot;
    for (const auto& m : model.materials) {
        EXPECT_LT(m.stages[static_cast<std::size_t>(S::Bump)].texture_index, 0);
    }
}


// ── NiFlipController wiring ───────────────────────────────────────────────
//
// CGSovereign's bussard collectors author the flip the way the 3ds Max
// exporter does: the NiTextureProperty carries its own image_link (equal to
// the controller's source 0) AND a controller_link. The builder used to
// require image_link == 0 (EBridge's authoring) and silently skipped this
// shape, leaving the bussards static on bussard1.tga.
TEST_F(ModelBuildTest, FlipControllerOnPropertyWithOwnImageIsWired) {
    write_tga("bussard1.tga");
    write_tga("bussard2.tga");
    write_tga("bussard3.tga");
    auto f = file_with_flip_controller(/*own_image=*/true);
    auto model = assets::detail::build_model(f, make_ctx());

    ASSERT_EQ(model.materials.size(), 1u);
    ASSERT_EQ(model.texture_animations.size(), 1u)
        << "a property with its own image AND a flip controller must animate";
    EXPECT_EQ(model.materials[0].animation_index, 0);
    // The static base stays the property's own image: it is what draws when
    // a pass does not substitute frames.
    EXPECT_EQ(base_texture_index(model), model.texture_animations[0].texture_indices[0]);
}

// Every source cycles, element 0 included. Both flip controllers in the
// corpus author stop_time == num_sources * delta (EBridge 8 x 0.1667 =
// 1.333; Sovereign 16 x 0.1111 = 1.778) — with source 0 held static as a
// non-frame the exporter would have written (N-1) * delta. The Sovereign
// also writes the property's static image EQUAL to source 0, which only
// makes sense if source 0 is a frame the controller shows.
TEST_F(ModelBuildTest, FlipControllerCyclesAllSourcesIncludingElementZero) {
    write_tga("bussard1.tga");
    write_tga("bussard2.tga");
    write_tga("bussard3.tga");
    for (bool own_image : {true, false}) {
        auto f = file_with_flip_controller(own_image);
        auto model = assets::detail::build_model(f, make_ctx());
        ASSERT_EQ(model.texture_animations.size(), 1u) << "own_image=" << own_image;
        const auto& anim = model.texture_animations[0];
        ASSERT_EQ(anim.texture_indices.size(), 3u)
            << "own_image=" << own_image << ": all 3 sources must be frames";
        EXPECT_NEAR(anim.delta, 0.1111, 1e-6);
        // Frames are distinct textures in source order; frame 0 is the
        // property's base.
        EXPECT_EQ(anim.texture_indices[0], base_texture_index(model));
        EXPECT_NE(anim.texture_indices[0], anim.texture_indices[1]);
        EXPECT_NE(anim.texture_indices[1], anim.texture_indices[2]);
    }
}

// The EBridge authoring (image_link == 0, controller supplies the images)
// keeps working: the property's Base stage is source 0 and it animates.
TEST_F(ModelBuildTest, FlipControllerWithoutOwnImageStillAnimates) {
    write_tga("bussard1.tga");
    write_tga("bussard2.tga");
    write_tga("bussard3.tga");
    auto f = file_with_flip_controller(/*own_image=*/false);
    auto model = assets::detail::build_model(f, make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    ASSERT_EQ(model.texture_animations.size(), 1u);
    EXPECT_EQ(model.materials[0].animation_index, 0);
    EXPECT_GE(base_texture_index(model), 0)
        << "Base stage must be assigned from the controller's source 0";
}

// A real exported file: the AnimateTest cube by Cordy
// (https://github.com/Cordanilus), committed under GPL-3.0 with the author's
// permission (see README.md). One box whose NiTextureProperty carries its own
// image_link (001_glow.tga) AND a 4-frame NiFlipController (001..004_glow,
// delta 0.1111) -- the same 3ds Max authoring as CGSovereign's bussards, which
// this replaced as the real-asset check so it runs on every machine.
TEST(ModelBuildRealAssets, AnimateTestCubeFlipIsWiredWithAllFourFrames) {
    const fs::path dir = test_support::project_root() / "native" / "tests" /
                         "assets" / "fixtures" / "animate_test_cube";
    const fs::path nif = dir / "AnimateTest.nif";
    ASSERT_TRUE(fs::is_regular_file(nif)) << "committed fixture missing: " << nif;

    nif::File f = nif::load(nif);
    assets::PathResolver resolver;
    assets::detail::ModelBuildContext ctx;
    ctx.resolver = &resolver;
    ctx.texture_search_paths = {dir};
    ctx.texture_uploader = stub_texture;
    ctx.mesh_uploader = stub_mesh;
    auto model = assets::detail::build_model(f, ctx);

    ASSERT_EQ(model.texture_animations.size(), 1u);
    const auto& anim = model.texture_animations[0];
    ASSERT_EQ(anim.texture_indices.size(), 4u);
    EXPECT_NEAR(anim.delta, 0.1111, 1e-4);
    for (std::size_t i = 1; i < anim.texture_indices.size(); ++i) {
        EXPECT_NE(anim.texture_indices[i - 1], anim.texture_indices[i])
            << "frames " << i - 1 << " and " << i << " share a texture";
    }
    int animated_materials = 0;
    for (const auto& m : model.materials) {
        if (m.animation_index == 0) {
            ++animated_materials;
            EXPECT_EQ(m.stages[static_cast<std::size_t>(
                          assets::Material::StageSlot::Base)].texture_index,
                      anim.texture_indices[0])
                << "static Base must be the controller's source 0";
        }
    }
    EXPECT_EQ(animated_materials, 1) << "the cube's one material must animate";
}

TEST(ModelBuildRealAssets, AnimateTestCubeMaterialIsBlended) {
    const fs::path dir = test_support::project_root() / "native" / "tests" /
                         "assets" / "fixtures" / "animate_test_cube";
    const fs::path nif = dir / "AnimateTest.nif";
    ASSERT_TRUE(fs::is_regular_file(nif)) << "committed fixture missing: " << nif;

    nif::File f = nif::load(nif);
    assets::PathResolver resolver;
    assets::detail::ModelBuildContext ctx;
    ctx.resolver = &resolver;
    ctx.texture_search_paths = {dir};
    ctx.texture_uploader = stub_texture;
    ctx.mesh_uploader = stub_mesh;
    auto model = assets::detail::build_model(f, ctx);

    int found = 0;
    for (const auto& m : model.materials) {
        if (m.animation_index != 0) continue;
        ++found;
        EXPECT_TRUE(m.blend_enabled);
        EXPECT_EQ(m.blend_src_factor, 6u);
        EXPECT_EQ(m.blend_dst_factor, 7u);
        EXPECT_FALSE(m.alpha_test_enabled);
        EXPECT_FALSE(m.no_sorter);
        EXPECT_FLOAT_EQ(m.alpha, 1.0f);
    }
    EXPECT_EQ(found, 1);
    EXPECT_TRUE(assets::model_has_blended_material(model));
    EXPECT_EQ(assets::solid_mesh_mask(model),
              std::vector<std::uint8_t>(model.meshes.size(), 0));
}

TEST(ModelHelpers, SolidMeshMaskMarksOnlyBlendedMeshes) {
    auto stub = [](int material_index) {
        return assets::Mesh(/*vao=*/0, /*vbo=*/0, /*ebo=*/0, /*index_count=*/3,
                            material_index, /*node_index=*/0);
    };
    assets::Model model;
    model.materials.resize(2);
    model.materials[1].blend_enabled = true;
    model.meshes.push_back(stub(0));
    model.meshes.push_back(stub(1));
    model.meshes.push_back(stub(0));
    EXPECT_EQ(assets::solid_mesh_mask(model),
              (std::vector<std::uint8_t>{1, 0, 1}));
    EXPECT_TRUE(assets::model_has_blended_material(model));

    model.materials[1].blend_enabled = false;
    EXPECT_EQ(assets::solid_mesh_mask(model),
              (std::vector<std::uint8_t>{1, 1, 1}));
    EXPECT_FALSE(assets::model_has_blended_material(model));
}

// A registry replacement that matches nothing (stock Fed hulls once the ID
// patch is merged away, or any NIF with no "ID" texture at all) must warn
// exactly ONCE per (source, old_substring), not once per build call — a
// mission that reloads a ship's model every frame would otherwise spam
// stderr forever.
TEST_F(ModelBuildTest, NoMatchingReplacementWarnsOnlyOnce) {
    auto f = trivial_file_with_one_trishape();
    auto ctx = make_ctx();
    ctx.texture_replacements = {{"ID", "x.tga"}};

    testing::internal::CaptureStderr();
    assets::detail::build_model(f, ctx);
    assets::detail::build_model(f, ctx);
    const std::string err = testing::internal::GetCapturedStderr();

    auto count = [](const std::string& haystack, const std::string& needle) {
        std::size_t n = 0, pos = 0;
        while ((pos = haystack.find(needle, pos)) != std::string::npos) {
            ++n;
            pos += needle.size();
        }
        return n;
    };
    EXPECT_EQ(count(err, "no texture matching 'ID'"), 1u) << err;
}

// Authored smoothing rides on the shape's data into interior normal
// generation (spec 2026-10-27-bridge-authored-smoothing-design.md §3.2).
class ModelBuildAuthored : public ModelBuildTest {};

TEST_F(ModelBuildAuthored, InteriorBuildUsesAttachedEdges) {
    // Two triangles folded 10 deg about the v0-v1 hinge; vertex i = data vertex i.
    const float a = 10.0f * 3.14159265f / 180.0f;
    auto make = [&](bool hard) {
        auto f = trivial_file_with_one_trishape();
        auto& d = std::get<nif::NiTriShapeData>(f.blocks[2]);
        d.num_vertices = 4;
        d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}, {0, -std::cos(a), std::sin(a)}};
        d.uv_sets[0] = {{0, 0}, {1, 0}, {0, 1}, {1, 1}};
        d.num_triangles = 2;
        d.triangles = {{0, 1, 2}, {1, 0, 3}};
        if (hard) {
            nif::AuthoredEdges e;
            e.hard.push_back({0, 1});
            d.authored_edges = e;
        }
        return f;
    };
    // Authored indices are data-vertex indices: build_mesh_cpu keeps vertex i = data vertex i.
    {
        auto ctx = make_ctx();
        ctx.keep_cpu_data = true;
        auto model = assets::detail::build_model(make(false), ctx);
        const auto& vs = model.meshes.at(0).cpu_data()->vertices;
        ASSERT_EQ(vs.size(), 4u);
        EXPECT_NEAR(vs[3].position.y, -std::cos(a), 1e-6f);
        EXPECT_NEAR(vs[3].position.z, std::sin(a), 1e-6f);
    }
    auto build = [&](bool hard, bool generate) {
        auto ctx = make_ctx();
        ctx.keep_cpu_data = true;
        ctx.generate_missing_normals = generate;
        auto model = assets::detail::build_model(make(hard), ctx);
        return model.meshes.at(0).cpu_data()->vertices.size();
    };
    EXPECT_EQ(build(false, true), 4u);   // 10 deg < crease: joined
    EXPECT_EQ(build(true, true), 6u);    // authored hard: split along the hinge
    EXPECT_EQ(build(true, false), 4u);   // no generation: record ignored

    auto ctx = make_ctx();
    ctx.generate_missing_normals = true;
    assets::detail::SmoothingReport report;
    ctx.smoothing_report = &report;
    assets::detail::build_model(make(true), ctx);
    ASSERT_EQ(report.edges.size(), 1u);
    EXPECT_TRUE(report.edges[0].found);
    EXPECT_FALSE(report.edges[0].joined_a);
    EXPECT_FALSE(report.edges[0].joined_b);
}

// --- Material emissive vs a _glow map's alpha mask (end to end) -------------
//
// build_model must tell a `_glow` map WITH an alpha channel (the hull's
// self-illumination mask) from one without, by what the file decodes to, and
// drop the material emissive only for the former. See MaterialBuild's
// GlowMapWithAlphaIgnoresMaterialEmissive for the rule.
namespace {

std::vector<std::uint8_t> tga_2x1(bool with_alpha) {
    if (with_alpha) {
        return {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 1, 0, 32, 8,
                0x10, 0x20, 0x30, 0x00,   0x40, 0x50, 0x60, 0x80};
    }
    return {0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 1, 0, 24, 0,
            0x10, 0x20, 0x30,   0x40, 0x50, 0x60};
}

void write_bytes(const fs::path& p, const std::vector<std::uint8_t>& bytes) {
    std::ofstream out(p, std::ios::binary);
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
}

// The RGBA pixels of nif_image_2x1, as stored in the file.
const std::vector<std::uint8_t> kNifImagePixels = {
    0x10, 0x20, 0x30, 0x00,   0x40, 0x50, 0x60, 0x80};

// A texture saved as a NetImmerse 3.1 NIF, the way some BC-era mod tools
// wrote one (the LB Sovereign mod's SOVn_glow.nif): the text header, one
// top-level NiRawImageData block (2x1 RGBA), then the End Of File marker. With
// `with_image` false the file holds no blocks at all.
std::vector<std::uint8_t> nif_image_2x1(bool with_image = true) {
    std::vector<std::uint8_t> out;
    auto text = [&](std::string_view s) { out.insert(out.end(), s.begin(), s.end()); };
    auto u32 = [&](std::uint32_t v) {
        for (int i = 0; i < 4; ++i) out.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
    };
    auto name = [&](std::string_view s) { u32(static_cast<std::uint32_t>(s.size())); text(s); };
    text("NetImmerse File Format, Version 3.1\n");
    text("Numerical Design Limited, Chapel Hill, NC 27514\n");
    text("Copyright (c) 1996-2000\n");
    text("All Rights Reserved\n");
    if (with_image) {
        name("Top Level Object");
        name("NiRawImageData");
        u32(0x05c1c4c0);           // link ID
        u32(2); u32(1); u32(2);    // width, height, image_type 2 = RGBA
        out.insert(out.end(), kNifImagePixels.begin(), kNifImagePixels.end());
    }
    name("End Of File");
    return out;
}

}  // namespace

class GlowMaskEmissiveTest : public ModelBuildTest {
protected:
    // The textured-shape fixture with its image renamed to `name` and its
    // material given the Valhalla's emissive.
    nif::File emissive_shape_with_image(const char* name) {
        auto f = file_with_textured_shape();
        std::get<nif::NiMaterialProperty>(f.blocks[3]).emissive =
            {0.346f, 0.346f, 0.346f};
        std::get<nif::NiImage>(f.blocks[5]).file_name = name;
        return f;
    }
};

TEST_F(GlowMaskEmissiveTest, GlowTgaWithAlphaDropsMaterialEmissive) {
    write_bytes(tmp_dir / "hull_glow.tga", tga_2x1(/*with_alpha=*/true));
    auto model = assets::detail::build_model(
        emissive_shape_with_image("hull_glow.tga"), make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.0f);
}

TEST_F(GlowMaskEmissiveTest, GlowTgaWithoutAlphaKeepsMaterialEmissive) {
    write_bytes(tmp_dir / "hull_glow.tga", tga_2x1(/*with_alpha=*/false));
    auto model = assets::detail::build_model(
        emissive_shape_with_image("hull_glow.tga"), make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.346f);
}

TEST_F(GlowMaskEmissiveTest, MissingGlowTgaKeepsMaterialEmissive) {
    // The checkerboard stand-in is RGBA, but it is not a glow mask: a glow map
    // that failed to load must not switch the material emissive off.
    auto model = assets::detail::build_model(
        emissive_shape_with_image("hull_glow.tga"), make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.346f);
}

// An external NiImage naming a .nif file decodes that NIF's NiRawImageData
// instead of failing as a TGA and falling back to the checkerboard.
TEST_F(GlowMaskEmissiveTest, NifImageFileUploadsItsPixels) {
    write_bytes(tmp_dir / "hull.nif", nif_image_2x1());
    std::vector<assets::Image> uploaded;
    auto ctx = make_ctx();
    ctx.texture_uploader = [&](const assets::Image& img, bool mips) {
        uploaded.push_back(img);
        return stub_texture(img, mips);
    };
    auto model = assets::detail::build_model(emissive_shape_with_image("hull.nif"), ctx);
    ASSERT_EQ(uploaded.size(), 1u);
    EXPECT_EQ(uploaded[0].width, 2u);
    EXPECT_EQ(uploaded[0].height, 1u);
    EXPECT_EQ(uploaded[0].format, assets::Image::Format::RGBA8);
    EXPECT_EQ(uploaded[0].pixels, kNifImagePixels);
    EXPECT_EQ(base_texture_index(model), 0);
}

// A `_glow` NIF image with alpha is a glow mask like a `_glow` TGA with alpha:
// it switches the material emissive off.
TEST_F(GlowMaskEmissiveTest, GlowNifImageWithAlphaDropsMaterialEmissive) {
    write_bytes(tmp_dir / "hull_glow.nif", nif_image_2x1());
    auto model = assets::detail::build_model(
        emissive_shape_with_image("hull_glow.nif"), make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.0f);
}

// A NIF with no NiRawImageData is not a texture: the checkerboard stands in,
// the build does not throw, and the material emissive is kept.
TEST_F(GlowMaskEmissiveTest, NifFileWithoutImageDataFallsBackToCheckerboard) {
    write_bytes(tmp_dir / "hull_glow.nif", nif_image_2x1(/*with_image=*/false));
    std::vector<assets::Image> uploaded;
    auto ctx = make_ctx();
    ctx.texture_uploader = [&](const assets::Image& img, bool mips) {
        uploaded.push_back(img);
        return stub_texture(img, mips);
    };
    auto model = assets::detail::build_model(emissive_shape_with_image("hull_glow.nif"), ctx);
    ASSERT_EQ(uploaded.size(), 1u);
    EXPECT_NE(uploaded[0].pixels, kNifImagePixels);
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.346f);
}

TEST_F(GlowMaskEmissiveTest, NonGlowTgaWithAlphaKeepsMaterialEmissive) {
    write_bytes(tmp_dir / "hull.tga", tga_2x1(/*with_alpha=*/true));
    auto model = assets::detail::build_model(
        emissive_shape_with_image("hull.tga"), make_ctx());
    ASSERT_EQ(model.materials.size(), 1u);
    EXPECT_FLOAT_EQ(model.materials[0].emissive.x, 0.346f);
}

// The stock Akira is the one stock ship with a non-zero material emissive:
// six materials ('Engine - Big', 'Engine - Small', 'Red Bulb', in the hull
// and wing groups) at 0.502, all drawn with AkiraMisc2_glow.tga, a 32-bit
// _glow map. Every hull material is textured by an RGBA _glow map, so after
// build_model none may keep a material emissive: the glow maps' alpha alone
// decides what self-illuminates.
TEST(ModelBuildRealAssets, StockAkiraGlowMapsDropEveryMaterialEmissive) {
    const fs::path ship = test_support::game_root() / "data/Models/Ships/Akira";
    const fs::path nif  = ship / "Akira.nif";
    if (!fs::is_regular_file(nif)) GTEST_SKIP() << "asset missing: " << nif;

    nif::File f = nif::load(nif);
    // Precondition: the raw file really carries emissive materials, so a pass
    // below is the rule acting, not a file with nothing to drop.
    int raw_emissive = 0;
    for (const auto& b : f.blocks) {
        if (const auto* mp = std::get_if<nif::NiMaterialProperty>(&b)) {
            if (mp->emissive.r > 0.0f) ++raw_emissive;
        }
    }
    ASSERT_GT(raw_emissive, 0);

    assets::PathResolver resolver;
    assets::detail::ModelBuildContext ctx;
    ctx.resolver = &resolver;
    ctx.texture_search_paths = {ship / "High"};
    ctx.texture_uploader = stub_texture;
    ctx.mesh_uploader = stub_mesh;
    auto model = assets::detail::build_model(f, ctx);

    ASSERT_FALSE(model.materials.empty());
    for (std::size_t i = 0; i < model.materials.size(); ++i) {
        const auto& m = model.materials[i];
        EXPECT_FLOAT_EQ(m.emissive.x, 0.0f) << "material " << i
            << " (base '" << m.base_texture_name << "') kept its emissive";
    }
}
