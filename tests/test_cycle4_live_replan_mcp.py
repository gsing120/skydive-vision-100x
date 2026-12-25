"""Cycle 4: the Live agent (frame suppression, spoken stop, target freshness,
scroll warnings), perceptual replan checks, MCP observations that carry an
element list, and two fail-closed edges (unsendable key events, hidden
characters in approval prompts). Every test is offline."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image, ImageDraw

from freefall.act.events import OSEvent
from freefall.act.quartz import QuartzBackend
from freefall.commands import parse_line, visible
from freefall.config import Config
from freefall.decide.base import Answer
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.live.agent import LiveAgent, diff_box, live_prompt
from freefall.live.base import LiveEvent
from freefall.live.fake import FakeLiveBackend
from freefall.mcp import build
from freefall.providers.base import ProviderError
from freefall.safety import gate
from freefall.server.session import Session
from freefall.types import Frame
from test_brain import DISPLAY, _live, make
from test_elements import FIELD, SEARCH, SEND, payload
from test_elements import client as element_client
from test_server import ack, client as server_client, frame, send, until
from test_unreadable_reply_retry import Planner


def _jpg(im: Image.Image) -> bytes:
    buf = BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()


# ------------------------------------------------------------ prompt and diff


def test_live_prompt_names_the_client_platform_and_its_modifier():
    assert "user's Mac" in live_prompt("macos") and "press cmd+a" in live_prompt("macos")
    assert "Windows PC" in live_prompt("windows") and "press ctrl+a" in live_prompt("windows")
    assert "Linux desktop" in live_prompt("linux") and "cmd" not in live_prompt("linux")


def test_diff_box_sees_an_isoluminant_color_change():
    red = Image.new("RGB", (320, 240), (255, 0, 0))
    green = Image.new("RGB", (320, 240), (0, 130, 0))  # about the same grey level as red
    frac, box = diff_box(red, green)
    assert frac > 0.9 and box is not None


# ------------------------------------------------- Live: which frames are sent

CLOCK = [(0, 0, 0), (255, 255, 255), (255, 0, 0)]
FIELD_INK = [(128, 128, 128), (10, 10, 10), (250, 250, 250)]


def _screen(clock: int = 0, field: int = 0, button: bool = False) -> bytes:
    """A 320x240 screen with a ticking clock top-right, a text field that is
    rewritten in place, and a button that can appear."""
    im = Image.new("RGB", (320, 240), (128, 128, 128))
    d = ImageDraw.Draw(im)
    d.rectangle((282, 2, 318, 18), fill=CLOCK[clock])
    d.rectangle((40, 100, 200, 118), fill=FIELD_INK[field])
    if button:
        d.rectangle((40, 170, 100, 200), fill=(220, 40, 40))
    return _jpg(im)


class _Eye:
    """A Live backend that only records the frames it is sent."""

    max_fps = burst_fps = 1000.0
    idle_s = 0.0

    def __init__(self, crops: bool = False):
        self.prefers_crops = crops
        self.sent: list[tuple[Frame, str]] = []

    async def send_frame(self, f: Frame, note: str = "") -> bool:
        self.sent.append((f, note))
        return True


async def _until(done, timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not done():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def _watching(*, crops: bool = False, **kw):
    """LiveAgent's frame pump alone, with a `show(jpeg)` that puts a frame on screen."""
    s = Session(Config(provider="fake:scripted", decider="local", grounder=""))
    eye = _Eye(crops)
    agent = LiveAgent(s, eye, None, None, idle_gap_s=0.0, **kw)
    pump = asyncio.create_task(agent._frames())

    async def show(jpeg: bytes) -> None:
        # Until the pump has judged this frame, however busy the machine is.
        judged = agent.metrics.frames_sent + agent.metrics.frames_skipped
        s.ring.push(Frame(jpeg, 320, 240, s.clock.now()))
        await _until(lambda: agent.metrics.frames_sent + agent.metrics.frames_skipped > judged)

    try:
        yield agent, eye, show
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        await s.close()


