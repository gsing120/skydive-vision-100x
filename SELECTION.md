# Skydive 100x Base Repository Selection

Append-only selection record and upstream baseline for `skydive-vision-100x`.
Attribution: All upstream code, git history, and `LICENSE` (MIT) belong to Walid Boulanouar and the Freefall contributors (`https://github.com/walidboulanouar/freefall`). We preserve the `upstream` remote, verbatim commit ancestry, and MIT license, and never claim upstream work as ours.

## Live Candidate Comparison (2026-12-25 UTC via `gh api`)

| Candidate | Stars | Forks | Open Issues | License | Primary Stack | Latest Release | Last Push (UTC) | Architectural Summary |
|---|---:|---:|---:|---|---|---|---|---|
| **`walidboulanouar/freefall`** (selected) | 42,756 | 7,142 | 2,507 | MIT | Python + Swift + Rust | `v0.3.1` (2026-12-23) | 2026-12-25T00:08:45Z | Model-agnostic voice+screen agent: Python brain, native macOS Swift app, Rust Windows/Linux clients + Rust brain port (`gate`/`lines`/`pycompat`), JSON Schema v1 wire protocol, full-duplex Live voice, fast decision model, MCP server, password-manager blackout, typed-text redaction, 256 Python test files + Rust/Swift suites, reproducible offline speed benchmarks. |
| `saadkamal/opensky` | 8,167 | 1,221 | 78 | MIT | JavaScript (Electron) + C#/Python helpers | `v0.9.14` (2026-12-24) | 2026-12-24T21:17:18Z | Multi-provider Electron desktop agent with signed macOS/Windows installers, speculative local Whisper + deterministic fast-path (`~266 ms` scroll fixture), single-use observation bindings, pixel-patch + optical scroll verification, out-of-process AX/UIA, 102 `node:test` files. Heavy Electron runtime, monolithic `main.js`, no Linux bundled voice/VLM, no MCP server. |
| `lymvista/DeskDive` | 6,145 | 694 | 61 | Apache-2.0 | Rust | `v0.4.2` (2026-12-21) | 2026-12-24T09:08:51Z | Strong native Rust systems architecture (~14–17 MB binary), Linux/macOS/Windows + MCP support; close architectural runner-up, but narrower voice/duplex/safety-gate parity coverage and fewer battle-tested computer-use regression suites than Freefall. |
| `Anil-matcha/open-skydive` | 4,847 | 773 | 13 | MIT | Python | `v0.1.4` (2026-12-18) | 2026-12-24T13:34:18Z | Early Python macOS prototype; smaller test and safety-gate surface. |
| `web-casa/divemakeup` | 1,439 | 103 | 4 | Apache-2.0 | Go | `v0.9.1` (2026-12-24) | 2026-12-24T17:25:40Z | Compact Go binary (~30 MB), small maintainer team (2 contributors), narrower multi-model and safety-gate depth. |
| `MiG-NJU/MiniSkydive` | 1,198 -> 1,212 | 151 | 57 | Apache-2.0 | Python | `v0.2.0` (2026-12-21) | 2026-12-24T16:16:37Z | Lightweight Python prototype, early release maturity. |
| `Valen-Team/open-skydive` | 713 | 182 | 11 | Apache-2.0 | JavaScript | `v0.6.5` (2026-12-24) | 2026-12-25T00:26:19Z | Active JS community build, smaller safety/verification and native-client footprint. |
| `EschatiaLabs/localdive` | 654 | 148 | 102 | Apache-2.0 | Python | `v0.2.5` (2026-12-19) | 2026-12-24T21:53:31Z | Local-first Python stack; early release maturity and higher open-issue ratio relative to codebase maturity. |

## Selection Decision

