import pytest
from PIL import Image

from tools.textures import pack_orm


def _save(path, size, rgb):
    Image.new("RGBA", size, rgb + (255,)).save(path)


def _px(path):
    return Image.open(path).convert("RGB").getpixel((0, 0))


def test_packs_red_channels_into_g_and_b(tmp_path):
    _save(tmp_path / "x_rough.tga", (4, 4), (40, 41, 42))
    _save(tmp_path / "x_metal.tga", (4, 4), (200, 1, 2))
    out = pack_orm.pack_folder(tmp_path)
    assert out == [tmp_path / "x_orm.tga"]
    assert _px(out[0]) == (255, 40, 200)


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
    with pytest.raises(ValueError, match="x"):
        pack_orm.pack_folder(tmp_path)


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
    _save(rough, (4, 4), (40, 0, 0))
    _save(metal, (4, 4), (200, 0, 0))
    orm = pack_orm.pack_folder(tmp_path)[0]
    assert pack_orm.verify(orm, rough, metal)
    Image.new("RGB", (4, 4), (255, 41, 200)).save(orm)
    assert not pack_orm.verify(orm, rough, metal)