async def _learn_clock(show) -> None:
    for tick in (0, 1, 0):
        await show(_screen(clock=tick))


def test_live_skips_a_ticking_clock_once_it_is_learned():
    async def run():
        async with _watching() as (agent, eye, show):
            await _learn_clock(show)
            for tick in (1, 0, 1):
                await show(_screen(clock=tick))
            assert len(eye.sent) == 3 and agent.metrics.ambient_skipped >= 1

    asyncio.run(run())


def test_live_sends_a_held_back_change_within_the_refresh_bound():
    """A change that looks ambient may still be real: the model gets it after a
    bounded delay, even if no other frame ever arrives."""

    async def run():
        async with _watching(ambient_refresh_s=2.0) as (agent, eye, show):
            await _learn_clock(show)
            await show(_screen(clock=1))
            assert len(eye.sent) == 3 and agent.metrics.ambient_skipped == 1  # held back
            await _until(lambda: len(eye.sent) > 3)
            assert len(eye.sent) == 4 and eye.sent[-1][0].jpeg == _screen(clock=1)

    asyncio.run(run())


def test_live_never_holds_back_frames_right_after_its_own_action():
    """Typing rewrites the same tiles again and again; the model must see it."""

    async def run():
        async with _watching(burst_s=60, ambient_refresh_s=60) as (agent, eye, show):
            await show(_screen(field=0))
            agent.last_act_t = agent.s.clock.now()
            for ink in (1, 2, 1, 2):
                await show(_screen(field=ink))
            assert len(eye.sent) == 5

    asyncio.run(run())


def test_live_sends_the_current_screen_while_the_user_is_speaking():
    async def run():
        async with _watching(ambient_refresh_s=60) as (agent, eye, show):
            await _learn_clock(show)
            agent.last_voice_t = agent.s.clock.now()
            await show(_screen(clock=1))
            assert len(eye.sent) == 4

    asyncio.run(run())


def test_live_forgets_an_ambient_area_once_it_stops_moving():
    async def run():
        async with _watching(ambient_refresh_s=60) as (agent, eye, show):
            await _learn_clock(show)
            for _ in range(5):
                await show(_screen(clock=1))  # the clock stopped on a new value
            assert len(eye.sent) == 4

    asyncio.run(run())


def test_live_crop_does_not_count_held_back_areas_as_seen():
    """A crop shows the model one region; the rest of its picture is unchanged."""

    async def run():
        async with _watching(crops=True, ambient_refresh_s=60) as (agent, eye, show):
            await _learn_clock(show)
            await show(_screen(clock=1, button=True))
            crop, note = eye.sent[-1]
            assert len(eye.sent) == 4 and note and crop.meta["crop"][1] > 100  # the button only
            agent.last_voice_t = agent.s.clock.now()
            await show(_screen(clock=1, button=True))  # the model never got this clock value
            assert len(eye.sent) == 5 and eye.sent[-1][0].meta["crop"][1] == 0

    asyncio.run(run())


# ----------------------------------------------------------- Live: spoken stop


async def _with_agent(duplex: bool, body) -> None:
    s = Session(Config(provider="fake:scripted", decider="local", grounder=""), ws=AsyncMock())
    agent = LiveAgent(s, FakeLiveBackend(), None, None)
    agent.duplex = duplex

    async def said(text: str, final: bool = True) -> None:
        await agent._on_event(LiveEvent("transcript_in", text=text, final=final))

    try:
        await body(agent, said)
    finally:
        await s.close()


def test_a_spoken_stop_holds_until_a_whole_new_request_without_speech_events():
    async def body(agent, said):
        await said("Stop!")
        assert agent.heard_stop
        await said("op", final=False)  # a late partial is not a new request
        assert agent.heard_stop
        await said("...")
        assert agent.heard_stop
        await said("open the mail")
        assert not agent.heard_stop

    asyncio.run(_with_agent(False, body))