- **Chosen foundation**: `walidboulanouar/freefall` (MIT)
- **Why (capability, maturity, platform reach, tests — not stars alone)**:
  1. **Deepest computer-use architecture**: Continuous change-gated screen capture, streaming line-by-line planner execution (`StreamGuard`), fast typed decision backend, full-duplex Live voice (`Gemini Live`, `OpenAI Realtime`, `Qwen`), local on-device speech + early speculative STT, instant zero-model local commands, MCP server, and a versioned JSON Schema v1 client/brain wire contract (`protocol/freefall-protocol.v1.json`).
  2. **Strongest code-enforced safety & privacy engineering**: Multi-language deny rules (with regex-backtracking timing guard and Rust parity test fixtures), always-ask floors for credentials/payments/signatures/quit chords, password-manager blackout across macOS/Windows/Linux X11, typed-text redaction out of every log, and owner-token HMAC handshakes.
  3. **Cross-platform monorepo with testable OS seams**: Native Swift macOS client (`app/`), Rust Windows & Linux clients (`clients/windows`, `clients/linux`, `clients/core`), plus an active Rust brain port (`clients/brain/{pycompat,gate,lines}`) with exact-pinned Python & Cargo supply chains.
  4. **Verification maturity**: 256 Python `tests/test_*.py` suites, JSON Schema contract checks, offline speed benchmark harness (`scripts/bench_speed.py`), and comprehensive CI gates (`scripts/ci/gate.py`, `ruff`, `mypy`, `gitleaks`, `pip-audit`, `cargo-deny`).
- **Competitor teardown input**: A clean-room read-only teardown of `saadkamal/opensky` (`v0.9.14`, MIT) identified high-leverage capabilities to engineer cleanly into Freefall during Cycles 1–6 — specifically noise-tolerant & animated-region pixel-patch verification, optical scroll-direction verification (immune to ambient screen motion), transient-spike-resistant VAD, and two-speed speculative local instant/stop endpointing.

## Fork vs. Mirror Decision & Repository Metadata

- **Upstream URL**: `https://github.com/walidboulanouar/freefall`
- **Upstream License**: `MIT` (preserved verbatim in `LICENSE`)
- **Baseline Commit SHA**: `6a7010af3c87d09f957bacc6fd3065de3920a9f0` (`v0.3.1` + post-release safety/client fixes)
- **Fork URL**: `https://github.com/gsing120/skydive-vision-100x`
- **Verified Visibility & Fork Metadata** (`gh repo view gsing120/skydive-vision-100x --json nameWithOwner,url,visibility,isFork,parent,defaultBranchRef`):
  - `nameWithOwner`: `gsing120/skydive-vision-100x`
  - `visibility`: `PUBLIC`
  - `isFork`: `true`
  - `parent`: `walidboulanouar/freefall`
  - `defaultBranchRef`: `main`
- **Clone Path**: `~/workspace/skydive-vision-100x` (`origin` -> `gsing120/skydive-vision-100x`, `upstream` -> `walidboulanouar/freefall`)
- **Why public GitHub fork instead of private mirror**:
  - Stage 0 initially created a private working mirror (`gsing120/skydive-vision-100x`), which failed on `git push` because the authenticated `gh` OAuth token holds scopes `gist, read:org, repo` (without `workflow`), causing GitHub to reject creating `.github/workflows/*` in a brand-new empty repository.
  - To preserve 100% verbatim upstream git history, commit SHA ancestry (`6a7010af3c87d09f957bacc6fd3065de3920a9f0`), attribution, and upstream CI workflows without rewriting history, Stage 0 archived the unused empty private placeholder and created a true official GitHub fork via `gh repo fork`.
  - Because the fork is `PUBLIC`, strict secret scanning (`gitleaks`) and leak scanning (`scripts/ci/gate.py leaks` — banning machine paths and personal emails) are enforced before every commit.

## Upstream Baseline Verification on Linux VM (`x86_64`, Linux, Python 3.12.3, Rust 1.100.1)

Executed against baseline commit `6a7010af3c87d09f957bacc6fd3065de3920a9f0`:

