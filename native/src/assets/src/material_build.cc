#include "material_build.h"

#include <cctype>
#include <string>
#include <string_view>

namespace assets::detail {

namespace {

/// True when `fname`'s basename (case-insensitive) ends in either
/// " lm.tga" (space-separated, as in stock BC content like
/// "door 04a lm.tga") or "_lm.tga" (underscore-separated, as a future
/// authoring-tool convention). Matches BC's baked-lightmap filename
/// rule for bridge geometry.
bool filename_is_lightmap(std::string_view fname) {
    auto lower_ends_with = [](std::string_view s, std::string_view suffix) {
        if (s.size() < suffix.size()) return false;
        for (std::size_t i = 0; i < suffix.size(); ++i) {
            char c = s[s.size() - suffix.size() + i];
            c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            if (c != suffix[i]) return false;
        }
        return true;
    };
    return lower_ends_with(fname, " lm.tga") ||
           lower_ends_with(fname, "_lm.tga");
}

/// Basename (after the last '/' or '\\') of the source file of NiImage link
/// `image_link`, "" for an embedded or unknown image.
std::string image_basename(
    std::uint32_t image_link,
    const std::unordered_map<std::uint32_t, std::string>* image_filename_for_link)
{
    if (!image_filename_for_link) return {};
    auto it = image_filename_for_link->find(image_link);
    if (it == image_filename_for_link->end()) return {};
    const std::string& fn = it->second;
    const auto cut = fn.find_last_of("/\\");
    return cut == std::string::npos ? fn : fn.substr(cut + 1);
}

void apply_material_property(Material& m, const nif::NiMaterialProperty& src) {
    m.ambient    = {src.ambient.r, src.ambient.g, src.ambient.b};
    m.diffuse    = {src.diffuse.r, src.diffuse.g, src.diffuse.b};
    m.specular   = {src.specular.r, src.specular.g, src.specular.b};
    m.emissive   = {src.emissive.r, src.emissive.g, src.emissive.b};
    m.glossiness = src.glossiness;
    m.alpha      = src.alpha;
}

void apply_alpha_property(Material& m, const nif::NiAlphaProperty& src) {
    // Decode the NiAlphaProperty bitfield (NetImmerse names):
    //   bit 0     : alpha-blend enable
    //   bits 1-4  : src blend factor (NetImmerse blend factor table)
    //   bits 5-8  : dst blend factor (NetImmerse blend factor table)
    //   bit 9     : alpha-test enable
    //   bits 10-12: alpha-test func (NetImmerse test function)
    //   bit 13    : no sorter (shape is not depth-sorted)
    auto f = src.flags;
    m.blend_enabled        = (f & 0x0001) != 0;
    m.blend_src_factor     = (f >> 1) & 0x0F;
    m.blend_dst_factor     = (f >> 5) & 0x0F;
    m.alpha_test_enabled   = (f & 0x0200) != 0;
    m.alpha_test_func      = (f >> 10) & 0x07;
    m.no_sorter            = (f & 0x2000) != 0;
    m.alpha_test_threshold = src.threshold;
}

void apply_zbuffer_property(Material& m, const nif::NiZBufferProperty& src) {
    auto f = src.flags;
    m.depth_test_enabled  = (f & 0x01) != 0;
    m.depth_write_enabled = (f & 0x02) != 0;
    m.depth_func          = (f >> 2) & 0x07;
}

void apply_vertex_color_property(Material& m, const nif::NiVertexColorProperty& src) {
    m.vc_source        = src.vertex_mode;
    m.vc_lighting_mode = src.lighting_mode;
}

void apply_texture_property(
    Material& m,
    const nif::NiTextureProperty& src,
    std::uint32_t texture_link_id,
    const std::unordered_map<std::uint32_t, std::uint32_t>* flip_image_override_for_prop,
    const std::unordered_map<std::uint32_t, int>* image_to_texture,
    const std::unordered_set<std::uint32_t>* glow_image_links,
    const std::unordered_set<std::uint32_t>* glow_alpha_image_links,
    const std::unordered_set<std::uint32_t>* specular_image_links,
    const std::unordered_map<std::uint32_t, int>* sibling_specular_for_image,
    const std::unordered_set<std::uint32_t>* normal_image_links,
    const std::unordered_map<std::uint32_t, int>* sibling_normal_for_image,
    const std::unordered_map<std::uint32_t, int>* sibling_rough_for_image,
    const std::unordered_map<std::uint32_t, int>* sibling_metal_for_image,
    const std::unordered_map<std::uint32_t, int>* const (&sibling_emissive_for_image)[4],
    const std::unordered_map<std::uint32_t, std::string>* image_filename_for_link)
{
    // Single-texture v3.x property — usually populates the Base stage.
    //
    // BC's AddLOD suffix conventions reinterpret this binding at runtime:
    //
    //   "_glow"     — image is the hull's diffuse (RGB) AND its self-
    //                 illumination mask (alpha). Bind to BOTH Base and
    //                 Glow so the lit term uses hull color and the glow
    //                 term adds emissive contribution.
    //
    //   "_specular" / "_spec" — image is a standalone per-texel specular
    //                 mask. Bind ONLY to Gloss. Do NOT dual-bind to Base
    //                 (that would replace the hull texture with the mask).
    //
    // NiFlipController override: when src.image_link is 0, the property's
    // texture is supplied by a NiFlipController hung off its
    // controller_link. flip_image_override_for_prop maps this property's
    // link_id to the controller's source-0 NiImage link — the static Base
    // a pass draws when it does not substitute frames (the opaque, cloak
    // and bridge passes all do, via Material::animation_index).
    std::uint32_t effective_image_link = src.image_link;
    if (effective_image_link == 0 && flip_image_override_for_prop) {
        auto it = flip_image_override_for_prop->find(texture_link_id);
        if (it != flip_image_override_for_prop->end()) {
            effective_image_link = it->second;
        }
    }
    int tex_idx = -1;
    if (image_to_texture) {
        if (auto it = image_to_texture->find(effective_image_link);
            it != image_to_texture->end()) {
            tex_idx = it->second;
        }
    }
    const bool is_specular = specular_image_links &&
        specular_image_links->find(effective_image_link) != specular_image_links->end();
    if (is_specular) {
        auto& gloss = m.stages[static_cast<std::size_t>(Material::StageSlot::Gloss)];
        gloss.texture_index = tex_idx;
        gloss.apply_mode    = 2;  // APPLY_MODULATE
        return;
    }
    const bool is_normal = normal_image_links &&
        normal_image_links->find(effective_image_link) != normal_image_links->end();
    if (is_normal) {
        auto& bump = m.stages[static_cast<std::size_t>(Material::StageSlot::Bump)];
        bump.texture_index = tex_idx;
        bump.apply_mode    = 2;  // APPLY_MODULATE
        return;
    }
    auto& base = m.stages[static_cast<std::size_t>(Material::StageSlot::Base)];
    base.texture_index = tex_idx;
    base.apply_mode    = 2;
    m.base_texture_name = image_basename(effective_image_link, image_filename_for_link);
    const bool is_glow = glow_image_links &&
        glow_image_links->find(effective_image_link) != glow_image_links->end();
    if (is_glow) {
        auto& glow = m.stages[static_cast<std::size_t>(Material::StageSlot::Glow)];
        glow.texture_index = tex_idx;
        glow.apply_mode    = 2;
        // A `_glow` map WITH an alpha channel is the surface's whole
        // self-illumination: the alpha says exactly where it glows. The
        // NiMaterialProperty emissive is then ignored, because the shader adds
        // it uniformly (emissive x base) over the entire surface. Community
        // ship mods carry a hull-wide material emissive (the USS Valhalla's
        // only material is 0.346 grey) that otherwise lights the whole hull,
        // shadow side included. Only a glow map without alpha, or a non-glow
        // image, keeps the material value. apply_material_property has already
        // run, so this overrides it.
        if (glow_alpha_image_links &&
            glow_alpha_image_links->count(effective_image_link) != 0) {
            m.emissive = {0.0f, 0.0f, 0.0f};
        }
    }
    // Phase 1 AddLOD shim: if the asset loader probed for a sibling
    // `_specular` texture next to this image and found one, bind it to
    // the Gloss slot. The hull texture stays in Base / Glow as above;
    // only the spec mask comes from the sibling lookup.
    if (sibling_specular_for_image) {
        auto it = sibling_specular_for_image->find(effective_image_link);
        if (it != sibling_specular_for_image->end()) {
            auto& gloss = m.stages[static_cast<std::size_t>(Material::StageSlot::Gloss)];
            gloss.texture_index = it->second;
            gloss.apply_mode    = 2;
        }
    }
    // Sibling shim, mirroring the _specular block above: if the asset loader
    // probed for a `_normal` texture next to this image and found one, bind it
    // to the Bump slot. The hull texture stays in Base / Glow.
    if (sibling_normal_for_image) {
        auto it = sibling_normal_for_image->find(effective_image_link);
        if (it != sibling_normal_for_image->end()) {
            auto& bump = m.stages[static_cast<std::size_t>(Material::StageSlot::Bump)];
            bump.texture_index = it->second;
            bump.apply_mode    = 2;
        }
    }
    // Bridge PBR sibling shims, mirroring the _normal block above: a probed
    // `_rough` / `_metal` sibling binds to Roughness / Metalness. The hull
    // texture stays in Base / Glow.
    if (sibling_rough_for_image) {
        auto it = sibling_rough_for_image->find(effective_image_link);
        if (it != sibling_rough_for_image->end()) {
            auto& rough = m.stages[static_cast<std::size_t>(Material::StageSlot::Roughness)];
            rough.texture_index = it->second;
            rough.apply_mode    = 2;
        }
    }
    if (sibling_metal_for_image) {
        auto it = sibling_metal_for_image->find(effective_image_link);
        if (it != sibling_metal_for_image->end()) {
            auto& metal = m.stages[static_cast<std::size_t>(Material::StageSlot::Metalness)];
            metal.texture_index = it->second;
            metal.apply_mode    = 2;
        }
    }
    // Emissive siblings (task 17): default, yellow-alert, red-alert. Same
    // shape as the blocks above; the base image's FRAME 0 for a flipbook
    // (effective_image_link), so a flipbook's emissive is static.
    constexpr Material::StageSlot kEmissiveSlots[4] = {
        Material::StageSlot::Emissive, Material::StageSlot::EmissiveYellow,
        Material::StageSlot::EmissiveRed, Material::StageSlot::EmissiveSpecial};
    for (int k = 0; k < 4; ++k) {
        const auto* sink = sibling_emissive_for_image[k];
        if (!sink) continue;
        auto it = sink->find(effective_image_link);
        if (it == sink->end()) continue;
        auto& stage = m.stages[static_cast<std::size_t>(kEmissiveSlots[k])];
        stage.texture_index = it->second;
        stage.apply_mode    = 2;
    }
}

void apply_multi_texture_property(
    Material& m,
    const nif::NiMultiTextureProperty& src,
    const std::unordered_map<std::uint32_t, int>* image_to_texture,
    const std::unordered_map<std::uint32_t, std::string>* image_filename_for_link)
{
    // Stage→slot mapping per material_translation.md, with a lightmap
    // override. BC's bridge authoring bakes per-surface lighting into a
    // "* lm.tga" texture sampled on a secondary UV set, but the stage it
    // lives in is NOT consistent across bridges:
    //
    //   - DBridge floors / EBridge floors, doors, walls, screens put the
    //     lightmap in stage 0 (uv_set=1).
    //   - EBridge ceiling / roof shapes put the lightmap in stage 3
    //     (uv_set=2) — positionally the "Glow" slot.
    //
    // The bridge fragment shader only multiplies in the StageSlot::Dark
    // texture, so any lightmap that lands anywhere else (e.g. Glow)
    // renders the surface flat — losing the baked shading. Route a
    // lightmap (recognised by its "* lm.tga" / "*_lm.tga" filename) to
    // StageSlot::Dark regardless of which multitexture stage authored it,
    // preserving its uv_set. The diffuse stays in Base (written first by
    // apply_texture_property).
    //
    // Fallback for unnamed cases: when a stage 0 entry has uv_set != 0 AND
    // Base is already populated, treat it as a lightmap too (the original
    // positional heuristic, kept for content that doesn't follow the
    // filename convention).
    using S = Material::StageSlot;
    static constexpr S slot_map[5] = {S::Base, S::Dark, S::Detail, S::Glow, S::Gloss};
    for (std::size_t i = 0; i < 5; ++i) {
        const auto& el = src.elements[i];
        if (!el.has_image) continue;

        bool is_lightmap = false;
        if (image_filename_for_link) {
            auto fn_it = image_filename_for_link->find(el.image_link);
            if (fn_it != image_filename_for_link->end()) {
                is_lightmap = filename_is_lightmap(fn_it->second);
            }
        }

        S target = slot_map[i];
        if (is_lightmap) {
            target = S::Dark;
        } else if (i == 0 && el.uv_set != 0) {
            auto& base = m.stages[static_cast<std::size_t>(S::Base)];
            if (base.texture_index >= 0) {
                target = S::Dark;
            }
        }

        int tex_idx = -1;
        if (image_to_texture) {
            if (auto it = image_to_texture->find(el.image_link); it != image_to_texture->end()) {
                tex_idx = it->second;
            }
        }
        // A stage that claims an image but whose link resolves to nothing
        // must not be written through. build_material runs this pass AFTER
        // apply_texture_property, so an unconditional assignment here lets an
        // unresolvable stage overwrite a Base texture the NiTextureProperty
        // already resolved -- and a shape can carry both properties. Stock BC
        // ships never do (they have a bare NiTextureProperty), but a Gamebryo
        // multi-material export does, which is how community ship mods reach
        // this path. The symptom was a hull rendering white with only its glow
        // map visible, because Base had been reset to -1.
        if (tex_idx < 0) continue;

        auto& stage = m.stages[static_cast<std::size_t>(target)];
        stage.texture_index = tex_idx;
        stage.clamp_mode    = el.clamp_mode;
        stage.filter_mode   = el.filter_mode;
        stage.uv_set        = el.uv_set;
        stage.apply_mode    = 2;  // APPLY_MODULATE — niflib default
        if (target == S::Base)
            m.base_texture_name = image_basename(el.image_link, image_filename_for_link);
    }
}

}  // namespace

Material build_material(const MaterialInputs& in) {
    Material m;
    if (in.material)      apply_material_property(m, *in.material);
    if (in.alpha)         apply_alpha_property(m, *in.alpha);
    if (in.zbuffer)       apply_zbuffer_property(m, *in.zbuffer);
    if (in.vertex_color)  apply_vertex_color_property(m, *in.vertex_color);
    const std::unordered_map<std::uint32_t, int>* const emissive_sinks[4] = {
        in.sibling_emissive_for_image, in.sibling_emissive_y_for_image,
        in.sibling_emissive_r_for_image, in.sibling_emissive_s_for_image};
    if (in.texture) apply_texture_property(m, *in.texture,
        in.texture_link_id, in.flip_image_override_for_prop,
        in.image_to_texture, in.glow_image_links, in.glow_alpha_image_links,
        in.specular_image_links,
        in.sibling_specular_for_image,
        in.normal_image_links,
        in.sibling_normal_for_image,
        in.sibling_rough_for_image,
        in.sibling_metal_for_image,
        emissive_sinks,
        in.image_filename_for_link);
    if (in.multi_texture) apply_multi_texture_property(m, *in.multi_texture,
        in.image_to_texture, in.image_filename_for_link);

    // Clamp any stage that references a UV set the geometry doesn't carry
    // to the highest available set. BC's EBridge ceiling/roof lightmaps
    // are authored on uv_set=2 but their meshes only have 2 UV sets
    // (indices 0,1); the original fixed-function multitexture engine
    // clamps such an out-of-range coordinate set rather than reading past
    // the vertex data. Without this the renderer would sample the
    // lightmap's (0,0) texel everywhere — black on the ceiling lightmap.
    if (in.geometry_uv_set_count > 0) {
        const std::uint32_t max_set =
            static_cast<std::uint32_t>(in.geometry_uv_set_count - 1);
        for (auto& stage : m.stages) {
            if (stage.texture_index >= 0 && stage.uv_set > max_set) {
                stage.uv_set = max_set;
            }
        }
    }

    return m;
}

}  // namespace assets::detail