def test_a_full_duplex_stop_holds_until_the_user_starts_speaking():
    async def body(agent, said):
        await said("stop")
        await said("open the mail")  # a transcript alone, maybe an echo
        assert agent.heard_stop
        await agent._on_event(LiveEvent("activity", active=True))
        assert not agent.heard_stop

    asyncio.run(_with_agent(True, body))


# ------------------------------------------------------ Live: target freshness

AX = [dict(role="AXButton", label="Search", id="search-button", x=1172, y=558, w=57, h=20)]


def _page(*boxes) -> bytes:
    im = Image.new("RGB", (1280, 831), (0, 0, 0))
    d = ImageDraw.Draw(im)
    for box in boxes:
        d.rectangle(box, fill=(255, 255, 255))
    return _jpg(im)


@asynccontextmanager
async def _live_session(first: bytes, ax=AX):
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    s = Session(cfg)
    s.capabilities = {"ax.query"}
    s.ring.push(Frame(first, 1280, 831, s.clock.now()))

    async def ax_query():
        return ax

    s.ax_query = ax_query
    await s.live_start()
    try:
        yield s, s.live
    finally:
        await s.live_stop()


def _grounder(s, at, then: bytes):
    """A slow grounding model: the screen changes to `then` while it looks."""

    class Slow:
        name = "slow"

        async def locate(self, target, f):
            s.ring.push(Frame(then, 1280, 831, s.clock.now()))
            return at

    return Slow()


@pytest.mark.parametrize("tool", ["act", "draw"])
def test_a_target_that_changed_while_it_was_being_located_is_refused(tool):
    async def run():
        async with _live_session(_page(), ax=None) as (s, a):
            a.resolver.grounder = _grounder(s, (640, 400), _page((600, 380, 680, 420)))
            if tool == "act":
                out = await a.tool_act(['click @"submit"'])
            else:
                out = await a.tool_draw(['circle @"submit" 30'])
            assert not out["ok"] and "changed" in out["error"], out
            assert not s.acted

    asyncio.run(run())


def test_a_target_covered_while_a_model_picks_it_from_the_list_is_refused():
    """The choice between listed elements is a model call too: seconds, not now."""

    async def run():
        async with _live_session(_page(), ax=[*AX, dict(AX[0], label="Archive", id="b2", x=600, y=380)]) as (s, a):

            class Chooser:
                async def decide(self, questions, **kw):
                    s.ring.push(Frame(_page((560, 340, 740, 470)), 1280, 831, s.clock.now()))
                    pick = next(o for o in questions[0].options if "Archive" in o)
                    return [Answer(questions[0].name, "choice", choice=pick, probabilities={pick: 0.99})]

            a.resolver.chooser = Chooser()
            resolved, err = await a._resolve_line('click @"put it away"')
            assert a.resolver.stats["ax_choice"] == 1
            assert resolved is None and "changed while it was being located" in err

    asyncio.run(run())


def test_a_capture_hold_while_a_target_is_being_located_is_refused():
    async def run():
        async with _live_session(_page(), ax=None) as (s, a):

            class Slow:
                name = "slow"

                async def locate(self, target, f):
                    s.note_frames_held("private window")
                    s.note_frames_held(None)
                    meta = {"hold_generation": s._frame_generation}
                    s.ring.push(Frame(_page(), 1280, 831, s.clock.now(), meta=meta))
                    return 640, 400

            a.resolver.grounder = Slow()
            resolved, err = await a._resolve_line('click @"submit"')
            assert resolved is None and "capture was held" in err

    asyncio.run(run())


