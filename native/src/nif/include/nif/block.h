// native/src/nif/include/nif/block.h
#pragma once

#include <nif/types.h>

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <variant>
#include <vector>

namespace nif {

/// Texture coordinate (u, v). 8 bytes.
struct TexCoord { float u, v; };

/// NiObjectNET base fields shared by every named NIF block (NiAVObject
/// blocks, NiProperty blocks, etc.). Field layout for v3.1.
struct ObjectNetBase {
    std::string name;
    std::uint32_t extra_data_link = 0;
    std::uint32_t controller_link = 0;
};

/// NiAVObject-derived block fields shared by NiNode and NiTriShape (and
/// other scene-graph blocks). Field layout for v3.1. Composes the
/// NiObjectNET base via `obj` rather than flattening the fields, matching
/// the pattern used by property blocks (NiZBufferProperty etc.).
struct AvObjectBase {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    Vec3 translation{};
    Mat3x3 rotation{ .m = {1, 0, 0, 0, 1, 0, 0, 0, 1} };
    float scale = 1.0f;
    Vec3 velocity{};
    std::vector<std::uint32_t> property_links;
    bool has_bounding_volume = false;
    // bounding_volume body deferred until a sample file requires it.
};

/// Generic scene-graph node. Adds child + effect arrays to the AV base.
struct NiNode {
    AvObjectBase av;
    std::vector<std::uint32_t> child_links;
    std::vector<std::uint32_t> effect_links;
};

/// Single triangle-mesh shape. Adds a Data ref pointing to a
/// NiTriShapeData block.
struct NiTriShape {
    AvObjectBase av;
    std::uint32_t data_link = 0;
};

/// Camera. v3.x body: NiAVObject + frustum bounds + viewport bounds +
/// lod_adjust + scene_link + 2 unknown ints.
struct NiCamera {
    AvObjectBase av;
    float frustum_left = 0.0f, frustum_right = 0.0f;
    float frustum_top = 0.0f, frustum_bottom = 0.0f;
    float frustum_near = 0.0f, frustum_far = 0.0f;
    float viewport_left = 0.0f, viewport_right = 0.0f;
    float viewport_top = 0.0f, viewport_bottom = 0.0f;
    float lod_adjust = 0.0f;
    std::uint32_t scene_link = 0;
    std::uint32_t unknown_int = 0;
    std::uint32_t unknown_int_3 = 0;  // only present in v3.x (until 3.1)
};

/// Common base fields for dynamic-effect (light) blocks. v3.x has
/// NiAVObject base + num_affected_node_pointers + uint32 array.
struct DynamicEffectBase {
    AvObjectBase av;
    std::uint32_t num_affected_node_pointers = 0;
    std::vector<std::uint32_t> affected_node_pointers;
};

/// NiTextureEffect (v3.1): a projected / environment-map texture effect. Parsed
/// only so the block walk continues past it (#53); the renderer does not use
/// it. Layout per niflib / OpenMW for v3.x, verified byte-exact by the issue's
/// reporter on a Kobayashi Maru NIF (Shrike.NIF: the next block's type string
/// starts right after unknown_short).
struct NiTextureEffect {
    DynamicEffectBase dyn;
    Mat3x3 model_projection_matrix{};
    Vec3 model_projection_translation{};
    std::uint32_t texture_filtering = 0;
    std::uint32_t texture_clamping = 0;
    std::uint32_t texture_type = 0;          // 0 projected light, 1 projected shadow, 2 env map, 3 fog
    std::uint32_t coordinate_generation = 0; // 0 world parallel, 1 world perspective, 2 sphere map, ...
    std::uint32_t image_link = 0;
    std::uint8_t  enable_clipping_plane = 0; // a single byte in BC's v3.1 files
    float clipping_plane[4]{};
    std::int16_t  ps2_l = 0;
    std::int16_t  ps2_k = 0;
    std::uint16_t unknown_short = 0;
};

/// Light common fields: dimmer + 3 colors.
struct LightCommon {
    DynamicEffectBase dyn;
    float dimmer = 1.0f;
    Color3 ambient_color{};
    Color3 diffuse_color{};
    Color3 specular_color{};
};

/// Point light: LightCommon + 3 attenuation coefficients.
struct NiPointLight {
    LightCommon light;
    float constant_attenuation = 0.0f;
    float linear_attenuation = 0.0f;
    float quadratic_attenuation = 0.0f;
};

/// Spot light: NiPointLight body + cutoff_angle + exponent.
struct NiSpotLight {
    LightCommon light;
    float constant_attenuation = 0.0f;
    float linear_attenuation = 0.0f;
    float quadratic_attenuation = 0.0f;
    float cutoff_angle = 0.0f;
    float exponent = 0.0f;
};

/// Ambient light source: just the LightCommon body, no extra fields.
struct NiAmbientLight {
    LightCommon light;
};

/// Directional light source: just the LightCommon body, no extra fields.
struct NiDirectionalLight {
    LightCommon light;
};

/// Single visibility key: time + visibility byte (0 = hidden, !=0 = visible).
struct VisKey {
    float time = 0.0f;
    std::uint8_t visible = 1;
};

/// Per-keyframe visibility data. v3.x: num_keys (uint32) + linear-typed keys.
struct NiVisData {
    std::uint32_t num_keys = 0;
    std::vector<VisKey> keys;
};

/// Float-keyframe data block. Same shape as NiKeyframeData's FloatKeyArray
/// but stored standalone (referenced by NiRollController and similar).
struct NiFloatData {
    std::uint32_t num_keys = 0;
    std::uint32_t interpolation = 0;
    struct K {
        float time = 0.0f, value = 0.0f;
        float fwd_tan = 0.0f, bwd_tan = 0.0f;       // QUADRATIC only
        float tension = 0.0f, bias = 0.0f, continuity = 0.0f;  // TBC only
    };
    std::vector<K> keys;
};

/// Roll-axis animation controller. v3.x body: NiTimeController fields +
/// data_link (ref to NiFloatData / NiPosData per niflib's link_stack).
struct NiRollController {
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    std::uint32_t data_link = 0;
};

/// Embedded RGB or RGBA image data referenced by an NiImage block (when
/// use_external == 0). 1 byte per channel, width × height pixels.
struct NiRawImageData {
    std::uint32_t width = 0;
    std::uint32_t height = 0;
    std::uint32_t image_type = 0;       // 1 = RGB, 2 = RGBA
    std::vector<std::uint8_t> pixels;   // row-major, channels-per-pixel = 3 or 4
};

/// Hard/soft edges authored in Blender (a mesh fix's BSM1 records), as vertex
/// index pairs a < b. In-memory only: never parsed from or written to a NIF.
struct AuthoredEdges {
    std::vector<std::array<std::uint16_t, 2>> hard, soft;
};

/// Vertex / index / per-vertex-attribute storage for an NiTriShape.
/// Inherits NiGeometryData → NiTriBasedGeomData → NiTriShapeData.
/// Field layout for v3.1.
struct NiTriShapeData {
    // NiGeometryData (v3.1 filtered):
    std::uint16_t num_vertices = 0;
    bool has_vertices = false;
    std::vector<Vec3> vertices;
    bool has_normals = false;
    std::vector<Vec3> normals;
    Vec3 bound_center{};
    float bound_radius = 0.0f;
    bool has_vertex_colors = false;
    std::vector<Color4> vertex_colors;
    std::uint16_t data_flags = 0;        // lower 6 bits = number of UV sets
    bool has_uv = false;
    /// uv_sets[set_index][vertex_index]
    std::vector<std::vector<TexCoord>> uv_sets;
    // NiTriBasedGeomData:
    std::uint16_t num_triangles = 0;
    // NiTriShapeData:
    std::uint32_t num_triangle_points = 0;
    /// Each triangle is three uint16 vertex indices.
    std::vector<std::array<std::uint16_t, 3>> triangles;
    std::uint16_t num_match_groups = 0;
    /// Each match group is a list of vertex indices that share a position.
    std::vector<std::vector<std::uint16_t>> match_groups;
    /// Set by apply_mesh_fix only; the NIF parser and writers ignore it.
    std::optional<AuthoredEdges> authored_edges;
};

/// Z-buffer test/write property. v3.1 has only NiObjectNET base + flags.
struct NiZBufferProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
};

