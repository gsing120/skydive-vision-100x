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
