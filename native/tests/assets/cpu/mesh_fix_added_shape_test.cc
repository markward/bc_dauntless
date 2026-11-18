// Tests for apply_mesh_fix's added shapes (spec:
// docs/superpowers/specs/2026-11-18-bridge-shape-diff-added-shapes-design.md
// §5-§6): each added shape appends a NiTriShapeData + NiTriShape pair, linked
// under the template's parent (a copy) or the scene root (a plain shape).
#include <gtest/gtest.h>
#include <assets/mesh_fix.h>
#include <nif/file.h>

#include <glm/glm.hpp>

#include <algorithm>
#include <cmath>
#include <string>
#include <vector>

namespace {

constexpr std::uint32_t kNone = 0xFFFFFFFF;

nif::Mat3x3 rot_z(float deg) {
    const float r = deg * 3.14159265f / 180.0f;
    const float c = std::cos(r), s = std::sin(r);
    return nif::Mat3x3{{c, -s, 0, s, c, 0, 0, 0, 1}};
}

nif::Mat3x3 rot_x(float deg) {
    const float r = deg * 3.14159265f / 180.0f;
    const float c = std::cos(r), s = std::sin(r);
    return nif::Mat3x3{{1, 0, 0, 0, c, -s, 0, s, c}};
}

nif::NiTriShapeData tri() {
    nif::NiTriShapeData d;
    d.num_vertices = 3;
    d.has_vertices = d.has_uv = true;
    d.data_flags = 1;
    d.vertices = {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}};
    d.uv_sets = {{{0, 0}, {1, 0}, {0, 1}}};
    d.num_triangles = 1; d.num_triangle_points = 3;
    d.triangles = {{0, 1, 2}};
    return d;
}

// Block-array index -> link id (deliberately irregular, max 205):
//   0 root NiNode "root" (100), transformed, children: sub
//   1 NiNode "sub" (205), transformed, children: Panel
//   2 NiTriShape "Panel" (7), transformed, data 3, props material/alpha/texture
//   3 NiTriShapeData (31)
//   4 NiMaterialProperty (40)   5 NiAlphaProperty (41)
//   6 NiTextureProperty (42) -> 7 NiImage "a.tga" (43)
//   8 NiTriShape "Orphan" (50), no parent, data 9   9 NiTriShapeData (51)
constexpr std::size_t kN = 10;

nif::File make() {
    nif::File f;
    nif::NiNode root; root.av.obj.name = "root";
    root.av.translation = {3, -2, 5}; root.av.rotation = rot_z(30); root.av.scale = 2;
    root.child_links = {205};
    nif::NiNode sub; sub.av.obj.name = "sub";
    sub.av.translation = {1, 0, 0}; sub.av.rotation = rot_x(-45);
    sub.child_links = {7};
    nif::NiTriShape panel; panel.av.obj.name = "Panel"; panel.data_link = 31;
    panel.av.translation = {0, 0, 1}; panel.av.rotation = rot_z(10); panel.av.scale = 0.5f;
    panel.av.flags = 0x0004;
    panel.av.property_links = {40, 41, 42};
    nif::NiTextureProperty tex; tex.image_link = 43;
    nif::NiImage img; img.use_external = 1; img.file_name = "a.tga";
    nif::NiTriShape orphan; orphan.av.obj.name = "Orphan"; orphan.data_link = 51;
    f.blocks = {root, sub, panel, tri(), nif::NiMaterialProperty{}, nif::NiAlphaProperty{},
                tex, img, orphan, tri()};
    f.block_ids = {100, 205, 7, 31, 40, 41, 42, 43, 50, 51};
    f.root = nif::BlockHandle{&f.blocks.front()};
    return f;
}

assets::ShapeEditPos lit(float x, float y, float z) {
    assets::ShapeEditPos p; p.literal = {x, y, z}; return p;
}
assets::ShapeEditUv lit_uv(float u, float v) {
    assets::ShapeEditUv t; t.literal = {u, v}; return t;
}

assets::AddedShape plain(std::string name) {
    assets::AddedShape a;
    a.kind = 0; a.template_block = kNone; a.name = std::move(name);
    a.vertices = {{lit(0, 0, 0), lit_uv(0, 0)}, {lit(2, 0, 0), lit_uv(1, 0)},
                  {lit(0, 4, 0), lit_uv(0, 1)}};
    a.triangles = {{0, 1, 2}};
    return a;
}

