# Skydive 100x — Neon Orchestration Cycles

Append-only cycle log for the 6-cycle Skydive 100x build on top of `walidboulanouar/freefall` (MIT; upstream history, `LICENSE`, and attribution preserved verbatim). Never delete or rewrite prior entries.

---

## Cycle 1 — Perceptual Action Verification & Execution Integrity

### (a) What was missing in the prompt/plan so far
1. **No perceptual action verification against ambient motion**: In upstream `v0.3.1` (`6a7010a`), `Session.media()` marks any frame whose JPEG bytes differ from the previous frame as `changed=True`. On any real desktop with a playing video, live ticker, clock, spinner, or animated banner (such as `scripts/bench_speed.py --busy-screen`), every frame is `changed=True`. As a result:
   - `Brain.screen_moved()` falsely reports instant `scroll` commands as `done` even when the target viewport never scrolled at all (only an ambient banner moved).
   - `Brain._settle()` falsely treats an unrelated ambient frame tick as an app reaction after a failed `click`, `double`, `el_press`, or `press return`, suppressing `"No visible screen change"` feedback to the planner.
   - There was no optical scroll-direction verification to distinguish rigid scroll translation in the expected direction from ambient noise or opposite-direction movement.
2. **Brittle exact-byte target staleness check**: `server/dispatch.py:stale()` compared a 17×17 target crop with exact raw byte inequality (`pixels(frame) != pixels(latest)`), causing false-positive `stale_target` aborts under harmless JPEG re-compression jitter or 1-pixel antialiasing/caret fringe while lacking structured perceptual patch metrics.
3. **Unbound MCP observe-then-act execution (TOCTOU gap)**: `freefall_observe` returned a screenshot and `seq`, while `freefall_act` and `freefall_point` accepted commands with no cryptographic, single-use observation binding. An external MCP agent could observe frame N, stall while a dialog or window switch occurred, and inject clicks onto an unrelated screen—or replay an old action against a stale observation.
4. **No bounded-hold fail-safe watchdog & unbounded MCP stop timeout**: `Executor` and `Brain` released held keys/mouse on run exit or interrupt, but imposed no maximum continuous hold duration (`max_hold_s`) while a turn or wait is active; a stalled planner or long wait after `hold mouse` / `hold shift` could leave inputs held down indefinitely. Meanwhile `mcp.Bridge.call` did not apply `QUERY_TIMEOUT` to `stop`.

### (b) Why it was not built yet
- Stage 0 focused exclusively on live candidate evaluation (8 open-source repositories), clean-room architectural teardowns, establishing the official MIT-preserving fork (`gsing120/skydive-vision-100x`), verifying the Linux VM toolchain, and capturing honest baseline metrics and platform-gate receipts (`SELECTION.md`, `receipts/stage0.md`). No product code changes were permitted during Stage 0.
- Additionally, upstream Freefall's `replan_ax` work only guarded mid-stream replans using client-provided `changed_rect` + accessibility tables (unavailable in full-screen/Linux/browser-canvas sessions and unused by `screen_moved()`, `_settle()`, `stale()`, or MCP `act`).

### (c) Rewritten 100x Prompt for Cycle 1
Build a zero-new-dependency, clean-room **Perceptual Action Verification & Execution Integrity Engine** directly into Freefall's Python brain and MCP layer, preserving 100% backward compatibility with the JSON Schema v1 wire protocol, upstream tests, and MIT attribution:

1. **Perceptual Verification Engine (`src/freefall/capture/verify.py`)** using pure Python + Pillow (already pinned):
   - `patch_changed(before, after, box, ...) -> PatchDiff`: Noise-tolerant RGB/luma patch comparison (mean absolute difference + changed-pixel ratio above per-pixel delta) that ignores JPEG re-compression jitter and single-pixel fringe while reliably flagging real visual shifts/occlusions.
   - `ambient_tile_mask(baseline_frames, exclude_rects, ...)`: Automatic coarse-grid ambient motion detector derived from pre-action `FrameRing` history plus any explicit `exclude_rects` (e.g., `Brain._changing_areas`), requiring no client-side `changed_rect` support.
   - `meaningful_change(before, after, baseline_frames, exclude_rects, ...) -> ScreenChange`: Distinguishes genuine non-ambient UI reactions from ambient-only animations (live tickers, clocks, videos) and sub-threshold compression noise.
   - `verify_scroll(before, after, *, x, y, dx, dy, baseline_frames, exclude_rects, ...) -> ScrollVerification`: Combines ambient masking, 1D strip/block SAD optical translation search along the commanded scroll axis (verifying shift magnitude and expected direction), and non-ambient viewport-change fallback for solid-color/virtualized/fixture views.