/// Vertex-color application mode. v3.1 has flags + vertex_mode + lighting_mode.
struct NiVertexColorProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    std::uint32_t vertex_mode = 0;
    std::uint32_t lighting_mode = 0;
};

/// Alpha-blend / alpha-test property. v3.1 has flags + threshold.
struct NiAlphaProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    std::uint8_t threshold = 0;
};

/// Texture-stage configuration (legacy pre-10.1 property).
/// v3.1: flags(uint16) + ps2_l(int16) + ps2_k(int16).
struct NiTextureModeProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    std::int16_t ps2_l = 0;
    std::int16_t ps2_k = -75;
};

/// Image data block (legacy pre-10.1). Either references an external file
/// path or a NiRawImageData block via image_data_link.
struct NiImage {
    std::uint8_t use_external = 0;       // 0 = embedded, !=0 = external file
    std::string file_name;                // populated when use_external != 0
    std::uint32_t image_data_link = 0;    // populated when use_external == 0
    std::uint32_t unknown_int = 7;
    float unknown_float = 128.5f;         // since 3.1
};

/// Single-texture property. v3.1: flags + image link.
struct NiTextureProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    std::uint32_t image_link = 0;
};

/// Per-stage entry inside a legacy NiMultiTextureProperty body.
/// Field set per niflib's NiMultiTextureProperty::Read for v3.1.
struct MultiTextureElement {
    bool has_image = false;
    std::uint32_t image_link = 0;
    std::uint32_t clamp_mode = 0;
    std::uint32_t filter_mode = 0;
    std::uint32_t uv_set = 0;
    std::int16_t  ps2_l = 0;
    std::int16_t  ps2_k = -75;
    std::uint16_t unknown_short3 = 0;
};