assets::AddedShape copy_of(std::uint32_t tmpl, std::string name) {
    auto a = plain(std::move(name));
    a.kind = 1; a.template_block = tmpl;
    return a;
}

assets::MeshFix fix_of(std::vector<assets::AddedShape> shapes) {
    assets::MeshFix fix; fix.added_shapes = std::move(shapes); return fix;
}

std::size_t index_of(const nif::File& f, std::uint32_t link) {
    for (std::size_t i = 0; i < f.block_ids.size(); ++i)
        if (f.block_ids[i] == link) return i;
    return static_cast<std::size_t>(-1);
}

void expect_mat_near(const glm::mat4& a, const glm::mat4& b, float tol) {
    for (int c = 0; c < 4; ++c)
        for (int r = 0; r < 4; ++r) EXPECT_NEAR(a[c][r], b[c][r], tol) << c << "," << r;
}

const nif::NiNode& node(const nif::File& f, std::size_t i) {
    return std::get<nif::NiNode>(f.blocks[i]);
}
const nif::NiTriShape& shape(const nif::File& f, std::size_t i) {
    return std::get<nif::NiTriShape>(f.blocks[i]);
}
const nif::NiTriShapeData& data(const nif::File& f, std::size_t i) {
    return std::get<nif::NiTriShapeData>(f.blocks[i]);
}

}  // namespace

TEST(MeshFixAddedShape, PlainShapeAppendsDataThenShapeUnderRoot) {
    auto f = make();
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({plain("replicator")})), "");
    ASSERT_EQ(f.blocks.size(), kN + 2);
    ASSERT_EQ(f.block_ids.size(), kN + 2);
    EXPECT_EQ(f.root.ptr, &f.blocks.front());
    ASSERT_TRUE(std::holds_alternative<nif::NiTriShapeData>(f.blocks[kN]));
    ASSERT_TRUE(std::holds_alternative<nif::NiTriShape>(f.blocks[kN + 1]));
    const auto& s = shape(f, kN + 1);
    EXPECT_EQ(s.av.obj.name, "replicator");
    EXPECT_EQ(s.av.flags, 0x0004);
    EXPECT_TRUE(s.av.property_links.empty());
    EXPECT_EQ(s.data_link, f.block_ids[kN]);
    ASSERT_EQ(node(f, 0).child_links.size(), 2u);
    EXPECT_EQ(node(f, 0).child_links.back(), f.block_ids[kN + 1]);
    EXPECT_EQ(f.added_shape_blocks, (std::vector<std::uint32_t>{kN + 1}));
    expect_mat_near(assets::nif_block_world(f, kN + 1), glm::mat4(1.0f), 1e-6f);

    const auto& d = data(f, kN);
    EXPECT_EQ(d.num_vertices, 3);
    EXPECT_TRUE(d.has_vertices);
    EXPECT_FALSE(d.has_normals);
    EXPECT_FALSE(d.has_vertex_colors);
    EXPECT_TRUE(d.has_uv);
    EXPECT_EQ(d.data_flags, 1);
    ASSERT_EQ(d.uv_sets.size(), 1u);
    ASSERT_EQ(d.uv_sets[0].size(), 3u);
    EXPECT_FLOAT_EQ(d.uv_sets[0][2].v, 1.0f);
    EXPECT_FLOAT_EQ(d.vertices[1].x, 2.0f);
    EXPECT_EQ(d.num_triangles, 1);
    EXPECT_EQ(d.num_triangle_points, 3u);
    EXPECT_EQ(d.triangles[0], (std::array<std::uint16_t, 3>{0, 1, 2}));
    EXPECT_FLOAT_EQ(d.bound_center.x, 1.0f);   // AABB (0..2, 0..4, 0)
    EXPECT_FLOAT_EQ(d.bound_center.y, 2.0f);
    EXPECT_NEAR(d.bound_radius, std::sqrt(5.0f), 1e-6f);
}

