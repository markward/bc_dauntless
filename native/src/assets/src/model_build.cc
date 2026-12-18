#include "model_build.h"

#include "animation_build.h"
#include "link_resolver.h"
#include "material_build.h"
#include "mesh_build.h"
#include "mesh_upload.h"
#include "normal_gen.h"
#include "skeleton_build.h"
#include "skin_offsets.h"
#include "skin_weights.h"

#include <assets/panel_files.h>
#include <assets/texture.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iterator>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>

namespace fs = std::filesystem;

namespace assets::detail {

namespace {

// Spec 2026-10-27-bridge-authored-smoothing-design.md §3.4: true makes every
// edge between a recorded shape and another shape hard (set beside
// kSetNormalCreaseDeg's use below). Off: cross-shape edges follow the crease.
constexpr bool kAuthoredShapeJoinsHard = false;

std::vector<std::uint8_t> read_file(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) {
        throw ModelBuildError(
            "could not open texture file: " + p.string());
    }
    in.seekg(0, std::ios::end);
    const auto size = static_cast<std::size_t>(in.tellg());
    in.seekg(0, std::ios::beg);
    std::vector<std::uint8_t> bytes(size);
    in.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(size));
    return bytes;
}

/// A 64x64 magenta/black checkerboard — the universal "missing texture"
/// marker. Substituted for any NiImage that can't be resolved or decoded so a
/// single bad texture never aborts the whole model build (which would skip the
/// ship entirely: invisible hull, GetRadius()==0, targeting reticle collapsed
/// to a point).
Image make_checkerboard() {
    constexpr std::uint32_t kDim = 64;
    constexpr std::uint32_t kCell = 8;
    Image img;
    img.width = kDim;
    img.height = kDim;
    img.format = Image::Format::RGBA8;
    img.pixels.resize(static_cast<std::size_t>(kDim) * kDim * 4);
    for (std::uint32_t y = 0; y < kDim; ++y) {
        for (std::uint32_t x = 0; x < kDim; ++x) {
            const bool on = (((x / kCell) + (y / kCell)) & 1u) != 0;
            const std::size_t i =
                (static_cast<std::size_t>(y) * kDim + x) * 4;
            img.pixels[i + 0] = on ? 255 : 0;   // R
            img.pixels[i + 1] = 0;               // G
            img.pixels[i + 2] = on ? 255 : 0;    // B (magenta when on)
            img.pixels[i + 3] = 255;             // A
        }
    }
    return img;
}

