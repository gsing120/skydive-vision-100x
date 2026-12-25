"""Perceptual verification: noise-tolerant target patches, automatic FrameRing
ambient-motion masking, optical scroll-direction verification, and ambient-immune
settle / instant-scroll checks."""

from __future__ import annotations

import asyncio
from io import BytesIO

from PIL import Image, ImageDraw

from freefall.capture.verify import (
    ambient_tile_mask,
    meaningful_change,
    patch_changed,
    verify_scroll,
)
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.server.dispatch import stale
from freefall.server.session import HEADER
from freefall.types import Frame
from test_brain import DISPLAY, _live
from test_server import ack, client, send, until


def _jpeg(im: Image.Image, quality: int = 70) -> bytes:
    buf = BytesIO()
    im.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _make_document(
    *,
    width: int = 480,
    height: int = 360,
    scroll_y: int = 0,
    scroll_x: int = 0,
    banner_tick: int | None = None,
    extra_label: str = "",
) -> Image.Image:
    """Render a deterministic textured page with horizontal bands/blocks so
    optical translation has clear signal, plus an optional animated bottom banner."""
    im = Image.new("RGB", (width, height), (242, 242, 244))
    d = ImageDraw.Draw(im)
    # Draw distinct textured cards spaced vertically and horizontally.
    for idx in range(-4, 16):
        y = idx * 48 - scroll_y
        if -48 < y < height:
            # Distinct luminance & horizontal width per row so shifts are unambiguous.
            shade = 35 + ((idx * 37) % 130)
            bar_w = 120 + ((idx * 53) % 240)
            x0 = 24 - scroll_x
            d.rectangle((x0, y + 6, x0 + bar_w, y + 32), fill=(shade, (shade + 40) % 200, 180))
            d.rectangle((x0 + bar_w + 14, y + 10, x0 + bar_w + 54, y + 28), fill=(210, 90, 60))
    if extra_label:
        d.rectangle((40, 140, 220, 176), fill=(25, 110, 220))
        d.text((52, 152), extra_label, fill=(255, 255, 255))
    if banner_tick is not None:
        by = height - 56
        d.rectangle((0, by, width, height), fill=(25, 28, 36))
        bar_x = (banner_tick * 67) % max(1, width - 80)
        d.rectangle((bar_x, by + 6, bar_x + 80, by + 22), fill=(255, 180, 20))
        d.rectangle((0, by + 30, ((banner_tick * 43) % width), by + 48), fill=(60, 210, 140))
    return im


def _frame(seq: int, im: Image.Image, t: float, *, quality: int = 70, changed: bool = True) -> Frame:
    f = Frame(_jpeg(im, quality=quality), im.width, im.height, t, display=DISPLAY, changed=changed)
    f.seq = seq
    return f


# ------------------------------------------------ noise-tolerant patch & stale


def test_patch_changed_tolerates_jpeg_recompression_and_1px_caret():
    base = _make_document()
    recompressed = _jpeg(base, quality=88)
    base_bytes = _jpeg(base, quality=65)
    assert base_bytes != recompressed  # raw bytes differ!

    # Same target box across different JPEG compression quality: not stale.
    box = (90, 90, 107, 107)
    res = patch_changed(base_bytes, recompressed, box)
    assert not res.changed, res

    # A 1px blinking caret inside the 17x17 target patch (~4% of pixels): not stale.
    with_caret = base.copy()
    d = ImageDraw.Draw(with_caret)
    d.line((98, 92, 98, 103), fill=(0, 0, 0), width=1)
    caret_res = patch_changed(base, with_caret, box)
    assert not caret_res.changed, caret_res

    # Real occlusion (dialog/color swap over the target): stale.
    occluded = base.copy()
    ImageDraw.Draw(occluded).rectangle((80, 80, 120, 120), fill=(220, 30, 30))
    occ_res = patch_changed(base, occluded, box)
    assert occ_res.changed and occ_res.mad > 20, occ_res


def test_stale_tolerates_jpeg_jitter_and_catches_real_target_occlusion():
    base = _make_document()
    old = _frame(1, base, 10.0, quality=65)
    jitter = _frame(2, base, 12.0, quality=88)
    cmd = parse_line("click 100 100")

    # Different JPEG bytes after the 1.5s grace window, but visually identical target patch.
    assert old.jpeg != jitter.jpeg
    assert not stale(cmd, old, jitter, 12.0)

    # Now paint a modal over (100, 100): must report stale after 1.5s grace window.
    occluded = base.copy()
    ImageDraw.Draw(occluded).rectangle((60, 60, 160, 160), fill=(200, 20, 20))
    latest = _frame(3, occluded, 12.0)
    assert not stale(cmd, old, latest, 11.0)  # inside 1.5s grace window contract
    assert stale(cmd, old, latest, 12.0)


