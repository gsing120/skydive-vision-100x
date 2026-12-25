# Cycle 1 Receipt: Perceptual Action Verification & Execution Integrity

- **Date (UTC)**: 2026-12-25
- **Orchestrator / Model**: Gemini Neon (XHigh)
- **Code Commit SHA Pushed**: `5266b73c925968bd33921a337b060923ccd16d50` (`origin/main` on `gsing120/skydive-vision-100x`)
- **Upstream Base**: `walidboulanouar/freefall` (MIT, `6a7010a`, preserved verbatim; all Cycle 1 work is original clean-room code layered atop Freefall)

## Missing / Why Summary

- **What was missing**:
  1. Upstream `Session.media()` marks any JPEG byte change as `changed=True`, causing `Brain.screen_moved()` and `Brain._settle()` to treat ambient animated banners, tickers, clocks, or playing videos as real reactions to failed scrolls, clicks, or Return presses — with no optical scroll-direction verification.
  2. `server/dispatch.py:stale()` compared a 17×17 target crop with exact raw byte equality, producing false `stale_target` aborts under harmless JPEG re-compression jitter or 1-pixel blinking carets.
  3. MCP `freefall_observe` -> `freefall_act` / `freefall_point` lacked cryptographic single-use observation bindings, leaving an observe-then-act TOCTOU window across dialogs, app switches, capture holds, stops, and replays; `mcp.Bridge.call` also lacked a bounded timeout on `stop`.
  4. `Executor` and `Brain` lacked a maximum continuous hold duration (`max_hold_s`) watchdog to fail-closed release stuck keys or mouse buttons if a planner stalls or a long `wait` runs while holding input.
- **Why not built yet**: Stage 0 covered candidate evaluation, fork/mirror setup, and Linux baseline receipts only (`SELECTION.md`, `receipts/stage0.md`), with no product code changes.

## What Was Built

1. **Pure-Pillow Perceptual Verification Engine (`src/freefall/capture/verify.py`)** — zero new dependencies:
   - `patch_changed()`: Noise-tolerant RGB/L-infinity target-patch diff (`mad`, `changed_ratio`, `low_ratio`) ignoring JPEG re-compression jitter and 1-pixel caret fringes while catching real occlusion/content/color shifts, with graceful fallback on synthetic/undecodable mock frames.
   - `ambient_tile_mask()` & `meaningful_change()`: Automatic 16×12 RGB tile-grid ambient motion detector derived from pre-action `FrameRing` history plus client `exclude_rects` (`_changing_areas`), with horizontal-band completion for sliding tickers/progress bars, 1-tile cluster dilation, whole-screen transition rejection (`>60%`), and isoluminant color detection (e.g. red `(255,0,0)` -> green `(0,128,0)`).
   - `verify_scroll()`: Combines ambient masking, 1D RGB strip/block SAD optical translation correlation along the commanded scroll axis (verifying magnitude and direction, catching opposite-direction shifts), and non-ambient viewport-change fallback for solid-color/fixture/virtualized views.
2. **Perceptual Wiring into Ring, Dispatch & Brain**:
   - `src/freefall/capture/ring.py`: Added optional `min_seq: int = 0` to `FrameRing.wait_change_after()` so callers can skip ambient-only ticks without busy-spinning while keeping `META_GRACE_S` and client-clock `shows_after` semantics intact.
   - `src/freefall/server/dispatch.py`: Upgraded `stale()` to use `patch_changed()` while preserving all upstream contracts (`ELEMENT_REF_VERBS`, `READS_ITS_FRAME`, 1.5 s grace window, geometry/display checks).
   - `src/freefall/brain/loop.py`: Snapshots pre-mutation frame and `FrameRing` baseline frames on every mutating dispatch; added `_frame_shows_effect()` and deadline-bounded `_wait_effect_after()` into `_settle()`, `screen_moved()`, and `_moved_since_mutation()`.
3. **Single-Use MCP Observation Bindings, Priority Stop, & Bounded Hold Watchdog**:
   - `src/freefall/server/session.py` & `src/freefall/mcp/__init__.py`: `freefall_observe` issues cryptographic single-use `obs_...` tokens bound to `(frame_seq, frame_t, frame, hold_generation, mode, target_app, baseline_frames)`. Optional `observation_id` on `freefall_act` and `freefall_point` remains 100% backward-compatible when omitted and fails closed on replay, forgery, mode/target change, capture holds, `stop()`, geometry changes, or non-ambient screen changes (while tolerating ambient-only animations). `Bridge.call` now bounds `"stop"` with `QUERY_TIMEOUT`, and `freefall_stop` invalidates all pending observation tokens and reports `invalidated_observations`.
   - `src/freefall/config.py`, `src/freefall/act/executor.py`, `src/freefall/brain/loop.py`, `src/freefall/cli.py`: Added validated `max_hold_s` (default `10.0`, range `0.1..30.0`, protected in `CWD_CONFIG_UNTRUSTED`) and fail-closed hold watchdogs in both `Executor` (including capping `wait` while holding input and dragging mouse back to `pressed_at` before `mouse_up`) and `Brain` (`hold_timeout` interrupt + automatic key/mouse release + feedback).
4. **Tests**:
   - `tests/test_perceptual_verification.py` (11 tests)
   - `tests/test_execution_integrity.py` (7 tests)

## Files Changed (`5266b73`)

- Added: `CYCLES-NEON.md`, `src/freefall/capture/verify.py`, `tests/test_perceptual_verification.py`, `tests/test_execution_integrity.py`
- Modified: `src/freefall/capture/ring.py`, `src/freefall/server/dispatch.py`, `src/freefall/server/session.py`, `src/freefall/brain/loop.py`, `src/freefall/act/executor.py`, `src/freefall/config.py`, `src/freefall/cli.py`, `src/freefall/mcp/__init__.py`

