"""Execution integrity: single-use MCP observation bindings, priority stop
invalidation, fail-closed bounded-hold watchdog, and untrusted config guards."""

from __future__ import annotations

import asyncio
import json
from io import BytesIO

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image, ImageDraw

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.mcp import build
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER
from freefall.types import Frame
from test_brain import DISPLAY, _live
from test_frame_hold_recovery import clear, hold
from test_server import ack, client, frame, until


def _jpeg(im: Image.Image) -> bytes:
    buf = BytesIO()
    im.convert("RGB").save(buf, format="JPEG", quality=75)
    return buf.getvalue()


def _busy_scene(banner_tick: int, *, dialog: bool = False) -> bytes:
    im = Image.new("RGB", (320, 240), (240, 240, 240))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 140, 60), fill=(50, 110, 220))
    if dialog:
        d.rectangle((80, 70, 260, 160), fill=(220, 40, 40))
    # Bottom animated banner (15% of frame height).
    d.rectangle((0, 204, 320, 240), fill=(25, 25, 35))
    x = (banner_tick * 47) % 240
    d.rectangle((x, 210, x + 60, 232), fill=(255, 180, 0))
    return _jpeg(im)


def _err_text(result) -> str:
    return " ".join(part.text for part in result.content if getattr(part, "text", None))


async def _observe_id(mcp_client) -> tuple[str, dict]:
    res = await mcp_client.call_tool("freefall_observe", {})
    assert not res.isError
    data = json.loads(res.content[0].text)
    obs_id = data["observation_id"]
    assert isinstance(obs_id, str) and obs_id.startswith("obs_") and len(obs_id) >= 24
    return obs_id, data


# ----------------------------------------- single-use MCP observation bindings


def test_mcp_observation_id_is_single_use_and_backward_compatible():
    async def run():
        async with client("dry-run") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            obs_id, data = await _observe_id(c)
            assert data["seq"] == s.ring.seq

            # First use succeeds.
            act_task = asyncio.create_task(
                c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs_id})
            )
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, cmd)
            res1 = await act_task
            assert not res1.isError

            # Replaying the exact same observation_id fails closed before any command is sent.
            res2 = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs_id})
            assert res2.isError and "observation_id" in _err_text(res2)

            # Fabricated or blank observation_id fails closed cleanly.
            for bad in ("", "obs_forged_token_1234567890", "not-an-obs"):
                res_bad = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": bad})
                assert res_bad.isError and "observation_id" in _err_text(res_bad)

            # Omitting observation_id stays 100% backward-compatible.
            compat_task = asyncio.create_task(c.call_tool("freefall_act", {"lines": ["click 10 10"]}))
            cmd2 = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, cmd2)
            assert not (await compat_task).isError

    asyncio.run(run())


def test_mcp_observation_id_fails_on_real_screen_change_but_tolerates_ambient_banner():
    async def run():
        async with client("dry-run") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            # Establish ambient bottom banner across 3 frames before observe.
            seq = s.ring.seq
            for tick in (1, 2, 3):
                seq += 1
                await ws.send(HEADER.pack(1, float(tick), seq) + _busy_scene(tick))
            await asyncio.sleep(0.05)

            # Observe, then tick ONLY the ambient banner -> observation still valid!
            obs_ambient, _ = await _observe_id(c)
            seq += 1
            await ws.send(HEADER.pack(1, 4.0, seq) + _busy_scene(4))
            await asyncio.sleep(0.05)
            act_ok = asyncio.create_task(
                c.call_tool("freefall_act", {"lines": ["click 50 40"], "observation_id": obs_ambient})
            )
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, cmd)
            assert not (await act_ok).isError

            # Observe again, then pop up a real dialog -> observation MUST fail closed!
            obs_stale, _ = await _observe_id(c)
            seq += 1
            await ws.send(HEADER.pack(1, 5.0, seq) + _busy_scene(5, dialog=True))
            await asyncio.sleep(0.05)
            res_stale = await c.call_tool("freefall_act", {"lines": ["click 50 40"], "observation_id": obs_stale})
            assert res_stale.isError
            msg = _err_text(res_stale)
            assert "stale observation_id" in msg and "screen changed" in msg

    asyncio.run(run())


def test_mcp_stop_mode_change_and_frame_hold_invalidate_observation_ids():
    async def run():
        async with client("background") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            # 1) freefall_stop invalidates pending observations and reports count.
            obs1, _ = await _observe_id(c)
            obs2, _ = await _observe_id(c)
            stop_res = await c.call_tool("freefall_stop", {})
            assert not stop_res.isError
            stop_payload = json.loads(stop_res.content[0].text)
            assert stop_payload["stopped"] is True and stop_payload["invalidated_observations"] == 2
            # Push a fresh frame after stop so fresh() would otherwise succeed.
            await ws.send(frame(s.ring.seq + 1, "white"))
            await asyncio.sleep(0.03)
            res_after_stop = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs1})
            assert res_after_stop.isError and "observation_id" in _err_text(res_after_stop)
            res_after_stop2 = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs2})
            assert res_after_stop2.isError

            # 2) Mode change invalidates pending observation.
            obs_mode, _ = await _observe_id(c)
            await c.call_tool("freefall_set_mode", {"mode": "dry-run"})
            res_mode = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs_mode})
            assert res_mode.isError and "observation_id" in _err_text(res_mode)

            # 3) Privacy/capture frame hold invalidates pending observation even after recovery.
            obs_hold, _ = await _observe_id(c)
            await hold(ws, s)
            await clear(ws, s)
            await ws.send(frame(s.ring.seq + 1, "white"))
            await asyncio.sleep(0.03)
            res_hold = await c.call_tool("freefall_act", {"lines": ["click 10 10"], "observation_id": obs_hold})
            assert res_hold.isError and "observation_id" in _err_text(res_hold)

            # 4) freefall_point enforces observation_id binding too.
            res_point = await c.call_tool(
                "freefall_point", {"instruction": "Click OK", "observation_id": "obs_invalid_token_1234"}
            )
            assert res_point.isError and "observation_id" in _err_text(res_point)

    asyncio.run(run())