def test_perceptual_helpers_handle_undecodable_mock_frames():
    a = Frame(b"\xff\xd8\x01", 128, 96, 1.0, changed=True)
    b = Frame(b"\xff\xd8\x02", 128, 96, 2.0, changed=True)
    assert patch_changed(a, a, (0, 0, 16, 16)).changed is False
    assert patch_changed(a, b, (0, 0, 16, 16)).changed is True
    assert meaningful_change(a, b).changed is True
    assert meaningful_change(a, b).reason == "undecodable_fallback"
    assert verify_scroll(a, b, dy=120).moved is True


# ----------------------------------------- ambient masking & meaningful_change


def test_ambient_banner_only_ticks_are_not_meaningful_changes():
    f1 = _frame(1, _make_document(banner_tick=1), 1.0)
    f2 = _frame(2, _make_document(banner_tick=2), 1.25)
    f3 = _frame(3, _make_document(banner_tick=3), 1.50)
    f4_banner_only = _frame(4, _make_document(banner_tick=4), 1.75)
    f5_real_ui = _frame(5, _make_document(banner_tick=5, extra_label="Saved"), 2.0)

    ambient = ambient_tile_mask([f1, f2, f3], frame_size=(480, 360))
    assert len(ambient) > 0 and len(ambient) < 60

    chg_ambient = meaningful_change(f3, f4_banner_only, baseline_frames=[f1, f2, f3])
    assert not chg_ambient.changed and chg_ambient.reason == "ambient_only", chg_ambient

    chg_real = meaningful_change(f3, f5_real_ui, baseline_frames=[f1, f2, f3])
    assert chg_real.changed and chg_real.reason == "non_ambient_change", chg_real


def test_whole_screen_transition_in_baseline_does_not_poison_ambient_mask():
    # Tab switch from white -> dark document right before the action (>60% tiles changed).
    tab_a = _frame(1, Image.new("RGB", (480, 360), (255, 255, 255)), 1.0)
    tab_b = _frame(2, _make_document(scroll_y=0), 1.2)
    ambient = ambient_tile_mask([tab_a, tab_b], frame_size=(480, 360))
    assert ambient == set()

    # Subsequent change is still detected cleanly.
    tab_b_scrolled = _frame(3, _make_document(scroll_y=60), 1.5)
    assert meaningful_change(tab_b, tab_b_scrolled, baseline_frames=[tab_a, tab_b]).changed


def test_meaningful_change_detects_isoluminant_color_transitions():
    """Red (255,0,0) and HTML green (0,128,0) have nearly identical grayscale
    luma (~76 vs ~75); RGB per-channel diff must still flag the change."""
    red = _frame(1, Image.new("RGB", (128, 96), "red"), 1.0)
    green = _frame(2, Image.new("RGB", (128, 96), "green"), 1.2)
    chg = meaningful_change(red, green)
    assert chg.changed and chg.non_ambient_mad > 100, chg


# ------------------------------------------ optical scroll verification


def test_verify_scroll_detects_vertical_and_horizontal_optical_shift():
    before = _frame(1, _make_document(scroll_y=0), 1.0)
    down = _frame(2, _make_document(scroll_y=60), 1.2)
    up = _frame(3, _make_document(scroll_y=-60), 1.4)

    res_down = verify_scroll(before, down, dy=240)
    assert res_down.moved and res_down.method == "optical_shift" and res_down.direction_ok
    assert res_down.shift_px[1] > 30 and res_down.confidence > 0.6, res_down

    res_up = verify_scroll(before, up, dy=-240)
    assert res_up.moved and res_up.method == "optical_shift" and res_up.direction_ok
    assert res_up.shift_px[1] < -30, res_up

    # Opposite shift: commanded scroll down (dy > 0) while content shifted as if scrolled up.
    res_wrong = verify_scroll(before, up, dy=240)
    assert not res_wrong.moved and res_wrong.method == "opposite_shift" and not res_wrong.direction_ok, res_wrong

    # Horizontal scroll right (dx > 0 -> content shifts left).
    h_after = _frame(4, _make_document(scroll_x=60), 1.6)
    res_h = verify_scroll(before, h_after, dx=200, dy=0)
    assert res_h.moved and res_h.method == "optical_shift" and res_h.direction_ok and res_h.shift_px[0] > 30, res_h


def test_verify_scroll_immune_to_animated_banner_when_page_does_not_move():
    f1 = _frame(1, _make_document(scroll_y=0, banner_tick=1), 1.0)
    f2 = _frame(2, _make_document(scroll_y=0, banner_tick=2), 1.2)
    f3 = _frame(3, _make_document(scroll_y=0, banner_tick=3), 1.4)
    f4_stuck = _frame(4, _make_document(scroll_y=0, banner_tick=4), 1.6)
    f5_moved = _frame(5, _make_document(scroll_y=64, banner_tick=5), 1.8)

    stuck = verify_scroll(f3, f4_stuck, dy=240, baseline_frames=[f1, f2, f3])
    assert not stuck.moved and stuck.method == "ambient_only" and stuck.ambient_tiles > 0, stuck

    moved = verify_scroll(f3, f5_moved, dy=240, baseline_frames=[f1, f2, f3])
    assert moved.moved and moved.method == "optical_shift" and moved.direction_ok and moved.shift_px[1] > 30, moved


