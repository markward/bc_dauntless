# Bridge Editor: Refresh

Date: 2026-12-14. Status: built and tested headless; ⚠️ not yet seen in game.

## What it is for

Mark paints bridge texture maps (albedo TGAs and their `_orm`, `_normal`,
`_emissive`, `_emissive_y/_r/_s` siblings) in another program. Before this
he had to restart the game to see each change. **Refresh**, a button in the
Bridge Editor's top bar after Revert, reads the bridge's files from disk
again while the editor stays open.

## What it does

- Builds the bridge model again from the files on disk: the NIF, its mesh
  fix, every albedo (flipbook frames and mesh-fix texture swaps included)
  and every sibling map.
- New files count. A sibling map that did not exist when the bridge loaded
  appears; one that was deleted stops being used.
- A new `<stem>.json` Lottie panel is picked up too, with what a fresh load
  does for it (the flipbook and the static `_emissive*` maps of that panel
  are set aside). Existing Lottie files are read again, as Developer Options
  → Lighting → Reload Bridge Panels does.
- The editor's session is kept: the selection (found again by block + name),
  the tab, the fly camera, the previewed state, the document with its
  unsaved edits, and the undo steps. The document is pushed again, so
  materials, glow, lights and projections apply to the refreshed bridge.
  Nothing is written to disk.
- Every reflection probe is captured again. A projecting spot reads the
  refreshed texture on the next frame (it looks the texture up per frame).
- A file that is found but does not decode (a half-written export) keeps the
  texture that file last decoded to, and is named in the status line. If it
  never decoded, the load's usual fallback applies: the checkerboard for an
  albedo, no map for a sibling. The other files still refresh.
- The status line says how many textures the bridge now has, and which
  files could not be read.

## Mechanism: reload the whole model, swap it in under the same handle

Two ways were weighed.

**A. Rebuild the texture set of the loaded model in place.** The loaded
model is shared as `const` between the main thread, the packets in flight
and the render thread. Changing its texture list and material stages in
place would need every one of those readers to be excluded, and the loader's
texture, sibling, Lottie and flipbook logic to be re-runnable against an
existing model. That is new machinery in the part of the code where a
mistake is a crash on the render thread.

**B. Load the model again through the normal loader and swap it in** (chosen).
`AssetCache::reload` runs the same `build_model` a first load runs, so there
is one implementation of the texture and sibling rules and nothing to keep
in step. The new model replaces the old one behind the SAME model handle
(`g_loaded_models[h - 1].handle`), so the instance, the lighting data keyed
by handle and mesh index (overrides, glow, spots, projections, the editor's
highlight) and the Python side's handle all carry over. The render thread
never sees a half-built model: each frame packet holds its models by shared
ownership, so frames in flight finish with the old model and the next packet
carries the new one.

Flow:

1. The page sends `bridge-emitters/refresh`; `BridgeEmittersPanel._refresh`
   calls `host_io.reload_bridge_model(iid)`.
2. The binding (main thread) finds the instance's model and the arguments it
   was loaded with (kept for interior loads only), and calls
   `AssetCache::reload`. The cache forgets its directory listings (a cached
   listing would still name a deleted file), builds the model, and replaces
   its entry. CPU decode happens here; the GL uploads are queued for the
   render thread exactly as for a first load.
3. The binding swaps the model handle's model and posts
   `BridgePass::model_reloaded(handle)` to the render thread (`render_post`):
   cached boxes for the handle are dropped, Lottie panels look for their
   files again, and every probe is requested again.
4. The old model is freed when the last packet that drew it retires; its GL
   objects go through the usual deferred release.
5. Python reads the model identity again (which maps each mesh has),
   `BridgeRuntime.model_reloaded()` does the same for the production runtime
   and forgets its measured mesh frames, and the panel pushes its document.

Keeping a texture when its file no longer decodes: an interior model records
which file each of its textures came from (`Model::texture_files`). On a
reload, a file that fails to decode takes the previous model's texture for
the same file through `Texture::share()`, a second owner of the same GL
texture; the GL object is deleted when the last owner dies.

## Production

The editor is only built under `--developer`, and only its Refresh calls the
binding. Nothing runs per frame. The two things every bridge load now
carries are small: the file-to-texture table on interior models, and a copy
of the load arguments beside an interior model's handle.

## Known limits

- Officers and other characters on the bridge are separate models: not
  refreshed. Comm sets and the viewscreen model are not refreshed either.
- The refresh runs on the main thread and the game stops for as long as a
  bridge load takes. ⚠️ Not measured on a real bridge.
- A changed mesh fix is read again, but the editor assumes shapes keep their
  block and name. A fix that removes the selected shape deselects it.
- Replacing the NIF itself while the editor is open is not supported: the
  lighting file is found by the NIF's content hash, and the open document
  still belongs to the old one. Restart instead.
- The lighting file on disk is not read again; Revert does that.
- A `_specular` sibling that does not decode is skipped silently, as at a
  first load, and is not named.
- The bar grew by one button; its width (and the rectangle the editor treats
  as "over the bar") went from 560 to 640 CSS px. ⚠️ Not checked on screen.

## Tests

- `native/tests/assets/cpu/cache_reload_test.cc`: the cube fixture in a temp
  directory; rewritten albedo, sibling and flipbook frame, a new `_orm`, a
  deleted `_emissive`, files that do not decode, a mesh fix and a Lottie file
  added after the load, and that the cache lets go of the replaced model.
- `native/tests/renderer/bridge_pbr_frame_test.cc`: a reloaded model
  recaptures every probe.
- `tests/host/test_bridge_editor_bindings.py`: the binding end to end on the
  cube (same instance, same handle, new maps reported).
- `tests/unit/test_bridge_emitters_panel.py`, `tests/unit/test_bridge_runtime.py`,
  `tests/ui/test_bridge_emitters_js.py`: the session survives, the document
  is pushed after the reload, the status line, the button.