def test_a_ref_goes_stale_when_the_screen_under_it_changes():
    async def run():
        async with _live_session(_page()) as (s, a):
            found = await a.tool_find("Search button")
            resolved, err = await a._resolve_line(f"click @{found['ref']}")
            assert err is None and resolved == "click 1200 568"
            s.ring.push(Frame(_page((1180, 550, 1220, 590)), 1280, 831, s.clock.now()))
            resolved, err = await a._resolve_line(f"click @{found['ref']}")
            assert resolved is None and "stale" in err
            resolved, err = await a._resolve_line("click 1200 568")  # nor as raw coordinates
            assert resolved is None and "raw coordinates" in err

    asyncio.run(run())


# ------------------------------------------------------- Live: scroll warnings


def _stripes(offset: int) -> bytes:
    im = Image.new("RGB", (1280, 831))
    d = ImageDraw.Draw(im)
    for i in range(-3, 30):
        y = i * 40 - offset
        d.rectangle((0, y, 1280, y + 19), fill=((i * 53) % 256, (i * 97) % 256, (i * 29) % 256))
    return _jpg(im)


def _scroll_with(*frames: tuple[float, int]):
    """Run a scroll; `frames` are (seconds after the act, content offset)."""

    async def run():
        async with _live_session(_stripes(0)) as (s, a):
            s.mode = "background"
            later: list[asyncio.Task] = []

            async def push(delay: float, offset: int) -> None:
                await asyncio.sleep(delay)
                s.ring.push(Frame(_stripes(offset), 1280, 831, s.clock.now()))

            async def live_act(lines):
                for delay, offset in frames:
                    if delay:
                        later.append(asyncio.create_task(push(delay, offset)))
                    else:
                        s.ring.push(Frame(_stripes(offset), 1280, 831, s.clock.now()))
                return [f"{lines[0]} (ok)"]

            s.live_act = live_act
            out = await a.tool_act(['scroll @"Search button" 0 5'])
            await asyncio.gather(*later)
            return out

    out = asyncio.run(run())
    assert out["ok"], out
    return out.get("warning")


def test_a_scroll_that_moved_nothing_is_reported():
    assert "no viewport movement" in _scroll_with((0.25, 0))


def test_a_frame_captured_before_the_scroll_rendered_raises_no_warning():
    assert _scroll_with((0, 0), (0.25, 80)) is None


def test_no_later_frame_means_no_claim_about_the_scroll():
    assert _scroll_with() is None


# ------------------------------------------------------ perceptual replan check

W, H = 1280, 831
EL = [{"n": 1, "role": "AXButton", "title": "Search", "x": 660, "y": 120, "w": 120, "h": 40}]
DIALOG = [440, 300, 400, 200]
BANNER = [0, 700, W, 131]


def _view(banner: int = 0, dialog: float = 0.0) -> bytes:
    """A window with a banner that animates and a dialog drawn only in pixels,
    at `dialog` opacity."""
    im = Image.new("RGB", (W, H), (235, 235, 235))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 700, W, H), fill=(20, 20, 30))
    x = (banner * 230) % 1000
    d.rectangle((x, 720, x + 200, 800), fill=(255, 180, 0))
    if dialog:
        fill = tuple(round(235 + (c - 235) * dialog) for c in (200, 30, 30))
        d.rectangle((440, 300, 840, 500), fill=fill)
    return _jpg(im)


def _replan(before: list[bytes], after: list[tuple[bytes, list[int]]], *, table: bool):
    """Run the stale-plan watch: `before` were on screen when the planner
    looked, `after` (jpeg, changed rect) arrive while it thinks."""
    decider = FakeDecider({"risk": 0, "needs_replan": 0.05})
    brain, _, _, _ = make(['done "x"\n'], decider=decider)
    brain.task = "search for Jev"
    if table:
        brain.elements = ElementStore()
        brain.elements.receive({"table": "e1", "frame_seq": 1, "frame": [W, H], "elements": EL})
        brain.table = brain.elements.latest

    def push(jpeg: bytes, rect: list[int]) -> int:
        f = Frame(jpeg, W, H, brain.clock.now(), display=DISPLAY, changed=True)
        f.meta.update(changed_rect=rect, windows=1)
        return brain.ring.push(f).seq

    async def go():
        brain._last_dispatch_t = None
        for jpeg in before:
            push(jpeg, [0, 0, W, H])
        request_t = brain.clock.now()
        watch = asyncio.create_task(brain._replan_watch(request_t))
        for jpeg, rect in after:
            await asyncio.sleep(0.15)
            seq = push(jpeg, rect)
            if table:
                brain.elements.receive({"table": "e1", "frame_seq": seq, "frame": [W, H], "unchanged": True})
        await asyncio.sleep(0.5)
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)

    asyncio.run(go())
    return sum("needs_replan" in c["questions"] for c in decider.calls), brain.replans_skipped