/// True if `fname`'s extension-less basename ends in "_glow"
/// (case-insensitive). Matches BC's AddLOD suffix convention.
bool filename_is_glow(std::string_view fname) {
    auto dot = fname.find_last_of('.');
    auto stem = (dot == std::string_view::npos) ? fname : fname.substr(0, dot);
    if (stem.size() < 5) return false;
    std::string tail(stem.substr(stem.size() - 5));
    std::transform(tail.begin(), tail.end(), tail.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return tail == "_glow";
}

/// True if `fname`'s extension-less basename ends in "_specular" or
/// "_spec" (case-insensitive). Matches BC's AddLOD suffix convention
/// for the 9th positional arg. Stock BC ships only ever use the long
/// form; "_spec" support exists for mod packs.
bool filename_is_specular(std::string_view fname) {
    auto dot = fname.find_last_of('.');
    auto stem = (dot == std::string_view::npos) ? fname : fname.substr(0, dot);
    auto lower_ends_with = [](std::string_view s, std::string_view suffix) {
        if (s.size() < suffix.size()) return false;
        for (std::size_t i = 0; i < suffix.size(); ++i) {
            char c = s[s.size() - suffix.size() + i];
            c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            if (c != suffix[i]) return false;
        }
        return true;
    };
    return lower_ends_with(stem, "_specular") || lower_ends_with(stem, "_spec");
}

/// Given a texture filename like "CardGalor01_glow.tga" or "Hull.tga",
/// produce the AddLOD-style sibling spec filename ("CardGalor01_specular.tga"
/// or "Hull_specular.tga"). Strips a trailing `_glow` (case-insensitive)
/// from the stem before appending `_specular`, so a _glow texture and
/// its hull-diffuse sibling resolve to the same spec map.
std::string sibling_specular_filename(std::string_view fname) {
    auto dot = fname.find_last_of('.');
    std::string stem(dot == std::string_view::npos ? fname : fname.substr(0, dot));
    std::string ext (dot == std::string_view::npos ? std::string{} : std::string(fname.substr(dot)));
    // Strip trailing "_glow" (case-insensitive, length 5).
    if (stem.size() >= 5) {
        std::string tail = stem.substr(stem.size() - 5);
        std::transform(tail.begin(), tail.end(), tail.begin(),
            [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (tail == "_glow") stem.resize(stem.size() - 5);
    }
    return stem + "_specular" + ext;
}

/// Interior sibling policy (spec 2026-10-08-bridge-emitters §9.2/§9.3): the
/// directories probed for a `_orm`/`_normal` sibling of
/// `resolved_albedo`. Policy OFF (every ship load) keeps today's behaviour:
/// probe every entry of ctx.texture_search_paths. Policy ON: a STOCK albedo
/// (its directory IS the last entry of texture_search_paths -- game_asset_dirs
/// always ends with it) is probed ONLY in ctx.sibling_overlay_dirs; any other
/// albedo (a mod / replacements override) is probed ONLY beside itself. An
/// empty resulting list means no sibling probe at all.
/// std::filesystem::equivalent() throws when a path doesn't exist, so this
/// uses the std::error_code overload -- a nonexistent search-path entry
/// (test fixtures routinely pass one) simply isn't treated as "stock".
std::vector<std::filesystem::path> sibling_dirs_for(
    const ModelBuildContext& ctx, const std::filesystem::path& resolved_albedo) {
    if (!ctx.interior_sibling_policy) return ctx.texture_search_paths;
    const auto parent = resolved_albedo.parent_path();
    std::error_code ec;
    const bool stock = !ctx.texture_search_paths.empty() &&
        std::filesystem::equivalent(parent, ctx.texture_search_paths.back(), ec) &&
        !ec;
    if (stock) return ctx.sibling_overlay_dirs;
    return {parent};
}

struct TextureLoadResult {
    std::unordered_map<std::uint32_t, int> image_to_texture;
    std::unordered_set<std::uint32_t>      glow_image_links;
    /// glow_image_links entries whose file really decoded as RGBA (never
    /// the checkerboard stand-in): see MaterialInputs::glow_alpha_image_links.
    std::unordered_set<std::uint32_t>      glow_alpha_image_links;
    std::unordered_set<std::uint32_t>      specular_image_links;
    /// NIF link_id of a non-_specular NiImage -> Model::textures index
    /// of a sibling "<basename>_specular.tga" file discovered on disk
    /// next to the loaded image. Phase 1 stand-in for BC's AddLOD
    /// runtime injection of a `_specular` suffix: the actual NIFs
    /// reference only the diffuse/glow image, but BC's engine pairs
    /// each one with a sibling spec map at load time. We replicate that
    /// here so the spec pass has something to bind on stock assets.
    std::unordered_map<std::uint32_t, int> sibling_specular_for_image;
    /// Link IDs of external NiImages whose filename is itself a `_normal` /
    /// `_norm` map.
    std::unordered_set<std::uint32_t>      normal_image_links;
    /// NIF link_id of a non-derived NiImage -> Model::textures index of a
    /// sibling "<basename>_normal.tga" found on disk beside it.
    std::unordered_map<std::uint32_t, int> sibling_normal_for_image;
    /// NIF link_id of a non-derived NiImage -> Model::textures index of a
    /// sibling "<basename>_orm.tga" found on disk beside it (bridge PBR
    /// map: R occlusion, G roughness, B metalness; spec
    /// 2026-10-08-bridge-emitters §9.2).
    std::unordered_map<std::uint32_t, int> sibling_orm_for_image;
    /// Same for the emissive siblings "<basename>_emissive.tga" (default /
    /// green), "_emissive_y" (yellow alert), "_emissive_r" (red alert).
    /// Probed on INTERIOR loads only (ctx.interior_sibling_policy).
    std::unordered_map<std::uint32_t, int> sibling_emissive_for_image;
    std::unordered_map<std::uint32_t, int> sibling_emissive_y_for_image;
    std::unordered_map<std::uint32_t, int> sibling_emissive_r_for_image;
    /// "_emissive_s": the special-alert state (spec 2026-10-08-bridge-emitters §13.1).
    std::unordered_map<std::uint32_t, int> sibling_emissive_s_for_image;
    /// NIF link ID -> source filename (NiImage::file_name) for external
    /// images. Used by material_build's lightmap-pass predicate.
    std::unordered_map<std::uint32_t, std::string> image_filename_for_link;
    /// NIF link_id of an interior external albedo -> index into
    /// Model::panel_sources (Bridge Lottie panels, spec 2026-10-28 §4).
    std::unordered_map<std::uint32_t, int> panel_for_image;
    /// Model::textures index of each such albedo -> its panel. Several images
    /// naming one file (a mesh fix's per-shape albedo op) share ONE panel, so
    /// a material matches through this map, not PanelSource::base_texture_index.
    std::unordered_map<int, int> panel_for_texture;
    /// Link IDs of those albedos that have a `<stem>.json` beside them: their
    /// static emissive maps and flipbook are set aside.
    std::unordered_set<std::uint32_t>      lottie_at_load;
    /// One line per such image: the `<stem>.json` it answers to (for messages).
    std::unordered_map<std::uint32_t, fs::path> lottie_json_for_link;
};

/// The previous model's texture for `key` (ModelBuildContext::previous), or
/// nullptr: no previous model, or it never decoded that file.
const Model::TextureFile* previous_texture_file(const ModelBuildContext& ctx,
                                                const std::string& key) {
    if (ctx.previous == nullptr) return nullptr;
    const auto it = ctx.previous->texture_files.find(key);
    if (it == ctx.previous->texture_files.end()) return nullptr;
    if (it->second.index < 0 ||
        it->second.index >= static_cast<int>(ctx.previous->textures.size()))
        return nullptr;
    return &it->second;
}

void note_failed_file(const ModelBuildContext& ctx, const fs::path& file) {
    if (ctx.failed_files) ctx.failed_files->push_back(file.filename().string());
}

/// Walk all NiImage blocks; load + decode + upload referenced TGAs or NIF
/// image files (or embedded NiRawImageData). Returns: nif block index of NiImage -> Model::textures index.
TextureLoadResult load_all_textures(
    const nif::File& f,
    Model& model,
    const ModelBuildContext& ctx,
    const LinkResolver& resolver)
{
    TextureLoadResult out;
    auto upload = ctx.texture_uploader
        ? ctx.texture_uploader
        : TextureUploaderFn(&assets::upload_image);

    for (std::uint32_t i = 0; i < f.blocks.size(); ++i) {
        const auto* img = std::get_if<nif::NiImage>(&f.blocks[i]);
        if (!img) continue;
        Image decoded;
        // Valid only when img->use_external != 0 AND the resolve below
        // succeeded; empty otherwise (missing/unreadable albedo -- the
        // derived-map block below falls back to probing every
        // texture_search_paths entry rather than applying the interior
        // sibling policy to an unresolved path).
        fs::path resolved_albedo;
        bool albedo_decoded = false;  // real file decoded, not the checkerboard
        // A reload's found-but-undecodable albedo: the previous model's
        // texture for the same file, used in place of the checkerboard.
        const Model::TextureFile* kept_albedo = nullptr;
        if (ctx.skip_texture_decode) {
            decoded = make_checkerboard();
        } else try {
            if (img->use_external != 0) {
                resolved_albedo = ctx.resolver->resolve(img->file_name, ctx.texture_search_paths);
                auto bytes = read_file(resolved_albedo);
                // A NIF here is a texture saved as a NIF image file (see
                // is_nif_bytes), not a model.
                decoded = is_nif_bytes(bytes)
                    ? decode_nif_image_file(resolved_albedo)
                    : decode_tga(bytes);
                albedo_decoded = true;
            } else {
                auto raw_idx = resolver.resolve(img->image_data_link);
                const nif::NiRawImageData* raw = nullptr;
                if (raw_idx != LinkResolver::kInvalidIndex && raw_idx < f.blocks.size()) {
                    raw = std::get_if<nif::NiRawImageData>(&f.blocks[raw_idx]);
                }
                if (!raw) {
                    throw ModelBuildError(
                        "NiImage at block " + std::to_string(i) +
                        ": missing or unresolvable NiRawImageData link");
                }
                decoded = decode_raw_image(*raw);
            }
        } catch (const std::exception& e) {
            // A missing / unreadable / undecodable texture must not abort the
            // whole model — that skips the ship (invisible, zero radius).
            // Substitute a visible checkerboard and carry on so geometry always
            // renders and the offending texture is obvious both on-screen and
            // in the log.
            // Found but not decoded (a half-written export), as opposed to
            // missing: reported, and a reload keeps what the file last gave.
            if (!resolved_albedo.empty()) {
                note_failed_file(ctx, resolved_albedo);
                kept_albedo = previous_texture_file(
                    ctx, texture_file_key(resolved_albedo, false));
            }
            std::fprintf(stderr,
                "[model_build] NiImage block %u ('%s'): %s; %s\n",
                i,
                (img->use_external != 0 ? img->file_name.c_str() : "<embedded>"),
                e.what(),
                kept_albedo ? "keeping the previous texture"
                            : "substituting checkerboard");
            decoded = make_checkerboard();
        }
        const bool albedo_rgba = kept_albedo
            ? kept_albedo->rgba
            : (albedo_decoded && decoded.format == Image::Format::RGBA8);
        Texture tex = kept_albedo
            ? ctx.previous->textures[static_cast<std::size_t>(kept_albedo->index)].share()
            : upload(decoded, /*generate_mipmaps=*/true);
        // The kept texture IS the file's last good decode: from here on it
        // counts as decoded (panel sources, the glow-alpha rule).
        if (kept_albedo) albedo_decoded = true;
        if (ctx.interior_sibling_policy && albedo_decoded && !resolved_albedo.empty()) {
            model.texture_files.emplace(
                texture_file_key(resolved_albedo, false),
                Model::TextureFile{static_cast<int>(model.textures.size()), albedo_rgba});
        }
        // Key by the NIF block's *link ID* (the value other blocks store
        // in their cross-references), not the array index. BC NIFs use
        // arbitrary 8-digit link IDs that don't equal the block array
        // position. TexDesc::source_link is a link ID, so the lookup at
        // the consumer site (apply_stage in material_build.cc) needs the
        // same key. Synthetic test files with empty block_ids fall back to
        // identity, where link_id == block_index.
        const std::uint32_t link_id =
            (i < f.block_ids.size()) ? f.block_ids[i] : i;
        out.image_to_texture[link_id] = static_cast<int>(model.textures.size());
        if (img->use_external != 0) {
            out.image_filename_for_link[link_id] = img->file_name;
        }
        if (img->use_external != 0 && filename_is_glow(img->file_name)) {
            out.glow_image_links.insert(link_id);
            if (albedo_rgba) {
                out.glow_alpha_image_links.insert(link_id);
            }
        }
        if (img->use_external != 0 && filename_is_specular(img->file_name)) {
            out.specular_image_links.insert(link_id);
        }
        if (img->use_external != 0 && filename_is_normal(img->file_name)) {
            out.normal_image_links.insert(link_id);
        }
        model.textures.push_back(std::move(tex));

        // Phase 1 AddLOD-shim: BC's engine, given an AddLOD `_specular`
        // suffix arg, loads a sibling texture for each NiImage by
        // substituting `_specular` for the existing suffix (or appending
        // it). Our load path bypasses AddLOD entirely, so we replicate
        // the behavior here: for every external NiImage that isn't
        // itself a `_specular` file, probe the texture search path for
        // its sibling. Found ones are registered as additional textures
        // and matched back to the original image's link_id so
        // apply_texture_property can bind them to StageSlot::Gloss.
        // Derived maps never get siblings probed for them. Without the
        // filename_is_normal half, every _normal image would send the loader
        // hunting for "<name>_normal_specular.tga" on each load.
        const bool is_derived_map = filename_is_specular(img->file_name)
                                 || filename_is_normal(img->file_name)
                                 || filename_is_emissive(img->file_name);
        if (img->use_external != 0 && !is_derived_map) {
            const std::string sibling_name =
                sibling_specular_filename(img->file_name);
            try {
                auto sibling_path =
                    ctx.resolver->resolve(sibling_name, ctx.texture_search_paths);
                auto sibling_bytes = read_file(sibling_path);
                Image sibling_decoded = decode_tga(sibling_bytes);
                Texture sibling_tex = upload(sibling_decoded, true);
                const int sibling_idx =
                    static_cast<int>(model.textures.size());
                out.sibling_specular_for_image[link_id] = sibling_idx;
                model.textures.push_back(std::move(sibling_tex));
            } catch (const std::exception&) {
                // No sibling on disk — silently skip. Most ships don't
                // ship spec masks. The spec contribution then falls
                // through to black_fallback in the renderer.
            }

            // Sibling normal / ORM / emissive maps. Split resolve from
            // decode so a missing file (the common case) stays silent while
            // a corrupt one is reported. The probe directory set depends on
            // the interior sibling policy (sibling_dirs_for) --
            // ctx.texture_search_paths, byte-identical to today, when the
            // policy is off (every ship load); computed once per image
            // since every suffix shares the same albedo.
            struct SiblingMapProbe {
                const char*                              suffix;
                std::unordered_map<std::uint32_t, int>*  sink;
                bool                                      reconstruct_z;
            };
            // The emissive siblings (task 17) are interior-only: a ship load
            // probes only those before kFirstEmissiveProbe (normal, ORM).
            constexpr std::size_t kFirstEmissiveProbe = 2;
            const SiblingMapProbe all_probes[] = {
                {"_normal", &out.sibling_normal_for_image, /*reconstruct_z=*/true},
                {"_orm",    &out.sibling_orm_for_image,    false},
                {"_emissive",   &out.sibling_emissive_for_image,   false},
                {"_emissive_y", &out.sibling_emissive_y_for_image, false},
                {"_emissive_r", &out.sibling_emissive_r_for_image, false},
                {"_emissive_s", &out.sibling_emissive_s_for_image, false},
            };
            const std::size_t probe_count = ctx.interior_sibling_policy
                ? std::size(all_probes) : kFirstEmissiveProbe;
            const auto sibling_dirs = resolved_albedo.empty()
                ? ctx.texture_search_paths
                : sibling_dirs_for(ctx, resolved_albedo);
            // Bridge Lottie panels: record where this still lives, and when a
            // `<stem>.json` sits beside it the static emissive maps below only
            // resolve (never decode or bind): the animation replaces them.
            bool lottie = false;
            if (ctx.interior_sibling_policy && albedo_decoded &&
                !resolved_albedo.empty()) {
                int panel = -1;
                for (std::size_t pi = 0; pi < model.panel_sources.size(); ++pi)
                    if (model.panel_sources[pi].albedo == resolved_albedo)
                        panel = static_cast<int>(pi);
                if (panel < 0) {
                    panel = static_cast<int>(model.panel_sources.size());
                    model.panel_sources.push_back(PanelSource{
                        resolved_albedo, sibling_dirs,
                        out.image_to_texture[link_id]});
                }
                out.panel_for_image[link_id] = panel;
                out.panel_for_texture[out.image_to_texture[link_id]] = panel;
                const PanelFiles pf = find_panel_files(resolved_albedo, sibling_dirs);
                if (!pf.by_variant[kPanelDefault].empty()) {
                    lottie = true;
                    out.lottie_at_load.insert(link_id);
                    out.lottie_json_for_link[link_id] = pf.by_variant[kPanelDefault];
                }
            }
            std::string set_aside;
            for (std::size_t pi = 0; pi < probe_count; ++pi) {
                const auto& probe = all_probes[pi];
                const std::string map_name =
                    sibling_map_filename(img->file_name, probe.suffix);
                std::filesystem::path map_path;
                bool found = false;
                try {
                    map_path = ctx.resolver->resolve(map_name, sibling_dirs);
                    found = true;
                } catch (const std::exception&) {
                    // No sibling on disk. Most models have none.
                }
                if (!found) continue;
                if (lottie && pi >= kFirstEmissiveProbe) {
                    if (!set_aside.empty()) set_aside += ", ";
                    set_aside += map_path.filename().string();
                    continue;
                }
                const std::string map_key =
                    texture_file_key(map_path, probe.reconstruct_z);
                try {
                    auto map_bytes = read_file(map_path);
                    Image map_decoded = decode_tga(map_bytes);
                    if (probe.reconstruct_z) {
                        // Blue re-derived from red/green: see texture.h. Done
                        // BEFORE upload so the mip chain averages unit vectors.
                        reconstruct_normal_map_z(map_decoded);
                    }
                    Texture map_tex = upload(map_decoded, true);
                    const int map_idx = static_cast<int>(model.textures.size());
                    (*probe.sink)[link_id] = map_idx;
                    if (ctx.interior_sibling_policy) {
                        model.texture_files.emplace(map_key, Model::TextureFile{
                            map_idx, map_decoded.format == Image::Format::RGBA8});
                    }
                    model.textures.push_back(std::move(map_tex));
                } catch (const std::exception& e) {
                    note_failed_file(ctx, map_path);
                    // A reload keeps the map this file last decoded to.
                    if (const auto* kept = previous_texture_file(ctx, map_key)) {
                        const int map_idx = static_cast<int>(model.textures.size());
                        (*probe.sink)[link_id] = map_idx;
                        model.texture_files.emplace(
                            map_key, Model::TextureFile{map_idx, kept->rgba});
                        model.textures.push_back(
                            ctx.previous->textures[static_cast<std::size_t>(kept->index)]
                                .share());
                        std::fprintf(stderr,
                            "[model_build] sibling map '%s': %s; keeping the "
                            "previous texture\n",
                            map_name.c_str(), e.what());
                        continue;
                    }
                    // SKIP, do not substitute the checkerboard the base-texture
                    // path uses: a checkerboard bound as a normal / ORM /
                    // emissive map is violent garbage lighting input, not a legible
                    // error. The stage stays empty and the hull renders
                    // exactly as it does today.
                    std::fprintf(stderr,
                        "[model_build] sibling map '%s': %s; skipping\n",
                        map_name.c_str(), e.what());
                }
            }
            if (!set_aside.empty()) {
                std::fprintf(stderr,
                    "[lottie] %s: static emissive maps set aside: %s\n",
                    out.lottie_json_for_link[link_id].string().c_str(),
                    set_aside.c_str());
            }
        }
    }
    return out;
}

glm::mat4 av_to_local_transform(const nif::AvObjectBase& av) {
    glm::mat4 m(1.0f);
    m[0] = glm::vec4(av.rotation.m[0], av.rotation.m[3], av.rotation.m[6], 0.0f);
    m[1] = glm::vec4(av.rotation.m[1], av.rotation.m[4], av.rotation.m[7], 0.0f);
    m[2] = glm::vec4(av.rotation.m[2], av.rotation.m[5], av.rotation.m[8], 0.0f);
    m[3] = glm::vec4(av.translation.x, av.translation.y, av.translation.z, 1.0f);
    if (av.scale != 1.0f) {
        m[0] *= av.scale;
        m[1] *= av.scale;
        m[2] *= av.scale;
    }
    return m;
}

struct NodeBuildResult {
    std::vector<Node> nodes;
    /// nif block index -> Model::nodes index
    std::unordered_map<std::uint32_t, int> nif_block_to_node_index;
    int root_node = 0;
};

/// Walk the scene graph: identify a root NiNode (one not referenced as a
/// child by any other NiNode), then recursively flatten it. Mesh attachment
/// is recorded as we walk so each Node carries indices into Model::meshes.
NodeBuildResult build_nodes(
    const nif::File& f,
    const LinkResolver& resolver)
{
    NodeBuildResult r;

    // Tally: how many distinct parents reference each block as a child?
    std::unordered_map<std::uint32_t, int> ref_count;
    for (std::uint32_t i = 0; i < f.blocks.size(); ++i) {
        const auto* node = std::get_if<nif::NiNode>(&f.blocks[i]);
        if (!node) continue;
        for (auto child_link : node->child_links) {
            auto child_idx = resolver.resolve(child_link);
            if (child_idx == LinkResolver::kInvalidIndex) continue;
            ref_count[child_idx]++;
        }
    }

    std::function<void(std::uint32_t, int)> walk =
        [&](std::uint32_t nif_idx, int parent) {
            if (nif_idx >= f.blocks.size()) return;
            const auto* node = std::get_if<nif::NiNode>(&f.blocks[nif_idx]);
            if (!node) return;
            Node out;
            out.name = node->av.obj.name;
            out.parent_index = parent;
            out.local_transform = av_to_local_transform(node->av);
            int self = static_cast<int>(r.nodes.size());
            r.nodes.push_back(std::move(out));
            r.nif_block_to_node_index[nif_idx] = self;
            if (parent >= 0) r.nodes[parent].children.push_back(self);

            for (auto child_link : node->child_links) {
                auto child_idx = resolver.resolve(child_link);
                if (child_idx != LinkResolver::kInvalidIndex) walk(child_idx, self);
            }
        };

    for (std::uint32_t i = 0; i < f.blocks.size(); ++i) {
        if (!std::get_if<nif::NiNode>(&f.blocks[i])) continue;
        if (ref_count[i] == 0) {
            walk(i, /*parent=*/-1);
            break;  // BC files have a single root NiNode
        }
    }
    return r;
}

/// child_link → parent NiNode block index. Built once per build_model
/// invocation and reused for every shape's inheritance walk. Keys are
/// NIF link IDs (the values stored in cross-block references), not block
/// array indices, to match every other cross-ref site in this file.
using ChildToParentMap = std::unordered_map<std::uint32_t, std::size_t>;

ChildToParentMap build_child_to_parent_map(const nif::File& f) {
    ChildToParentMap out;
    out.reserve(f.blocks.size());
    for (std::size_t i = 0; i < f.blocks.size(); ++i) {
        const auto* n = std::get_if<nif::NiNode>(&f.blocks[i]);
        if (!n) continue;
        for (std::uint32_t c : n->child_links) {
            out[c] = i;
        }
    }
    return out;
}

MaterialInputs gather_material_inputs(
    const nif::File& f,
    std::uint32_t shape_block_index,
    const nif::NiTriShape& shape,
    const ChildToParentMap& child_to_parent,
    const std::unordered_map<std::uint32_t, int>& image_to_texture,
    const std::unordered_set<std::uint32_t>& glow_image_links,
    const std::unordered_set<std::uint32_t>& specular_image_links,
    const std::unordered_map<std::uint32_t, int>& sibling_specular_for_image,
    const std::unordered_set<std::uint32_t>& normal_image_links,
    const std::unordered_map<std::uint32_t, int>& sibling_normal_for_image,
    const std::unordered_map<std::uint32_t, int>& sibling_orm_for_image,
    const LinkResolver& resolver,
    bool added)
{
    MaterialInputs in;
    in.image_to_texture = &image_to_texture;
    in.glow_image_links = &glow_image_links;
    in.specular_image_links = &specular_image_links;
    in.sibling_specular_for_image = &sibling_specular_for_image;
    in.normal_image_links = &normal_image_links;
    in.sibling_normal_for_image = &sibling_normal_for_image;
    in.sibling_orm_for_image = &sibling_orm_for_image;

    // An added shape takes only its OWN texture: texture and multi-texture
    // properties on ancestors are skipped (spec 2026-11-18 added shapes §5).
    bool own_links = true;
    auto consider = [&](std::uint32_t link) {
        auto idx = resolver.resolve(link);
        if (idx == LinkResolver::kInvalidIndex) return;
        if (idx >= f.blocks.size()) return;
        const auto& b = f.blocks[idx];
        // Child overrides parent: only fill each per-type slot if it's
        // still empty. The walk visits the shape's own links first
        // (depth 0), then each ancestor NiNode in turn.
        if (auto* p = std::get_if<nif::NiMaterialProperty>(&b)) {
            if (!in.material) in.material = p;
        } else if (auto* p = std::get_if<nif::NiTextureProperty>(&b)) {
            if (added && !own_links) return;
            if (!in.texture) {
                in.texture = p;
                in.texture_link_id = link;
            }
        } else if (auto* p = std::get_if<nif::NiMultiTextureProperty>(&b)) {
            if (added && !own_links) return;
            if (!in.multi_texture) in.multi_texture = p;
        } else if (auto* p = std::get_if<nif::NiAlphaProperty>(&b)) {
            if (!in.alpha) in.alpha = p;
        } else if (auto* p = std::get_if<nif::NiZBufferProperty>(&b)) {
            if (!in.zbuffer) in.zbuffer = p;
        } else if (auto* p = std::get_if<nif::NiVertexColorProperty>(&b)) {
            if (!in.vertex_color) in.vertex_color = p;
        }
    };

    for (auto link : shape.av.property_links) consider(link);
    own_links = false;

    if (shape_block_index >= f.block_ids.size()) return in;
    std::uint32_t cur_id = f.block_ids[shape_block_index];
    while (true) {
        auto it = child_to_parent.find(cur_id);
        if (it == child_to_parent.end()) break;
        const std::size_t parent_idx = it->second;
        const auto* parent = std::get_if<nif::NiNode>(&f.blocks[parent_idx]);
        if (!parent) break;
        for (auto link : parent->av.property_links) consider(link);
        cur_id = f.block_ids[parent_idx];
    }

    return in;
}

/// For a NiTriShape at block index `shape_idx`, find the parent NiNode that
/// lists it in its child_links. Returns the Node index in `nodes_result`,
/// or -1 if not attached to any node.
int find_parent_node_index(
    const nif::File& f,
    std::uint32_t shape_idx,
    const NodeBuildResult& nodes_result,
    const LinkResolver& resolver)
{
    for (auto& [parent_nif_idx, node_idx] : nodes_result.nif_block_to_node_index) {
        const auto* n = std::get_if<nif::NiNode>(&f.blocks[parent_nif_idx]);
        if (!n) continue;
        for (auto c : n->child_links) {
            if (resolver.resolve(c) == shape_idx) return node_idx;
        }
    }
    return -1;
}

/// Apply BC `ObjectClass::ReplaceTexture(new_path, old_substring)` semantics at
/// build time. For each requested replacement, every Model::textures index
/// whose source NIF basename contains `old_substring` (CASE-SENSITIVE) is
/// matched; the replacement TGA is decoded + uploaded once, appended, and every
/// Material stage that pointed at a matched index is repointed to it. Because
/// the stage *slot* (e.g. Glow for a `_glow` registry texture) was fixed during
/// material build, repointing preserves the original draw semantics — a Galaxy
/// saucer's registry glow simply renders a different name.
///
/// The match is CASE-SENSITIVE on purpose: BC's registry textures spell the tag
/// uppercase (`Ent-D_topdish_ID_glow.tga`, `Ent-E-dishtopbottomID_glow.tga`) and
/// scripts pass "ID". A case-insensitive match would also hit `Ent-D_Bridge-...`
/// ("id" inside "Bridge"), painting the registry onto the bridge module too.
///
/// A replacement that matches nothing, or whose new TGA can't be loaded, leaves
/// the model untouched (warn-and-skip), so a bad registry never crashes a spawn.
void apply_texture_replacements(
    Model& model,
    const TextureLoadResult& tex_result,
    const ModelBuildContext& ctx)
{
    if (ctx.texture_replacements.empty()) return;
    auto upload = ctx.texture_uploader
        ? ctx.texture_uploader
        : TextureUploaderFn(&assets::upload_image);

    // Model::textures index -> source NIF basename (external images only).
    std::unordered_map<int, std::string> source_for_index;
    for (const auto& [link_id, tex_idx] : tex_result.image_to_texture) {
        auto it = tex_result.image_filename_for_link.find(link_id);
        if (it != tex_result.image_filename_for_link.end())
            source_for_index[tex_idx] =
                fs::path(it->second).filename().string();
    }

    for (const auto& rep : ctx.texture_replacements) {
        std::unordered_set<int> matched;
        for (const auto& [tex_idx, base] : source_for_index) {
            // Case-sensitive substring (see the function comment): BC's "ID"
            // tag is uppercase; a case-fold would also hit "...Bridge..." etc.
            if (!rep.old_substring.empty() &&
                base.find(rep.old_substring) != std::string::npos)
                matched.insert(tex_idx);
        }
        if (matched.empty()) {
            // Warn once per (source, old_substring): a mission that reloads a
            // ship's model every frame would otherwise spam stderr forever,
            // and this is the EXPECTED state for stock Fed hulls once their
            // ID patch is merged away by a mesh fix (see mesh_fix.h).
            static std::unordered_set<std::string> warned;
            const std::string key = model.source.string() + '|' + rep.old_substring;
            if (warned.insert(key).second) {
                std::fprintf(stderr,
                    "apply_texture_replacements: no texture matching '%s' in %s; "
                    "leaving model untouched\n",
                    rep.old_substring.c_str(), model.source.string().c_str());
            }
            continue;
        }

        // Resolve the replacement by BASENAME against the model's texture
        // search dirs (case-insensitive), exactly like the NIF's own textures.
        // BC's ReplaceTexture paths omit the LOD subdir ("FedShips/Dauntless.tga"
        // when the file is really in FedShips/High/), and SetTextureSharePath +
        // the engine's LOD pick supply it — the search dirs already include the
        // per-ship + shared High/ dirs, so resolving by basename does the same.
        Texture tex;
        try {
            auto path = ctx.resolver->resolve(rep.new_texture,
                                              ctx.texture_search_paths);
            auto bytes = read_file(path);
            Image decoded = decode_tga(bytes);
            tex = upload(decoded, /*generate_mipmaps=*/true);
        } catch (const std::exception& e) {
            std::fprintf(stderr,
                "apply_texture_replacements: failed to load '%s' (%s); "
                "leaving model untouched\n",
                rep.new_texture.c_str(), e.what());
            continue;
        }
        const int new_index = static_cast<int>(model.textures.size());
        model.textures.push_back(std::move(tex));

        for (auto& mat : model.materials) {
            for (auto& stage : mat.stages) {
                if (stage.texture_index >= 0 &&
                    matched.count(stage.texture_index))
                    stage.texture_index = new_index;
            }
        }
    }
}

}  // namespace

/// True if `u_axis`, `v_axis` and `normal` don't span a usable 3D basis:
/// `u_axis x v_axis` near zero (parallel/zero axes), `normal` near zero
/// (glm::normalize(0) is NaN), or `normal` lying in the span(u_axis, v_axis)
/// plane (det([u_axis v_axis n_hat]) near zero -- decal_body_to_mask's
/// glm::inverse would return inf/NaN). The zero-normal check must run
/// BEFORE normalizing, and the cross-product check must run before dividing
/// by its length, so this checks in that order.
bool decal_projector_is_degenerate(
    const glm::vec3& u_axis, const glm::vec3& v_axis, const glm::vec3& normal)
{
    const glm::vec3 cross = glm::cross(u_axis, v_axis);
    const float cross_len = glm::length(cross);
    if (cross_len < 1e-9f) return true;

    const float normal_len = glm::length(normal);
    if (normal_len < 1e-9f) return true;

    const glm::vec3 n_hat = normal / normal_len;
    const float det = glm::dot(cross, n_hat);  // == det([u_axis v_axis n_hat])
    return std::fabs(det) < 1e-9f * cross_len;
}

void premultiply_decal_mask(Image& image)
{
    if (image.format != Image::Format::RGBA8) return;
    auto& px = image.pixels;
    for (std::size_t i = 0; i + 3 < px.size(); i += 4) {
        const unsigned a = px[i + 3];
        for (std::size_t c = 0; c < 3; ++c)
            px[i + c] = static_cast<std::uint8_t>((px[i + c] * a + 127u) / 255u);
    }
}

std::string decal_mask_key(const std::filesystem::path& mask)
{
    std::error_code ec;
    auto resolved = std::filesystem::weakly_canonical(mask, ec);
    if (ec) {
        ec.clear();
        resolved = std::filesystem::absolute(mask, ec);
        if (ec) resolved = mask;
        resolved = resolved.lexically_normal();
    }
    return resolved.string();
}

namespace {

/// Build Model::decals (see ModelDecal, model.h) from ctx.decals, in request
/// order. No-op when ctx.decals is empty (the overwhelming majority of
/// models). A request with a non-empty `shape` is restricted to the meshes
/// built from that shape (decal i's bit is cleared in every OTHER mesh's
/// Mesh::decal_mask()); an
/// empty `shape` paints every mesh. Masks are shared (spec §2.4a): each
/// distinct mask (decal_mask_key) is decoded and uploaded ONCE into
/// Model::decal_masks, and every placement naming it gets that slot. Nothing
/// here can throw out of a ship load: an unknown shape, a degenerate
/// projector, a mask that fails to decode or one that would be a fifth
/// distinct mask each skip just that request, and requests past kMaxDecals
/// are dropped -- each warning once (per the model + decal identity) so a
/// mission that reloads a ship's model every frame never spams stderr.
void apply_decals(Model& model, const ModelBuildContext& ctx)
{
    if (ctx.decals.empty()) return;
    auto upload = ctx.texture_uploader
        ? ctx.texture_uploader
        : TextureUploaderFn(&assets::upload_image);

    static std::unordered_set<std::string> warned;
    auto warn_once = [](const std::string& key) {
        return warned.insert(key).second;
    };

    // slot_keys[s] = decal_mask_key of Model::decal_masks[s].
    std::vector<std::string> slot_keys;
    auto push_decal = [&model](const DecalRequest& req, int slot) {
        ModelDecal decal;
        decal.body_to_mask =
            decal_body_to_mask(req.origin, req.u_axis, req.v_axis, req.normal);
        decal.normal = glm::normalize(req.normal);
        decal.depth = req.depth;
        decal.mask_slot = slot;

        const auto bit = static_cast<std::uint16_t>(1u << model.decals.size());
        if (!req.shape.empty()) {
            for (auto& mesh : model.meshes) {
                if (mesh.shape_name() != req.shape)
                    mesh.set_decal_mask(
                        static_cast<std::uint16_t>(mesh.decal_mask() & ~bit));
            }
        }
        model.decals.push_back(decal);
    };

    for (std::size_t r = 0; r < ctx.decals.size(); ++r) {
        const auto& req = ctx.decals[r];
        if (static_cast<int>(model.decals.size()) >= kMaxDecals) {
            if (warn_once(model.source.string() + "|decal-cap")) {
                std::fprintf(stderr,
                    "apply_decals: more than %d decals requested for %s; "
                    "using the first %d, dropping %zu\n",
                    kMaxDecals, model.source.string().c_str(), kMaxDecals,
                    ctx.decals.size() - r);
            }
            break;
        }

        if (!req.shape.empty()) {
            const bool found = std::any_of(
                model.meshes.begin(), model.meshes.end(),
                [&](const Mesh& m) { return m.shape_name() == req.shape; });
            if (!found) {
                if (warn_once(model.source.string() + "|decal-shape|" + req.shape)) {
                    std::fprintf(stderr,
                        "apply_decals: no shape named '%s' in %s; skipping decal\n",
                        req.shape.c_str(), model.source.string().c_str());
                }
                continue;
            }
        }
        if (decal_projector_is_degenerate(req.u_axis, req.v_axis, req.normal)) {
            if (warn_once(model.source.string() + "|decal-degenerate|" + req.shape)) {
                std::fprintf(stderr,
                    "apply_decals: degenerate projector for shape '%s' in %s "
                    "(u_axis, v_axis and normal don't span a basis); "
                    "skipping decal\n",
                    req.shape.c_str(), model.source.string().c_str());
            }
            continue;
        }

        const std::string mask_key = decal_mask_key(req.mask);
        const auto known = std::find(slot_keys.begin(), slot_keys.end(), mask_key);
        if (known != slot_keys.end()) {
            push_decal(req, static_cast<int>(known - slot_keys.begin()));
            continue;
        }
        if (static_cast<int>(slot_keys.size()) >= kMaxDecalMasks) {
            if (warn_once(model.source.string() + "|decal-mask-cap")) {
                std::fprintf(stderr,
                    "apply_decals: more than %d distinct masks for %s; "
                    "skipping the placement using %s (and any later one "
                    "needing another new mask)\n",
                    kMaxDecalMasks, model.source.string().c_str(),
                    req.mask.string().c_str());
            }
            continue;
        }

        Image decoded;
        try {
            auto bytes = read_file(req.mask);
            decoded = decode_image(bytes);
        } catch (const std::exception& e) {
            if (warn_once(model.source.string() + "|decal-mask|" + req.mask.string())) {
                std::fprintf(stderr,
                    "apply_decals: failed to load mask '%s' for shape '%s' "
                    "in %s (%s); skipping decal\n",
                    req.mask.string().c_str(), req.shape.c_str(),
                    model.source.string().c_str(), e.what());
            }
            continue;
        }

        // Premultiply RGB by alpha (spec §2): opaque.frag composites
        // base*(1-a) + mask.rgb, and filtering premultiplied texels never
        // pulls transparent texels' RGB into letter edges as a dark halo.
        // RGB8 / R8 masks have implicit alpha 1 -- nothing to do (still
        // attached: alpha-less is treated as fully opaque), but that's easy
        // to miss until it's live, so warn once per mask path.
        if (decoded.format == Image::Format::RGBA8) {
            premultiply_decal_mask(decoded);
        } else {
            if (warn_once(model.source.string() + "|decal-no-alpha|" + req.mask.string())) {
                std::fprintf(stderr,
                    "apply_decals: mask %s has no alpha channel; the whole "
                    "decal rectangle will be painted\n",
                    req.mask.string().c_str());
            }
        }

        model.decal_masks.push_back(static_cast<int>(model.textures.size()));
        model.textures.push_back(upload(decoded, /*generate_mipmaps=*/true));
        slot_keys.push_back(mask_key);
        push_decal(req, static_cast<int>(slot_keys.size()) - 1);
    }
}

}  // namespace

bool filename_is_normal(std::string_view fname) {
    auto dot = fname.find_last_of('.');
    auto stem = (dot == std::string_view::npos) ? fname : fname.substr(0, dot);
    auto lower_ends_with = [](std::string_view s, std::string_view suffix) {
        if (s.size() < suffix.size()) return false;
        for (std::size_t i = 0; i < suffix.size(); ++i) {
            char c = s[s.size() - suffix.size() + i];
            c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            if (c != suffix[i]) return false;
        }
        return true;
    };
    return lower_ends_with(stem, "_normal") || lower_ends_with(stem, "_norm");
}

bool filename_is_emissive(std::string_view fname) {
    auto dot = fname.find_last_of('.');
    auto stem = (dot == std::string_view::npos) ? fname : fname.substr(0, dot);
    auto lower_ends_with = [](std::string_view s, std::string_view suffix) {
        if (s.size() < suffix.size()) return false;
        for (std::size_t i = 0; i < suffix.size(); ++i) {
            char c = s[s.size() - suffix.size() + i];
            c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            if (c != suffix[i]) return false;
        }
        return true;
    };
    return lower_ends_with(stem, "_emissive") || lower_ends_with(stem, "_emissive_y") ||
           lower_ends_with(stem, "_emissive_r") || lower_ends_with(stem, "_emissive_s");
}

std::string sibling_map_filename(std::string_view fname, std::string_view suffix) {
    auto dot = fname.find_last_of('.');
    std::string stem(dot == std::string_view::npos ? fname : fname.substr(0, dot));
    std::string ext (dot == std::string_view::npos ? std::string{}
                                                   : std::string(fname.substr(dot)));
    // Strip trailing "_glow" (case-insensitive, length 5).
    if (stem.size() >= 5) {
        std::string tail = stem.substr(stem.size() - 5);
        std::transform(tail.begin(), tail.end(), tail.begin(),
            [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (tail == "_glow") stem.resize(stem.size() - 5);
    }
    return stem + std::string(suffix) + ext;
}

std::string texture_file_key(const std::filesystem::path& file, bool reconstructed_z) {
    return file.string() + (reconstructed_z ? "|z" : "");
}

std::string sibling_normal_filename(std::string_view fname) {
    return sibling_map_filename(fname, "_normal");
}

glm::mat4 decal_body_to_mask(const glm::vec3& origin, const glm::vec3& u_axis,
                             const glm::vec3& v_axis, const glm::vec3& normal) {
    const glm::vec3 n = glm::normalize(normal);
    const glm::mat3 basis(u_axis, v_axis, n);  // columns: u, v, n
    const glm::mat3 m = glm::inverse(basis);
    const glm::vec3 t = -(m * origin);

    glm::mat4 result(1.0f);
    result[0] = glm::vec4(m[0], 0.0f);
    result[1] = glm::vec4(m[1], 0.0f);
    result[2] = glm::vec4(m[2], 0.0f);
    result[3] = glm::vec4(t, 1.0f);
    return result;
}

Model build_model(const nif::File& f, const ModelBuildContext& ctx) {
    if (!ctx.resolver) throw ModelBuildError("ModelBuildContext::resolver is null");

    LinkResolver resolver(f);
    Model model;
    model.source = f.source;

    // 1. Skeleton (may be empty for ships).
    auto skel = build_skeleton(f);
    const auto nif_block_to_bone = skel.nif_block_to_bone_index;  // copy for weight fill
    model.skeleton = std::move(skel.skeleton);

    // Map each skeleton bone's name -> its index, to bind rigid shapes to the
    // bone their NIF node corresponds to (the node and bone share a name).
    // Assumes bone names are unique (true for the canonical Bip01 skeleton);
    // a duplicate name would keep the last bone, mis-following only under a pose.
    std::unordered_map<std::string, int> bone_by_name;
    for (std::size_t b = 0; b < model.skeleton.bones.size(); ++b)
        bone_by_name[model.skeleton.bones[b].name] = static_cast<int>(b);

    // 2. Textures.
    auto tex_result = load_all_textures(f, model, ctx, resolver);

    // Optional: report each texture's authored source basename. Only external
    // NiImages have one; synthesized siblings (_specular / _normal) and
    // embedded raw images keep the empty default.
    if (ctx.out_texture_sources) {
        ctx.out_texture_sources->assign(model.textures.size(), std::string{});
        for (const auto& [link_id, tex_idx] : tex_result.image_to_texture) {
            auto it = tex_result.image_filename_for_link.find(link_id);
            if (it == tex_result.image_filename_for_link.end()) continue;
            if (tex_idx < 0 ||
                tex_idx >= static_cast<int>(ctx.out_texture_sources->size()))
                continue;
            (*ctx.out_texture_sources)[tex_idx] =
                std::filesystem::path(it->second).filename().string();
        }
    }

    // 3. Nodes.
    auto nodes = build_nodes(f, resolver);
    if (nodes.nodes.empty()) throw ModelBuildError("no NiNode root in NIF file");
    model.nodes = std::move(nodes.nodes);
    model.root_node = 0;

    // Bind-world of each model node (product of node local_transforms root->node).
    // Used to bake RIGID character shapes into bind-model space (SP2). Nodes are
    // ordered parents-before-children, so a single linear pass suffices.
    std::vector<glm::mat4> node_bind_world(model.nodes.size(), glm::mat4(1.0f));
    for (std::size_t i = 0; i < model.nodes.size(); ++i) {
        const auto& nd = model.nodes[i];
        node_bind_world[i] = nd.parent_index >= 0
            ? node_bind_world[nd.parent_index] * nd.local_transform
            : nd.local_transform;
    }

    // 4. Meshes + materials, in lock-step.
    auto mesh_upload = ctx.mesh_uploader
        ? ctx.mesh_uploader
        : MeshUploaderFn([](MeshCpu cpu) { return upload_mesh(cpu); });

    auto child_to_parent = build_child_to_parent_map(f);

    // NiFlipController plumbing. For every NiTextureProperty whose
    // controller_link resolves to a NiFlipController, build:
    //   (a) flip_image_override_for_prop: (property link_id → source-0
    //       NiImage link_id) so apply_texture_property assigns the
    //       first frame to stages[Base].texture_index. Only needed for
    //       the EBridge authoring, where the property's own image_link
    //       is 0 and the controller alone supplies the images. The
    //       3ds Max exporter (CGSovereign's bussards) writes the
    //       property's image_link EQUAL to source 0 as well as the
    //       controller — that image is already the Base, so no override.
    //   (b) flip_animation_index_for_prop: (property link_id →
    //       Model::texture_animations index) so the renderer can pick
    //       per-frame textures at draw time;
    //   (c) Model::texture_animations entry: full timing + per-frame
    //       texture indices (resolved via tex_result.image_to_texture).
    std::unordered_map<std::uint32_t, std::uint32_t> flip_image_override_for_prop;
    std::unordered_map<std::uint32_t, int>           flip_animation_index_for_prop;
    for (std::size_t i = 0; i < f.blocks.size(); ++i) {
        const auto* prop = std::get_if<nif::NiTextureProperty>(&f.blocks[i]);
        if (!prop) continue;
        auto ctrl_idx = resolver.resolve(prop->obj.controller_link);
        if (ctrl_idx == LinkResolver::kInvalidIndex) continue;
        if (ctrl_idx >= f.blocks.size()) continue;
        const auto* ctrl = std::get_if<nif::NiFlipController>(&f.blocks[ctrl_idx]);
        if (!ctrl || ctrl->image_links.empty()) continue;
        const std::uint32_t prop_link_id =
            (i < f.block_ids.size()) ? f.block_ids[i] : static_cast<std::uint32_t>(i);
        if (prop->image_link == 0) {
            flip_image_override_for_prop[prop_link_id] = ctrl->image_links[0];
        }

        TextureAnimation anim;
        anim.delta      = static_cast<double>(ctrl->delta);
        anim.start_time = static_cast<double>(ctrl->start_time);
        anim.frequency  = static_cast<double>(ctrl->frequency);
        anim.phase      = static_cast<double>(ctrl->phase);
        // Every source is a frame, element 0 included. This used to skip
        // element 0 on the theory that it was a static base (EBridge's
        // LCarsSchematicRight) — an inference from the filename, not RE'd.
        // The authored timing says otherwise: both controllers in the
        // corpus write stop_time == num_sources * delta (EBridge 8 x
        // 0.1667 = 1.333, Sovereign 16 x 0.1111 = 1.778); a held source 0
        // would give (N-1) * delta. The Sovereign also authors the
        // property's static image equal to source 0.
        anim.texture_indices.reserve(ctrl->image_links.size());
        for (std::uint32_t link : ctrl->image_links) {
            auto it = tex_result.image_to_texture.find(link);
            if (it == tex_result.image_to_texture.end()) {
                // Frame's NiImage didn't load — drop the whole anim
                // to avoid binding an invalid index later.
                anim.texture_indices.clear();
                break;
            }
            anim.texture_indices.push_back(it->second);
        }
        if (anim.texture_indices.empty()) continue;
        const int anim_idx = static_cast<int>(model.texture_animations.size());
        model.texture_animations.push_back(std::move(anim));
        flip_animation_index_for_prop[prop_link_id] = anim_idx;
    }

    // Surface-point sampling accumulator (SP): per-built-mesh, keep a pointer
    // to the CPU vertices and the node index so we can sample MODEL-space hull
    // points after the loop. We retain the vertices regardless of
    // ctx.keep_cpu_data because the sample is cheap and we discard the rest.
    struct ShapeVerts {
        std::vector<MeshCpu::Vertex> verts;  // positions in `to_model` source space
        glm::mat4 to_model{1.0f};            // source-space -> MODEL space
    };
    std::vector<ShapeVerts> shape_verts_for_sampling;

    // Built shapes wait here until every shape exists, so normals can be
    // generated across all normal-less shapes together before upload.
    struct PendingMesh {
        MeshCpu cpu;
        std::string shape_name;
        int block = -1;
        bool added = false;
        glm::mat4 to_model{1.0f};
        bool has_authored_normals = true;
        std::vector<glm::vec4> source_colours;  // NIF float colours; only for normal-less shapes
        const nif::AuthoredEdges* authored = nullptr;  // a mesh fix's smoothing record
    };
    std::vector<PendingMesh> pending;

    std::unordered_set<std::uint32_t> flip_replaced_warned;
    bool any_trishape = false;
    for (std::uint32_t i = 0; i < f.blocks.size(); ++i) {
        const auto* shape = std::get_if<nif::NiTriShape>(&f.blocks[i]);
        if (!shape) continue;
        any_trishape = true;
        // Honor the NiAVObject "hidden" flag (bit 0x01): the stock engine never
        // draws hidden shapes. BC character NIFs (BodyMaleM, liu_head, …) carry
        // ~30 hidden "Biped Object" boxes — the 3ds Max Biped skeleton-bone
        // visualization geometry, flagged 0x0005 — alongside the 1-2 visible
        // skinned meshes (0x0004). Rendering the hidden boxes draws a "lego
        // skeleton" doubled body and lets the head graft pick a placeholder box
        // under "Bip01 Head" instead of the real (skinned) head mesh. A corpus
        // scan confirms the bit is set ONLY on those character boxes — every
        // ship and bridge shape is 0x0004 — so skipping it is character-only in
        // effect and byte-identical for all other models.
        if (shape->av.flags & 0x0001u) continue;
        auto data_idx = resolver.resolve(shape->data_link);
        const nif::NiTriShapeData* data = nullptr;
        if (data_idx != LinkResolver::kInvalidIndex && data_idx < f.blocks.size()) {
            data = std::get_if<nif::NiTriShapeData>(&f.blocks[data_idx]);
        }
        if (!data) continue;  // shape with no data block — skip silently

        auto mat_inputs = gather_material_inputs(
            f, /*shape_block_index=*/i, *shape, child_to_parent,
            tex_result.image_to_texture, tex_result.glow_image_links,
            tex_result.specular_image_links,
            tex_result.sibling_specular_for_image,
            tex_result.normal_image_links,
            tex_result.sibling_normal_for_image,
            tex_result.sibling_orm_for_image, resolver,
            std::binary_search(f.added_shape_blocks.begin(),
                               f.added_shape_blocks.end(),
                               static_cast<std::uint32_t>(i)));
        mat_inputs.image_filename_for_link = &tex_result.image_filename_for_link;
        mat_inputs.glow_alpha_image_links = &tex_result.glow_alpha_image_links;
        mat_inputs.sibling_emissive_for_image = &tex_result.sibling_emissive_for_image;
        mat_inputs.sibling_emissive_y_for_image = &tex_result.sibling_emissive_y_for_image;
        mat_inputs.sibling_emissive_r_for_image = &tex_result.sibling_emissive_r_for_image;
        mat_inputs.sibling_emissive_s_for_image = &tex_result.sibling_emissive_s_for_image;
        mat_inputs.flip_image_override_for_prop = &flip_image_override_for_prop;
        mat_inputs.geometry_uv_set_count = data->uv_sets.size();
        Material mat = build_material(mat_inputs);
        if (mat_inputs.texture_link_id != 0) {
            auto it = flip_animation_index_for_prop.find(mat_inputs.texture_link_id);
            if (it != flip_animation_index_for_prop.end()) {
                mat.animation_index = it->second;
            }
        }
        // Bridge Lottie panels: the material's panel is the one whose decoded
        // still is its Base stage (frame 0 for a flipbook). A Lottie file
        // replaces the flipbook, so the material shows its still and the
        // renderer plays the animation instead.
        {
            const int base_tex = mat.stages[static_cast<std::size_t>(
                Material::StageSlot::Base)].texture_index;
            const auto panel_it = tex_result.panel_for_texture.find(base_tex);
            if (panel_it != tex_result.panel_for_texture.end()) {
                const int pi = panel_it->second;
                mat.panel_index = pi;
                if (mat.animation_index >= 0) {
                    for (const auto& [link, idx] : tex_result.panel_for_image) {
                        if (idx != pi || !tex_result.lottie_at_load.count(link)) continue;
                        if (flip_replaced_warned.insert(link).second) {
                            std::fprintf(stderr,
                                "[lottie] %s: replaces the flipbook on this material\n",
                                tex_result.lottie_json_for_link[link].string().c_str());
                        }
                        mat.animation_index = -1;
                        break;
                    }
                }
            }
        }
        int mat_index = static_cast<int>(model.materials.size());
        model.materials.push_back(std::move(mat));

        int node_index = find_parent_node_index(f, i, nodes, resolver);

        // Skinning: if this shape carries a NiTriShapeSkinController via its
        // controller link, map its bones to skeleton indices and fill
        // per-vertex weights. BC character shapes attach the skin controller
        // directly to the shape's controller link, so we resolve that single
        // link rather than walking the controller chain. Mirrors
        // gather_bone_block_indices' resolve. Resolve it FIRST so we know
        // whether this shape is rigid before building the mesh (SP2).
        const nif::NiTriShapeSkinController* skin = nullptr;
        if (!model.skeleton.bones.empty()) {
            std::uint32_t ctrl = shape->av.obj.controller_link;
            if (ctrl != 0) {
                auto ci = resolver.resolve(ctrl);
                if (ci != LinkResolver::kInvalidIndex && ci < f.blocks.size())
                    skin = std::get_if<nif::NiTriShapeSkinController>(&f.blocks[ci]);
            }
        }

        // SP2: ALL character shapes (rigid AND skinned) are baked into
        // bind-model space via the parent node's bind-world. The renderer feeds
        // u_model = inst.world, so the per-node bind-world factor SP1's
        // node-walk applied is no longer in u_model and MUST live in the verts.
        // fill_skin_weights applies no compensating bind transform, so skinned
        // verts must already be in bind-model space. At bind, palette = identity
        // ⇒ pos = inst.world · node_bind_world[parent] · v_nodelocal, exactly
        // SP1's world_per_node[parent]·v; under a pose the palette poses it. The
        // ONLY rigid/skinned difference is the WEIGHTS (single parent bone vs
        // multi-bone via fill_skin_weights). Non-skeleton models keep identity.
        glm::mat4 bake(1.0f);
        if (!model.skeleton.bones.empty() &&
            node_index >= 0 &&
            node_index < static_cast<int>(node_bind_world.size()))
            bake = node_bind_world[node_index];

        MeshCpu cpu = build_mesh_cpu(*shape, *data, mat_index, node_index, bake);

        if (!model.skeleton.bones.empty()) {
            if (skin) {
                std::vector<int> skin_bone_to_skeleton(skin->bone_links.size(), -1);
                for (std::size_t b = 0; b < skin->bone_links.size(); ++b) {
                    auto blk = resolver.resolve(skin->bone_links[b]);
                    auto it = nif_block_to_bone.find(blk);
                    if (it != nif_block_to_bone.end())
                        skin_bone_to_skeleton[b] = it->second;
                }
                fill_skin_weights(cpu, *skin, skin_bone_to_skeleton);

                // BC skins from the controller's per-influence offsets, not
                // the vertex array; where the two disagree (kessok_head.NIF,
                // stored rotated 90°) seat the shape where BC draws it.
                std::vector<std::optional<glm::mat4>> skin_bone_bind(
                    skin->bone_links.size());
                for (std::size_t b = 0; b < skin->bone_links.size(); ++b) {
                    auto it = nodes.nif_block_to_node_index.find(
                        resolver.resolve(skin->bone_links[b]));
                    if (it != nodes.nif_block_to_node_index.end())
                        skin_bone_bind[b] = node_bind_world[it->second];
                }
                if (seat_from_skin_offsets(cpu, *skin, skin_bone_bind))
                    std::fprintf(stderr,
                        "[model_build] skinned shape '%s' (block %u): vertex "
                        "data disagrees with its skin offsets; seated from the "
                        "offsets, as BC skins it\n",
                        shape->av.obj.name.c_str(), static_cast<unsigned>(i));
            } else {
                // Skinned model, but this shape carries NO skin controller. In
                // BC, body parts are rigid shapes parented to bone nodes (the
                // static node-walk in draw_model already places them via
                // u_model = world * node_chain). When this model is drawn
                // through the skinned program, every vertex is blended by the
                // bone palette; a default {0,0,0,0} weight would collapse the
                // shape to the origin.
                //
                // Bind every vertex fully to the shape's PARENT bone so the
                // rigid part follows the right bone under a pose. node_index is
                // this shape's parent NiNode; the node and its skeleton bone
                // share a name, so we resolve it through bone_by_name. Fall back
                // to bone 0 (the root) only if unmatched. At bind pose every
                // palette entry is identity, so binding to the parent bone is
                // byte-identical to bone 0 and matches the static draw exactly;
                // under a pose it now follows the correct bone (SP1's bone-0
                // caveat is resolved here).
                int rigid_bone = 0;
                if (node_index >= 0 &&
                    node_index < static_cast<int>(model.nodes.size())) {
                    auto it = bone_by_name.find(model.nodes[node_index].name);
                    if (it != bone_by_name.end()) rigid_bone = it->second;
                }
                const auto idx =
                    static_cast<std::uint8_t>(std::clamp(rigid_bone, 0, 255));
                for (auto& v : cpu.vertices) {
                    v.bone_indices = glm::u8vec4(idx, 0, 0, 0);
                    v.bone_weights = glm::u8vec4(255, 0, 0, 0);
                }
            }
        }

        if (node_index >= 0) {
            int mesh_idx = static_cast<int>(pending.size());
            model.nodes[node_index].meshes.push_back(mesh_idx);
        }

        // SP: stash this shape's vertices for surface-point sampling. cpu's
        // positions are node-local with `bake` (the parent node's bind-world,
        // identity for ships) already applied. We record the verts and the node
        // index; the post-loop sampler transforms them to MODEL space.
        {
            ShapeVerts sv;
            sv.verts = cpu.vertices;  // copy (cheap; sampled & discarded below)
            // node->model is node_bind_world[node_index]. cpu's verts already
            // have `bake` applied (identity for ships; node_bind_world for
            // character shapes), so undo it: to_model = node_bind_world * inv(bake).
            // Ships: inv(I)=I -> node_bind_world. Characters: cancels to identity
            // (verts already in bind-model == model space). Shapes with no node
            // (node_index < 0) stay in their own local space (to_model = inv(bake)).
            glm::mat4 nb(1.0f);
            if (node_index >= 0 &&
                node_index < static_cast<int>(node_bind_world.size()))
                nb = node_bind_world[node_index];
            sv.to_model = nb * glm::inverse(bake);
            shape_verts_for_sampling.push_back(std::move(sv));
        }

        PendingMesh pm;
        pm.cpu = std::move(cpu);
        pm.shape_name = shape->av.obj.name;
        pm.block = static_cast<int>(i);
        pm.added = std::binary_search(f.added_shape_blocks.begin(),
                                      f.added_shape_blocks.end(),
                                      static_cast<std::uint32_t>(i));
        pm.to_model = shape_verts_for_sampling.back().to_model;
        pm.has_authored_normals = data->has_normals;
        if (data->authored_edges) pm.authored = &*data->authored_edges;
        if (!data->has_normals && data->has_vertex_colors) {
            pm.source_colours.reserve(data->vertex_colors.size());
            for (const auto& c : data->vertex_colors)
                pm.source_colours.push_back({c.r, c.g, c.b, c.a});
        }
        pending.push_back(std::move(pm));
    }
    if (!any_trishape) throw ModelBuildError("no NiTriShape in NIF file");

    // Interior sets: shapes authored without normals get them generated
    // jointly in MODEL space, so seams between shapes smooth (spec
    // 2026-10-08-bridge-lighting-baseline-design.md §3). Shapes with authored
    // normals are not handed over and stay bit-for-bit as loaded.
    if (ctx.generate_missing_normals) {
        std::vector<NormalGenShape> shapes;
        std::vector<int> shape_blocks;  // NormalGen index -> NIF block
        for (auto& pm : pending)
            if (!pm.has_authored_normals) {
                shapes.push_back({&pm.cpu, pm.to_model, std::move(pm.source_colours), pm.authored});
                shape_blocks.push_back(pm.block);
            }
        generate_normals_across_shapes(shapes, kSetNormalCreaseDeg, ctx.smoothing_report,
                                       kAuthoredShapeJoinsHard);
        if (ctx.smoothing_report)
            for (auto& e : ctx.smoothing_report->edges)
                e.shape = static_cast<std::uint32_t>(shape_blocks[e.shape]);
    }

    // Avoid copying the CPU vertex data unless retention is requested.
    // The source shape name rides on the Mesh so hull decals can be
    // restricted to a shape (apply_decals, and the renderer's per-instance
    // decal overrides).
    for (auto& pm : pending) {
        if (ctx.keep_cpu_data) {
            Mesh mesh = mesh_upload(MeshCpu(pm.cpu));
            mesh.set_cpu_data(std::move(pm.cpu));
            mesh.set_shape_name(pm.shape_name);
            mesh.set_source_block(pm.block);
            mesh.set_added(pm.added);
            model.meshes.push_back(std::move(mesh));
        } else {
            Mesh mesh = mesh_upload(std::move(pm.cpu));
            mesh.set_shape_name(pm.shape_name);
            mesh.set_source_block(pm.block);
            mesh.set_added(pm.added);
            model.meshes.push_back(std::move(mesh));
        }
    }

    // SP: sample ~96 MODEL-SPACE hull surface points spread across all shapes,
    // roughly proportional to each shape's vertex count, deterministically
    // (fixed per-shape stride). For VFX (hull discharges, wake) that need to
    // anchor across the WHOLE hull — saucer rim, nacelles, pylons — not just the
    // central subsystem mounts. Done once at load; ~96 vec3 is negligible.
    {
        constexpr std::size_t kTargetSamples = 96;
        std::size_t total_verts = 0;
        for (const auto& sv : shape_verts_for_sampling)
            total_verts += sv.verts.size();
        if (total_verts > 0) {
            model.surface_points.reserve(kTargetSamples + shape_verts_for_sampling.size());
            for (const auto& sv : shape_verts_for_sampling) {
                if (sv.verts.empty()) continue;
                // Proportional quota for this shape (at least 1 so every shape
                // contributes a point — keeps nacelles/pylons represented).
                std::size_t quota = static_cast<std::size_t>(
                    (sv.verts.size() * kTargetSamples) / total_verts);
                if (quota < 1) quota = 1;
                if (quota > sv.verts.size()) quota = sv.verts.size();
                // Fixed stride => deterministic, evenly spread across the shape.
                const std::size_t stride =
                    std::max<std::size_t>(1, sv.verts.size() / quota);
                std::size_t taken = 0;
                for (std::size_t vi = 0;
                     vi < sv.verts.size() && taken < quota;
                     vi += stride, ++taken) {
                    const glm::vec3& p = sv.verts[vi].position;
                    glm::vec4 mp = sv.to_model * glm::vec4(p, 1.0f);
                    model.surface_points.emplace_back(mp.x, mp.y, mp.z);
                }
            }
        }
    }

    // 5. Animations.
    model.animations = build_animations(f);

    // 6. Federation registry / hull-name texture swaps (BC ReplaceTexture).
    //    No-op when ctx.texture_replacements is empty (the common case).
    apply_texture_replacements(model, tex_result, ctx);

    // 7. Hull-name decals (project feature; see DecalRequest, model.h).
    //    No-op when ctx.decals is empty (the overwhelming majority of models).
    apply_decals(model, ctx);

    return model;
}

}  // namespace assets::detail
