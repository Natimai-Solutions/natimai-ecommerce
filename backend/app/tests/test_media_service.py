"""Image re-encoding for public media: formats, sizes, metadata, orientation."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app.core.errors import AppError
from app.features.media.service import encode_variants, validate_kind


def _image_bytes(
    size: tuple[int, int],
    fmt: str,
    *,
    mode: str = "RGB",
    exif: Image.Exif | None = None,
) -> bytes:
    image = Image.new(
        mode, size, (200, 80, 20, 128) if mode == "RGBA" else (200, 80, 20)
    )
    buffer = io.BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def test_large_jpeg_gives_three_webp_widths() -> None:
    variants = encode_variants(_image_bytes((2400, 1200), "JPEG"))
    assert [v.width for v in variants] == [480, 960, 1600]
    assert [v.height for v in variants] == [240, 480, 800]
    for variant in variants:
        with Image.open(io.BytesIO(variant.data)) as decoded:
            assert decoded.format == "WEBP"
            assert decoded.size == (variant.width, variant.height)


def test_small_image_is_never_upscaled() -> None:
    variants = encode_variants(_image_bytes((300, 200), "PNG"))
    assert [(v.width, v.height) for v in variants] == [(300, 200)]


def test_metadata_is_dropped_and_orientation_applied() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90° clockwise to display
    exif[0x010F] = "CameraMaker"  # Make — must not survive the re-encoding
    variants = encode_variants(_image_bytes((1000, 500), "JPEG", exif=exif))
    largest = variants[-1]
    # Portrait once the EXIF orientation is applied.
    assert (largest.width, largest.height) == (500, 1000)
    with Image.open(io.BytesIO(largest.data)) as decoded:
        assert not decoded.getexif()
        assert "exif" not in decoded.info


def test_large_jpeg_is_decoded_reduced_yet_full_width() -> None:
    """A JPEG is decoded at 1/2, 1/4 or 1/8 when that still covers the
    largest width (memory): the widths produced are exact all the same."""
    variants = encode_variants(_image_bytes((7000, 3500), "JPEG"))
    assert [(v.width, v.height) for v in variants] == [
        (480, 240),
        (960, 480),
        (1600, 800),
    ]


def test_quarter_turned_large_jpeg_keeps_its_full_width() -> None:
    """Rotated by its EXIF orientation, the stored height becomes the width:
    the reduced decoding must still cover 1600 px on that side."""
    exif = Image.Exif()
    exif[0x0112] = 6
    variants = encode_variants(_image_bytes((6000, 2000), "JPEG", exif=exif))
    assert [(v.width, v.height) for v in variants] == [
        (480, 1440),
        (960, 2880),
        (1600, 4800),
    ]


def test_grayscale_and_cmyk_jpegs_come_out_in_colour() -> None:
    for mode in ("L", "CMYK"):
        buffer = io.BytesIO()
        Image.new(mode, (2000, 1000)).save(buffer, format="JPEG")
        variants = encode_variants(buffer.getvalue())
        assert variants[-1].width == 1600
        with Image.open(io.BytesIO(variants[-1].data)) as decoded:
            assert decoded.mode == "RGB"


def test_heights_keep_the_original_ratio() -> None:
    """Each height from the original size: neither the reduced decoding nor
    the chain of resizes shifts it by a pixel."""
    for size, fmt in (((4502, 1043), "JPEG"), ((8458, 975), "PNG")):
        variants = encode_variants(_image_bytes(size, fmt))
        assert [(v.width, v.height) for v in variants] == [
            (w, round(size[1] * w / size[0])) for w in (480, 960, 1600)
        ]


def test_phone_jpeg_with_extra_frames_is_accepted() -> None:
    """A phone photo with a depth map or preview frame (MPO) is a JPEG."""
    buffer = io.BytesIO()
    frames = [Image.new("RGB", (2000, 1500), (10, 20, 30)) for _ in range(2)]
    frames[0].save(buffer, format="MPO", save_all=True, append_images=frames[1:])
    with Image.open(io.BytesIO(buffer.getvalue())) as probe:
        assert probe.format == "MPO"
    variants = encode_variants(buffer.getvalue())
    assert (variants[-1].width, variants[-1].height) == (1600, 1200)


def test_avif_is_accepted() -> None:
    """Some suppliers publish their pictures in AVIF."""
    variants = encode_variants(_image_bytes((2000, 1000), "AVIF"))
    assert [(v.width, v.height) for v in variants][-1] == (1600, 800)
    with Image.open(io.BytesIO(variants[-1].data)) as decoded:
        assert decoded.format == "WEBP"


def test_transparency_is_kept() -> None:
    variants = encode_variants(_image_bytes((600, 600), "PNG", mode="RGBA"))
    with Image.open(io.BytesIO(variants[-1].data)) as decoded:
        assert decoded.mode == "RGBA"


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b"not an image at all", "media.invalid"),
        (_image_bytes((50, 50), "GIF", mode="P"), "media.format"),
        (_image_bytes((50, 50), "BMP"), "media.format"),
    ],
)
def test_refused_inputs(payload: bytes, code: str) -> None:
    with pytest.raises(AppError) as refused:
        encode_variants(payload)
    assert refused.value.code == code
    assert refused.value.status_code == 400


def test_pixel_bomb_is_refused_before_decoding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.features.media.service.MAX_PIXELS", 10_000)
    with pytest.raises(AppError) as refused:
        encode_variants(_image_bytes((200, 200), "PNG"))
    assert refused.value.code == "media.too_many_pixels"


def test_unknown_kind_is_refused() -> None:
    assert validate_kind("homepage") == "homepage"
    with pytest.raises(AppError):
        validate_kind("homepgae")
