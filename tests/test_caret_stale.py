"""Exercise the wire sink with real JPEG encoding and no OS input."""

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from freefall.commands import parse_line
from freefall.config import Config
from freefall.server.dispatch import WireSink, stale
from freefall.server.session import Session
from freefall.types import Frame


def shot(image, quality=70, **meta):
    buf = BytesIO()
    image.save(buf, "JPEG", quality=quality)
    return Frame(buf.getvalue(), *image.size, t=-3, meta=meta)


def cell():
    image = Image.new("RGB", (96, 96), "white")
    for y in (46, 50):
        ImageDraw.Draw(image).line((36, y, 44, y), fill="black")
    return image


def dispatch(before, after, *, refused, click="click 48 48"):
    session = Session(Config(), ws=object())
    try:
        session.cmd_id = "click"
        session.label = AsyncMock()
        session.request = AsyncMock(return_value={"ok": True, "observed": {"via": "dry-run"}})
        session.ring.push(before)
        session.ring.push(after)
        result = asyncio.run(WireSink(session).execute(parse_line(click), before))
        if refused:
            session.request.assert_not_awaited()
            assert result.error == "stale_target"
            assert result.via == "none" and result.input_emitted is False and result.pre_dispatch_refusal is True
        else:
            session.request.assert_awaited_once()
            assert result.error is None
    finally:
        session.tasks.close()


@pytest.mark.parametrize("width", [1, 2])
@pytest.mark.parametrize("color", ["black", "#1271ef"])
@pytest.mark.parametrize("height", [14, 20])
def test_blink_next_to_formula_survives_jpeg_in_both_directions(width, color, height):
    base = cell()
    ink = base.copy()
    ImageDraw.Draw(ink).rectangle((47, 48 - height // 2, 46 + width, 47 + height // 2), fill=color)
    off, on = shot(base), shot(ink)
    dispatch(off, on, refused=False)
    dispatch(on, off, refused=False)
    dispatch(off, shot(Image.open(BytesIO(on.jpeg))), refused=False)
    assert stale(parse_line("drag 42 48 56 48"), off, on, 0)


def test_caret_cannot_hide_a_highlight():
    before = cell()
    after = Image.new("RGB", before.size, "#ebf4fe")
    draw = ImageDraw.Draw(after)
    for y in (46, 50):
        draw.line((36, y, 44, y), fill="black")
    draw.line((47, 38, 47, 57), fill="black")
    dispatch(shot(before), shot(after), refused=True)


def test_recompressed_flat_cell():
    base = Image.new("RGB", (96, 96), (240, 240, 240))
    before = shot(base, quality=85)
    after = shot(Image.open(BytesIO(before.jpeg)))
    assert Image.open(BytesIO(before.jpeg)).getpixel((48, 48)) != Image.open(BytesIO(after.jpeg)).getpixel((48, 48))
    dispatch(before, after, refused=False)


@pytest.mark.parametrize("change", ["text", "button", "highlight", "dialog", "scroll", "move", "rule", "dot", "mixed"])
def test_real_change_is_refused_before_dispatch(change):
    before = cell()
    after = before.copy()
    draw = ImageDraw.Draw(after)
    if change == "text":
        draw.text((44, 42), "A", fill="black")
    elif change == "button":
        draw.rounded_rectangle((40, 42, 65, 54), radius=3, fill="blue")
    elif change == "highlight":
        draw.rectangle((32, 36, 72, 60), fill="#eff5ff")
    elif change == "dialog":
        draw.rectangle((12, 12, 87, 87), fill="gray")
    elif change in ("scroll", "move"):
        after = Image.new("RGB", before.size, "white")
        after.paste(before, (0, 18) if change == "scroll" else (6, 0))
    elif change == "rule":
        draw.line((48, 0, 48, 95), fill="black")
    elif change == "dot":
        draw.point((48, 48), fill="black")
    else:
        draw.line((47, 38, 47, 57), fill="black")
        draw.line((52, 40, 52, 55), fill="black")
    dispatch(shot(before), shot(after), refused=True)


@pytest.mark.parametrize("change", ["resolution", "display", "scale", "region", "windows"])
def test_mapping_or_window_change_with_identical_content(change):
    meta = dict(display=1, scale=1, region=[0, 0, 96, 96], windows=1)
    before = shot(cell(), **meta)
    if change == "resolution":
        after = shot(cell().resize((192, 192)), **meta)
    else:
        meta[change] = [12, 0, 96, 96] if change == "region" else 2
        after = shot(cell(), **meta)
    assert stale(parse_line("click 48 48"), before, after, before.t + 0.1)
    dispatch(before, after, refused=True)


@pytest.mark.parametrize("change", ["badge", "icon", "text"])
def test_remote_blink_does_not_mask_faint_controls(change):
    before = Image.new("RGB", (96, 96), "white")
    after = before.copy()
    draw = ImageDraw.Draw(after)
    draw.line((33, 38, 33, 57), fill="black")
    if change == "text":
        draw.text((45, 42), "ok", fill="#d2d2d2")
    else:
        draw.rectangle((47, 46, 51, 50), fill="#ffffb8" if change == "badge" else "#c3dcff")
    dispatch(shot(before), shot(after), refused=True)


@pytest.mark.parametrize("point", ["0 0", "0 48", "48 0", "95 95"])
def test_edge_click_does_not_dilute_mean_with_padding(point):
    before = Image.new("RGB", (96, 96), "white")
    after = Image.new("RGB", before.size, "#fcfcfc")
    dispatch(shot(before), shot(after), refused=True, click=f"click {point}")


@pytest.mark.parametrize("change", ["caret", "text", "button", "icon"])
def test_bilinear_retina_click(change):
    # Same source rectangles and pixel-centre mapping as CaretStaleTests.
    source = Image.new("RGB", (1512, 945), "white")
    draw = ImageDraw.Draw(source)
    draw.rectangle((757, 463, 758, 485), fill="black")
    if change == "text":
        draw.rectangle((753, 463, 762, 465), fill="black")
    elif change == "button":
        draw.rectangle((753, 463, 762, 485), fill="black")
    elif change == "icon":
        draw.rectangle((763, 471, 766, 477), fill="#c3dcff")
    scale = 1512 / 1280
    after = source.transform((1280, 800), Image.Transform.AFFINE, (scale, 0, 0, 0, scale, 0), Image.Resampling.BILINEAR)
    if change == "caret":
        assert [255 - after.getpixel((x, 402))[0] for x in range(640, 643)] == [24, 255, 140]
    off, on = shot(Image.new("RGB", after.size, "white")), shot(after)
    for first, second in ((off, on), (on, off)):
        dispatch(first, second, refused=change != "caret", click="click 642 402")
