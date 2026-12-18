// native/tests/nif/texture_effect_test.cc -- NiTextureEffect (#53).
//
// Some community ships (the Kobayashi Maru Shrike) carry an NiTextureEffect
// block. With no parser for it the block walk stopped there and every later
// block (shapes, NiImages) was dropped: the ship rendered with no hull. These
// tests build a synthetic v3.1 file in the layout the reporter verified on
// the real NIF and check that the walk reads the block and carries on.
#include <gtest/gtest.h>

#include <nif/block.h>
#include <nif/file.h>

#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <variant>
#include <vector>

namespace {

using Bytes = std::vector<unsigned char>;

void put_u8(Bytes& b, std::uint8_t v) { b.push_back(v); }
void put_u16(Bytes& b, std::uint16_t v) {
    b.push_back(static_cast<unsigned char>(v & 0xFF));
    b.push_back(static_cast<unsigned char>(v >> 8));
}
void put_u32(Bytes& b, std::uint32_t v) {
    for (int i = 0; i < 4; ++i) b.push_back(static_cast<unsigned char>((v >> (8 * i)) & 0xFF));
}
void put_f32(Bytes& b, float f) {
    std::uint32_t u = 0;
    std::memcpy(&u, &f, sizeof u);
    put_u32(b, u);
}
void put_str(Bytes& b, const std::string& s) {
    put_u32(b, static_cast<std::uint32_t>(s.size()));
    b.insert(b.end(), s.begin(), s.end());
}
void put_line(Bytes& b, const std::string& s) {
    b.insert(b.end(), s.begin(), s.end());
    b.push_back('\n');
}

// One NiTextureEffect block (type string, link id, body).
void put_texture_effect(Bytes& b) {
    put_str(b, "NiTextureEffect");
    put_u32(b, 1);                        // link id
    // NiObjectNET
    put_str(b, "EnvMap");                 // name
    put_u32(b, 0xFFFFFFFF);               // extra data link
    put_u32(b, 0xFFFFFFFF);               // controller link
    // NiAVObject
    put_u16(b, 0);                        // flags
    for (int i = 0; i < 3; ++i) put_f32(b, 0.0f);                        // translation
    for (int i = 0; i < 9; ++i) put_f32(b, (i % 4 == 0) ? 1.0f : 0.0f);  // rotation
    put_f32(b, 1.0f);                     // scale
    for (int i = 0; i < 3; ++i) put_f32(b, 0.0f);                        // velocity
    put_u32(b, 0);                        // num properties
    put_u32(b, 0);                        // has bounding volume: no
    // NiDynamicEffect
    put_u32(b, 0);                        // num affected nodes
    // NiTextureEffect
    for (int i = 0; i < 9; ++i) put_f32(b, (i % 4 == 0) ? 2.0f : 0.0f);  // projection matrix
    put_f32(b, 1.0f); put_f32(b, 2.0f); put_f32(b, 3.0f);              // projection translation
    put_u32(b, 3);                        // filtering
    put_u32(b, 1);                        // clamping
    put_u32(b, 2);                        // type: environment map
    put_u32(b, 2);                        // coordinate generation: sphere map
    put_u32(b, 7);                        // source image link
    put_u8(b, 1);                         // clipping plane enabled: ONE byte in v3.1
    put_f32(b, 0.0f); put_f32(b, 0.0f); put_f32(b, 1.0f); put_f32(b, 5.0f);  // plane
    put_u16(b, 0);                        // PS2 L
    put_u16(b, static_cast<std::uint16_t>(-75));  // PS2 K
    put_u16(b, 0);                        // unknown short
}

std::filesystem::path write_nif(const Bytes& b, const char* tag) {
    auto path = std::filesystem::temp_directory_path() /
                (std::string("nif_texture_effect_") + tag + ".nif");
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out.write(reinterpret_cast<const char*>(b.data()), static_cast<std::streamsize>(b.size()));
    return path;
}

Bytes header() {
    Bytes b;
    put_line(b, "NetImmerse File Format, Version 3.1");
    put_line(b, "");
    return b;
}

}  // namespace

TEST(NiTextureEffectParse, WalkContinuesPastTheBlock) {
    Bytes b = header();
    put_texture_effect(b);
    put_str(b, "NiFloatData");            // a later block must still be read
    put_u32(b, 2);                        // link id
    put_u32(b, 0);                        // num keys (no interpolation field)
    put_str(b, "End Of File");

    auto f = nif::load(write_nif(b, "walk"));
    EXPECT_TRUE(f.eof_reached);
    EXPECT_TRUE(f.stopped_at_block_type.empty()) << f.stopped_at_block_type;
    ASSERT_EQ(f.blocks.size(), 2u);
    EXPECT_TRUE(std::holds_alternative<nif::NiFloatData>(f.blocks[1]));
}

TEST(NiTextureEffectParse, ReadsTheV31Fields) {
    Bytes b = header();
    put_texture_effect(b);
    put_str(b, "End Of File");

    auto f = nif::load(write_nif(b, "fields"));
    ASSERT_TRUE(f.eof_reached);
    ASSERT_EQ(f.blocks.size(), 1u);
    const auto* e = std::get_if<nif::NiTextureEffect>(&f.blocks[0]);
    ASSERT_NE(e, nullptr);
    EXPECT_EQ(e->dyn.av.obj.name, "EnvMap");
    EXPECT_EQ(e->model_projection_translation.z, 3.0f);
    EXPECT_EQ(e->texture_filtering, 3u);
    EXPECT_EQ(e->texture_clamping, 1u);
    EXPECT_EQ(e->texture_type, 2u);
    EXPECT_EQ(e->coordinate_generation, 2u);
    EXPECT_EQ(e->image_link, 7u);
    EXPECT_EQ(e->enable_clipping_plane, 1u);
    EXPECT_EQ(e->clipping_plane[3], 5.0f);
    EXPECT_EQ(e->ps2_k, -75);
}
