"""Cycle 2 tests: periodicity transient-immune VAD, two-speed EarlyTranscriber,
VoicePipeline stop bypass & speculative stop preemption, Session PTT early-stop
preemption, and config validation."""

from __future__ import annotations

import array
import asyncio
import math
import random
from pathlib import Path

import pytest

from freefall.audio import EnergyVAD, VoicePipeline, read_wav
from freefall.audio.early import EarlyTranscriber
from freefall.audio.sources import resample
from freefall.audio.vad import high_freq_ratio, is_speech_like, pitch_periodicity, rms_dbfs
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, ConfigError, load_config
from freefall.decide.base import Answer
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER

from test_server import client, frame, send, until

ROOT = Path(__file__).resolve().parents[1]
VOICE_FIX = ROOT / "tests" / "fixtures" / "voice"
BENCH_FIX = ROOT / "tests" / "fixtures" / "voice-bench"
RATE = 24000


def _silence(ms: int, rate: int = RATE) -> bytes:
    return b"\x00\x00" * (rate * ms // 1000)


def _tone(ms: int, dbfs: float = -18.0, rate: int = RATE, hz: float = 220.0) -> bytes:
    amp = 32768 * 10 ** (dbfs / 20.0) * math.sqrt(2.0)
    n = rate * ms // 1000
    return array.array(
        "h", (int(max(-32768, min(32767, amp * math.sin(2 * math.pi * hz * i / rate)))) for i in range(n))
    ).tobytes()


def _white_burst(ms: int, sigma: float = 5000.0, rate: int = RATE, seed: int = 7) -> bytes:
    rng = random.Random(seed)
    n = rate * ms // 1000
    return array.array("h", (max(-32768, min(32767, int(rng.gauss(0.0, sigma)))) for _ in range(n))).tobytes()


def _fan(ms: int, level: float = 600.0, rate: int = RATE, seed: int = 3) -> bytes:
    rng = random.Random(seed)
    out, lp = array.array("h"), 0.0
    for _ in range(rate * ms // 1000):
        lp = 0.9 * lp + 0.1 * rng.gauss(0.0, 1.0)
        out.append(max(-32768, min(32767, int(lp * level * 4.4))))
    return out.tobytes()


def _load(path: Path, rate: int = RATE) -> bytes:
    pcm, src_rate = read_wav(path)
    return resample(pcm, src_rate, rate)


def _last_voiced_s(pcm: bytes, rate: int = RATE, threshold_db: float = -40.0) -> float:
    step = rate // 50 * 2
    end = 0.0
    for i in range(0, len(pcm), step):
        if rms_dbfs(pcm[i : i + step]) > threshold_db:
            end = min(len(pcm), i + step) / 2 / rate
    return end


def _run_vad(pcm: bytes, *, rate: int = RATE, chunk_ms: int = 40, **vad_kw) -> list[tuple[str, float]]:
    vad = EnergyVAD(rate=rate, **vad_kw)
    step = rate * chunk_ms // 1000 * 2
    events: list[tuple[str, float]] = []
    for i in range(0, len(pcm), step):
        events.extend((e.kind, e.t) for e in vad.feed(pcm[i : i + step]) if e.kind != "speech")
    return events


# ------------------------------------------------------------------ VAD & DSP
def test_acoustic_classifiers_separate_speech_from_broadband_noise():
    speech = _load(BENCH_FIX / "scroll.wav")
    cough = _load(VOICE_FIX / "cough.wav")
    # Peak vowel chunk of scroll.wav vs peak burst of cough.wav
    vowel = speech[int(0.20 * RATE) * 2 : int(0.24 * RATE) * 2]
    cough_burst = cough[int(0.20 * RATE) * 2 : int(0.24 * RATE) * 2]
    fan = _fan(40)
    white = _white_burst(40)
    dc_mock = b"\x00\x20" * 960

    assert high_freq_ratio(vowel) < 0.35
    assert pitch_periodicity(vowel, RATE) > 0.85
    assert is_speech_like(vowel, RATE)
    assert is_speech_like(dc_mock, RATE)
    assert is_speech_like(_tone(40), RATE)
    # Short chunks (< 20 ms) fail open.
    assert is_speech_like(_white_burst(10), RATE)

    for noise in (cough_burst, fan, white):
        assert high_freq_ratio(noise) >= 0.35
        assert pitch_periodicity(noise, RATE) < 0.45
        assert not is_speech_like(noise, RATE)


def test_scroll_plus_cough_closes_near_hangover_instead_of_1780ms():
    scroll = _load(BENCH_FIX / "scroll.wav")
    cough = _load(VOICE_FIX / "cough.wav")
    pcm = scroll + _silence(300) + cough + _silence(2000)
    speech_end = _last_voiced_s(scroll)

    filtered = _run_vad(pcm, transient_filter=True)
    baseline = _run_vad(pcm, transient_filter=False)
    assert [k for k, _ in filtered] == ["start", "end"]
    assert [k for k, _ in baseline] == ["start", "end"]
    filtered_ms = (filtered[1][1] - speech_end) * 1000
    baseline_ms = (baseline[1][1] - speech_end) * 1000
    assert 480 <= filtered_ms <= 740, filtered_ms
    assert baseline_ms >= 1500, baseline_ms


def test_standalone_cough_never_opens_phantom_utterance():
    cough = _silence(200) + _load(VOICE_FIX / "cough.wav") + _silence(500)
    assert _run_vad(cough, transient_filter=True) == []
    assert [k for k, _ in _run_vad(cough, transient_filter=False)] == ["start", "end"]


def test_keyboard_clicks_during_pause_do_not_hold_utterance_open():
    # Two sharp 40 ms broadband key clacks during the trailing pause.
    pcm = (
        _silence(200)
        + _tone(600)
        + _silence(200)
        + _white_burst(40, seed=1)
        + _silence(200)
        + _white_burst(40, seed=2)
        + _silence(1000)
    )
    speech_end = 0.8
    events = _run_vad(pcm, transient_filter=True)
    assert [k for k, _ in events] == ["start", "end"]
    assert 0.50 <= events[1][1] - speech_end <= 0.65, events


def test_all_recorded_speech_fixtures_have_zero_cutoffs():
    paths = sorted(BENCH_FIX.glob("*.wav")) + [
        p for p in sorted(VOICE_FIX.glob("*.wav")) if p.stem not in ("silence", "cough")
    ]
    for path in paths:
        pcm = _load(path)
        speech_end = _last_voiced_s(pcm)
        events = _run_vad(pcm + _silence(1500), transient_filter=True)
        ends = [t for k, t in events if k == "end"]
        assert len(ends) == 1, (path.name, events)
        assert ends[0] >= speech_end - 0.04, (path.name, ends[0], speech_end)
        # Ensure real speech fixtures never drop below reasonable hangover (except pause.wav trailing unvoiced release)
        if path.stem != "pause":
            assert ends[0] >= speech_end, (path.name, ends[0], speech_end)


def test_trailing_word_with_initial_fricative_after_pause_stays_one_utterance():
    scroll = _load(BENCH_FIX / "scroll.wav")
    for tail_path in (VOICE_FIX / "en_stop.wav", BENCH_FIX / "search.wav"):
        tail = _load(tail_path)
        # 360 ms pause before a word starting with unvoiced /s/.
        pcm = scroll + _silence(360) + tail + _silence(1000)
        events = _run_vad(pcm, transient_filter=True)
        ends = [t for k, t in events if k == "end"]
        assert len(ends) == 1, (tail_path.name, events)
        assert ends[0] >= (len(scroll) + len(_silence(360)) + len(tail)) / 2 / RATE, tail_path.name


# ------------------------------------------------------- Two-speed Early STT
class _ScriptedSTT:
    name = "fake:scripted-stt"

    def __init__(self, text: str = "stop", delay: float = 0.0):
        self.text = text
        self.delay = delay
        self.calls: list[int] = []

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        self.calls.append(len(pcm))
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.text


def _feed_early(early: EarlyTranscriber, *chunks: bytes, rate: int = RATE) -> bytes:
    audio = bytearray()
    step = rate * 2 // 50  # 20 ms
    for c in chunks:
        for i in range(0, len(c), step):
            piece = c[i : i + step]
            audio.extend(piece)
            early.feed(piece, audio)
    return bytes(audio)


def test_early_transcriber_two_speed_probe_notifies_and_reuses_single_call():
    async def run():
        stt = _ScriptedSTT("stop")
        seen: list[str] = []
        early = EarlyTranscriber(
            stt,
            RATE,
            pause_ms=250,
            fast_pause_ms=150,
            on_early_text=seen.append,
        )
        # 180 ms quiet is past fast_pause_ms (150) but under pause_ms (250).
        _feed_early(early, _tone(500), _silence(180))
        await asyncio.sleep(0.02)
        assert seen == ["stop"]
        assert len(stt.calls) == 1
        assert await early.take() == "stop"
        assert len(stt.calls) == 1 and early.stats.used == 1

    asyncio.run(run())


def test_early_transcriber_two_speed_discards_if_speaker_continues_and_ignores_callback_errors():
    async def run():
        stt = _ScriptedSTT("stop")

        def boom(_text: str) -> None:
            raise RuntimeError("callback failure")

        early = EarlyTranscriber(
            stt,
            RATE,
            pause_ms=250,
            fast_pause_ms=150,
            on_early_text=boom,
        )
        _feed_early(early, _tone(500), _silence(180))
        await asyncio.sleep(0.01)
        _feed_early(early, _tone(300))
        assert early.stats.discarded == 1
        assert await early.take() is None

    asyncio.run(run())


def test_early_transcriber_does_not_notify_after_cancel_or_take():
    async def run():
        gate = asyncio.Event()

        class SlowSTT(_ScriptedSTT):
            async def transcribe(self, pcm: bytes, rate: int) -> str:
                self.calls.append(len(pcm))
                await gate.wait()
                return self.text

        seen: list[str] = []
        early = EarlyTranscriber(
            SlowSTT("stop"),
            RATE,
            pause_ms=250,
            fast_pause_ms=150,
            on_early_text=seen.append,
        )
        _feed_early(early, _tone(500), _silence(180))
        early.cancel()
        gate.set()
        await asyncio.sleep(0.02)
        assert seen == []

    asyncio.run(run())


# ---------------------------------------------- VoicePipeline stop preemption
@pytest.mark.parametrize("phrase", ["Stop!", "Arrête!", "توقف!"])
def test_voice_pipeline_stop_bypasses_broken_decider(phrase: str):
    class BrokenDecider:
        def __init__(self):
            self.calls = 0

        async def decide(self, questions, *, text=""):
            self.calls += 1
            raise RuntimeError("decider offline")

    async def run():
        decider = BrokenDecider()
        stops: list[str] = []
        finals: list[str] = []
        pipe = VoicePipeline(
            _ScriptedSTT(phrase),
            decider,
            partial_every_s=60,
            on_stop=stops.append,
            on_final=finals.append,
        )

        async def chunks():
            data = _silence(120, 16000) + _tone(400, rate=16000) + _silence(700, 16000)
            step = 640
            for i in range(0, len(data), step):
                yield data[i : i + step], 16000
                await asyncio.sleep(0)

        events = await pipe.run(chunks())
        assert decider.calls == 0
        assert stops == [phrase]
        assert finals == []
        assert not pipe.had_final_decision_failure
        assert any(e.kind == "stop" and e.probability == 1.0 for e in events)

    asyncio.run(run())


def test_voice_pipeline_stop_phrase_with_extra_words_still_uses_decider():
    class CountingDecider:
        def __init__(self):
            self.calls = 0

        async def decide(self, questions, *, text=""):
            self.calls += 1
            return [Answer(q.name, q.kind, probability=0.95) for q in questions]

    async def run():
        decider = CountingDecider()
        stops: list[str] = []
        finals: list[str] = []
        pipe = VoicePipeline(
            _ScriptedSTT("stop the timer"),
            decider,
            partial_every_s=60,
            on_stop=stops.append,
            on_final=finals.append,
        )

        async def chunks():
            data = _silence(120, 16000) + _tone(500, rate=16000) + _silence(700, 16000)
            for i in range(0, len(data), 640):
                yield data[i : i + 640], 16000
                await asyncio.sleep(0)

        await pipe.run(chunks())
        assert decider.calls == 1
        assert stops == []
        assert finals == ["stop the timer"]

    asyncio.run(run())


def test_voice_pipeline_stop_without_on_stop_preserves_final_and_bypasses_decider():
    class BrokenDecider:
        async def decide(self, questions, *, text=""):
            raise RuntimeError("offline")

    async def run():
        finals: list[str] = []
        pipe = VoicePipeline(_ScriptedSTT("stop"), BrokenDecider(), partial_every_s=60, on_final=finals.append)

        async def chunks():
            data = _silence(120, 16000) + _tone(400, rate=16000) + _silence(700, 16000)
            for i in range(0, len(data), 640):
                yield data[i : i + 640], 16000
                await asyncio.sleep(0)

        events = await pipe.run(chunks())
        assert finals == ["stop"]
        assert not pipe.had_final_decision_failure
        assert events[-1].kind == "final" and events[-1].probability == 1.0

    asyncio.run(run())


def test_voice_pipeline_speculative_stop_fires_before_hangover_end_and_once():
    async def run():
        stops: list[tuple[str, int]] = []
        end_seen = False
        vad_holder: list[EnergyVAD] = []

        def make_vad(rate: int) -> EnergyVAD:
            class TrackingVAD(EnergyVAD):
                def feed(self, pcm: bytes, *, emit_speech: bool = True):
                    nonlocal end_seen
                    evs = super().feed(pcm, emit_speech=emit_speech)
                    if any(e.kind == "end" for e in evs):
                        end_seen = True
                    return evs

            v = TrackingVAD(rate=rate, transient_filter=True)
            vad_holder.append(v)
            return v

        stt = _ScriptedSTT("stop")
        pipe = VoicePipeline(
            stt,
            None,
            partial_every_s=60,
            early=True,
            early_pause_ms=250,
            speculative_stop_ms=150,
            vad_factory=make_vad,
            on_stop=lambda text: stops.append((text, 1 if end_seen else 0)),
        )

        async def chunks():
            data = _silence(120, 16000) + _tone(400, rate=16000) + _silence(700, 16000)
            for i in range(0, len(data), 640):
                yield data[i : i + 640], 16000
                await asyncio.sleep(0.002)

        await pipe.run(chunks())
        assert stops == [("stop", 0)]  # fired before VAD end, and only once
        assert pipe.early_stats.early_stops == 1
        assert pipe.early_stats.used == 1
        assert len(stt.calls) == 1

    asyncio.run(run())


# -------------------------------------------- Session PTT early-stop preempt
def test_session_ptt_early_stop_preempts_active_turn_before_release(monkeypatch):
    planning = asyncio.Event()

    class HangingPlanner(FakeProvider):
        async def stream(self, *args, **kwargs):
            planning.set()
            await asyncio.Future()
            yield ""  # pragma: no cover

    stt = _ScriptedSTT("stop")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: HangingPlanner())
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: stt)

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            await ws.send(frame())
            task = await s.start("browse forever", user=True)
            await asyncio.wait_for(planning.wait(), 2)
            obs_id = s.issue_observation(s.ring.newest())
            assert s.turn_busy()

            # Stream "stop" + 220 ms silence while still holding talk keys (no input.audio.end yet).
            seq = 1
            for chunk in (_tone(450), _silence(220)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await asyncio.sleep(0.15)
            assert not s.turn_busy()
            assert s.describe(s.tasks.get(task["task_id"]))["state"] == "stopped"
            assert obs_id not in s._observations
            assert len(s.audio) > 0  # preserved in case speaker continues

            # Releasing PTT settles cleanly with a single STT call and no extra task.
            await send(ws, "input.audio.end")
            await until(ws, "computer.label.updated", label="Paused")
            assert len(stt.calls) == 1

    asyncio.run(run())


def test_session_ptt_stop_then_continue_preserves_full_request(monkeypatch):
    planning = asyncio.Event()
    calls = {"n": 0}

    class SttSeq:
        name = "fake:seq"

        async def transcribe(self, pcm: bytes, rate: int) -> str:
            calls["n"] += 1
            return "stop" if calls["n"] == 1 else "stop the timer"

    class FirstHangsSecondFinishes(FakeProvider):
        async def stream(self, *args, **kwargs):
            if not planning.is_set():
                planning.set()
                await asyncio.Future()
            yield 'done "timer stopped"\n'

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FirstHangsSecondFinishes())
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SttSeq())

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            await ws.send(frame())
            t1 = await s.start("browse forever", user=True)
            await asyncio.wait_for(planning.wait(), 2)

            seq = 1
            for chunk in (_tone(450), _silence(220)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await asyncio.sleep(0.15)
            assert s.describe(s.tasks.get(t1["task_id"]))["state"] == "stopped"

            # Speaker continues "... the timer" before releasing PTT.
            tail = _tone(400)
            for i in range(0, len(tail), 960):
                await ws.send(HEADER.pack(2, 0, seq) + tail[i : i + 960])
                seq += 1
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="stop the timer")
            assert calls["n"] == 2

    asyncio.run(run())


# ---------------------------------------------------------- Config validation
def test_config_validates_stt_early_pause_ms_and_vad_transient_filter(monkeypatch):
    assert "stt_early_pause_ms" in CWD_CONFIG_UNTRUSTED
    assert Config().stt_early_pause_ms == 250
    assert Config().vad_transient_filter is True

    monkeypatch.setenv("FREEFALL_STT_EARLY_PAUSE_MS", "50")
    with pytest.raises(ConfigError, match="stt_early_pause_ms"):
        load_config(overrides={})

    monkeypatch.setenv("FREEFALL_STT_EARLY_PAUSE_MS", "180")
    monkeypatch.setenv("FREEFALL_VAD_TRANSIENT_FILTER", "false")
    cfg = load_config(overrides={})
    assert cfg.stt_early_pause_ms == 180
    assert cfg.vad_transient_filter is False

    with pytest.raises(ValueError, match="stt_early_pause_ms"):
        load_config(overrides={"stt_early_pause_ms": True})

    with pytest.raises(ValueError, match="vad_transient_filter"):
        load_config(overrides={"vad_transient_filter": "yes"})