2. **Wire Perceptual Verification into Dispatch & Brain (`src/freefall/server/dispatch.py`, `src/freefall/brain/loop.py`, `src/freefall/server/session.py`)**:
   - Upgrade `dispatch.stale()` to use `patch_changed` (keeping all existing contracts: `ELEMENT_REF_VERBS`, `READS_ITS_FRAME`, 1.5 s grace window, geometry/display checks).
   - Capture pre-action frame + recent `FrameRing` baseline frames at mutation time in `Brain`, and upgrade `Brain.screen_moved(cmd=...)` and `Brain._settle()` so instant scrolls and click/Return settles are immune to ambient animated banners/videos while preserving 100% compatibility with solid-color and `BenchFixture` tests.
3. **Execution Integrity — Single-Use MCP Observation Bindings, Priority Stop, & Bounded Hold Watchdog (`src/freefall/config.py`, `src/freefall/act/executor.py`, `src/freefall/brain/loop.py`, `src/freefall/server/session.py`, `src/freefall/mcp/__init__.py`)**:
   - `freefall_observe()` issues a cryptographically random, single-use `observation_id` bound to `(frame_seq, frame_t, hold_generation, mode, target_app, frame, baseline_frames)`.
   - `freefall_act(lines, observation_id=None)` and `freefall_point(instruction, observation_id=None)` stay backward-compatible when omitted, and when supplied atomically consume the token and fail closed on unknown/replayed tokens, mode/target changes, capture holds, `stop()`, geometry changes, or non-ambient screen changes (while tolerating ambient-only animations!).
   - `freefall_stop()` applies bounded `QUERY_TIMEOUT` in `Bridge.call`, immediately invalidates all pending observation bindings, cancels active hold watchdogs, and reports `invalidated_observations`.
   - Configurable `max_hold_s` (default `10.0`, validated `0.1..30.0`, listed in `CWD_CONFIG_UNTRUSTED`) enforced by a fail-closed hold watchdog in both `Executor` and `Brain` (`BrainConfig.max_hold_s`) that automatically releases stuck keys/mouse (dragging mouse back to `pressed_at` first) and surfaces explicit telemetry/feedback if a hold ever exceeds the safety ceiling.
4. **Verification, Benchmarks & Security Receipts**:
   - Add thorough unit and end-to-end tests covering noise-tolerant `stale()`, optical scroll verification (valid shift, opposite shift, static viewport under animated banner, solid-color/fixture compatibility), ambient-immune `_settle()`, single-use `observation_id` lifecycle/TOCTOU/replay/ambient tolerance, bounded-hold watchdog auto-release, and `CWD_CONFIG_UNTRUSTED` protection for `max_hold_s`.
   - Run targeted + regression pytest suites, `ruff check`, `ruff format --check`, `scripts/ci/gate.py` (`pins`, `conflicts`, `workflows`, `leaks` on changed files), `gitleaks`, and `scripts/bench_speed.py` (including `--busy-screen`), recording exact commands, pass/fail counts, commit SHAs, and honest platform gates in `receipts/cycle1.md`.

---

## Cycle 2 — Noise-Immune Voice Endpointing, Two-Speed Speculative Early STT & Fail-Closed Stop Preemption

