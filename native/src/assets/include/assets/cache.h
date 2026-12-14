// native/src/assets/include/assets/cache.h
//
// Refcounted, NIF-path-keyed asset cache. Single-threaded by design (one
// thread calls load / evict / the destructor). With the host's GPU hooks set
// (assets/gpu_names.h) it needs no GL context at all: load() builds the CPU
// side and returns at once, the textures' and meshes' GL objects are made by
// jobs on the host's GPU resource queue, and the destructor's (and an
// eviction's) GL deletes are deferred through the same queue until no frame
// in flight can draw them. Without the hooks (tools, unit tests) uploads and
// deletes run in the call, so a current GL 3.3 core context is needed at
// load() time and at destruction, as before.
#pragma once

#include <assets/asset.h>
#include <assets/mesh.h>
#include <assets/model.h>
#include <assets/texture.h>

#include <filesystem>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace assets {

class AssetError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

/// Dedupe-key fragment for ONE decal request: `shape=mask@<geometry>;`, where
/// <geometry> is the raw bytes of origin, u_axis, v_axis, normal and depth,
/// hex-encoded -- lossless, so any placement edit (the SPV's main edit, which
/// leaves shape and mask alone) yields a distinct key. Shared by
/// AssetCache's cache key and the host binding's load_model dedupe so the two
/// layers can never disagree about what "the same decal" means.
std::string decal_request_key(const DecalRequest& d);

/// What AssetCache::reload could not read: each file that was found on disk
/// but did not decode (a half-written export), by file name.
struct ReloadReport {
    std::vector<std::string> failed_files;
};

class AssetCache {
public:
    struct Config {
        bool keep_cpu_data = false;
        // Test-only injection points. Production callers leave both empty;
        // the cache substitutes upload_image / upload_mesh (deferred when the
        // host's upload hook is set).
        std::function<Texture(const Image&, bool)> texture_uploader;
        std::function<Mesh(MeshCpu)>               mesh_uploader;

        /// Directory holding mesh-fix files, evaluated at EACH load (resolve
        /// at use; the project asset root can be set after the cache is
        /// built). Empty function or empty path ⇒ no fixes.
        std::function<std::filesystem::path()> mesh_fix_dir;
    };

    AssetCache();                     // equivalent to AssetCache(Config{})
    explicit AssetCache(Config cfg);
    ~AssetCache();
    AssetCache(const AssetCache&) = delete;
    AssetCache& operator=(const AssetCache&) = delete;