/// Legacy v3.x multi-texture property. Body is a custom 5-element list
/// of MultiTextureElement entries.
struct NiMultiTextureProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    std::uint32_t unknown_int = 0;
    std::array<MultiTextureElement, 5> elements;
};

/// Per-vertex bone weight in legacy v3.x skin data.
struct OldSkinWeight {
    float weight = 0.0f;
    std::uint16_t vertex_index = 0;
    Vec3 unknown_vector{};
};

/// Legacy v3.x skinning controller. Per-bone vertex influence lists.
/// (NiTimeController fields + numBones + per-bone vertex counts and links
/// + per-(bone,vertex) weight data.)
struct NiTriShapeSkinController {
    // NiTimeController:
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    // body:
    std::uint32_t num_bones = 0;
    std::vector<std::uint32_t> vertex_counts_per_bone;
    std::vector<std::uint32_t> bone_links;
    /// bone_weights[bone_index][vertex_within_bone] -> OldSkinWeight
    std::vector<std::vector<OldSkinWeight>> bone_weights;
};

/// Keyframe animation data block. Holds rotation, translation, scale
/// keyframe arrays referenced by NiKeyframeController.
struct NiKeyframeData {
    std::uint32_t num_rotation_keys = 0;
    std::uint32_t rotation_type = 0;     // 1=linear, 2=quadratic, 3=TBC, 4=XYZ
    /// Per-rotation keyframe; raw fields preserved for fidelity. Layout
    /// per niflib's Key<Quaternion> NifStream spec.
    struct QuatKey {
        float time = 0.0f;
        Quat value{};
        float tension = 0.0f, bias = 0.0f, continuity = 0.0f;  // only for rotation_type == TBC
    };
    std::vector<QuatKey> quaternion_keys;
    /// Used only when rotation_type == 4 and version <= 10.1.0.0.
    float unknown_float = 0.0f;
    struct FloatKeyArray {
        std::uint32_t num_keys = 0;
        std::uint32_t interpolation = 0;
        struct K {
            float time = 0.0f, value = 0.0f;
            float fwd_tan = 0.0f, bwd_tan = 0.0f;       // QUADRATIC
            float tension = 0.0f, bias = 0.0f, continuity = 0.0f;  // TBC
        };
        std::vector<K> keys;
    };
    /// xyz_rotations[0..2] only populated when rotation_type == 4.
    std::array<FloatKeyArray, 3> xyz_rotations;
    struct Vec3KeyArray {
        std::uint32_t num_keys = 0;
        std::uint32_t interpolation = 0;
        struct K {
            float time = 0.0f;
            Vec3 value{};
            Vec3 fwd_tan{}, bwd_tan{};                  // QUADRATIC
            float tension = 0.0f, bias = 0.0f, continuity = 0.0f;
        };
        std::vector<K> keys;
    };
    Vec3KeyArray translations;
    FloatKeyArray scales;
};

/// Visibility-animation controller. v3.x body: NiTimeController fields +
/// data_link (ref to NiVisData).
struct NiVisController {
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    std::uint32_t data_link = 0;
};

/// Look-at constraint. v3.x body: NiTimeController fields + look_at_node_link.
struct NiLookAtController {
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    std::uint32_t look_at_node_link = 0;
};

/// Texture-flip controller — cycles through a list of NiImage links over time.
struct NiFlipController {
    // NiTimeController:
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    // body:
    std::uint32_t texture_slot = 0;
    float delta = 0.0f;
    std::uint32_t num_sources = 0;
    std::vector<std::uint32_t> image_links;
};

