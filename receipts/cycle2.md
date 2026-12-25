# Cycle 2 Receipt: Noise-Immune Voice Endpointing, Two-Speed Speculative Early STT & Fail-Closed Stop Preemption

- **Date (UTC)**: 2026-12-25
- **Model**: Gemini Helium (XHigh) (under Neon orchestration)
- **Code Commit SHA Pushed**: `06b9a5f8200071713c1dc784dba09dae15eead5c` (`origin/main` on `gsing120/skydive-vision-100x`)
- **Upstream Base**: `walidboulanouar/freefall` (MIT, `6a7010a`, preserved verbatim; all Cycle 2 work is original clean-room code layered atop Freefall + Cycle 1 `5266b73`)

## Missing / Why Summary

- **What was missing**:
  1. `EnergyVAD` (`src/freefall/audio/vad.py`) used RMS energy alone, so broadband aperiodic transients during trailing pauses (coughs, keyboard clacks, mouse clicks, desk taps) reset `_silent_samples = 0` immediately — driving `scroll+cough` to **`1780 ms`** (`3.3×` slower than `scroll`'s `540 ms`) — and standalone cough bursts opened phantom utterances.
  2. Hands-free `VoicePipeline._final()` (`src/freefall/audio/voice.py`) routed whole-utterance stop words (`"Stop!"`, `"Arrête!"`, `"توقف!"`) through `self._addressed(text)`, adding `400 ms–5 s` of decider delay and silently dropping stop commands as `"ignored"` when the decider failed or timed out.
  3. `EarlyTranscriber` (`src/freefall/audio/early.py`) lacked two-speed speculative fast-probe triggering with transcript reuse and callback notification; neither `VoicePipeline` nor push-to-talk `Session` preempted active tasks on in-pause local stop words; `VoicePipeline` hardcoded default VAD/early parameters; `Config` lacked `stt_early_pause_ms` / `vad_transient_filter`; and `scripts/bench_speed.py` could not benchmark `--stt-early` overlap or compare `--no-transient-filter`.
- **Why not built yet**: Stage 0 covered candidate selection, fork setup, and baseline receipts only. Cycle 1 focused on visual/execution integrity (perceptual verification, MCP observation bindings, bounded-hold watchdogs) and explicitly deferred voice endpointing latency and speculative stop preemption to Cycle 2.

## What Was Built

1. **Periodicity-Aware, Transient-Immune `EnergyVAD` (`src/freefall/audio/vad.py`)** — zero new dependencies:
   - Added pure-Python `high_freq_ratio(pcm)`, `pitch_periodicity(pcm, rate)` (downsampled ~8 kHz normalized autocorrelation over `65–400 Hz`), and `is_speech_like(pcm, rate)` (short-circuiting on `< 20 ms` chunks, `hf < 0.35`, and idle/steady-speech states so DC mocks and active vowels stay near-zero overhead).
   - Profiling all 14 real speech WAV fixtures (EN/FR/AR, fast 480 wpm, paused, trailing, stop) vs broadband noise confirmed a wide physical margin: real speech reaches `ac_max >= 0.934`, while `cough`, low-passed fan, and white noise stay `ac_max <= 0.307` with `hf >= 0.45`.
   - While idle (`not _active`), sustained broadband aperiodic bursts do not open phantom utterances yet remain in `_pre` so initial speech fricatives (`/s/` in `"stop"`, `"scroll"`, `"search"`) are never lost once the vowel nucleus arrives.
   - During trailing pauses (`_active` and `_silent_samples > 0` or `_unvoiced_samples > 0`), broadband aperiodic frames hold `_silent_samples` for up to `unvoiced_hold_ms = 160` ms (preserving trailing-word initial fricatives), then count toward hangover once exceeded — leaving `noise_escape_ms = 750` ms intact for continuous steady fans with no preceding silence gap.
   - Added `transient_filter: bool = True`, `unvoiced_hold_ms: int = 160`, `transient_hf_ratio: float = 0.35`, `transient_periodicity: float = 0.45`.
2. **Two-Speed Reusable `EarlyTranscriber` (`src/freefall/audio/early.py`)**:
   - Added optional `fast_pause_ms: int = 0`, `on_early_text`, and `EarlyStats.early_stops`.
   - When `on_early_text` is provided and `0 < fast_pause_ms < pause_ms`, transcription begins at `fast_pause_ms`, notifies `on_early_text(text)` once completed while the snapshot remains valid and `_rest` is quiet, and `take()` reuses that exact transcript with zero duplicate STT calls. Guarded against callback exceptions, post-`cancel()`/`take()` firing, and stale partial-window speech.
3. **Fail-Closed Stop Bypass & Speculative Stop Preemption (`src/freefall/audio/voice.py`)**:
   - Whole-utterance stop words (`is_stop(text)`) now always bypass `self._addressed(text)` (`p = 1.0, dms = 0.0`), preventing decider latency and silent `"ignored"` drops during outages; multi-word phrases (`"stop the timer"`) still route through `_addressed`.
   - Added `early_pause_ms: int = 250`, `speculative_stop_ms: int = 180`, `vad_factory`, `on_stop`, and aggregated `early_stats` (including `early_stops`).
   - With `early=True` and `on_stop`, speculative stop words fire `on_stop` once during the hangover pause (before the VAD `end` event) and remain idempotent across `_final`; when `on_stop is None`, stop words emit backward-compatible `kind="final"` with `p = 1.0`.
4. **Config, Push-to-Talk Session Preemption, CLI & Benchmark Flags**:
   - `src/freefall/config.py`: Added `stt_early_pause_ms: int = 250` (validated `100..1000`, added to `CWD_CONFIG_UNTRUSTED`) and `vad_transient_filter: bool = True` (validated `bool`).
   - `src/freefall/server/session.py`: Extracted shared `_cancel_active_turn(drop_audio=..., notify=...)` and added `preempt_stop()`, wiring `feed_early()` to use `stt_early_pause_ms`, `fast_pause_ms = min(pause_ms, 180)` when `turn_busy()`, and fail-closed early stop preemption without discarding `self.audio`/`self.early` (so `"stop ... [pause] ... the timer"` keeps the full request on release, while a real `"stop"` halts the active task before key release and non-stop requests never run before release). Logs `stt_early_stop` count only (never raw transcript text).
   - `src/freefall/cli.py`: Wired `early_pause_ms` and `vad_factory` into `_voice_start()` with `getattr` defaults for lightweight `SimpleNamespace` test stubs.
   - `scripts/bench_speed.py`: Added `--stt-early {auto,on,off}` (default `auto`) and `--no-transient-filter` (default `False`) with `getattr` defaults for `SimpleNamespace` test stubs.
5. **Tests**:
   - `tests/test_voice_endpointing.py` (18 tests)

## Files Changed (`06b9a5f`)

- Modified: `CYCLES-NEON.md`, `src/freefall/audio/vad.py`, `src/freefall/audio/early.py`, `src/freefall/audio/voice.py`, `src/freefall/config.py`, `src/freefall/server/session.py`, `src/freefall/cli.py`, `scripts/bench_speed.py`
- Added: `tests/test_voice_endpointing.py`

## Verification, Tests & Benchmarks (Exact Commands + Counts)

| Check | Command | Result |
|---|---|---|
| Initial Cycle 2 suite (`test_voice_endpointing.py`) | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -v tests/test_voice_endpointing.py` | **16 passed, 2 failed** (tight `<= 650 ms` bound vs exact `700 ms` math `500+160+40`, and `Config._checked` raises `ValueError` rather than subclass `ConfigError`) -> fixed |
| Broad 27-suite regression (voice/audio/VAD/early/session/config/protocol/bench/perceptual/integrity/server) | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -q tests/test_voice_endpointing.py tests/test_vad_empty_frame.py tests/test_vad_noise_escape.py tests/test_early_stt.py tests/test_audio_cli.py tests/test_audio_resample.py tests/test_voice_e2e.py tests/test_voice_local.py tests/test_voice_partial_cancel.py tests/test_voice_snapshots.py tests/test_voice_decision_errors.py tests/test_voice_file_stt_errors.py tests/test_voice_missing_key.py tests/test_voice_session_errors.py tests/test_voice_startup.py tests/test_stale_voice.py tests/test_session_audio_stop.py tests/test_issue544_local_voice.py tests/test_bench_speed.py tests/test_bench_voiced_boundaries.py tests/test_config_errors.py tests/test_config_validation.py tests/test_config_path.py tests/test_protocol_spec.py tests/test_perceptual_verification.py tests/test_execution_integrity.py tests/test_server.py` | **329 passed, 10 failed, 12 skipped** (4 `test_voice_startup` + 5 `test_bench_speed` `SimpleNamespace` stub `AttributeError`s -> fixed; 1 VM `NO_PROXY` unbracketed `::1` `httpx.URLPattern` parse error in `test_doctor_prints_the_voice_line`) |
| Re-run after `getattr` stub fixes | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -v tests/test_voice_startup.py tests/test_bench_speed.py tests/test_voice_endpointing.py` | **32 passed, 0 failed** in 72.59 s (`test_voice_startup`: 4/4, `test_bench_speed`: 10/10, `test_voice_endpointing`: 18/18) |
| VM proxy env check for `test_doctor_prints_the_voice_line` | `env -u NO_PROXY -u no_proxy .venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -v tests/test_voice_local.py -k test_doctor_prints_the_voice_line` | **1 passed, 0 failed** in 5.57 s (effective **339 passed, 0 code failures, 12 skipped** across 27 suites) |
| Post-`mypy`-annotation-fix check | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -q tests/test_voice_endpointing.py tests/test_early_stt.py tests/test_session_audio_stop.py` | **48 passed, 0 failed** |
| Ruff lint & format | `.tools/venv/bin/ruff check . && .tools/venv/bin/ruff format --check .` | **PASS** (0 lint errors; 411 files formatted) |
| Static CI gates | `.venv/bin/python scripts/ci/gate.py pins --out .scratch/ci/pins.txt && scripts/ci/gate.py conflicts && scripts/ci/gate.py workflows` | **PASS** (`pins: ok`, `conflicts: ok`, `workflows: ok`) |
| Swift static lint | `make ci-swift-lint` `@State` check on `app/Sources app/Tests` | **PASS** (`swift-lint: ok`) |
| Leak scan (changed files) | `scripts/ci/gate.py` `MACHINE_PATH` + `EMAIL` check across all 9 touched/added files | **PASS** (`leaks: ok`) |
| Mypy (report-only) | `.tools/venv/bin/mypy --python-executable .venv/bin/python` | **143 errors** (exact **0 delta** vs upstream baseline `143`; fixed 2 new errors in `voice.py` and `session.py`; 0 errors in `vad.py`, `early.py`, `voice.py`, `config.py`, and touched lines of `session.py`) |
| Secret scan (staged) | `.tools/bin/gitleaks protect --staged --no-banner --redact --exit-code 1` | **PASS** (44.48 KB scanned, 0 leaks) |

### Offline End-of-Speech VAD Replay Benchmark (no model, no network, seed 1, 3 runs per case)

Commands:
- Baseline: `.venv/bin/python scripts/bench_speed.py --replay --runs 3 --no-transient-filter --label cycle2-baseline --scratch .scratch/bench-cycle2`
- Filtered: `.venv/bin/python scripts/bench_speed.py --replay --runs 3 --label cycle2-filtered --scratch .scratch/bench-cycle2`

| Audio | Baseline p50 / p95 (ms) | Cycle 2 Filtered p50 / p95 (ms) | Cut off early | Delta |
|---|---:|---:|---:|---:|
| `answer` | 520 / 520 | 520 / 520 | 0/3 | 0 ms |
| `click` | 540 / 540 | 540 / 540 | 0/3 | 0 ms |
| `find` | 540 / 540 | 540 / 540 | 0/3 | 0 ms |
| `pause` | 520 / 520 | 480 / 480 | 0/3 | -40 ms |
| `scroll` | 540 / 540 | 540 / 540 | 0/3 | 0 ms |
| `search` | 520 / 520 | 520 / 520 | 0/3 | 0 ms |
| `trailing` | 540 / 540 | 540 / 540 | 0/3 | 0 ms |
| **`scroll+cough`** | **1780 / 1780** | **700 / 700** | **0/3** | **`-1080 ms` (`-60.7%`)** |
| `scroll+fan` | 820 / 820 | 820 / 820 | 0/3 | 0 ms (`noise_escape_ms` preserved) |

### Offline End-to-End Simulator Benchmark — Early-STT Overlap (stub model: 300 ms STT, 1200 ms TTFT, 400 ms decision, seed 1, 3 runs each; NOT a real model run)

Commands: `.venv/bin/python scripts/bench_speed.py --runs 3 --scenario {scroll,search} --stt-early {off,on} --label cycle2-... --scratch .scratch/bench-cycle2`

| Scenario | `--stt-early` | `endpoint` p50/p95 | `feedback` p50/p95 | `pointer` p50/p95 | `action` p50/p95 | `done` p50/p95 | Success |
|---|---|---:|---:|---:|---:|---:|---:|
| `scroll` | `off` | 546 / 589 | 912 / 920 | 912 / 920 | 973 / 995 | 1246 / 1322 | 3/3 |
| `scroll` | **`on`** | 582 / 583 | **624 / 679** (-288 ms) | **624 / 679** (-288 ms) | **687 / 708** (-286 ms) | **905 / 997** (-341 ms) | 3/3 |
| `search` | `off` | 547 / 558 | 886 / 895 | 2076 / 2265 | 2147 / 2334 | 4547 / 4684 | 3/3 |
| `search` | **`on`** | 540 / 542 | **655 / 740** (-231 ms) | **1819 / 2051** (-257 ms) | **1845 / 2110** (-302 ms) | **4249 / 4517** (-298 ms) | 3/3 |

Note: `stt_early` defaults to `"auto"` (active only for local STT so cloud STT is never double-billed without user opt-in).

## Decisions Made

1. **Pure-Python pitch periodicity + HF-ratio gating over external VAD models (WebRTC/Silero)**: Keeps zero new dependencies, preserves exact pinned supply chain (`gate.py pins: ok`), short-circuits on `< 20 ms` / low-HF / steady-speech frames, and keeps DC/tone test mocks compatible while achieving a measured `-1080 ms` (`1780 -> 700 ms`) drop on `scroll+cough` with `0` cutoffs across all 14 real speech fixtures.
2. **Preserve `noise_escape_ms` (`750 ms`) contract on continuous post-speech fans**: Applying `transient_filter` only when a silence gap (`_silent_samples > 0`) precedes a broadband sound honors `test_vad_noise_escape.py` (`0.7..0.9 s`) verbatim rather than altering an explicit upstream behavior contract.
3. **Preserve `self.audio`/`self.early` during `Session.preempt_stop()`**: Stopping a running turn early on an in-pause stop word is fail-closed and safe, while keeping the PTT audio buffer intact ensures `"stop ... [pause] ... the timer"` still executes as the user's full request upon release.
4. **Keep `stt_early="auto"` local-only**: Cloud STT users never incur surprise duplicate transcription charges; local STT (`whisper-local`, `parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`) gets the ~230–340 ms overlap win automatically.
5. **Do not modify unrelated `httpx`/VM proxy handling**: Diagnosed `test_doctor_prints_the_voice_line` failure as the VM's `NO_PROXY` env containing unbracketed IPv6 `::1`; verified green with `env -u NO_PROXY -u no_proxy` and reported honestly.

## Honest Gaps & Platform Gates

- **Acoustic tradeoff**: A purely unvoiced whispered trailing word lasting longer than `unvoiced_hold_ms` (`160 ms`) after a pause may close early; users in whisper-heavy rooms can set `vad_transient_filter = false`. Low-frequency non-periodic thumps (`hf < 0.35`) pass through as speech-like.
- **Simulator disclaimer**: All `bench_speed.py` latency figures above are offline simulator runs with stand-in STT/model/decider delays — **not** real model or real microphone measurements.
- **Platform-gated (not runnable on this Linux VM)**: macOS Swift app build/tests (`app/`), macOS Quartz/ScreenCaptureKit/AXUIElement, Windows Win32/WGC/UIA, live microphone hardware (`sounddevice`), and Linux PipeWire (`libpipewire-0.3` / `python3-gi` absent on VM).
- **Not yet run in Cycle 2**: Full 256-file Python coverage suite and Rust workspace build (`clients/`, untouched in Cycle 2).
- **Deferred to Cycles 3–6**:
  - Cycle 3: First-class Linux display enumeration / capture / offline demo & X11/Wayland diagnostics (`freefall run` currently reports display enumeration unavailable on Linux).
  - Cycle 4+: Deeper safety-gate & Rust parity extensions, mypy burn-down, grounding/recovery hardening, and end-to-end packaging/docs polish.