@pytest.mark.parametrize("table", [True, False], ids=["app-window", "full-screen"])
def test_a_pixel_only_dialog_in_a_new_area_reaches_the_model(table):
    asked, _ = _replan([_view()], [(_view(dialog=1.0), DIALOG)], table=table)
    assert asked == 1


def test_a_banner_that_was_already_animating_is_not_asked_about():
    asked, skipped = _replan([_view(banner=i) for i in range(4)], [(_view(banner=4), BANNER)], table=False)
    assert (asked, skipped) == (0, 1)


def test_a_dialog_that_fades_in_slowly_is_not_learned_as_ambient():
    after = [(_view(dialog=a), DIALOG) for a in (0.012, 0.03, 0.06, 1.0)]
    asked, _ = _replan([_view()], after, table=False)
    assert asked >= 1


def test_one_change_just_before_planning_does_not_hide_the_next_one():
    """A page that finished loading as the planner looked is not ambient motion."""
    asked, _ = _replan([_view(), _view(dialog=0.3)], [(_view(dialog=1.0), DIALOG)], table=False)
    assert asked == 1


# ------------------------------------------- inspect crops across a model retry


class _Images(Planner):
    """Records whether each call was shown the inspect crop."""

    async def stream(self, messages, **kw):
        self.zoomed = getattr(self, "zoomed", [])
        self.zoomed.append("Image 2 shows" in messages[1].content)
        async for piece in super().stream(messages, **kw):
            yield piece


@pytest.mark.parametrize("screen_changes", [False, True])
def test_a_retried_turn_keeps_an_inspect_crop_only_on_the_same_screen(screen_changes):
    brain, _, _, _ = _live(
        "", decider=FakeDecider({"risk": 0, "step_done": 0.99}), max_turns=4, early_done_threshold=None
    )
    brain.ring.push(Frame(_view(), W, H, brain.clock.now(), display=DISPLAY))
    brain.provider = _Images(
        "inspect 100 100 400 300\n",
        ProviderError("HTTP 503 from api.example.com: overloaded", status=503),
        'done "ok"\n',
    )

    async def backoff(_):
        if screen_changes:
            brain.ring.push(Frame(_view(dialog=1.0), W, H, brain.clock.now(), display=DISPLAY))

    brain._blip_sleep = backoff
    asyncio.run(brain.run("read the small print"))
    assert brain.provider.zoomed == [False, True, not screen_changes]


# ------------------------------------------- MCP observations and element lists