TEST(MeshFixAddedShape, CopyTakesTemplateParentTransformAndNonTextureProperties) {
    auto f = make();
    const glm::mat4 template_world = assets::nif_block_world(f, 2);
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({copy_of(2, "Panel.001")})), "");
    const auto& s = shape(f, kN + 1);
    EXPECT_EQ(s.av.property_links, (std::vector<std::uint32_t>{40, 41}));
    EXPECT_EQ(node(f, 1).child_links, (std::vector<std::uint32_t>{7, f.block_ids[kN + 1]}));
    EXPECT_EQ(node(f, 0).child_links, (std::vector<std::uint32_t>{205}));
    EXPECT_FLOAT_EQ(s.av.translation.z, 1.0f);
    EXPECT_FLOAT_EQ(s.av.scale, 0.5f);
    EXPECT_EQ(s.av.rotation.m, shape(f, 2).av.rotation.m);
    EXPECT_EQ(s.av.flags, 0x0004);
    expect_mat_near(assets::nif_block_world(f, kN + 1), template_world, 1e-6f);
    EXPECT_EQ(f.added_shape_blocks, (std::vector<std::uint32_t>{kN + 1}));
}

TEST(MeshFixAddedShape, CopyOfEmptiedTemplateKeepsItsParentAndProperties) {
    auto f = make();
    auto fix = fix_of({copy_of(2, "Panel.001")});
    assets::ShapeEdit e;
    e.block = 2; e.orig_vertex_count = 3; e.orig_triangle_count = 1;
    e.remove_triangles = {0};
    fix.shape_edits = {e};
    fix.textures = {{2, "b.tga", std::nullopt}};   // the template gains its own texture too
    ASSERT_EQ(assets::apply_mesh_fix(f, fix), "");
    EXPECT_TRUE(data(f, 3).triangles.empty());
    EXPECT_EQ(shape(f, kN + 1).av.property_links, (std::vector<std::uint32_t>{40, 41}));
    EXPECT_EQ(node(f, 1).child_links.back(), f.block_ids[kN + 1]);
}

TEST(MeshFixAddedShape, AppendsWithFreshLinkIdsOnRealIds) {
    auto f = make();
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({plain("a"), copy_of(2, "b")})), "");
    ASSERT_EQ(f.blocks.size(), kN + 4);
    EXPECT_EQ(f.block_ids[kN], 206u);
    EXPECT_EQ(f.block_ids[kN + 1], 207u);
    EXPECT_EQ(f.block_ids[kN + 2], 208u);
    EXPECT_EQ(f.block_ids[kN + 3], 209u);
    EXPECT_EQ(index_of(f, shape(f, kN + 1).data_link), kN);
    EXPECT_EQ(index_of(f, shape(f, kN + 3).data_link), kN + 2);
    EXPECT_EQ(index_of(f, node(f, 0).child_links.back()), kN + 1);
    EXPECT_EQ(index_of(f, node(f, 1).child_links.back()), kN + 3);
    EXPECT_EQ(f.added_shape_blocks, (std::vector<std::uint32_t>{kN + 1, kN + 3}));
}

TEST(MeshFixAddedShape, IdentityFileLinksByIndex) {
    nif::File f;
    nif::NiNode root; root.av.obj.name = "root"; root.child_links = {1};
    nif::NiTriShape s; s.av.obj.name = "S"; s.data_link = 2;
    f.blocks = {root, s, tri()};
    f.root = nif::BlockHandle{&f.blocks.front()};
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({plain("new")})), "");
    EXPECT_TRUE(f.block_ids.empty());
    EXPECT_EQ(shape(f, 4).data_link, 3u);
    EXPECT_EQ(node(f, 0).child_links, (std::vector<std::uint32_t>{1, 4}));
}

TEST(MeshFixAddedShape, PositionsResolveIntoTheNewFrame) {
    auto f = make();
    const glm::mat4 w = assets::nif_block_world(f, 2);
    auto a = plain("p");
    a.vertices[0].pos = {};
    a.vertices[0].pos.ref = assets::ShapeEditRef{2, 1};
    a.vertices[1].pos = {};
    a.vertices[1].pos.ref = assets::ShapeEditRef{2, 2};
    a.vertices[1].pos.delta = {0, 0, 1};
    a.vertices[2].uv0 = {};
    a.vertices[2].uv0.ref = assets::ShapeEditRef{2, 1};
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({a})), "");
    const auto& d = data(f, kN);
    const glm::vec3 m0 = glm::vec3(w * glm::vec4(1, 0, 0, 1));
    const glm::vec3 m1 = glm::vec3(w * glm::vec4(0, 1, 0, 1)) + glm::vec3(0, 0, 1);
    EXPECT_NEAR(d.vertices[0].x, m0.x, 1e-5f);
    EXPECT_NEAR(d.vertices[0].y, m0.y, 1e-5f);
    EXPECT_NEAR(d.vertices[0].z, m0.z, 1e-5f);
    EXPECT_NEAR(d.vertices[1].x, m1.x, 1e-5f);
    EXPECT_NEAR(d.vertices[1].y, m1.y, 1e-5f);
    EXPECT_NEAR(d.vertices[1].z, m1.z, 1e-5f);
    EXPECT_FLOAT_EQ(d.uv_sets[0][2].u, 1.0f);
}

