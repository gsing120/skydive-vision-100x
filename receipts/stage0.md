# Stage 0 Receipt: Selection, Fork, and Baseline

- **Date (UTC)**: 2026-12-25
- **Orchestrator / Model**: Gemini Neon (XHigh)
- **Continuity Note**: The initial Stage 0 invocation selected `walidboulanouar/freefall`, created the fork, cloned into `~/workspace/skydive-vision-100x`, set up `.venv` and `.tools/`, and ran lint/mypy/gitleaks, then hit the 60-minute driver timeout (`exit=124`) during concurrent fat-LTO Rust `--release` + `coverage` execution before writing `SELECTION.md` and `receipts/stage0.md`. Per resume instructions, Cycle 1 completed and recorded Stage 0 first before starting Cycle 1 code work.

## Selection Summary

- **Chosen Repository**: `walidboulanouar/freefall`
- **Upstream URL**: `https://github.com/walidboulanouar/freefall`
- **License**: `MIT` (preserved verbatim in `LICENSE`)
- **Baseline Commit SHA**: `6a7010af3c87d09f957bacc6fd3065de3920a9f0` (`v0.3.1` + post-release fixes)
- **Why Chosen**: Strongest end-to-end open-source Skydive alternative on architecture, capability, safety gates, cross-platform monorepo design (Python brain + Swift macOS + Rust Windows/Linux + Rust brain port + JSON Schema v1 protocol), full-duplex Live voice, MCP server, offline speed benchmarks, and test depth (256 Python test files + Swift + Rust suites). Live metrics for all 8 candidates are recorded in `SELECTION.md`.

## Fork & Clone Verification

- **Fork URL**: `https://github.com/gsing120/skydive-vision-100x`
- **Verified Visibility**: `PUBLIC` (`isFork: true`, `parent: walidboulanouar/freefall`, verified via `gh repo view gsing120/skydive-vision-100x`)
- **Clone Path**: `~/workspace/skydive-vision-100x`
- **Remotes**: `origin` (`gsing120/skydive-vision-100x`), `upstream` (`walidboulanouar/freefall`)
- **Fork vs. Mirror Decision**: Switched from an initial private placeholder mirror to an official public GitHub fork because the authenticated `gh` token lacks `workflow` scope (preventing push of upstream `.github/workflows/*` to a new empty repo). Official fork preserves 100% verbatim upstream history, SHA ancestry, attribution, and CI definitions. Because visibility is `PUBLIC`, strict secret/leak scanning is enforced before every commit.

## Baseline Test & Gate Counts (Linux VM, `6a7010a`)

- `ruff check .`: **PASS** (0 issues)
- `ruff format --check .`: **PASS** (403 files formatted)
- `scripts/ci/gate.py pins`, `conflicts`, `workflows`: **PASS** (`ok`)
- `ci-swift-lint` static `@State` check: **PASS** (`swift-lint: ok`)
- `mypy` (`src/freefall`): **143 errors** (upstream report-only; not yet a CI gate)
- `gitleaks detect` (full 80-commit baseline history): **PASS** (0 leaks)
- Core Python suites (11 suites covering protocol schema, instant commands, early STT, VAD, server/stale, gate/lines parity fixtures): **311 passed, 1 timing fail under concurrent rustc load** (`test_done_check_scroll_down_text_to_posted_event_under_50_ms_no_network` passed standalone at `1.4 ms` / `2.2 ms` median: **312/312 effective pass without CPU contention**).
- `scripts/bench_speed.py --replay --runs 3`: **PASS** (9/9 audio fixtures, 0 cutoffs, 0 timeouts; baseline hands-free `scroll` endpoint p50 = `540 ms`).
- **Honest Platform & Environment Gaps**:
  - macOS Swift build/tests (`app/`), macOS Quartz/ScreenCaptureKit capture, and Windows Win32/WGC/UIA backends cannot execute on this Linux VM.
  - Python CLI `freefall run` reports `capture unavailable: display enumeration is macOS (Quartz) and Windows (Win32) only; there is none on linux`.
  - Linux PipeWire (`libpipewire-0.3`) and `python3-gi` are not installed on this VM.
  - Full 256-file coverage + fat-LTO `--release` Rust build timed out under shared 4-CPU contention, and crates.io fetches for uncached Rust client crates experienced network slow-transfer stalls.

## Decisions Made

1. Selected `walidboulanouar/freefall` (MIT) over `saadkamal/opensky` (MIT) and `lymvista/DeskDive` (Apache-2.0) on architectural breadth, safety-gate rigor, protocol schema discipline, and test coverage, while carrying forward clean-room architectural insights from the Opensky teardown.
2. Used an official public GitHub fork (`gsing120/skydive-vision-100x`) to preserve verbatim upstream commit history and workflows under the available `gh` token scopes, paired with strict pre-commit leak/secret scanning.
3. Adopted sequential targeted verification and offline Rust checks on this shared 4-CPU VM to avoid LTO/coverage contention timeouts while recording every platform gate honestly.