/// Keyframe animation controller (NiTimeController + data ref).
/// v3.1 body: next_controller_link, flags, frequency, phase, start_time,
/// stop_time, unknown_integer (only since v3.1 and earlier), data_link.
struct NiKeyframeController {
    std::uint32_t next_controller_link = 0;
    std::uint16_t flags = 0;
    float frequency = 1.0f;
    float phase = 0.0f;
    float start_time = 0.0f;
    float stop_time = 0.0f;
    std::uint32_t unknown_integer = 0;
    std::uint32_t data_link = 0;
};

/// String-typed extra data attached to a node (legacy pre-v10).
struct NiStringExtraData {
    std::uint32_t next_extra_data_link = 0;
    std::uint32_t bytes_remaining = 0;
    std::string string_data;
};

/// Voxel-collision extra data. References a NiBinaryVoxelData block.
struct NiBinaryVoxelExtraData {
    std::uint32_t next_extra_data_link = 0;
    std::uint32_t unknown_int = 0;
    std::uint32_t data_link = 0;
};

/// Raw voxel-collision data block. Header layout confirmed via cleanroom
/// analysis of all 84 *_vox.nif files in the BC asset corpus (34 bytes):
///   3 × uint16  grid dimensions (dim_x, dim_y, dim_z)
///   1 × float   cubic cell edge length (cell_size)
///   3 × float   AABB minimum corner (aabb_min)
///   3 × float   AABB maximum corner (aabb_max)
/// Followed by a variable-length payload up to the EOF sentinel. Container
/// layout: fillField[L] | numVectors | planes | numBytes2 | bytes2 | trailer[5].
/// The leading fillField bytes are the 7-bit per-node fill values (0–127) over
/// the (dim_x-1)×(dim_y-1)×(dim_z-1) interior-node lattice; decoded by
/// voxel::from_nif_voxel_data(). raw_voxel_payload retains the full payload
/// (fillField + planes + bytes2 + trailer) for consumers that need the
/// unparsed sub-structures. planes and bytes2 are not sub-parsed here.
/// See docs/reference/engine/nif-voxel-format.md (FULLY SOLVED).
struct NiBinaryVoxelData {
    std::uint16_t dim_x = 0;               // grid resolution, X (was unknown_short1)
    std::uint16_t dim_y = 0;               // grid resolution, Y (was unknown_short2)
    std::uint16_t dim_z = 0;               // grid resolution, Z (was unknown_short3)
    float cell_size = 0.f;                 // cubic cell edge, world units (was unknown_7_floats[0])
    std::array<float, 3> aabb_min{};       // grid AABB min corner (was unknown_7_floats[1..3])
    std::array<float, 3> aabb_max{};       // grid AABB max corner (was unknown_7_floats[4..6])
    /// Full payload after the 34-byte header, up to the EOF sentinel.
    /// Layout: fillField[L] | numVectors | planes | numBytes2 | bytes2 | trailer[5].
    /// The fillField (leading L bytes) holds the 7-bit per-node fill values for
    /// the interior-node lattice; use voxel::from_nif_voxel_data() to decode.
    /// planes and bytes2 are retained here but not sub-parsed.
    std::vector<std::uint8_t> raw_voxel_payload;
};

/// Surface material property. v3.1: flags + 4 colors + glossiness + alpha.
struct NiMaterialProperty {
    ObjectNetBase obj;
    std::uint16_t flags = 0;
    Color3 ambient{ 1.0f, 1.0f, 1.0f };
    Color3 diffuse{ 1.0f, 1.0f, 1.0f };
    Color3 specular{ 1.0f, 1.0f, 1.0f };
    Color3 emissive{ 0.0f, 0.0f, 0.0f };
    float glossiness = 10.0f;
    float alpha = 1.0f;
};

using Block = std::variant<
    std::monostate,
    NiNode,
    NiTriShape,
    NiTriShapeData,
    NiZBufferProperty,
    NiVertexColorProperty,
    NiAlphaProperty,
    NiTextureModeProperty,
    NiImage,
    NiTextureProperty,
    NiMaterialProperty,
    NiKeyframeController,
    NiTriShapeSkinController,
    NiMultiTextureProperty,
    NiKeyframeData,
    NiStringExtraData,
    NiFlipController,
    NiBinaryVoxelExtraData,
    NiBinaryVoxelData,
    NiCamera,
    NiPointLight,
    NiSpotLight,
    NiAmbientLight,
    NiDirectionalLight,
    NiRawImageData,
    NiVisController,
    NiVisData,
    NiLookAtController,
    NiRollController,
    NiFloatData,
    NiTextureEffect
>;

struct BlockHandle {
    const Block* ptr = nullptr;
    explicit operator bool() const { return ptr != nullptr; }
    const Block& operator*() const { return *ptr; }
    const Block* operator->() const { return ptr; }
};

}  // namespace nif