TEST(MeshFixAddedShape, CopyPositionsResolveIntoTheTemplateFrame) {
    auto f = make();
    auto a = copy_of(2, "c");
    a.vertices[0].pos = {};
    a.vertices[0].pos.ref = assets::ShapeEditRef{2, 1};   // the template's own (1,0,0)
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({a})), "");
    const auto& d = data(f, kN);
    EXPECT_NEAR(d.vertices[0].x, 1.0f, 1e-5f);
    EXPECT_NEAR(d.vertices[0].y, 0.0f, 1e-5f);
    EXPECT_NEAR(d.vertices[0].z, 0.0f, 1e-5f);
}

TEST(MeshFixAddedShape, TextureAndSmoothingMayNameAnAddedShape) {
    auto f = make();
    auto fix = fix_of({plain("p")});
    fix.textures = {{kN + 1, "b.tga", std::nullopt}};
    assets::MeshFixSmoothing sm;
    sm.block = kN + 1; sm.vertex_count = 3; sm.edges.hard = {{0, 1}};
    fix.smoothing = {sm};
    ASSERT_EQ(assets::apply_mesh_fix(f, fix), "");
    ASSERT_EQ(f.blocks.size(), kN + 4);                    // shape pair, then texture pair
    ASSERT_TRUE(std::holds_alternative<nif::NiImage>(f.blocks[kN + 2]));
    ASSERT_TRUE(std::holds_alternative<nif::NiTextureProperty>(f.blocks[kN + 3]));
    EXPECT_EQ(shape(f, kN + 1).av.property_links,
              (std::vector<std::uint32_t>{f.block_ids[kN + 3]}));
    ASSERT_TRUE(data(f, kN).authored_edges.has_value());
    EXPECT_EQ(data(f, kN).authored_edges->hard.size(), 1u);

    auto g = make();
    fix.smoothing[0].vertex_count = 4;
    EXPECT_NE(assets::apply_mesh_fix(g, fix), "");
    EXPECT_EQ(g.blocks.size(), kN);
}

TEST(MeshFixAddedShape, NoAddedShapesLeavesFileAsBefore) {
    auto f = make();
    assets::MeshFix fix;
    fix.textures = {{2, "b.tga", std::nullopt}};
    ASSERT_EQ(assets::apply_mesh_fix(f, fix), "");
    EXPECT_TRUE(f.added_shape_blocks.empty());
    EXPECT_EQ(f.blocks.size(), kN + 2);
    EXPECT_EQ(node(f, 0).child_links, (std::vector<std::uint32_t>{205}));
    EXPECT_EQ(node(f, 1).child_links, (std::vector<std::uint32_t>{7}));
}

namespace {
// A refused added shape refuses the whole fix: the valid shape edit and
// texture op riding with it do not land either. `why` is a fragment of the
// expected refusal.
void expect_refused(assets::MeshFix fix, const char* why) {
    auto f = make();
    assets::ShapeEdit e;
    e.block = 2; e.orig_vertex_count = 3; e.orig_triangle_count = 1;
    e.moves = {{0, lit(9, 9, 9)}};
    fix.shape_edits.push_back(e);
    fix.textures.push_back({2, "b.tga", std::nullopt});
    const std::string err = assets::apply_mesh_fix(f, fix);
    EXPECT_NE(err.find(why), std::string::npos) << "want '" << why << "', got '" << err << "'";
    EXPECT_EQ(f.blocks.size(), kN) << why;
    EXPECT_EQ(f.block_ids.size(), kN) << why;
    EXPECT_EQ(node(f, 0).child_links.size(), 1u) << why;
    EXPECT_EQ(node(f, 1).child_links.size(), 1u) << why;
    EXPECT_EQ(shape(f, 2).av.property_links.size(), 3u) << why;
    EXPECT_FLOAT_EQ(data(f, 3).vertices[0].x, 0.0f) << why;
    EXPECT_TRUE(f.added_shape_blocks.empty()) << why;
}
}  // namespace

