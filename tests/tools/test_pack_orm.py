import pytest
from PIL import Image

from tools.textures import pack_orm


def _save(path, size, rgb):
    Image.new("RGBA", size, rgb + (255,)).save(path)


def _px(path):
    return Image.open(path).convert("RGB").getpixel((0, 0))


# 3x2, every pixel distinct and every channel distinct from the others: a
# flipped row order, swapped axes or the wrong source channel all change the
# packed bytes.
_W, _H = 3, 2


def _save_asym(path, red_values):
    """Save a 3x2 RGBA image whose red channel is `red_values` (row-major);
    green and blue carry different, decoy values."""
    img = Image.new("RGBA", (_W, _H))
    img.putdata([(r, (r + 77) % 256, (r + 151) % 256, 255) for r in red_values])
    img.save(path)


_ROUGH_RED = [10, 20, 30, 40, 50, 60]
_METAL_RED = [200, 190, 180, 170, 160, 150]


def test_packs_red_channels_into_g_and_b(tmp_path):
    _save_asym(tmp_path / "x_rough.tga", _ROUGH_RED)
    _save_asym(tmp_path / "x_metal.tga", _METAL_RED)
    out = pack_orm.pack_folder(tmp_path)
    assert out == [tmp_path / "x_orm.tga"]
    img = Image.open(out[0])
    assert img.size == (_W, _H)
    r, g, b = img.convert("RGB").split()
    assert r.tobytes() == bytes([255] * (_W * _H))
    assert g.tobytes() == bytes(_ROUGH_RED)
    assert b.tobytes() == bytes(_METAL_RED)


def test_output_is_rle_compressed(tmp_path):
    _save_asym(tmp_path / "x_rough.tga", _ROUGH_RED)
    out = pack_orm.pack_folder(tmp_path)
    assert Image.open(out[0]).info.get("compression") == "tga_rle"


def test_rough_only_packs_metal_zero(tmp_path):
    _save(tmp_path / "x_rough.tga", (4, 4), (90, 0, 0))
    out = pack_orm.pack_folder(tmp_path)
    assert _px(out[0]) == (255, 90, 0)


def test_metal_only_packs_rough_255(tmp_path):
    _save(tmp_path / "x_metal.tga", (4, 4), (30, 0, 0))
    out = pack_orm.pack_folder(tmp_path)
    assert _px(out[0]) == (255, 255, 30)


def test_existing_orm_is_never_overwritten(tmp_path):
    _save(tmp_path / "x_orm.tga", (4, 4), (7, 8, 9))
    _save(tmp_path / "x_rough.tga", (4, 4), (90, 0, 0))
    before = (tmp_path / "x_orm.tga").read_bytes()
    assert pack_orm.pack_folder(tmp_path) == []
    assert (tmp_path / "x_orm.tga").read_bytes() == before


def test_size_mismatch_raises_naming_the_stem(tmp_path):
    _save(tmp_path / "x_rough.tga", (4, 4), (1, 1, 1))
    _save(tmp_path / "x_metal.tga", (8, 8), (1, 1, 1))
    with pytest.raises(ValueError, match="^x: "):
        pack_orm.pack_folder(tmp_path)


def test_size_mismatch_writes_nothing_for_any_stem(tmp_path):
    _save(tmp_path / "a_rough.tga", (4, 4), (1, 1, 1))
    _save(tmp_path / "b_rough.tga", (4, 4), (1, 1, 1))
    _save(tmp_path / "b_metal.tga", (8, 8), (1, 1, 1))
    with pytest.raises(ValueError, match="^b: "):
        pack_orm.pack_folder(tmp_path)
    assert not (tmp_path / "a_orm.tga").exists()
    assert not (tmp_path / "b_orm.tga").exists()


def test_stem_with_space_and_upper_ext(tmp_path):
    _save(tmp_path / "Map 16_rough.TGA", (4, 4), (50, 0, 0))
    out = pack_orm.pack_folder(tmp_path)
    assert [p.name for p in out] == ["Map 16_orm.tga"]


def test_output_is_24_bit_rgb_same_size(tmp_path):
    _save(tmp_path / "x_rough.tga", (6, 3), (50, 0, 0))
    out = pack_orm.pack_folder(tmp_path)
    img = Image.open(out[0])
    assert img.mode == "RGB"
    assert img.size == (6, 3)


def test_verify_true_after_pack_false_after_tamper(tmp_path):
    rough, metal = tmp_path / "x_rough.tga", tmp_path / "x_metal.tga"
    _save_asym(rough, _ROUGH_RED)
    _save_asym(metal, _METAL_RED)
    orm = pack_orm.pack_folder(tmp_path)[0]
    assert pack_orm.verify(orm, rough, metal)
    # Same pixels, rows swapped: verify compares whole channels in order.
    flipped = Image.open(orm).convert("RGB").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    flipped.save(orm)
    assert not pack_orm.verify(orm, rough, metal)


def _snapshot(folder):
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


def test_cli_pack_exits_zero_and_writes_the_orm(tmp_path, capsys):
    _save_asym(tmp_path / "x_rough.tga", _ROUGH_RED)
    assert pack_orm._main([str(tmp_path)]) == 0
    assert (tmp_path / "x_orm.tga").exists()
    assert "x: wrote x_orm.tga" in capsys.readouterr().out


def test_cli_verify_only_on_a_good_folder_exits_zero_and_writes_nothing(tmp_path):
    _save_asym(tmp_path / "x_rough.tga", _ROUGH_RED)
    _save_asym(tmp_path / "x_metal.tga", _METAL_RED)
    pack_orm.pack_folder(tmp_path)
    before = _snapshot(tmp_path)
    assert pack_orm._main([str(tmp_path), "--verify-only"]) == 0
    assert _snapshot(tmp_path) == before


def test_cli_verify_only_after_tamper_exits_one(tmp_path):
    _save_asym(tmp_path / "x_rough.tga", _ROUGH_RED)
    _save_asym(tmp_path / "x_metal.tga", _METAL_RED)
    orm = pack_orm.pack_folder(tmp_path)[0]
    Image.new("RGB", (_W, _H), (255, 41, 200)).save(orm)
    assert pack_orm._main([str(tmp_path), "--verify-only"]) == 1