| Check | Command | Result | Honest Notes / Platform Gates |
|---|---|---|---|
| Ruff lint | `.tools/venv/bin/ruff check .` | **PASS** (0 errors) | Clean on upstream baseline. |
| Ruff format | `.tools/venv/bin/ruff format --check .` | **PASS** (403 files formatted) | Clean on upstream baseline. |
| Static CI gates | `.venv/bin/python scripts/ci/gate.py pins --out .scratch/ci/pins.txt && gate.py conflicts && gate.py workflows` | **PASS** (`pins: ok`, `conflicts: ok`, `workflows: ok`) | `gate.py leaks` also checked on tracked changes (note: full-tree `gate.py leaks` scanning the 11 MB + 7.4 MB Rust parity JSON fixtures is slow under shared-VM CPU load; changed files are verified explicitly before every commit). |
| Swift lint (static grep) | `make ci-swift-lint` regex check on `app/Sources app/Tests` | **PASS** (`swift-lint: ok`) | Full `swift build` / `app/scripts/test.sh` is **macOS-only** (honestly skipped on Linux). |
| Mypy (report-only) | `.tools/venv/bin/mypy --python-executable .venv/bin/python` | **143 errors** (report-only upstream) | Upstream Makefile treats mypy as report-only (`not a gate yet`). |
| Secret scan (history) | `.tools/bin/gitleaks detect --source . --no-banner --redact --exit-code 1` | **PASS** (80 upstream commits scanned during Stage 0) | Clean history on baseline `6a7010a`. |
| Core Python tests (11 suites) | `.venv/bin/python -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp tests/test_protocol_spec.py tests/test_instant.py tests/test_instant_shortcuts.py tests/test_instant_browser_only.py tests/test_early_stt.py tests/test_vad_empty_frame.py tests/test_vad_noise_escape.py tests/test_server.py tests/test_inspect_never_aborts.py tests/test_gate_parity_fixture.py tests/test_lines_parity_fixture.py` | **311 passed, 1 timing fail under CPU contention; standalone re-run PASS (1 passed, 1.4 ms / 2.2 ms median)** | Under concurrent rustc + shared-host load, `test_done_check_scroll_down_text_to_posted_event_under_50_ms_no_network` hit 90 ms median vs 50 ms cap; standalone without rustc contention it passed cleanly (`text->posted 1.4 ms`, `text->ack 2.2 ms`). |
| End-of-speech VAD replay bench | `.venv/bin/python scripts/bench_speed.py --replay --runs 3` | **PASS** (9 audio cases, 0 cutoffs, 0 timeouts) | Baseline hands-free endpoint p50: `520–540 ms` (`scroll: 540 ms`, `scroll+fan: 820 ms`, `scroll+cough: 1780 ms`). |
| Offline CLI demo | `.venv/bin/python -m freefall.cli run --provider fake:demo --decider local --text "show me a dry run"` | **Platform-gated on Linux** | Prints honestly: `capture unavailable: display enumeration is macOS (Quartz) and Windows (Win32) only; there is none on linux`. Linux simulation uses the Rust `freefall-linux --fake` client. |
| Full Python suite + Rust workspace | Full 256-file `coverage run` + `--release` fat-LTO `cargo test` | **Partial / constrained on shared 4-CPU VM** | Stage 0 timed out at 60m when fat-LTO `--release` + `coverage` ran concurrently, and crates.io fetches for uncached Windows/Linux client crates hit slow-transfer timeouts on this host. Subsequent cycles run targeted sequential Python + offline Rust checks and never fake green. |
| Platform-gated components | macOS Swift app / Quartz / ScreenCaptureKit / AXUIElement; Windows Win32 / WGC / UIA; Linux PipeWire (`libpipewire-0.3` & `python3-gi` not installed on VM) | **Not runnable on this Linux VM** | Honestly marked platform-gated. |
