# Finish receipt: Dec 25, 2026

- **Builder**: Claude Sonnet 5.6 (`claude-sonnet-5-6`). One finishing pass, no reprompt cycles. Reviewed by an Opus 5.6 supervisor (`claude-opus-5-6`, read-only, verdict approved with fixes); its patch was applied and is included below as K-O.
- **Base**: `c0e2e9a` (`origin/main` after Cycle 3) plus 38 uncommitted files of partial Cycle 4 work.
- **Upstream**: [`walidboulanouar/freefall`](https://github.com/walidboulanouar/freefall) `6a7010a`, MIT. `LICENSE` is unchanged and upstream attribution is kept. Nothing was pushed to upstream.
- **Scope of "100x"**: it is the project's name and goal. No 100x speed or capability result was measured, and none is claimed.

## What the loops delivered

| Cycle | Delivered | Detail |
|---|---|---|
| 1 (`5266b73`) | Perceptual action verification (`capture/verify.py`), single-use MCP `observation_id`, bounded-hold watchdog | `receipts/cycle1.md` |
| 2 (`06b9a5f`) | Transient-immune VAD, two-speed early STT, fail-closed voice stop preemption | `receipts/cycle2.md` |
| 3 (`0a69d10`) | Linux X11 display listing, capture blackout and CLI, auto-zoom miss recovery, accessibility role parity, more instant commands | `receipts/cycle3.md` |
| 4 (partial, uncommitted) | Platform-aware Live prompt, RGB and ambient-masked Live frame diff, spoken stop on every Live backend, `@tN` ref freshness, Live scroll warning, ambient-immune replanning, blip-retry zoom gating, element list and geometry on MCP `observe`, mypy 143 to 50. No tests, no receipt. | `CYCLES-NEON.md`, Cycle 4 |

Cycle 4 was completed and kept. No part of it was reverted. This file is also its receipt; there is no separate `receipts/cycle4.md`.

## What finishing changed

Each item below is a fault found in the partial work (or next to it) and fixed, with a test in `tests/test_cycle4_live_replan_mcp.py` where behaviour changed. K-O were found by the Opus supervisor review.

| | Fault | Fix |
|---|---|---|
| A | Live ambient masking could hide a real change for good, including the effect of Live's own typing. | No holding back right after an action or while the user speaks. A held-back change is sent in full within 6 s. Cropped sends no longer count masked areas as seen. |
| B | A spoken "stop" could be undone by any later transcript. | Non-duplex backends need a whole new request; duplex backends need a new speech start. |
| C | A `@tN` ref was bound to a later frame than the one it was found on. | The ref binds to the grounded frame. A target that changes while being located is refused. |
| D | The post-scroll warning could read a frame from before the scroll. | It waits (up to 0.6 s) for a later frame and makes no claim without one. |
| E | The replan watcher could skip a real change, such as a new dialog, as ambient motion. | The baseline holds pre-request frames only, and a tile must move twice to count as ambient. |
| F | A dead branch in the blip retry path. | Removed. |
| G | MCP `observe` element numbers were not bound, so `press #N` resolved against whatever list was newest. | The observation records the element list; `act` with that `observation_id` refuses if it changed. |
| H | Quartz input with no key, code or text returned as if it had been sent. | It raises `ValueError`. |
| I | The element-list wait that fix G added to MCP `observe` let a dialog or mode switch arriving during the wait count as already seen, so `act` ran. This pass introduced it. | What `act` is checked against is read with the frame, before the wait. |
| J | From Cycle 1: one change before `observe`, such as a menu closing, marked that area as moving, so `act` missed a later dialog there. | An area has to move twice. |
| - | Approval prompts showed invisible and bidirectional characters raw. | `commands.visible()` spells them out. The terminal prompt escapes control characters too; the confirm summary sent to clients keeps them, because upstream tests pin the typed line there, and escapes bidi and zero-width characters. |
| - | mypy still reported 50 errors. | 0 errors. |
| K | Supervisor: an `ax+choice` `@tN` ref bound to the frame after the model choice call, so a target covered during the call still clicked. | Binds to the frame current when the element list was read. |
| L | Supervisor: MCP `act` waited for the element list twice after the observation check, so a dialog landing in a wait got the keystrokes. | Staleness checks split into `check_observation` and re-run after both waits, before the first line. |
| M | Supervisor: a Live ref recorded the hold generation after locating, missing a hold that came and went. | Takes the located frame's own hold generation. |
| N | Supervisor: `visible()` left blank-but-printable characters (U+3164, U+2800, U+FFA0, variation selectors) unescaped. | Also escapes them; U+FE0E/U+FE0F stay for ordinary emoji. |
| O | Supervisor: `observe` reported `macos` on Linux when no client named a platform. | Reports the real OS. |

I and J were found by a second Sonnet 5.6 finisher session that a driver launched on the same task. It only read the tree while this one worked. Both were reproduced with its scripts and have tests here.

Docs: `README.md` now says it is a fork whose download links serve upstream builds without these changes, gives the version as 0.3.1 (it said 0.3.0), and describes the `observation_id` binding on `freefall_observe` and `freefall_act`.

## Teardown findings

Competitor findings (opensky, DeskDive) were used as ideas only. No code or prose was copied from either.

| Source | Finding | Decision and reason |
|---|---|---|
| opensky, DeskDive | Single-use observation binding | Already in from Cycle 1; extended here to element numbers (G). |
| opensky | Local VAD and a command fast path | Already in from Cycles 2 and 3. |
| opensky | Optical and accessibility outcome checks | Already in from Cycle 1; the Live scroll warning was corrected (D). |
| opensky | Approval hygiene: a person must see what they approve | **Adopted**, clean-room: hidden characters are spelled out. |
| opensky, DeskDive | An approval surface the model cannot reach | No new window. Added a test that no MCP tool is named to confirm or approve. |
| DeskDive | Priority release and local-first cancel | Already in from Cycles 1 and 2; spoken stop on Live fixed here (B). |
| DeskDive | Holds bounded to 1 s | Rejected: it would break existing hold and drag behavior. The 10 s default watchdog from Cycle 1 stays. |
| DeskDive | Closed refusal codes and a multi-state dispatch result | Rejected for this pass: it changes the result contract across every client. |
| DeskDive | Subprocess containment, private native storage, distribution | Not done: native platform work that cannot be verified here. |
| freefall (upstream) | Protocol, owner HMAC, single-actor lock, scrubber, supply-chain checks | Already present, since this is the upstream code. Nothing to port. |
| opensky, DeskDive | Screenshot-loop design, monolith files, their capture pipelines | Rejected, as the teardowns advise. |

## Verification

All runs are on this Linux VM (running as root, 4 shared CPUs).

The full Python suite was run as four parallel shards (8,323 collected), not one run, under heavy load from other builds. Progress marks counted from the shard logs: **8,256 passed, 55 skipped, 7 failed** (8,318 marks; 5 collected tests left no progress mark). All 7 failures are explained and none comes from this diff:

- `test_doctor_data_folder.py::test_a_folder_that_cannot_be_written_is_reported`: runs as root (already in the Cycle 3 receipt).
- Four `httpx.InvalidURL` failures (`test_speech_model_storage`, `test_voice_local`, `test_local_timeout_1225`, `test_http_client_loops`): this VM's `NO_PROXY` contains `[::1]`, which httpx cannot parse. (Unsetting it is not a fix for the whole suite: `test_voice_e2e.py` and some of `test_bench_speed.py` then send loopback calls to the proxy and fail. Use `NO_PROXY=localhost,127.0.0.1`.) Re-run with `NO_PROXY`/`no_proxy` unset after the supervisor patch: those 4 plus `test_gate_round5.py` and `test_platform.py`, **30 passed**.
- Two 50 ms timing failures (`test_safety_tasks_capture`, `test_instant`) on a loaded machine; both passed on re-run when load fell (supervisor-verified, including on the pre-finish tree).

The timing-sensitive `test_gate_backtracking.py` sweep passed inside shard 2. An earlier single full run was stopped at about 35% inside that file under load and is not quoted as a result.

After the supervisor patch: `tests/test_cycle4_live_replan_mcp.py` **45 passed**; `ruff check` clean; `ruff format --check` 419 files formatted; `mypy` 0 errors in 111 files. The full suite was not re-run with the patch before the commit (it has been since: see "Second supervision"); the supervisor tested the patch on a scratch copy (10 new regression cases fail before, pass after; 16 affected test files green apart from load-timing and a scratch-copy artifact).

Rust: `freefall-gate --lib` 33 passed, 2 timing failures under load, both passing 5/5 with the machine quiet (supervisor-verified). No Rust file changed. That pass had no result for the lines, protocol or pycompat crates, or the Rust backtracking test; the second supervision below ran them.

### Second supervision (Opus 5.6, on the pushed commit `31fc7ba`)

A second Opus 5.6 session read the whole diff and re-ran the checks on the committed tree, which the first review could not. No product code was changed.

**Full Python suite**, in parallel parts, same VM: 8,333 collected (the earlier 8,323 plus the 10 cases the supervisor patch added). First run: **8,255 passed, 55 skipped, 23 failed**. All 23 are explained:

| Failures | Cause | Evidence |
|---|---|---|
| 14 in `test_voice_e2e.py`, 4 in `test_bench_speed.py` | This run had `NO_PROXY` unset, so loopback calls went to the VM's proxy | Pass with `NO_PROXY=localhost,127.0.0.1` (54 and 4 passed) |
| 2 in `test_linux_appimage_signals.py` | The run was a background job, which ignores SIGINT | Pass with normal signal handling (8 passed) |
| 1 in `test_doctor_data_folder.py` | Runs as root | Passes as root without the permission-bypass capability (9 passed) |
| 1 in `test_gate_backtracking.py` (the sweep) | Wall-clock limits on a loaded machine | The same sweep in three slices: 6,300 of 6,300 cases, none slow |
| 1 in `test_cycle4_live_replan_mcp.py` | **A flaky test this pass added** | See below |

**Fixed:** `test_live_sends_a_held_back_change_within_the_refresh_bound` allowed 0.4 s for everything before its first assertion, and its helper gave the frame loop a fixed 50 ms. With each frame comparison slowed to 0.5 s the old test fails and the new one passes. The helper now waits until the frame has been judged. The Live code was right; only the test changed. The file: 45 passed.

**Do the tests catch the faults?** Each behaviour fix (A-E, G-O, and the hidden characters in the confirm summary) was undone in a scratch copy, one at a time: `tests/test_cycle4_live_replan_mcp.py` failed every time. F, the escaping in the terminal prompt and the mypy row were not checked this way.

**Static checks:** `ruff check` and `ruff format --check` clean; `mypy` 0 errors in 111 files; `gate.py` pins, workflows, conflicts and leaks ok; gitleaks found nothing in `31fc7ba`. `LICENSE` is identical to upstream's.

**Rust** (offline, installed stable toolchain, release build): `freefall-lines` 24 passed, `freefall-protocol` 8, `freefall-pycompat` 8, `freefall-gate` 48 (35 unit, 13 parity), 0 failed. Backtracking test: 2 of 3 passed; the third, the full pattern sweep, had not finished after 13 minutes on the shared VM when this was written, so it has no result.

**Visibility:** the fork is public, as `SELECTION.md` records. GitHub does not let a fork of a public repository be made private.

## Not run, and why

- **macOS**: the Swift app build and tests, Quartz, ScreenCaptureKit and AXUIElement. No Swift toolchain and no Mac. Only the static `ci-swift-lint` ran. Fault H is tested with Quartz stubbed.
- **Windows**: Win32, WGC, UIA. No Windows machine.
- **Linux Wayland/PipeWire**: not available on this VM.
- **Live models** (Gemini Live, OpenAI Realtime, Qwen) and **hardware microphone**: no keys used and nothing spent. Live behavior is tested against fakes and synthetic frames only.
- **`cargo fmt --check`**: rustfmt is not installed. No Rust file changed.
- **Rust**: run with the installed stable toolchain, not the pinned 1.98.1. Clippy ran with one workspace-manifest warning. No Windows target, no Linux or Windows client crates.
- **`pip-audit`, `cargo-deny`, `actionlint`, `zizmor`** (`make ci-deps`, `ci-workflows`): not run. No dependency or workflow file changed. `gate.py pins` and `gate.py workflows` ran.
- **GitHub Actions**: CI has never run on the fork. Actions are enabled there, but the run list is empty.
- **Coverage** floor and **benchmarks**: not re-run. No speed claim is made for this pass.

## Known limits

- The replan watcher does not re-check a change confined to an area that was already animating before the planner looked.
- Live can hold back a change in a constantly moving area for up to 6 s while idle.
- Live now waits up to 0.6 s after a scroll before answering the tool call, to read a later frame. The Cycle 4 plan asked for no wait; a zero-wait check could read a stale frame. The latency cost was not measured.
- On a busy screen Live may refuse a target more often, because a target that changes while being located is refused.
- MCP element numbers are protected only when the caller passes `observation_id`. It stays optional so existing callers keep working.
- `make ci-types` still only reports. mypy is now at 0, so it can become a gate; that was left until CI has run on the fork.
- The fork note says upstream's README claims, including the "#1 open-source alternative" tagline, were not re-verified. The tagline was left in place.
- MCP `act` does not see a change confined to an area that was really moving before `observe`.
- The check for whether an action had an effect (Cycle 1, `brain/loop.py`) still treats one earlier change in an area as motion, so it can report no effect where there was one. Not changed.
- After a person approves an MCP line, the code re-checks which app is in front but not the screen (older behaviour, found by supervisor reading, not run).
- On non-duplex Live, a tool call arriving before the final transcript of the request after a spoken stop is refused, and speech ending in "... stop" can trigger a stop. Both fail closed.
- A Live ref whose screen patch cannot be read is treated as fresh.
- An `observation_id` guards the first line of an MCP `act`. Later lines of the same batch are not re-checked against it, because the first one is expected to change the screen.
