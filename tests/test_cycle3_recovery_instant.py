"""Cycle 3 tests: auto-zoom miss recovery, cross-platform Resolver roles, and instant commands."""

from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from brain_host import as_brain_host
from freefall import instant
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.live.resolve import match_ax
from freefall.safety.gate import SafetyGate
from freefall.types import Frame


def _jpeg_bytes(size=(640, 480), bg=(220, 220, 220), dot=(100, 100)) -> bytes:
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle((dot[0] - 8, dot[1] - 8, dot[0] + 8, dot[1] + 8), fill=(20, 90, 220))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_auto_zoom_on_missed_click_attaches_crop_for_next_turn():
    from test_brain import _live

    frame1 = _jpeg_bytes()
    brain, provider, _, _ = _live(
        ['click 100 100\ndone "clicked"\n', 'done "checked"\n'],
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
    )
    brain.ring.push(Frame(frame1, 640, 480, brain.clock.now()))
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb == "click":
            arrived = brain.clock.now()
            # Unchanged JPEG -> _settle finds no visible change and triggers auto-zoom.
            brain.ring.push(Frame(frame1, 640, 480, arrived, changed=False, meta={"captured": 1.6}))
            res.posted_client_t, res.posted_t = 1.5, arrived + 0.01
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("click the blue button"))
    assert result.status == "done" and len(provider.calls) == 2
    assert provider.calls[1]["images"] == 2  # full screenshot + auto-zoom crop
    ctx2 = provider.calls[1]["messages"][1].content
    assert "auto-zoom around missed click" in ctx2
    assert len(brain._auto_zoomed_pts) == 1


def test_auto_zoom_skips_repeat_near_same_point_and_synthetic_bytes():
    from test_brain import _live

    brain, _, _, _ = _live(['done "ok"\n'], decider=FakeDecider({"risk": 0}))
    # Synthetic invalid JPEG bytes should never crash auto-zoom
    brain.ring.push(Frame(b"\xff\xd8not-a-real-jpeg", 640, 480, brain.clock.now()))
    brain._auto_zoom_on_miss(parse_line("click 100 100", width=640, height=480))
    assert brain.extra_images == []

    # Valid JPEG populates extra_images once, then skips duplicate misses near (100, 100)
    brain.ring.push(Frame(_jpeg_bytes(), 640, 480, brain.clock.now()))
    brain._auto_zoom_on_miss(parse_line("click 100 100", width=640, height=480))
    assert len(brain.extra_images) == 1
    brain.extra_images.clear()
    brain._auto_zoom_on_miss(parse_line("click 106 105", width=640, height=480))
    assert brain.extra_images == []


def test_resolver_matches_linux_and_windows_normalized_roles():
    candidates = [
        {"role": "text", "title": "Submit", "x": 10, "y": 10, "w": 80, "h": 20},
        {"role": "button", "title": "Submit", "x": 200, "y": 300, "w": 90, "h": 32},
        {"role": "field", "placeholder": "Search messages", "x": 40, "y": 50, "w": 220, "h": 30},
        {"role": "link", "title": "Settings", "x": 300, "y": 50, "w": 70, "h": 20},
        {"role": "row", "title": "Result A", "x": 20, "y": 120, "w": 300, "h": 28},
        {"role": "row", "title": "Result B", "x": 20, "y": 160, "w": 300, "h": 28},
    ]
    el, _ = match_ax("Submit button", candidates)
    assert el["role"] == "button"
    el_field, _ = match_ax("search field", candidates)
    assert el_field["role"] == "field"
    el_link, _ = match_ax("Settings link", candidates)
    assert el_link["role"] == "link"
    el_ord, _ = match_ax("second result", candidates)
    assert el_ord["title"] == "Result B"


@pytest.mark.parametrize(
    "text, platform, expected_kind, expected_attr",
    [
        ("copy", "macos", "press", ("keys", ("cmd", "c"))),
        ("copy that", "linux", "press", ("keys", ("control", "c"))),
        ("paste", "windows", "press", ("keys", ("control", "v"))),
        ("cut it", "macos", "press", ("keys", ("cmd", "x"))),
        ("select all", "linux", "press", ("keys", ("control", "a"))),
        ("selecciona todo", "macos", "press", ("keys", ("cmd", "a"))),
        ("redo", "macos", "press", ("keys", ("cmd", "shift", "z"))),
        ("redo that", "windows", "press", ("keys", ("control", "y"))),
        ("scroll left", "linux", "scroll", ("dx", -360)),
        ("scroll right 2", "linux", "scroll", ("dx", 240)),
        ("scroll to top", "macos", "press", ("keys", ("cmd", "up"))),
        ("scroll to the top", "linux", "press", ("keys", ("control", "home"))),
        ("bottom of page", "windows", "press", ("keys", ("control", "end"))),
        ("scroll to bottom", "macos", "press", ("keys", ("cmd", "down"))),
    ],
)
def test_cycle3_instant_commands_match(text, platform, expected_kind, expected_attr):
    intent = instant.match(text, platform=platform)
    assert intent is not None and intent.kind == expected_kind
    attr, val = expected_attr
    assert getattr(intent, attr) == val


@pytest.mark.parametrize(
    "text",
    [
        "copy this error message",
        "paste the link in Slack",
        "cut the third paragraph",
        "select all unread emails",
        "redo the last three edits",
        '"copy"',
        '"select all"',
        "scroll left and click close",
    ],
)
def test_longer_or_quoted_cycle3_phrases_go_to_model(text):
    assert instant.match(text, platform="linux") is None


@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
def test_cycle3_instant_lines_pass_safety_gate(monkeypatch, platform):
    as_brain_host(monkeypatch, platform)
    gate = SafetyGate(platform=platform)
    for text in ("copy", "paste", "cut", "select all", "redo", "scroll left", "scroll to top", "scroll to bottom"):
        intent = instant.match(text, platform=platform)
        assert intent is not None
        lines = instant.plan(intent, 1280, 800)
        assert len(lines) == 1
        cmd = parse_line(lines[0], width=1280, height=800)
        assert asyncio.run(gate.check(cmd)).action == "allow", (platform, text, lines)
