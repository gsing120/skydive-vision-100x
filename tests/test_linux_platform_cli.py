"""First-class Linux display enumeration, X11 password-manager blackout, doctor, and live Xvfb tests."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from freefall import cli
from freefall.act import backend as act_backend
from freefall.capture import backends, displays, displays_linux
from freefall.capture.errors import CaptureError
from freefall.config import Config
from freefall.types import DisplayGeometry


def test_detect_display_server():
    assert displays_linux.detect_display_server({"DISPLAY": ":99"}) == "x11"
    assert displays_linux.detect_display_server({"XDG_SESSION_TYPE": "x11"}) == "x11"
    assert displays_linux.detect_display_server({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}) == "wayland"
    assert displays_linux.detect_display_server({"XDG_SESSION_TYPE": "wayland"}) == "wayland"
    assert displays_linux.detect_display_server({}) == "none"


def test_linux_headless_and_wayland_errors(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)

    with pytest.raises(CaptureError) as caught:
        displays.list_displays()
    assert "linux" in str(caught.value) and "DISPLAY" in str(caught.value)

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(CaptureError) as caught_wl:
        displays.cursor_position()
    assert "Wayland" in str(caught_wl.value) and "freefall-linux" in str(caught_wl.value)


def test_linux_multi_monitor_enumeration_and_sorting(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")

    class FakeMSS:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        monitors = [
            {"left": -1920, "top": 0, "width": 4480, "height": 1440},
            {"left": 0, "top": 0, "width": 2560, "height": 1440, "is_primary": True},
            {"left": -1920, "top": 0, "width": 1920, "height": 1080, "is_primary": False},
        ]

    import mss

    monkeypatch.setattr(mss, "MSS", FakeMSS)
    found = displays.list_displays()
    assert len(found) == 2
    assert found[0] == DisplayGeometry(1, 0.0, 0.0, 2560.0, 1440.0, 1.0, True)
    assert found[1] == DisplayGeometry(2, -1920.0, 0.0, 1920.0, 1080.0, 1.0, False)


def test_is_password_manager_and_visible_vaults_occlusion():
    assert displays_linux.is_password_manager("keepassxc")
    assert displays_linux.is_password_manager("/usr/bin/1password")
    assert displays_linux.is_password_manager("Bitwarden")
    assert displays_linux.is_password_manager("seahorse", "Passwords and Keys")
    assert displays_linux.is_password_manager("kwalletd6", "KDE Wallet")
    assert not displays_linux.is_password_manager("firefox", "Passwords and Keys")
    assert not displays_linux.is_password_manager("gedit", "notes.txt")

    # A vault at (100, 100, 200, 200) partially covered by an opaque window at (150, 100, 150, 200)
    # leaves only the uncovered left slice (100, 100, 50, 200).
    wins = [
        SimpleNamespace(vault=False, opaque=True, rect=(150.0, 100.0, 150.0, 200.0)),
        SimpleNamespace(vault=True, opaque=True, rect=(100.0, 100.0, 200.0, 200.0)),
    ]
    rects = displays_linux.visible_vaults(
        wins,
        is_vault=lambda w: w.vault,
        covers=lambda w: w.opaque,
        rect_fn=lambda w: w.rect,
    )
    assert rects == [(100.0, 100.0, 50.0, 200.0)]


def test_blackout_rects_scales_to_frame():
    disp = DisplayGeometry(1, 0.0, 0.0, 1000.0, 500.0, 1.0, True)
    img = Image.new("RGB", (500, 250), (240, 240, 240))
    out = displays_linux.blackout_rects(img, disp, [(200.0, 100.0, 100.0, 100.0)])
    # Inside blacked region -> (0, 0, 0); outside -> untouched
    assert out.getpixel((125, 75)) == (0, 0, 0)
    assert out.getpixel((10, 10)) == (240, 240, 240)


def test_linux_make_backend_and_mss_blackout(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(CaptureError) as exc_sck:
        backends.make_backend("sck")
    assert "macOS-only" in str(exc_sck.value)

    with pytest.raises(CaptureError) as exc_excl:
        backends.make_backend("auto", exclude_bundle_ids=["com.example.app"])
    assert "freefall-linux --private" in str(exc_excl.value)

    class FakeShot:
        size = (100, 100)
        raw = bytes([255, 255, 255, 0] * (100 * 100))

    class FakeMSS:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, region):
            return FakeShot()

    import mss

    monkeypatch.setattr(mss, "MSS", FakeMSS)
    calls = [0]

    def fake_rects():
        calls[0] += 1
        return [(20.0, 20.0, 30.0, 30.0)] if calls[0] == 1 else [(60.0, 60.0, 20.0, 20.0)]

    monkeypatch.setattr(displays_linux, "x11_password_manager_rects", fake_rects)
    b = backends.make_backend("auto")
    assert b.name == "mss"
    shot = b.grab(DisplayGeometry(1, 0.0, 0.0, 100.0, 100.0, 1.0, True), 100)
    assert shot.getpixel((30, 30)) == (0, 0, 0)  # pre-grab vault blacked out
    assert shot.getpixel((70, 70)) == (0, 0, 0)  # post-grab vault blacked out
    assert shot.getpixel((5, 5)) == (255, 255, 255)


def test_linux_live_backend_and_cli_live_refusal(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(RuntimeError) as exc:
        act_backend.live_backend()
    assert "freefall-linux" in str(exc.value)

    monkeypatch.setattr(
        cli,
        "_config_from_args",
        lambda _a: Config(
            provider="openai:gpt-6-luna", decider="local", runs_dir=str(tmp_path), data_dir=str(tmp_path)
        ),
    )
    rc = cli.main(["run", "--live", "--yes-live", "--text", "hi"])
    assert rc == 2
    assert "freefall-linux" in capsys.readouterr().out


def test_linux_doctor_reports_linux_rows_and_fixes(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_config_from_args", lambda _a: Config(decider="local"))
    monkeypatch.setattr(cli, "_local_servers", lambda _c: _empty_async([]))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: False)
    monkeypatch.setattr(cli, "pointer_check", lambda _c: ("off", None))
    monkeypatch.setattr(cli, "voice_check", lambda _c: ("off", None))
    monkeypatch.setattr(cli, "chatgpt_plan_check", lambda _c: ("not installed", None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])
    monkeypatch.setattr(displays, "list_displays", lambda: [DisplayGeometry(1, 0.0, 0.0, 1280.0, 800.0, 1.0, True)])
    monkeypatch.setattr(displays, "cursor_position", lambda: (10.0, 20.0))

    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Display server" in out
    assert "Accessibility (AT-SPI)" in out
    assert "1280x800 px" in out
    assert "Freefall.app" not in out
    assert "Quartz" not in out
    assert "System Settings" not in out
    assert "x-apple.systempreferences" not in out


def test_linux_doctor_headless_reports_linux_fix_without_macos_settings(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(cli, "_config_from_args", lambda _a: Config(decider="local"))
    monkeypatch.setattr(cli, "_local_servers", lambda _c: _empty_async([]))
    monkeypatch.setattr(cli, "_port_open", lambda *_a: False)
    monkeypatch.setattr(cli, "pointer_check", lambda _c: ("off", None))
    monkeypatch.setattr(cli, "voice_check", lambda _c: ("off", None))
    monkeypatch.setattr(cli, "chatgpt_plan_check", lambda _c: ("not installed", None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])

    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "No X11 or Wayland display server is active" in out
    assert "System Settings" not in out
    assert "x-apple.systempreferences" not in out


async def _empty_async(val):
    return val


@pytest.fixture
def xvfb_display():
    """Launch an ephemeral headless Xvfb display for live X11 verification."""
    xvfb = shutil.which("Xvfb")
    if not xvfb:
        pytest.skip("Xvfb not installed")
    r_fd, w_fd = os.pipe()
    os.set_inheritable(w_fd, True)
    proc = subprocess.Popen(
        [xvfb, "-displayfd", str(w_fd), "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-noreset"],
        pass_fds=(w_fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(w_fd)
    try:
        raw = b""
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and b"\n" not in raw:
            chunk = os.read(r_fd, 64)
            if not chunk:
                break
            raw += chunk
        os.close(r_fd)
        num = raw.decode("ascii", "ignore").strip()
        if not num.isdigit():
            pytest.skip(f"Xvfb failed to report display number: {raw!r}")
        yield f":{num}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _create_x11_window(dpy, lib, x: int, y: int, w: int, h: int, color: int, wm_class: bytes, title: bytes):
    screen = lib.XDefaultScreen(dpy)
    root = lib.XDefaultRootWindow(dpy)
    win = lib.XCreateSimpleWindow(dpy, root, x, y, w, h, 0, color, color)
    lib.XStoreName(dpy, win, title)
    atom_cls = lib.XInternAtom(dpy, b"WM_CLASS", 0)
    xa_string = 31
    lib.XChangeProperty(dpy, win, atom_cls, xa_string, 8, 0, wm_class, len(wm_class))
    lib.XMapWindow(dpy, win)
    lib.XSync(dpy, 0)
    _ = screen
    return win


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux X11 only")
def test_live_xvfb_display_capture_blackout_and_demo(xvfb_display, monkeypatch, tmp_path):
    monkeypatch.setenv("DISPLAY", xvfb_display)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    found = displays.list_displays()
    assert len(found) == 1
    assert found[0].width_pt == 1280.0 and found[0].height_pt == 800.0
    cx, cy = displays.cursor_position()
    assert 0.0 <= cx < 1280.0 and 0.0 <= cy < 800.0

    # Map a real white KeePassXC window + a real red normal window on Xvfb and verify
    # MSSBackend blacks out ONLY KeePassXC pixels in the captured frame.
    lib = displays_linux._load_x11()
    assert lib is not None
    lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
    lib.XDefaultScreen.restype = ctypes.c_int
    lib.XCreateSimpleWindow.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    lib.XCreateSimpleWindow.restype = ctypes.c_ulong
    lib.XStoreName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_char_p]
    lib.XChangeProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
    ]
    lib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]

    dpy = lib.XOpenDisplay(xvfb_display.encode("utf-8"))
    assert dpy
    try:
        _create_x11_window(dpy, lib, 100, 100, 200, 150, 0xFFFFFF, b"keepassxc\x00KeePassXC\x00", b"KeePassXC")
        _create_x11_window(dpy, lib, 500, 100, 200, 150, 0xFF0000, b"gedit\x00Gedit\x00", b"Notes")
        rects = displays_linux.x11_password_manager_rects()
        assert any(r == (100.0, 100.0, 200.0, 150.0) for r in rects), rects

        backend = backends.make_backend("auto")
        shot = backend.grab(found[0], 1280)
        assert shot.getpixel((200, 175)) == (0, 0, 0)  # KeePassXC blacked out
        assert shot.getpixel((600, 175))[0] > 200  # Normal Gedit window preserved
    finally:
        lib.XCloseDisplay(dpy)

    # Full `make demo` CLI run (exact default flags, no --no-tap) end-to-end against real Xvfb!
    env = {
        **os.environ,
        "DISPLAY": xvfb_display,
        "FREEFALL_RUNS_DIR": str(tmp_path / "runs"),
        "FREEFALL_DATA_DIR": str(tmp_path / "data"),
    }
    for k in ("WAYLAND_DISPLAY", "NO_PROXY", "no_proxy"):
        env.pop(k, None)
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "freefall.cli",
            "run",
            "--provider",
            "fake:demo",
            "--decider",
            "local",
            "--text",
            "show me a dry run",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert done.returncode == 0, done.stderr + done.stdout
    assert "capture: mss display 1 1280x800 px" in done.stdout
    assert "Quartz" not in done.stdout
    assert "result: done" in done.stdout

    # Verify `freefall doctor` and `freefall bench capture` succeed cleanly against live Xvfb.
    doc = subprocess.run(
        [sys.executable, "-m", "freefall.cli", "doctor"],
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert doc.returncode == 0, doc.stderr + doc.stdout
    assert "1280x800 px" in doc.stdout and "Quartz" not in doc.stdout

    bench = subprocess.run(
        [sys.executable, "-m", "freefall.cli", "bench", "capture", "-n", "2"],
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert bench.returncode == 0, bench.stderr + bench.stdout
    assert "capture mss: 1280x800" in bench.stdout