TEST(MeshFixAddedShape, RefusesTemplateThatIsNotATriShape) {
    expect_refused(fix_of({copy_of(4, "c")}), "template is not a NiTriShape");
    expect_refused(fix_of({copy_of(1, "c")}), "template is not a NiTriShape");
}

TEST(MeshFixAddedShape, RefusesCopyWithoutATemplate) {
    expect_refused(fix_of({copy_of(kNone, "c")}), "template block out of range");
    expect_refused(fix_of({copy_of(kN, "c")}), "template block out of range");
}

TEST(MeshFixAddedShape, RefusesTemplateWithoutParent) {
    expect_refused(fix_of({copy_of(8, "c")}), "template has no parent NiNode");
}

TEST(MeshFixAddedShape, RefusesPlainWithATemplate) {
    auto a = plain("p"); a.template_block = 2;
    expect_refused(fix_of({a}), "a plain shape names a template");
}

TEST(MeshFixAddedShape, RefusesEmptyName) {
    expect_refused(fix_of({plain("")}), "name is empty");
}

TEST(MeshFixAddedShape, RefusesDuplicateAddedName) {
    expect_refused(fix_of({plain("x"), copy_of(2, "x")}), "name is used by another added shape");
}

TEST(MeshFixAddedShape, RefusesNameOfAStockShape) {
    expect_refused(fix_of({plain("Panel")}), "name is a stock shape's");
}

TEST(MeshFixAddedShape, RefusesTriangleIndexOutOfRange) {
    auto a = plain("p"); a.triangles = {{0, 1, 3}};
    expect_refused(fix_of({a}), "triangle index out of range");
}

TEST(MeshFixAddedShape, RefusesRepeatedTriangleIndex) {
    auto a = plain("p"); a.triangles = {{0, 1, 1}};
    expect_refused(fix_of({a}), "triangle repeats an index");
}

TEST(MeshFixAddedShape, RefusesZeroAreaTriangle) {
    auto a = plain("p"); a.vertices[2].pos = lit(4, 0, 0);   // collinear
    expect_refused(fix_of({a}), "triangle has zero area");
}

TEST(MeshFixAddedShape, RefusesNoVerticesOrNoTriangles) {
    { auto a = plain("p"); a.triangles.clear();     expect_refused(fix_of({a}), "triangle count must be 1..65535"); }
    { auto a = plain("p"); a.vertices.clear(); a.triangles.clear();
                                                    expect_refused(fix_of({a}), "vertex count must be 1..65535"); }
}

TEST(MeshFixAddedShape, RefusesAnUnresolvedReference) {
    auto a = plain("p");
    a.vertices[0].pos = {};
    a.vertices[0].pos.ref = assets::ShapeEditRef{kN + 1, 0};   // an added block, not original
    expect_refused(fix_of({a}), "reference block out of range");
}

TEST(MeshFixAddedShape, RefusesShapeEditNamingAnAddedBlock) {
    auto fix = fix_of({plain("p")});
    assets::ShapeEdit e;
    e.block = kN + 1; e.orig_vertex_count = 3; e.orig_triangle_count = 1;
    fix.shape_edits = {e};
    expect_refused(fix, "shape edit 0: block out of range");
}

TEST(MeshFixAddedShape, CopyDropsATemplateMultiTextureLink) {
    auto f = make();
    f.blocks.push_back(nif::NiMultiTextureProperty{});
    f.block_ids.push_back(60);
    std::get<nif::NiTriShape>(f.blocks[2]).av.property_links = {40, 60, 41};
    ASSERT_EQ(assets::apply_mesh_fix(f, fix_of({copy_of(2, "Panel.001")})), "");
    ASSERT_EQ(f.added_shape_blocks.size(), 1u);
    EXPECT_EQ(shape(f, f.added_shape_blocks[0]).av.property_links,
              (std::vector<std::uint32_t>{40, 41}));
}

TEST(MeshFixAddedShape, RefusesAPlainShapeWhenTheRootScaleIsZero) {
    auto f = make();
    std::get<nif::NiNode>(f.blocks[0]).av.scale = 0.0f;
    const std::string err = assets::apply_mesh_fix(f, fix_of({plain("p")}));
    EXPECT_NE(err.find("root scale is 0"), std::string::npos) << err;
    EXPECT_EQ(f.blocks.size(), kN);
    EXPECT_EQ(f.block_ids.size(), kN);
    EXPECT_EQ(node(f, 0).child_links.size(), 1u);
    EXPECT_TRUE(f.added_shape_blocks.empty());
}
