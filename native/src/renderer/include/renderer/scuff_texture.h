// native/src/renderer/include/renderer/scuff_texture.h
#pragma once

namespace renderer {

/// The collision-scuff normal map: a tiling crumpled-sheet-metal tangent-space
/// normal map (OpenGL +Y green) at <project assets>/textures/scuff_normal.tga
/// (uncompressed 24-bit; the decoder is TGA-only). opaque.frag's apply_scuffs samples it in each scuff's own slip
/// frame on texture unit 7, so every scuff is a differently placed, rotated
/// patch of the same sheet.
///
/// Lazily loaded once per GL session on first use; returns the GL texture id,
/// or 0 when the file is absent or undecodable (logged once) -- the shader
/// then draws the scuff's albedo terms with no relief rather than nothing.
unsigned int ensure_scuff_normal_texture();

/// Load the map ahead of the first scuff drawn (boot; perf-register P-11).
/// No GL: decodes on the calling thread and pushes the upload onto the GPU
/// queue, which the render thread's next drain runs (render-thread spec §4).
/// A reset_scuff_normal_texture() before that drain drops the upload.
void prewarm_scuff_normal_texture();

/// The texture id loaded so far, or 0; never loads (test seam).
unsigned int scuff_normal_texture_id();

/// Release the texture while its GL context is still current (host shutdown)
/// and forget the load attempt, so the next session reloads. A fresh context
/// reuses GL ids from 1, so a stale id leaking into it binds something else
/// entirely.
void reset_scuff_normal_texture();

/// Test seam: serve `id` from ensure_scuff_normal_texture() instead of the
/// file (0 clears). The caller keeps ownership of `id`.
void set_scuff_normal_texture_override(unsigned int id);

}  // namespace renderer