def test_verify_scroll_preserves_solid_color_fixture_compatibility():
    white = _frame(1, Image.new("RGB", (128, 96), "white"), 1.0)
    gray = _frame(2, Image.new("RGB", (128, 96), "gray"), 1.2)
    same = _frame(3, Image.new("RGB", (128, 96), "gray"), 1.4)

    ok = verify_scroll(white, gray, dy=360)
    assert ok.moved and ok.method == "viewport_change" and ok.direction_ok

    still = verify_scroll(gray, same, dy=360)
    assert not still.moved and still.method == "identical"


# ----------------------------------------- end-to-end instant scroll & _settle


def test_instant_scroll_rejects_ambient_banner_only_and_accepts_subsequent_real_scroll():
    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.35
            # Establish 3 pre-action frames with an animated bottom banner.
            seq = s.ring.seq
            for idx in range(1, 4):
                seq += 1
                await ws.send(HEADER.pack(1, float(idx), seq) + _jpeg(_make_document(banner_tick=idx)))
                await send(ws, "media.frame.meta", seq=seq, display=7, captured=float(idx))
            await asyncio.sleep(0.05)

            # 1) Scroll fails (page stays at scroll_y=0) while banner keeps animating -> MUST report no_change!
            await send(ws, "input.text.append", text="scroll down")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"].startswith("scroll ")
            await ack(ws, c)
            for tick in (4, 5):
                await asyncio.sleep(0.05)
                seq += 1
                await ws.send(HEADER.pack(1, 10.0 + tick, seq) + _jpeg(_make_document(scroll_y=0, banner_tick=tick)))
                await send(ws, "media.frame.meta", seq=seq, display=7, captured=10.0 + tick)
            err = await until(ws, "error", code="instant")
            assert "nothing on screen moved" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert s.stopped

            # 2) Scroll succeeds: an ambient-only banner tick arrives first, THEN the real scrolled frame arrives.
            s.stopped.clear()
            await send(ws, "input.text.append", text="scroll down")
            c2 = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c2)
            # First frame: only banner moved (must be skipped, not fail early).
            await asyncio.sleep(0.03)
            seq += 1
            await ws.send(HEADER.pack(1, 20.0, seq) + _jpeg(_make_document(scroll_y=0, banner_tick=6)))
            await send(ws, "media.frame.meta", seq=seq, display=7, captured=20.0)
            # Second frame: content actually scrolled down 64 px!
            await asyncio.sleep(0.05)
            seq += 1
            await ws.send(HEADER.pack(1, 21.0, seq) + _jpeg(_make_document(scroll_y=64, banner_tick=7)))
            await send(ws, "media.frame.meta", seq=seq, display=7, captured=21.0)
            await until(ws, "task.updated", title="scroll down", state="done")
            await asyncio.wait_for(s.job, 2)
            assert not s.stopped

    asyncio.run(run())


def test_brain_settle_ignores_ambient_banner_after_dead_click():
    async def run():
        brain, _, _, _ = _live(
            ['click 100 100\ndone "clicked"\n', 'done "already done"\n'],
            decider=FakeDecider({"risk": 0, "step_done": 0.95}),
            early_done_threshold=None,
        )
        brain.cfg.app_response_timeout_s = 0.25
        # Seed baseline frames with an animated bottom banner.
        for idx in range(1, 4):
            brain.ring.push(_frame(idx, _make_document(banner_tick=idx), float(idx)))

        async def tick_banner():
            for tick in range(4, 9):
                await asyncio.sleep(0.05)
                brain.ring.push(_frame(tick, _make_document(banner_tick=tick), brain.clock.now()))

        ticker = asyncio.create_task(tick_banner())
        try:
            # Dispatch one dead click, then settle: ambient ticks must NOT hide no-change!
            cmd = parse_line("click 100 100")
            brain._frame_at_mutation = brain.ring.newest()
            brain._baseline_at_mutation = list(brain.ring.latest(4))
            brain._last_mutating_cmd = cmd
            brain._changes_at_mutation = brain.ring.changes
            brain._seq_at_mutation = brain.ring.seq
            brain._last_dispatch_t = brain.clock.now()
            no_change = await brain._settle()
        finally:
            ticker.cancel()
            await asyncio.gather(ticker, return_exceptions=True)

        assert no_change is True
        assert any("No visible screen change after click 100 100" in f for f in brain.feedback)

    asyncio.run(run())