### (a) What was missing in the prompt/plan so far
1. **Non-speech transient spikes blow up hands-free VAD endpoint latency**: In baseline `src/freefall/audio/vad.py`, `EnergyVAD` uses RMS energy alone with a fixed `500 ms` silence hangover and a `750 ms` steady-noise escape. Any broadband aperiodic transient arriving during a trailing pause (cough, keyboard clack, mouse click, desk tap) resets `_silent_samples = 0` immediately — driving `scroll+cough` to **`1780 ms`** (`3.3×` slower than `scroll`'s `540 ms`) on `scripts/bench_speed.py --replay --runs 3` — and standalone broadband cough bursts (`cough.wav`) can falsely open phantom utterances and trigger wasted STT calls.
2. **Acoustic separation was unexploited**: Profiling all 16 committed WAV fixtures (English, French, Arabic, fast 480 wpm speech, paused/trailing utterances) plus `cough.wav`, low-passed fan noise, and white noise reveals a huge zero-dependency physical margin: every real speech fixture reaches pitch autocorrelation **`ac_max >= 0.934`** (vowels/nasals `0.70–0.999`), whereas broadband aperiodic noise (`cough`, `fan_lp`, `white_noise`) stays at **`ac_max <= 0.307`** with high-frequency difference ratio `hf >= 0.45`.
3. **Safety & latency bug in hands-free `VoicePipeline` stop handling**: In `src/freefall/audio/voice.py`, `_final()` routed whole-utterance stop words (`"Stop!"`, `"Arrête!"`, `"توقف!"`) through `self._addressed(text)` — adding up to `400 ms–5 s` of decider latency AND silently dropping `"Stop!"` as `"ignored"` whenever the decider failed or timed out (`p is None`).
4. **No two-speed speculative early transcription or fail-closed stop preemption**: `EarlyTranscriber` (`src/freefall/audio/early.py`) supported only a single `pause_ms = 250` snapshot with no fast-probe callback to preempt a running task on spoken stop words during the pause (while reusing the completed transcript so zero duplicate STT calls occur if speech stays quiet). Neither `VoicePipeline` nor `Session` pre-empted active tasks on early local stop detection, `VoicePipeline` hardcoded default `EnergyVAD` and `EarlyTranscriber` parameters, `Session` had no configurable `stt_early_pause_ms`, and `scripts/bench_speed.py` could not measure `stt_early="on"` overlap or compare `transient_filter=True` vs `False`.

### (b) Why it was not built yet
- Stage 0 established the MIT-preserving fork (`gsing120/skydive-vision-100x`) and baseline receipts only.
- Cycle 1 prioritized visual/execution integrity (pure-Pillow perceptual action verification, optical scroll verification, single-use MCP `observation_id` bindings, and bounded-hold watchdogs) and explicitly deferred voice endpointing latency and speculative stop preemption to Cycle 2.

### (c) Rewritten 100x Prompt for Cycle 2
Build a zero-new-dependency, pure-Python **Noise-Immune Voice Endpointing, Two-Speed Speculative Early STT & Fail-Closed Stop Preemption** layer across Freefall's audio pipeline, session, CLI, and benchmark harness — preserving 100% backward compatibility with existing tests, JSON Schema v1 wire contracts, cloud-egress privacy rules (`stt_early="auto"` stays local-only), and upstream MIT attribution:

1. **Periodicity-Aware, Transient-Immune `EnergyVAD` (`src/freefall/audio/vad.py`)**:
   - Add pure-Python `high_freq_ratio(pcm)` and `pitch_periodicity(pcm, rate)` (downsampled ~8 kHz normalized autocorrelation over `65–400 Hz`, short-circuiting immediately when `hf < 0.35`, `< 20 ms`, or during active continuous speech so quiet/steady-speech overhead stays near zero and DC/tone test mocks stay 100% compatible).
   - Add `transient_filter: bool = True`, `unvoiced_hold_ms: int = 160`, `transient_hf_ratio: float = 0.35`, and `transient_periodicity: float = 0.45`.
   - When `not _active`: prevent sustained broadband aperiodic bursts (coughs, taps, fans) from opening phantom utterances while keeping them in `_pre` so initial speech fricatives (`/s/` in `"stop"`, `"scroll"`, `"search"`) are never lost once the vowel nucleus arrives.
   - When `_active` and in a pause (`_silent_samples > 0` or `_unvoiced_samples > 0`): hold `_silent_samples` for up to `unvoiced_hold_ms` on broadband aperiodic frames (so initial fricatives of trailing words like `"scroll... [pause]... search"` credit back cleanly and reset silence), and once pure aperiodic sound exceeds `unvoiced_hold_ms`, count it toward silence so coughs/clicks cannot hold utterances open — while keeping `noise_escape_ms` (`750 ms`) intact for continuous post-speech steady fans with no preceding silence gap.
   - Document the honest tradeoff: pure unvoiced whispered trailing words longer than `unvoiced_hold_ms` after a pause may require `vad_transient_filter = false`.
2. **Two-Speed Reusable `EarlyTranscriber` (`src/freefall/audio/early.py`)**:
   - Keep `EarlyTranscriber(stt, rate, pause_ms=250, ...)` backward-compatible.
   - Add optional `fast_pause_ms: int = 0` (when `0 < fast_pause_ms < pause_ms` and `on_early_text` is provided, start the speculative STT run at `fast_pause_ms`, invoke `on_early_text(text)` once completed while the snapshot remains valid, and reuse that exact transcript in `take()` with zero duplicate STT calls if the speaker stays quiet; speaking again discards cleanly). Guard callbacks against exceptions and post-`cancel()`/`take()` firing.
3. **Fail-Closed Stop Bypass & Speculative Stop Preemption in `VoicePipeline` (`src/freefall/audio/voice.py`)**:
   - Fix `_final()` so whole-utterance stop words (`is_stop(text)`) **always** bypass `self._addressed(text)` (`p = 1.0, dms = 0.0`) — zero decider latency and never dropped as `"ignored"` during decider outages. Multi-word tasks like `"stop the timer"` stay routed through `_addressed`.
   - Add optional `vad_factory`, `early_pause_ms: int = 250`, `speculative_stop_ms: int = 180`, `on_stop`, and aggregated `early_stats` (including `early_stops`).
   - When `early=True` and `on_stop` is set, run the fast speculative probe and preemptively invoke `on_stop(text)` once per utterance during the pause as soon as `is_stop(clean_transcript(text))` matches (idempotent across `_final`, emitting `VoiceEvent("stop", ...)` when `on_stop` is set and preserving `kind="final"` when `on_stop is None`).
4. **Config, Push-to-Talk Session Preemption, CLI & Honest Benchmarks (`src/freefall/config.py`, `src/freefall/server/session.py`, `src/freefall/cli.py`, `scripts/bench_speed.py`)**:
   - Add validated `stt_early_pause_ms: int = 250` (`100..1000`, in `CWD_CONFIG_UNTRUSTED`) and `vad_transient_filter: bool = True`.
   - Wire `Session.feed_early()` to use `stt_early_pause_ms`, engage `fast_pause_ms = min(pause_ms, 180)` when interrupting an active turn (`self.turn_busy()`), and run fail-closed `Session.preempt_stop()` when `is_stop(clean_transcript(text))` hits while a turn is busy — cancelling the active job/Live tools, invalidating MCP observations, and setting `fresh_after` **without** clearing `self.audio`/`self.early` so `"stop... [pause]... the timer"` still finishes on release while a real `"stop"` stops immediately before key release (and non-stop acting requests like `"click the send button"` still never run before release).
   - Wire `vad_factory` and `early_pause_ms` into `cli._voice_start()`.
   - Add `--no-transient-filter` and `--stt-early {auto,on,off}` to `scripts/bench_speed.py` (preserving defaults for apples-to-apples comparisons; saving Cycle 2 results separately under `.scratch/bench-cycle2/`).
5. **Tests, Benchmarks & Verification Receipts**:
   - Add `tests/test_voice_endpointing.py` covering acoustic features, cough/click/fan/fricative/all-14-speech-WAV replay safety, two-speed `EarlyTranscriber`, `VoicePipeline` stop bypass + speculative stop + `early_stats`, `Session` PTT early-stop preemption (stop-only vs `"stop... the timer"` vs idle vs non-stop), and config validation.
   - Run targeted + regression pytest suites, `scripts/bench_speed.py --replay` (with and without `--no-transient-filter`), `scripts/bench_speed.py` (`--stt-early auto` vs `--stt-early on`), `ruff check`, `ruff format --check`, static CI gates (`pins`, `conflicts`, `workflows`, `leaks` on changed files), `ci-swift-lint`, `mypy`, and `gitleaks`; record exact results, commit SHAs, decisions, and honest gaps in `receipts/cycle2.md`.

---

## Cycle 3 — First-Class Linux Platform Reach, X11 Privacy Blackout, Closed-Loop Visual Recovery & Zero-Model Action/Grounding Expansion

### (a) What was missing in the prompt/plan so far
1. **Python CLI, capture, display enumeration, and diagnostics were non-functional on Linux**:
   - `src/freefall/capture/displays.py` raised `CaptureError("display enumeration is macOS (Quartz) and Windows (Win32) only; there is none on linux")` for both `list_displays()` and `cursor_position()`, breaking `make demo` (`freefall run --provider fake:demo`), `freefall bench capture`, and local `freefall mcp` on Linux despite `mss` already being a pinned dependency.
   - `src/freefall/capture/backends.py` attempted `SCKBackend` (`ScreenCaptureKit`) first on Linux, offered no Linux-specific `--exclude-app` / `sck` guidance, and `MSSBackend` captured raw root screenshots without blacking out open password-manager windows (unlike `clients/linux/src/x11.rs` + `clients/core/src/privacy.rs`).
   - `src/freefall/cli.py` ran `_perm_checks_macos()` (`Quartz`/`AVFoundation`) and `/usr/bin/defaults` (`app_selection()`) on Linux, printed macOS `"pt"` units and `Freefall.app` setup instructions in `freefall doctor`, and crashed inside `QuartzBackend` if `--live` was requested on Linux instead of failing closed with explicit guidance toward `freefall-linux`.
2. **No closed-loop auto-inspect recovery when pixel actions produce no screen change**:
   - In `src/freefall/brain/loop.py`, Cycle 1's `_settle()` detected when a `click` or `double` caused no non-ambient screen change (`no_change`), but the next turn still received the same downscaled full-screen frame (`1280 px` wide), causing repeat misses on small/low-contrast UI targets until the repeat guard aborted the task.
3. **Cross-platform AX role blind spot in `LiveAgent` `Resolver` & narrow instant-command coverage**:
   - `src/freefall/live/resolve.py` matched only macOS `AX*` role names (`AXButton`, `AXTextField`, ...) and penalized normalized lowercase roles (`button`, `field`, `combobox`, `password`, `link`, `checkbox`, `radio`, `tab`, `menuitem`, `text`, `row`, `cell`, `disclosure`) emitted by Linux (`atspi.rs`) and Windows (`uia.rs`) clients.
   - `src/freefall/instant.py` lacked zero-model shortcuts for everyday clipboard/selection/redo/horizontal-scroll/top-bottom navigation (`copy`, `paste`, `cut`, `select all`, `redo`, `scroll left/right`, `scroll to top/bottom`), forcing unnecessary VLM round-trips (`1.2–4.5 s` latency + token spend).

### (b) Why it was not built yet
- Stage 0 established selection/fork metadata and documented the Linux CLI failure honestly as a baseline gap (`SELECTION.md`, `receipts/stage0.md`).
- Cycle 1 built the pure-Pillow perceptual verification engine, MCP single-use `observation_id` bindings, and bounded-hold watchdogs, deferring Linux CLI/capture parity to Cycle 3.
- Cycle 2 focused on voice endpointing latency (`EnergyVAD` transient filter) and fail-closed early STT stop preemption, again explicitly deferring first-class Linux platform reach and recovery/grounding upgrades to Cycle 3.

### (c) Rewritten 100x Prompt for Cycle 3
Deliver **first-class Linux CLI & X11 capture/privacy parity, closed-loop visual miss recovery, cross-platform Live AX role resolution, and expanded zero-model instant actions** using zero new dependencies, preserving 100% compatibility with upstream safety/parity fixtures, JSON Schema v1 contracts, and MIT attribution:

1. **Linux Display Enumeration, Cursor Query & X11 Password-Manager Blackout (`src/freefall/capture/displays_linux.py`, `src/freefall/capture/displays.py`, `src/freefall/capture/backends.py`, `src/freefall/act/backend.py`)**:
   - Add `displays_linux.py` using already-pinned `mss` + pure-Python `ctypes` `libX11` (and `/proc/<pid>/comm` / `WM_CLASS` / `WM_NAME` + `_NET_CLIENT_LIST_STACKING` occlusion):
     - Display server detection (`x11`, `wayland`, `none`) matching `clients/linux/src/display.rs`.
     - Real `list_displays()` and `cursor_position()` on Linux X11 (supporting single/multi-monitor origins, primary heuristic, and `Xvfb`!).
     - Clear, honest `CaptureError` diagnostics naming `linux` when headless (neither `DISPLAY` nor `WAYLAND_DISPLAY` set) or Wayland-only (guiding to `freefall-linux` / ScreenCast portal).
     - `x11_password_manager_rects()` & `blackout_rects()` mirroring `clients/core/src/privacy.rs` + `clients/linux/src/x11.rs` (`PASSWORD_MANAGER_APPS` + `PASSWORD_MANAGER_TITLES`, hidden/depth occlusion checks), wired into `MSSBackend.grab()` on Linux before and after grab so vaults never leak into frames.
   - Update `displays.py` and `backends.py` to dispatch cleanly on `sys.platform.startswith("linux")` (and update `tests/test_capture_display_contract.py` unsupported-OS placeholder from `"linux"` to `"freebsd"` while adding comprehensive Linux unit + live `Xvfb` tests).
   - Update `act/backend.py` so `live_backend()` fails cleanly with a Linux-specific `RuntimeError` pointing to `freefall-linux` rather than crashing with `ModuleNotFoundError: Quartz`.
2. **First-Class Linux `freefall doctor`, `make demo`, `bench`, & CLI Polish (`src/freefall/cli.py`)**:
   - Implement `_perm_checks_linux()` for `freefall doctor`: Display server (`X11` / `Wayland` / `none`), Screen capture (`mss` / `libpipewire-0.3.so.0`), Accessibility (`AT-SPI` bus/launcher), Live input (explicit honest boundary pointing to `freefall-linux --mode background`), and Microphone (`sounddevice` with `_MIC_QUERY_TIMEOUT_S`).
   - Fix `cmd_doctor()`, `_model_fixes()`, `_run_async()`, and `build_parser()` so Linux reports `"px"` units, avoids macOS `app_selection()` / `Freefall.app` prompts, and provides accurate Linux setup steps — making `make demo` (`freefall run --provider fake:demo --decider local --text "show me a dry run"`), `freefall doctor`, and `freefall bench capture` work end-to-end under X11 / `Xvfb`!
3. **Closed-Loop Auto-Inspect Recovery on Failed Clicks (`src/freefall/brain/loop.py`)**:
   - When non-dry-run `_settle()` finds `no_change` after a pixel `click` or `double` (`x`, `y`), automatically crop & upscale a bounded high-detail neighborhood around `(x, y)` from the newest frame into `self.extra_images` (once per coordinate cluster via `_auto_zoomed_pts`, skipping safely on synthetic non-JPEG test bytes) so the next planner turn immediately inspects the missed control without burning an extra turn on `inspect`.
4. **Cross-Platform `Resolver` Role Parity & Expanded Zero-Model Instant Commands (`src/freefall/live/resolve.py`, `src/freefall/instant.py`)**:
   - Extend `TEXT_ROLES`, `BUTTON_ROLES`, `ROLE_WORDS`, and `INTERACTIVE` in `resolve.py` to support normalized Linux/Windows roles (`field`, `combobox`, `password`, `button`, `link`, `checkbox`, `radio`, `tab`, `menuitem`, `text`, `row`, `cell`, `disclosure`).
   - Expand `instant.py` with safe, exact-phrase zero-model commands (`copy`, `paste`, `cut`, `select all`, `redo`, `scroll left/right`, `scroll to top/bottom`) passing through `SafetyGate`, keeping quoted phrases literal and longer tasks routed to the model.
5. **Verification, Live `Xvfb` Proof & Receipts**:
   - Add `tests/test_linux_platform_cli.py` and `tests/test_cycle3_recovery_instant.py` (including real `Xvfb` end-to-end verification of `list_displays`, `cursor_position`, `MSSBackend` blackout, `make demo`, `freefall doctor`, and `freefall bench capture`).
   - Run targeted + regression pytest suites, live `Xvfb` verification, `ruff check`, `ruff format --check`, static CI gates (`pins`, `conflicts`, `workflows`, `leaks` on changed files), `ci-swift-lint`, `mypy`, and `gitleaks`; commit, push, and record all exact receipts and honest gaps in `receipts/cycle3.md`.


---

## Cycle 4 — Live Voice+Screen Agent Hardening, Perceptual Replan Immunity, AX-Aware MCP Observation, Static Type-Safety Burn-Down & Offline Rust Parity Verification

### (a) What was missing in the prompt/plan so far
1. **Always-on Live mode (`src/freefall/live/agent.py`) missed the Cycle 1–3 upgrades**:
   - **Cross-platform prompt bug**: `LIVE_PROMPT` was formatted once at import time from `sys.platform` (`"Windows PC"` or `"Mac"`), ignoring `session.platform` — telling Linux clients (and Windows clients connected to a Linux/macOS brain) they are `"on the user's Mac"` and to emit `press cmd+a` instead of `press ctrl+a`.
   - **Color-blind & ambient-blind Live video streaming**: `diff_box(prev, cur)` converted frames to grayscale `L` only (dropping isoluminant UI state changes such as red `(255, 0, 0)` -> green `(0, 128, 0)` badges) and applied zero ambient-motion masking. On any screen with a live clock, video, spinner, or animated banner, `LiveAgent._frames()` streamed redundant frames or ticker crops on every tick, inflating multimodal token spend and distracting the Live model.
   - **Non-duplex Live sessions lacked fail-closed spoken `"Stop!"`**: `LiveAgent._on_event` only ran `_spoken_stop()` when `self.duplex` was `True`, leaving standard Gemini Live (`gemini-live-1`, `gemini-4-live`), OpenAI Realtime (`gpt-realtime-2.1`), and Qwen sessions reliant on the cloud model voluntarily calling `task(op="stop")` when the user said `"Stop!"`.
   - **Unbounded, freshness-blind Live target refs (`@tN`) & blind scroll execution**: `LiveAgent.refs` retained resolved coordinates indefinitely across screen scrolls, geometry/display changes, capture holds, target-app switches, and stops — letting `click @t1` land on stale coordinates after UI changes — and `tool_act` never checked post-action frames with `verify_scroll` when a newer frame had already arrived.
2. **Full-screen mid-stream replanning was blind to ambient motion, and blip-retries reused stale inspect zooms (`src/freefall/brain/loop.py`)**:
   - `Brain._replan_watch()` only skipped ambient motion when the client supplied both `changed_rect` and an `ElementTable` (`_already_changing` + `_same_elements`). In full-screen sessions (Linux/Windows/macOS default), every ambient ticker or video frame triggered a cloud `needs_replan` decider call.
   - On transient provider blip retries (`blip_retried` in `Brain._run()`), `self.extra_images` restored prior `inspect` zoom crops unconditionally even if the screen frame changed during the backoff sleep (unlike the `unreadable` retry path, which gated zooms through `_retry_zoom`).
3. **MCP `freefall_observe` omitted screen geometry, platform, target app, and accessibility elements (`src/freefall/server/session.py`, `src/freefall/mcp/__init__.py`)**:
   - External MCP agents received only a raw JPEG + `seq` + `observation_id`, forcing pixel guesswork even when a Private-mode client was already streaming a fresh `ElementTable` (`#N role "name" @x,y`).
4. **Static type-safety debt (`143` upstream `mypy` errors) & unverified Rust brain/protocol parity**:
   - `pyproject.toml` tracks `mypy` in report-only mode (`143` errors across 35 files, including latent `None`-dereference and protocol-attribute bugs in `brain/loop.py`, `live/`, `commands.py`, `elements.py`, `tasks/__init__.py`, `server/dispatch.py`, `cli.py`).
   - Cycles 0–3 never executed the offline-compilable Rust brain & protocol crates (`freefall-protocol`, `freefall-pycompat`, `freefall-lines`, `freefall-gate`) despite their lockfile dependencies being present locally.

### (b) Why it was not built yet
- Cycles 1–3 tackled the foundational layers sequentially: Cycle 1 built the pure-Pillow perceptual verifier (`capture/verify.py`), MCP `observation_id` bindings, and bounded holds in the planner loop; Cycle 2 tackled hands-free/PTT VAD and early STT stop preemption; Cycle 3 brought first-class Linux X11 capture/blackout/CLI parity, auto-zoom recovery, and normalized AX roles in `live/resolve.py`.
- `LiveAgent`, `Brain._replan_watch()`, `freefall_observe` AX/geometry enrichment, static `mypy` burn-down, and offline Rust brain/protocol parity execution were deliberately deferred until those underlying primitives (`verify.py`, `displays_linux.py`, `resolve.py` role parity) were in place.

### (c) Rewritten 100x Prompt for Cycle 4
Propagate Cycle 1–3's perceptual verification, fail-closed safety, and cross-platform rigor into the **always-on Live voice+screen agent**, **mid-stream replan watcher**, **MCP observation surface**, **static type safety (`mypy`)**, and **Rust brain/protocol parity verification** — with zero new dependencies, 100% backward compatibility with JSON Schema v1 and upstream tests, and preserved MIT attribution:

1. **Live Voice+Screen Agent 100x Upgrade (`src/freefall/live/agent.py`)**:
   - Add `live_prompt(platform: str | None = None) -> str` parameterized by `resolve_platform(platform)` (`Mac` + `cmd`, `Windows PC` + `ctrl`, `Linux desktop` + `ctrl`); keep `LIVE_PROMPT = live_prompt()` exported for backward compatibility and use `live_prompt(getattr(self.s, "platform", None))` in `LiveAgent.start()`.
   - Upgrade `diff_box(prev, cur, threshold=24, *, ambient_tiles=())` to RGB max-channel (`L-infinity`) diff (catching isoluminant color transitions) with optional ambient-tile masking so ambient tickers/clocks are skipped (`LiveMetrics.ambient_skipped`, exposed in `summary()`) and `prefers_crops` boxes tighten strictly around real non-ambient changes. Wire a bounded rolling frame history + `ambient_tile_mask` into `LiveAgent._frames()` while preserving full-screen transition handling (`test_live_burst.py`).
   - Enable universal fail-closed spoken `"Stop!"` (`_spoken_stop()`) across **all** Live backends (not only `self.duplex`), clearing `heard_stop` cleanly on `activity(active=True)` and on any subsequent non-stop user `transcript_in`.
   - Bind Live `@tN` refs to lightweight `_RefBinding` metadata (`frame_seq`, geometry, `display`, `hold_generation`, `target_app`, and a 33×33 RGB crop around `(x, y)`), cap ref storage at 64 entries, clear refs on `_spoken_stop()`, and fail closed in `_resolve_line()` / `tool_draw()` whenever target app, capture hold generation, geometry, or the local perceptual patch around `(x, y)` changed since `find`.
   - In non-dry-run `tool_act()`, when a newer post-action frame is already present in `self.s.ring` after a `scroll`, run zero-wait `verify_scroll()` and attach a non-breaking `"warning"` field if no viewport movement was observed.
2. **Perceptual Mid-Stream Replan Immunity & Blip-Retry Zoom Safety (`src/freefall/brain/loop.py`)**:
   - Upgrade `Brain._replan_watch()` to check `meaningful_change()` against pre-turn + observed baseline frames when window count and frame geometry match `base` (and either no AX table is active or `_same_elements` holds), skipping wasted `needs_replan` cloud decider calls on real ambient-only frames (`replans_skipped += 1`) while preserving synthetic-frame fallback and immediate replanning on real dialogs/changes.
   - Fix `blip_retried` in `Brain._run()` to gate restored inspect crops via `_retry_zoom` when `source is not None and zooms`, preventing stale inspect zooms from attaching to a newer post-sleep frame.
3. **AX-Aware & Geometry-Aware MCP `freefall_observe` (`src/freefall/server/session.py`, `src/freefall/mcp/__init__.py`)**:
   - Enrich `Session.call("observe")` with strictly additive fields: `width`, `height`, `platform`, `target_app`, and (when a fitting `ElementTable` is available for the target app) `elements` (`table.lines()`) + `elements_truncated`, updating `freefall_observe` documentation accordingly.
4. **Static Type-Safety Burn-Down (`mypy` across `src/freefall/`)**:
   - Eliminate latent `None`-dereference, protocol-attribute, platform-guard, and annotation errors across `src/freefall/`, driving `mypy` from `143` errors down to `0` (verified with zero regressions across Python tests and Rust gate/lines parity fixtures).
5. **Comprehensive Tests, Offline Rust Brain/Protocol Verification & Receipts**:
   - Add `tests/test_cycle4_live_replan_mcp.py` covering cross-platform `live_prompt`, RGB isoluminant + ambient-immune `diff_box` / `_frames`, universal spoken `"Stop!"` on non-duplex backends, `@tN` freshness & perceptual patch staleness, non-blocking Live `scroll` warning, full-screen perceptual `_replan_watch` immunity + pixel dialog detection, blip-retry zoom frame safety, and AX/geometry-aware `freefall_observe`.
   - Run targeted + broad Python regression suites, offline Rust tests for `freefall-protocol`, `freefall-pycompat`, `freefall-lines`, and `freefall-gate` (including `--release --test backtracking` timing guard) + `cargo fmt --check`, `ruff check`, `ruff format --check`, `mypy`, static CI gates (`pins`, `conflicts`, `workflows`, `leaks` on changed files), `ci-swift-lint`, and `gitleaks`; commit, push, and write `receipts/cycle4.md`.

---

## Finish pass Dec 25, 2026 (loops stopped)

Gurvir stopped the improvement loops after Cycle 4 partial work. Sonnet 5.6 completed Cycle 4 with refinements, Opus 5.6 supervised (approved with fixes, patch applied). Full detail and exact test counts: `receipts/finish-dec25.md`. No further cycles.