# ------------------------------------------------ bounded hold watchdog


class RecordingBackend(DryRunBackend):
    def __init__(self):
        self.events = []

    def post(self, ev):
        self.events.append(ev)


def _dummy_frame() -> Frame:
    return Frame(b"\xff\xd8", 1280, 800, 1.0, display=DISPLAY, changed=True)


def test_executor_bounded_hold_watchdog_auto_releases_key_and_mouse():
    async def run():
        backend = RecordingBackend()
        timed_out = []
        ex = Executor(
            backend,
            SessionClock(),
            live=True,
            max_hold_s=0.12,
            on_hold_timeout=lambda evs: timed_out.append(evs),
        )
        f = _dummy_frame()

        # Hold shift, then stall past max_hold_s: watchdog must auto-release.
        r1 = await ex.execute(parse_line("hold shift"), f)
        assert r1.error is None and ex.held.keys == ["shift"]
        await asyncio.sleep(0.22)
        assert ex.hold_expired is True
        assert ex.held.keys == []
        assert len(timed_out) == 1 and any(e.kind == "key_up" and e.key == "shift" for e in backend.events)

        # Hold mouse at (100, 100), drag to (400, 300), then stall: must drag back before mouse_up!
        backend.events.clear()
        ex.hold_expired = False
        await ex.execute(parse_line("move 100 100"), f)
        await ex.execute(parse_line("hold mouse"), f)
        await ex.execute(parse_line("move 400 300"), f)
        assert ex.held.button == "left"
        await asyncio.sleep(0.22)
        assert ex.hold_expired is True and ex.held.button is None
        tail = backend.events[-2:]
        assert tail[0].kind == "mouse_drag" and tail[1].kind == "mouse_up"
        assert (tail[0].x, tail[0].y) == (tail[1].x, tail[1].y)

    asyncio.run(run())


def test_executor_wait_cannot_exceed_hold_limit_and_explicit_release_cancels_timer():
    async def run():
        backend = RecordingBackend()
        ex = Executor(backend, SessionClock(), live=True, max_hold_s=0.15)
        f = _dummy_frame()

        # Explicit release before timeout keeps hold_expired False.
        await ex.execute(parse_line("hold shift"), f)
        await ex.execute(parse_line("release shift"), f)
        await asyncio.sleep(0.22)
        assert ex.hold_expired is False

        # Holding shift and issuing `wait 2000` is cut at max_hold_s and releases shift.
        await ex.execute(parse_line("hold shift"), f)
        res = await ex.execute(parse_line("wait 2000"), f)
        assert res.error is not None and "safety hold limit" in res.error
        assert ex.held.keys == []

    asyncio.run(run())


def test_brain_hold_watchdog_releases_stuck_hold_when_planner_stalls():
    class SlowTurn2Provider(FakeProvider):
        def __init__(self):
            super().__init__(script=["hold shift\n", 'done "released"\n'])
            self.calls = 0

        async def stream(self, messages, *, images=(), **kw):
            self.calls += 1
            if self.calls == 1:
                yield "hold shift\n"
                return
            await asyncio.sleep(0.35)
            yield 'done "finished"\n'

    async def run():
        provider = SlowTurn2Provider()
        brain, _, backend, _ = _live(
            ['done "unused"\n'],
            decider=FakeDecider({"risk": 0, "step_done": 0.95}),
            early_done_threshold=None,
            max_hold_s=0.12,
        )
        brain.cfg.app_response_timeout_s = 0.05
        brain.provider = provider
        brain.executor.max_hold_s = 0.5  # let Brain's watchdog fire first
        res = await brain.run("drag with shift")
        assert brain.hold_timeouts >= 1
        assert brain.executor.held.keys == [] and not brain.gate.held
        assert any("safety hold limit" in line for line in brain.feedback) or res.status in ("done", "max_turns")

    asyncio.run(run())


def test_config_max_hold_s_validation_and_untrusted_cwd_protection(tmp_path, monkeypatch):
    # Bounds enforced via env var.
    monkeypatch.setenv("FREEFALL_MAX_HOLD_S", "0.05")
    with pytest.raises(ConfigError, match="max_hold_s"):
        load_config(overrides={})
    monkeypatch.setenv("FREEFALL_MAX_HOLD_S", "45")
    with pytest.raises(ConfigError, match="max_hold_s"):
        load_config(overrides={})
    monkeypatch.setenv("FREEFALL_MAX_HOLD_S", "5.0")
    assert load_config(overrides={}).max_hold_s == 5.0
    monkeypatch.delenv("FREEFALL_MAX_HOLD_S")

    # Cloned repo ./freefall.toml must NOT weaken max_hold_s.
    (tmp_path / "freefall.toml").write_text("max_hold_s = 30.0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg = load_config(overrides={})
    assert cfg.max_hold_s == 10.0