def test_observe_reports_geometry_and_only_a_current_element_list():
    async def run():
        async with element_client() as (ws, s):
            await send(ws, "ax.elements", **payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            seen = await s.call("observe")
            assert (seen["width"], seen["height"], seen["target_app"]) == (128, 96, "FixtureApp")
            assert seen["platform"] in {"macos", "windows", "linux"}
            assert seen["elements"][1].startswith('#2 button "Search"') and seen["elements_truncated"] is False
            # A newer frame whose element table has not arrived: the old list
            # does not describe it.
            await ws.send(frame(seq=18, color="black"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await asyncio.sleep(0.1)
            newer = await s.call("observe")
            assert newer["seq"] == 18 and "elements" not in newer

    asyncio.run(run())


async def _refused(s, lines, observation_id) -> str:
    work = asyncio.create_task(s.call("act", lines=lines, observation_id=observation_id))
    done, _ = await asyncio.wait({work}, timeout=1.5)
    if not done:
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)
        pytest.fail("the line was run instead of refused")
    with pytest.raises(ValueError) as exc:
        work.result()
    return str(exc.value)


def test_an_element_number_is_refused_once_its_list_has_changed():
    async def run():
        async with element_client() as (ws, s):
            await send(ws, "ax.elements", **payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            seen = await s.call("observe")
            # Same pixels, but #2 now names another control.
            await send(ws, "ax.elements", **payload(FIELD, dict(SEND, n=2), table="t2"))
            await asyncio.sleep(0.05)
            assert "element list" in await _refused(s, ["press #2"], seen["observation_id"])

    asyncio.run(run())


def test_an_element_number_is_refused_when_the_observation_listed_none():
    async def run():
        async with element_client() as (ws, s):
            seen = await s.call("observe")
            assert "elements" not in seen
            await send(ws, "ax.elements", **payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            assert "element list" in await _refused(s, ["press #2"], seen["observation_id"])

    asyncio.run(run())


def test_an_element_number_runs_against_the_list_it_was_read_from():
    async def run():
        async with element_client() as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            await send(ws, "ax.elements", **payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            seen = await s.call("observe")
            work = asyncio.create_task(
                c.call_tool("freefall_act", {"lines": ["press #2"], "observation_id": seen["observation_id"]})
            )
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["element"] == dict(table="t1", n=2)
            await ack(ws, cmd)
            assert not (await work).isError
            # No MCP tool lets the calling agent approve its own confirmation.
            names = [t.name for t in (await c.list_tools()).tools]
            assert names and not [n for n in names if "confirm" in n or "approve" in n]

    asyncio.run(run())


def _plain(dialog: int | None = None) -> bytes:
    """A 128x96 grey screen, with a box of shade `dialog` in the middle."""
    image = Image.new("RGB", (128, 96), (128, 128, 128))
    if dialog is not None:
        ImageDraw.Draw(image).rectangle((40, 30, 90, 66), fill=(dialog, dialog, dialog))
    out = BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def _show(s, jpeg: bytes) -> None:
    last = s.ring.newest()
    s.ring.push(Frame(jpeg, last.width, last.height, s.clock.now(), meta=dict(last.meta)))


@pytest.mark.parametrize("change", ["dialog", "mode"])
def test_a_change_while_observe_waits_for_the_element_list_refuses_the_act(change):
    """The observation is of the frame picked, not of what arrived while
    observe was still waiting for its element list."""

    async def run():
        async with element_client() as (ws, s):
            _show(s, _plain())
            wait_for = s.elements.wait_for

            async def slow_wait(*args, **kwargs):
                if change == "dialog":
                    _show(s, _plain(250))
                else:
                    await s.call("set_mode", mode="dry-run")
                return await wait_for(*args, **kwargs)

            s.elements.wait_for = slow_wait
            seen = await s.call("observe")
            why = "screen changed" if change == "dialog" else "mode or target changed"
            with pytest.raises(ValueError, match=why):
                s.consume_observation(seen["observation_id"])

    asyncio.run(run())


@pytest.mark.parametrize("nth", [1, 2])  # before parsing, and before the first line
def test_a_dialog_while_act_waits_for_the_element_list_refuses_the_act(nth):
    """A key goes wherever the focus is, so no later check would catch it."""

    async def run():
        async with element_client() as (ws, s):
            await send(ws, "ax.elements", **payload(FIELD, SEARCH))
            await asyncio.sleep(0.05)
            _show(s, _plain())
            seen = await s.call("observe")
            wait_for = s.elements.wait_for

            waits = []

            async def slow_wait(*args, **kwargs):
                waits.append(1)
                if len(waits) == nth:
                    _show(s, _plain(250))
                return await wait_for(*args, **kwargs)

            s.elements.wait_for = slow_wait
            assert "screen changed" in await _refused(s, ['type "hi"'], seen["observation_id"])

    asyncio.run(run())


def test_observe_names_the_real_os_when_no_client_did(monkeypatch):
    async def run():
        s = Session(Config(provider="fake:scripted", decider="local", grounder=""))
        s.capture = SimpleNamespace(stop=lambda: None)  # no real capture
        s.ring.push(Frame(_plain(), 128, 96, s.clock.now()))
        try:
            return (await s.call("observe"))["platform"]
        finally:
            s.capture = None
            await s.close()

    for name, expected in (("linux", "linux"), ("darwin", "macos"), ("win32", "windows")):
        monkeypatch.setattr("freefall.server.session.sys", SimpleNamespace(platform=name, stderr=None))
        assert asyncio.run(run()) == expected


def test_one_change_before_observe_does_not_hide_a_later_one_there():
    """A menu closing is not motion: a dialog opening in its place is a change."""

    async def run():
        async with element_client() as (ws, s):
            for jpeg in (_plain(30), _plain(30), _plain(), _plain()):
                _show(s, jpeg)
            seen = await s.call("observe")
            _show(s, _plain(250))
            with pytest.raises(ValueError, match="screen changed"):
                s.consume_observation(seen["observation_id"])

    asyncio.run(run())


# ----------------------------------------------------- fail-closed input edges


@pytest.mark.parametrize(
    "event",
    [OSEvent("key_down"), OSEvent("key_down", key="return"), OSEvent("unicode")],
    ids=["no-key", "no-code", "no-text"],
)
def test_an_event_with_nothing_to_send_is_an_error_not_a_silent_success(event):
    backend = QuartzBackend.__new__(QuartzBackend)
    backend.source, backend.down_codes, backend.down_flags = None, {}, {}
    backend.Q = SimpleNamespace(CGEventCreateKeyboardEvent=lambda *a: a)
    sent = []
    backend._post = lambda *a: sent.append(a)
    with pytest.raises(ValueError):
        backend.post(event)
    assert not sent


def test_approval_prompts_show_hidden_characters(monkeypatch):
    """A right-to-left override or a zero-width space must not change what the
    person approving reads."""
    asked = []
    monkeypatch.setattr(gate, "ask_line", lambda prompt: asked.append(prompt) or "n")
    cmd = parse_line('type "pay \u202egnp.exe\u200b now"')
    verdict = gate.Verdict("confirm", "risk 0.90 >= 0.6", 0.9)
    assert asyncio.run(gate.terminal_confirm(cmd, verdict)) is False
    shown = "".join(asked)
    assert "\\u{202E}" in shown and "\\u{200B}" in shown
    assert "\u202e" not in shown and "\u200b" not in shown


def test_the_confirm_request_spells_out_reordering_characters():
    """The pill a client draws from the summary must read as the line runs."""

    async def run():
        async with server_client("background") as (ws, s):
            cmd = parse_line('type "pay \u202egnp.exe\u200b now"')
            verdict = gate.Verdict("confirm", "risk 0.90 >= 0.6", 0.9)
            dispatcher = s.brain()
            s.cmd_id = "c1"  # set by the line being run
            work = asyncio.create_task(dispatcher.gate.ask(cmd, verdict))
            asked = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=asked["confirm_id"], approved=False)
            assert await work is False
            summary = asked["summary"]
            assert "\\u{202E}" in summary and "\\u{200B}" in summary
            assert "\u202e" not in summary and "\u200b" not in summary

    asyncio.run(run())


@pytest.mark.parametrize("blank", ["\u3164", "\u2800", "\uffa0", "\ufe01", "\U000e0100"])
def test_blank_characters_that_count_as_printable_are_spelled_out(blank):
    assert visible(f"a{blank}b") == f"a\\u{{{ord(blank):04X}}}b"
    assert visible("caf\u00e9 \u2764\ufe0f") == "caf\u00e9 \u2764\ufe0f"