## Verification, Tests & Benchmarks (Exact Commands + Counts)

| Check | Command | Result |
|---|---|---|
| New Cycle 1 suites | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp -v tests/test_perceptual_verification.py tests/test_execution_integrity.py` | **18 passed, 0 failed** (11 perceptual + 7 integrity) |
| Broad 25-suite regression (all touched subsystems + parity + bench + config) | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp tests/test_perceptual_verification.py tests/test_execution_integrity.py tests/test_protocol_spec.py tests/test_server.py tests/test_settle_race.py tests/test_instant.py tests/test_instant_shortcuts.py tests/test_instant_browser_only.py tests/test_mcp_tool_errors.py tests/test_mcp_task_outcome.py tests/test_mcp_decide_label.py tests/test_mouse_hold.py tests/test_hold_while_planning.py tests/test_hold_bypass_probes.py tests/test_frame_hold_recovery.py tests/test_replan_ax.py tests/test_inspect_never_aborts.py tests/test_safety_tasks_capture.py tests/test_brain.py tests/test_config_errors.py tests/test_config_validation.py tests/test_config_path.py tests/test_bench_speed.py tests/test_gate_parity_fixture.py tests/test_lines_parity_fixture.py` | **1,256 passed, 0 failed** in 107.10 s |
| Post-`FrameSource` typing fix re-check | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp tests/test_perceptual_verification.py tests/test_execution_integrity.py tests/test_settle_race.py tests/test_hold_while_planning.py` | **37 passed, 0 failed** in 12.89 s |
| Offline busy-screen scroll bench (stub model) | `.venv/bin/python scripts/bench_speed.py --runs 3 --scenario scroll --busy-screen --label cycle1-busy-scroll --scratch .scratch/bench-cycle1` | **3/3 pass**, `endpoint p50 = 541 ms`, `done p50 = 932 ms` (baseline `929 ms`, no latency regression) |
| Offline busy-screen click bench (stub model) | `.venv/bin/python scripts/bench_speed.py --runs 3 --scenario click --busy-screen --label cycle1-busy-click --scratch .scratch/bench-cycle1` | **3/3 pass**, `endpoint p50 = 501 ms`, `done p50 = 2989 ms` |
| Ruff lint & format | `.tools/venv/bin/ruff check . && .tools/venv/bin/ruff format --check .` | **PASS** (0 lint errors; 409 files formatted) |
| Static CI gates | `.venv/bin/python scripts/ci/gate.py pins --out .scratch/ci/pins.txt && scripts/ci/gate.py conflicts && scripts/ci/gate.py workflows` | **PASS** (`pins: ok`, `conflicts: ok`, `workflows: ok`) |
| Leak scan (changed files) | `scripts/ci/gate.py` `MACHINE_PATH` + `EMAIL` check on all modified/added files | **PASS** (`leaks: ok`) |
| Swift static lint | `make ci-swift-lint` `@State` check on `app/Sources app/Tests` | **PASS** (`swift-lint: ok`) |
| Mypy (report-only) | `.tools/venv/bin/mypy --python-executable .venv/bin/python` | **143 errors** (exact 0 delta vs upstream baseline; 0 errors in `verify.py`, `ring.py`, `mcp/__init__.py`) |
| Secret scan (history + staged) | `.tools/bin/gitleaks detect --source . --no-banner --redact --exit-code 1` and `gitleaks protect --staged` | **PASS** (81 commits / 214.91 MB + 72.10 KB staged, 0 leaks) |

## Decisions Made

1. **RGB over grayscale L for tile-grid & optical verification**: Initial grayscale `L` thumbnails missed isoluminant red `(255, 0, 0)` -> green `(0, 128, 0)` transitions (`test_hold_while_planning.py` caught this immediately). Switched tile-grid diff to per-pixel RGB max-channel (`L-infinity`) and optical 1D shift matching to RGB channel mean, locking in an explicit isoluminant regression test.
2. **Row-strip completion + 1-tile dilation for ambient masking**: Pure per-tile baseline history missed sliding progress bars and news tickers advancing into adjacent columns. Completing rows with `>= 3` moving tiles and dilating isolated clusters by 1 tile (strictly capped at `<= 50%` of frame area, and ignoring `> 60%` whole-screen transitions) accurately masks live banners/videos without over-masking.
3. **Backward-compatible optional `observation_id` on MCP**: Kept `observation_id: str | None = None` optional on `freefall_act` and `freefall_point` so all existing MCP callers and tests stay green, while providing cryptographic single-use TOCTOU protection whenever passed.
4. **Zero new dependencies**: Built all perceptual and execution-integrity logic using Python stdlib + already-pinned Pillow so exact supply-chain pins and `gate.py pins` remain untouched.

## Honest Gaps & Platform Gates

- **Platform-gated (not runnable on this Linux VM)**: macOS Swift app build/tests (`app/`), macOS Quartz/ScreenCaptureKit/AXUIElement, Windows Win32/WGC/UIA, and Linux PipeWire (`libpipewire-0.3` / `python3-gi` absent on VM).
- **Not yet run in Cycle 1**: Full 256-file Python coverage suite and Rust workspace build (`clients/Cargo.toml`, untouched in Cycle 1).
- **Deferred to Cycles 2–6**:
  - Cycle 2: Voice endpointing latency (`scroll+cough` 1780 ms / `scroll+fan` 820 ms / `scroll` 540 ms) & early speculative local stop preemption.
  - Cycle 3: First-class Linux display enumeration / capture / offline demo (`make demo` currently reports display enumeration unavailable on Linux).
  - Cycle 4+: Deeper safety-gate & Rust parity extensions, mypy burn-down, grounding/recovery enhancements.
