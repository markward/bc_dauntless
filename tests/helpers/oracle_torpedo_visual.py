"""FROZEN ORACLE: the deleted Python torpedo visual record (C runtime phase 2
Task 20 slice 20-I2a; Ruling T20-9 I2-3).

native_combat._WHITE / DEFAULT_TORPEDO_VISUAL / _color_tuple /
_resolve_game_texture / _torp_visual_record / torpedo_visual_changed, copied
verbatim from engine/appc/native_combat.py at the commit that deleted them
(5340a47e1's text). The record is C now: native/src/host/torpedoes_native.cc
THE VISUAL RECORD (visual_record, color_tuple, resolve_texture; the bare
torpedo's record is one C-held tuple, `_dauntless_host.torpedo_default_visual()`),
and Torpedo.CreateTorpedoModel / CreateDisruptorModel cache it through the C
visual_changed. This copy is the REFERENCE the differential compares the C
with (tests/host/test_native_torpedo_feed.py, tests/unit/
test_torpedo_visual_record_native.py) and the colour rule the render marshal
tests expect. Never edit it to match the C; the C changes to match this.
torpedo_visual_changed's last line calls the C push binding, as it did.
"""
import _dauntless_host as _h


# The visual record of a torpedo no Create*Model ran on: what
# _torp_visual_record makes of Torpedo.__init__'s defaults (no textures, so
# _resolve_game_texture's "" with no path lookup; every colour None, so
# _color_tuple's white; every size 0), set by Torpedo.__init__ as its
# `_vis_native` so every torpedo has a record from birth (pushed at row-add;
# Create*Model replaces it). Pinned against _torp_visual_record by
# tests/host/test_native_torpedo_feed.py.
_WHITE = (1.0, 1.0, 1.0, 1.0)
DEFAULT_TORPEDO_VISUAL = (
    "", "", "", _WHITE, _WHITE, _WHITE, _WHITE, _WHITE,
    0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0,
    False, 0.0, 0.0, 0.0)


def _color_tuple(color):
    """TGColorA → (r, g, b, a) tuple, or white when None."""
    if color is None:
        return (1.0, 1.0, 1.0, 1.0)
    # TGColorA in our shim has GetRed/Green/Blue/Alpha or r/g/b/a attrs.
    for attr_set in (("r", "g", "b", "a"),
                     ("GetRed", "GetGreen", "GetBlue", "GetAlpha")):
        try:
            vals = []
            for a in attr_set:
                v = getattr(color, a)
                vals.append(v() if callable(v) else v)
            return tuple(float(v) for v in vals)
        except Exception:
            continue
    return (1.0, 1.0, 1.0, 1.0)


def _resolve_game_texture(path: str) -> str:
    """SDK projectile scripts reference textures by 'data/Textures/...' which
    in BC means relative-to-game-root.  Absolutise against the configured
    game root (engine.paths.game_asset, read at use) so the renderer's
    ifstream resolves regardless of where the BC install actually lives."""
    if not path:
        return ""
    from engine import paths
    return str(paths.game_asset(path))


def _torp_visual_record(t):
    """The static visual record of `t` (`_vis_native`; the 21-tuple
    `combat_torp_set_visual` takes, minus `_id`): everything the native
    torpedo feed (torpedo_feed.h) draws from a torpedo that is not per-frame
    state, colours UNDIMMED (the feed dims them by TORPEDO_BRIGHTNESS),
    textures resolved now. Raises whatever those reads raise."""
    return (
        _resolve_game_texture(t._core_texture),
        _resolve_game_texture(t._glow_texture),
        _resolve_game_texture(t._flares_texture),
        _color_tuple(t._core_color),
        _color_tuple(t._glow_color),
        _color_tuple(t._flares_color),
        _color_tuple(t._shell_color),
        _color_tuple(t._bolt_core_color),
        t._core_size_a, t._core_size_b,
        t._glow_size_a, t._glow_size_b, t._glow_size_c,
        t._num_flares, t._flares_size_a, t._flares_size_b,
        # (id slots in here)
        bool(t._is_disruptor), float(t._bolt_length),
        float(t._bolt_width),
        max(t._glow_size_a, t._glow_size_b),
    )


def torpedo_visual_changed(t) -> None:
    """`CreateTorpedoModel` / `CreateDisruptorModel` ran: cache the static
    visual record on `t` (`_vis_native`, _torp_visual_record; textures
    resolved now, a recorded departure: at creation, not per frame) and push
    it if the torpedo already has a row. Cached whatever the mirror, so a
    mirror made live with the torpedo in flight still finds it (controller
    ruling, Task 2 review). A torpedo created BEFORE its row exists (the SDK
    order: model, then `register`) is pushed by the C row-add (torpedoes_native
    .h THE REGISTRY) and at every rebuild. Before any model the record is DEFAULT_TORPEDO_VISUAL
    (set by Torpedo.__init__)."""
    d = t.__dict__
    d.pop("_vis_native", None)
    try:
        d["_vis_native"] = _torp_visual_record(t)
    except Exception:
        pass            # unreadable: no record; the push below clears the row's
    _h.torpedo_row_push_visual(t)