    /// Synchronous load. Identical (nif_path, texture_search_paths) returns
    /// the same handle. Different texture_search_paths with the same nif_path
    /// throws AssetError. The list is searched first-match-wins, mirroring
    /// BC's per-ship-dir + shared-dir lookup. The single-path overload is a
    /// convenience wrapper that wraps `texture_search_path` in a 1-element
    /// vector.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::filesystem::path& texture_search_path);
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths);

    /// Load with Federation registry / hull-name texture swaps applied
    /// (BC ObjectClass::ReplaceTexture). The replacement list is folded into
    /// the cache key, so distinct registries on the same NIF yield distinct
    /// model variants while same-registry hulls share one. An empty list is
    /// equivalent to the plain overload.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements);

    /// Load with hull-name decals applied on top of any registry swap (BC has
    /// no native equivalent; see DecalRequest in model.h). The decal list is
    /// also folded into the cache key -- like texture_replacements, an empty
    /// list is byte-identical to the 3-argument overload, so this is a pure
    /// addition with no behaviour change for existing callers.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements,
                     const std::vector<DecalRequest>& decals);

    /// Load with an explicit import SCALE, baked into vertex positions (never
    /// applied to a NIF: only glTF/GLB paths, see assets::is_gltf_path,
    /// support this). `scale` is folded into the cache key exactly like
    /// texture_replacements/decals, so the same path at two scales yields two
    /// distinct model variants; `Model::source` becomes
    /// `hull_source_string(nif_path, scale)`. The 4-argument overload is
    /// `scale = 1.0f`, byte-identical to today's behaviour. For a NIF path,
    /// `scale != 1.0f` throws AssetError -- no production caller needs a
    /// scaled NIF, so this is YAGNI rather than silently ignored. glTF paths
    /// ignore texture_replacements and decals (BC-registry / hull-decal
    /// features that don't apply to rock-catalogue meshes); a non-empty list
    /// there warns once and is otherwise ignored.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements,
                     const std::vector<DecalRequest>& decals,
                     float scale);

    /// Load with the planet geosphere LOD replacement (spec
    /// docs/superpowers/specs/2026-10-06-planet-geosphere-design.md): when
    /// `geosphere` is true, assets::apply_geosphere runs on the built model
    /// before it is published, populating Model::sphere_map on a qualifying
    /// single-mesh sphere (empty otherwise -- the gate failing is not an
    /// error). `geosphere` is folded into the cache key like scale/
    /// texture_replacements/decals, so a plain and a geosphere load of the
    /// same path are distinct cached entries; the 5-argument overload is
    /// `geosphere = false`, byte-identical to today's behaviour.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements,
                     const std::vector<DecalRequest>& decals,
                     float scale, bool geosphere);

    /// Load as an INTERIOR set model (bridge/comm-set geometry): when
    /// `interior` is true, shapes authored without normals get generated ones
    /// (spec 2026-10-08-bridge-lighting-baseline-design.md §3), via
    /// ModelBuildContext::generate_missing_normals. `interior` is folded into
    /// the cache key like scale/geosphere, so a plain and an interior load of
    /// the same path are distinct cached entries; the 6-argument overload is
    /// `interior = false`, byte-identical to today's behaviour. The glTF
    /// branch ignores `interior` -- glTF meshes always carry normals.
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements,
                     const std::vector<DecalRequest>& decals,
                     float scale, bool geosphere, bool interior);

    /// Load as an interior model with an explicit sibling-overlay search
    /// list for the bridge PBR `_orm` (R occlusion, G roughness, B metalness)
    /// and normal maps (spec
    /// 2026-10-09-bridge-pbr §9.2/§9.3): when `interior` is true AND the
    /// resolved albedo lives in the stock dir (the last entry of
    /// `texture_search_paths`), a `_orm`/`_normal` sibling is
    /// probed ONLY in `sibling_overlay_dirs`; otherwise ONLY beside the
    /// albedo itself. `sibling_overlay_dirs` is folded into the cache key
    /// like scale/geosphere/interior, so two loads differing only in it are
    /// distinct cached entries; the 7-argument overload passes an empty
    /// list. The glTF branch ignores it (glTF meshes have no sibling-map
    /// convention).
    ModelHandle load(const std::filesystem::path& nif_path,
                     const std::vector<std::filesystem::path>& texture_search_paths,
                     const std::vector<TextureReplacement>& texture_replacements,
                     const std::vector<DecalRequest>& decals,
                     float scale, bool geosphere, bool interior,
                     const std::vector<std::filesystem::path>& sibling_overlay_dirs);

    /// Developer reload (the Bridge Editor's Refresh): build the model again
    /// from the files on disk, whatever the cache holds, and make it the
    /// cached entry for these arguments. Same arguments as the 8-argument
    /// load. The NIF, its mesh fix and every texture are read again and the
    /// directory listings are forgotten first, so a sibling map added since
    /// the last load is found and a deleted one is gone. A texture file that
    /// is found but does not decode keeps the PREVIOUS model's texture for
    /// that file (shared, see Texture::share) when the previous model, still
    /// alive, had one; else the load's usual fallback. Each such file is
    /// named in `report`. The previous model is untouched: holders of its
    /// handle keep drawing it until they let go. `previous` names it; null =
    /// the entry cached for these arguments (which misses when a mesh fix
    /// file appeared or went since, as that changes the key). The cache drops
    /// its own pin on the previous model either way. Throws what load throws
    /// (the previous entry then stays cached).
    ModelHandle reload(const std::filesystem::path& nif_path,
                       const std::vector<std::filesystem::path>& texture_search_paths,
                       const std::vector<TextureReplacement>& texture_replacements,
                       const std::vector<DecalRequest>& decals,
                       float scale, bool geosphere, bool interior,
                       const std::vector<std::filesystem::path>& sibling_overlay_dirs,
                       ReloadReport* report = nullptr,
                       ModelHandle previous = nullptr);

    /// Unpin every cached entry for `nif_path`, AT ANY SCALE. A glTF path's
    /// cache key carries a `#s=<scale>` suffix (see the 5-argument `load`
    /// overload / hull_source_string) for every scale != 1.0f, so this drops
    /// the plain canonical-path entry AND every `<canonical path>#s=...`
    /// entry -- a scaled glTF variant is evicted along with its scale == 1.0f
    /// sibling. (NIF-only cache-key suffixes -- texture-replacement / decal /
    /// mesh-fix variants -- are untouched by this call, matching prior
    /// behaviour: no caller passes a non-default scale for a NIF path.) A
    /// still-outstanding ModelHandle keeps the model alive regardless; this
    /// only drops the cache's OWN pin, so a model with no other referents is
    /// freed on its next handle release.
    void evict(const std::filesystem::path& nif_path);
    void evict_unused();

private:
    ModelHandle load_or_reload(
        const std::filesystem::path& nif_path,
        const std::vector<std::filesystem::path>& texture_search_paths,
        const std::vector<TextureReplacement>& texture_replacements,
        const std::vector<DecalRequest>& decals,
        float scale, bool geosphere, bool interior,
        const std::vector<std::filesystem::path>& sibling_overlay_dirs,
        bool reload, ReloadReport* report, ModelHandle previous);

    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace assets
