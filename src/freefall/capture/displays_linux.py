"""Linux display enumeration, cursor position, and X11 password-manager blackout.

Uses already-pinned ``mss`` for X11/RandR monitor geometry and ``ctypes``
``libX11`` (when available) for pointer coordinates and X11 window stacking
inspection — zero new dependencies. On Wayland-only or headless environments,
raises actionable ``CaptureError`` diagnostics pointing to ``freefall-linux``
(ScreenCast portal + PipeWire) or X11/Xvfb.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence, TypeVar

from PIL import Image, ImageDraw

from ..types import DisplayGeometry
from .errors import CaptureError

# Mirror clients/core/src/privacy.rs so Python X11 capture enforces the same
# password-manager blackout policy as the Rust client.
PASSWORD_MANAGER_APPS = (
    "1password",
    "bitwarden",
    "keepassxc",
    "keepass",
    "dashlane",
    "lastpass",
    "protonpass",
    "seahorse",
    "gcrprompter",
    "kwalletmanager",
)
PASSWORD_MANAGER_TITLES = (
    ("seahorse", "passwordsandkeys"),
    ("kwalletd", "kdewallet"),
)

_IS_VIEWABLE = 2
_ANY_PROPERTY_TYPE = 0


def detect_display_server(env: dict[str, str] | os._Environ[str] | None = None) -> str:
    """Return 'wayland', 'x11', or 'none' matching clients/linux/src/display.rs."""
    source = os.environ if env is None else env
    kind = (source.get("XDG_SESSION_TYPE") or "").strip().lower()
    has_wayland = bool((source.get("WAYLAND_DISPLAY") or "").strip())
    has_x11 = bool((source.get("DISPLAY") or "").strip())
    if kind == "wayland" or has_wayland:
        return "wayland"
    if kind == "x11" or has_x11:
        return "x11"
    return "none"


def _has_x11_display(env: dict[str, str] | os._Environ[str] | None = None) -> bool:
    source = os.environ if env is None else env
    return bool((source.get("DISPLAY") or "").strip())


def _require_x11_display(env: dict[str, str] | os._Environ[str] | None = None) -> str:
    source = os.environ if env is None else env
    display = (source.get("DISPLAY") or "").strip()
    if display:
        return display
    server = detect_display_server(source)
    if server == "wayland":
        raise CaptureError(
            "native Wayland display enumeration on linux requires the freefall-linux client "
            "(ScreenCast portal + PipeWire); start an X11/XWayland DISPLAY for Python CLI capture"
        )
    raise CaptureError(
        "no graphical session on linux (DISPLAY and WAYLAND_DISPLAY are unset); "
        "set DISPLAY (e.g. X11 or Xvfb) or use freefall-linux --fake"
    )


def _squash(text: str) -> str:
    return "".join(ch.lower() for ch in text if ch.isalnum())


def is_password_manager(name: str, title: str = "") -> bool:
    """True if process/class `name` and window `title` identify a password vault."""
    leaf = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = re.sub(r"\.exe$", "", leaf, flags=re.I)
    app = _squash(stem)
    if app and any(app.startswith(prefix) for prefix in PASSWORD_MANAGER_APPS):
        return True
    squashed_title = _squash(title)
    return bool(squashed_title) and any(
        app.startswith(owner) and squashed_title == target for owner, target in PASSWORD_MANAGER_TITLES
    )


def _intersect(a: tuple[float, float, float, float], b: tuple[float, float, float, float]):
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[0] + a[2], b[0] + b[2])
    y2 = min(a[1] + a[3], b[1] + b[3])
    return (x1, y1, x2 - x1, y2 - y1) if x2 > x1 and y2 > y1 else None


def visible_parts(
    rect: tuple[float, float, float, float],
    above: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """Subtract opaque `above` rects from `rect`, returning visible pieces."""
    parts = [rect]
    for hole in above:
        nxt: list[tuple[float, float, float, float]] = []
        for p in parts:
            inter = _intersect(p, hole)
            if inter is None:
                nxt.append(p)
                continue
            hx, hy, hw, hh = inter
            x, y, w, h = p
            if hy > y:
                nxt.append((x, y, w, hy - y))
            if hy + hh < y + h:
                nxt.append((x, hy + hh, w, y + h - (hy + hh)))
            if hx > x:
                nxt.append((x, hy, hx - x, hh))
            if hx + hw < x + w:
                nxt.append((hx + hw, hy, x + w - (hx + hw), hh))
        parts = nxt
    return parts


_T = TypeVar("_T")


def visible_vaults(
    front_to_back: Sequence[_T],
    is_vault: Callable[[_T], bool],
    covers: Callable[[_T], bool],
    rect_fn: Callable[[_T], tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """Return unoccluded portions of password-manager windows in front-to-back order."""
    out: list[tuple[float, float, float, float]] = []
    above: list[tuple[float, float, float, float]] = []
    for win in front_to_back:
        if is_vault(win):
            out.extend(visible_parts(rect_fn(win), above))
        if covers(win):
            above.append(rect_fn(win))
    return out


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


@functools.cache
def _load_x11():
    """Load libX11 with explicit 64-bit ctypes signatures, or return None."""
    path = ctypes.util.find_library("X11")
    if not path:
        return None
    try:
        lib = ctypes.CDLL(path)
    except OSError:
        return None
    c_ulong_p = ctypes.POINTER(ctypes.c_ulong)
    c_int_p = ctypes.POINTER(ctypes.c_int)
    c_uint_p = ctypes.POINTER(ctypes.c_uint)
    c_ubyte_p = ctypes.POINTER(ctypes.c_ubyte)

    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XCloseDisplay.restype = ctypes.c_int
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.XInternAtom.restype = ctypes.c_ulong
    lib.XQueryPointer.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        c_ulong_p,
        c_ulong_p,
        c_int_p,
        c_int_p,
        c_int_p,
        c_int_p,
        c_uint_p,
    ]
    lib.XQueryPointer.restype = ctypes.c_int
    lib.XQueryTree.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        c_ulong_p,
        c_ulong_p,
        ctypes.POINTER(c_ulong_p),
        c_uint_p,
    ]
    lib.XQueryTree.restype = ctypes.c_int
    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XFree.restype = ctypes.c_int
    lib.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes)]
    lib.XGetWindowAttributes.restype = ctypes.c_int
    lib.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        c_int_p,
        c_int_p,
        c_ulong_p,
    ]
    lib.XTranslateCoordinates.restype = ctypes.c_int
    lib.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        c_ulong_p,
        c_int_p,
        c_ulong_p,
        c_ulong_p,
        ctypes.POINTER(c_ubyte_p),
    ]
    lib.XGetWindowProperty.restype = ctypes.c_int
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    return lib


_X_ERROR_HANDLER_T = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_NOOP_X_ERROR_HANDLER = _X_ERROR_HANDLER_T(lambda _dpy, _ev: 0)
_NOOP_X_ERROR_HANDLER_PTR = ctypes.cast(_NOOP_X_ERROR_HANDLER, ctypes.c_void_p)
_ULONG_BYTES = ctypes.sizeof(ctypes.c_ulong)


def _x11_prop(lib, dpy: int, win: int, atom: int, long_len: int = 4096) -> tuple[int, bytes]:
    if not atom:
        return 0, b""
    actual_type = ctypes.c_ulong(0)
    actual_fmt = ctypes.c_int(0)
    nitems = ctypes.c_ulong(0)
    bytes_after = ctypes.c_ulong(0)
    prop_ptr = ctypes.POINTER(ctypes.c_ubyte)()
    status = lib.XGetWindowProperty(
        dpy,
        win,
        atom,
        0,
        long_len,
        0,
        _ANY_PROPERTY_TYPE,
        ctypes.byref(actual_type),
        ctypes.byref(actual_fmt),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop_ptr),
    )
    if status != 0 or not prop_ptr:
        return 0, b""
    try:
        fmt = actual_fmt.value
        count = nitems.value
        if fmt == 32:
            # Xlib returns format-32 properties as an array of C unsigned long.
            arr = ctypes.cast(prop_ptr, ctypes.POINTER(ctypes.c_ulong * count)).contents
            return 32, b"".join(int(v).to_bytes(_ULONG_BYTES, "little", signed=False) for v in arr)
        if fmt == 16:
            nbytes = count * 2
        elif fmt == 8:
            nbytes = count
        else:
            return fmt, b""
        return fmt, ctypes.string_at(prop_ptr, nbytes)
    finally:
        lib.XFree(prop_ptr)


def _x11_prop_u32_list(lib, dpy: int, win: int, atom: int, long_len: int = 4096) -> list[int]:
    fmt, raw = _x11_prop(lib, dpy, win, atom, long_len=long_len)
    if fmt != 32 or not raw:
        return []
    return [int.from_bytes(raw[i : i + _ULONG_BYTES], "little") for i in range(0, len(raw), _ULONG_BYTES)]


def _proc_names(pid: int) -> list[str]:
    names: list[str] = []
    if pid <= 0:
        return names
    comm = Path(f"/proc/{pid}/comm")
    try:
        val = comm.read_text(encoding="utf-8", errors="replace").strip()
        if val:
            names.append(val)
    except OSError:
        pass
    exe = Path(f"/proc/{pid}/exe")
    try:
        target = os.readlink(exe)
        if target:
            names.append(target.rsplit("/", 1)[-1])
    except OSError:
        pass
    return names


@dataclass
class _X11Win:
    wid: int
    pid: int | None
    rect: tuple[float, float, float, float]
    viewable: bool
    hidden: bool
    depth: int
    managed: bool
    names: list[str]
    title: str


def x11_password_manager_rects() -> list[tuple[float, float, float, float]]:
    """Visible (unoccluded) portions of mapped X11 password-manager windows."""
    display = (os.environ.get("DISPLAY") or "").strip()
    if not display:
        return []
    lib = _load_x11()
    if lib is None:
        return []
    dpy = lib.XOpenDisplay(display.encode("utf-8"))
    if not dpy:
        return []
    # Install a no-op error handler while walking windows so a transient BadWindow
    # race on a closing window never terminates the process via Xlib's default exit(1).
    prev_handler = lib.XSetErrorHandler(_NOOP_X_ERROR_HANDLER_PTR)
    try:
        root = lib.XDefaultRootWindow(dpy)
        atom_stack = lib.XInternAtom(dpy, b"_NET_CLIENT_LIST_STACKING", 0)
        atom_list = lib.XInternAtom(dpy, b"_NET_CLIENT_LIST", 0)
        atom_pid = lib.XInternAtom(dpy, b"_NET_WM_PID", 0)
        atom_state = lib.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        atom_hidden = lib.XInternAtom(dpy, b"_NET_WM_STATE_HIDDEN", 0)
        atom_wm_class = lib.XInternAtom(dpy, b"WM_CLASS", 0)
        atom_wm_name = lib.XInternAtom(dpy, b"WM_NAME", 0)
        atom_net_name = lib.XInternAtom(dpy, b"_NET_WM_NAME", 0)

        managed_ids = _x11_prop_u32_list(lib, dpy, root, atom_stack) or _x11_prop_u32_list(lib, dpy, root, atom_list)
        managed_set = set(managed_ids)
        ordered_ids = list(managed_ids)
        seen = set(ordered_ids)

        root_ret = ctypes.c_ulong(0)
        parent_ret = ctypes.c_ulong(0)
        children_ptr = ctypes.POINTER(ctypes.c_ulong)()
        nchildren = ctypes.c_uint(0)
        if lib.XQueryTree(
            dpy,
            root,
            ctypes.byref(root_ret),
            ctypes.byref(parent_ret),
            ctypes.byref(children_ptr),
            ctypes.byref(nchildren),
        ):
            try:
                for i in range(nchildren.value):
                    cid = int(children_ptr[i])
                    if cid not in seen:
                        ordered_ids.append(cid)
                        seen.add(cid)
            finally:
                if children_ptr:
                    lib.XFree(children_ptr)

        windows: list[_X11Win] = []
        attrs = _XWindowAttributes()
        rx, ry = ctypes.c_int(0), ctypes.c_int(0)
        child_ret = ctypes.c_ulong(0)
        for wid in ordered_ids:
            if not lib.XGetWindowAttributes(dpy, wid, ctypes.byref(attrs)):
                continue
            if attrs.width <= 0 or attrs.height <= 0:
                continue
            if not lib.XTranslateCoordinates(
                dpy, wid, root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child_ret)
            ):
                continue
            pids = _x11_prop_u32_list(lib, dpy, wid, atom_pid, long_len=1)
            pid = pids[0] if pids else None
            states = _x11_prop_u32_list(lib, dpy, wid, atom_state, long_len=64)
            hidden = atom_hidden in states
            names = _proc_names(pid) if pid else []
            _, cls_raw = _x11_prop(lib, dpy, wid, atom_wm_class, long_len=256)
            for part in cls_raw.split(b"\x00"):
                if part:
                    names.append(part.decode("utf-8", "replace"))
            _, title_raw = _x11_prop(lib, dpy, wid, atom_net_name, long_len=256)
            if not title_raw:
                _, title_raw = _x11_prop(lib, dpy, wid, atom_wm_name, long_len=256)
            title = title_raw.rstrip(b"\x00").decode("utf-8", "replace")
            if not names and not title:
                continue
            windows.append(
                _X11Win(
                    wid=wid,
                    pid=pid,
                    rect=(float(rx.value), float(ry.value), float(attrs.width), float(attrs.height)),
                    viewable=attrs.map_state == _IS_VIEWABLE,
                    hidden=hidden,
                    depth=int(attrs.depth),
                    managed=(not managed_set) or (wid in managed_set),
                    names=names,
                    title=title,
                )
            )
        front_to_back = list(reversed(windows))

        def _shown(w: _X11Win) -> bool:
            return w.viewable and not w.hidden and w.rect[2] > 0 and w.rect[3] > 0

        def _is_vault(w: _X11Win) -> bool:
            return _shown(w) and any(is_password_manager(n, w.title) for n in w.names)

        def _covers(w: _X11Win) -> bool:
            return _shown(w) and w.managed and w.depth < 32

        def _rect(w: _X11Win) -> tuple[float, float, float, float]:
            return w.rect

        return visible_vaults(front_to_back, is_vault=_is_vault, covers=_covers, rect_fn=_rect)
    finally:
        lib.XSetErrorHandler(prev_handler)
        lib.XCloseDisplay(dpy)


def blackout_rects(
    img: Image.Image,
    display: DisplayGeometry,
    rects: list[tuple[float, float, float, float]],
) -> Image.Image:
    """Black out global-coordinate `rects` inside `img` representing `display`."""
    if not rects or display.width_pt <= 0 or display.height_pt <= 0:
        return img
    sx = img.width / display.width_pt
    sy = img.height / display.height_pt
    disp_rect = (display.x, display.y, display.width_pt, display.height_pt)
    draw = None
    for rect in rects:
        clipped = _intersect(rect, disp_rect)
        if clipped is None:
            continue
        rx, ry, rw, rh = clipped
        x0 = max(0, int((rx - display.x) * sx))
        y0 = max(0, int((ry - display.y) * sy))
        x1 = min(img.width, max(0, math.ceil((rx + rw - display.x) * sx)))
        y1 = min(img.height, max(0, math.ceil((ry + rh - display.y) * sy)))
        if x1 <= x0 or y1 <= y0:
            continue
        if draw is None:
            if img.mode != "RGB":
                img = img.convert("RGB")
            draw = ImageDraw.Draw(img)
        draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=(0, 0, 0))
    return img


def list_displays() -> list[DisplayGeometry]:
    """Enumerate Linux X11 displays via mss (main display first, then origin)."""
    _require_x11_display()
    import mss

    try:
        with mss.MSS() as sct:
            monitors = list(sct.monitors)
    except Exception as exc:
        raise CaptureError(f"could not list the displays on linux: {exc}") from exc
    entries = monitors[1:] if len(monitors) > 1 else monitors[:1]
    if not entries:
        raise CaptureError("no active display: the screen is asleep or locked, wake it and retry")

    has_primary = any(bool(m.get("is_primary")) for m in entries)
    out: list[DisplayGeometry] = []
    for idx, m in enumerate(entries, 1):
        w = float(m["width"])
        h = float(m["height"])
        if w <= 0 or h <= 0:
            continue
        x = float(m["left"])
        y = float(m["top"])
        is_main = bool(m.get("is_primary")) if has_primary else (x == 0.0 and y == 0.0)
        out.append(DisplayGeometry(display_id=idx, x=x, y=y, width_pt=w, height_pt=h, scale=1.0, is_main=is_main))
    if not out:
        raise CaptureError("no active display: the screen is asleep or locked, wake it and retry")
    if not any(d.is_main for d in out):
        out[0].is_main = True
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def cursor_position() -> tuple[float, float]:
    """Query the X11 root pointer coordinates on Linux."""
    display = _require_x11_display()
    lib = _load_x11()
    if lib is None:
        raise CaptureError("could not read the cursor position on linux: libX11 is not available")
    dpy = lib.XOpenDisplay(display.encode("utf-8"))
    if not dpy:
        raise CaptureError(f"could not read the cursor position on linux: cannot open X display {display!r}")
    try:
        root = lib.XDefaultRootWindow(dpy)
        root_ret = ctypes.c_ulong(0)
        child_ret = ctypes.c_ulong(0)
        rx = ctypes.c_int(0)
        ry = ctypes.c_int(0)
        wx = ctypes.c_int(0)
        wy = ctypes.c_int(0)
        mask = ctypes.c_uint(0)
        ok = lib.XQueryPointer(
            dpy,
            root,
            ctypes.byref(root_ret),
            ctypes.byref(child_ret),
            ctypes.byref(rx),
            ctypes.byref(ry),
            ctypes.byref(wx),
            ctypes.byref(wy),
            ctypes.byref(mask),
        )
        if not ok:
            raise CaptureError("could not read the cursor position on linux: XQueryPointer failed")
        return float(rx.value), float(ry.value)
    finally:
        lib.XCloseDisplay(dpy)


def has_pipewire_lib() -> bool:
    """True when libpipewire-0.3 is loadable (for Wayland capture in freefall-linux)."""
    try:
        ctypes.CDLL("libpipewire-0.3.so.0")
        return True
    except OSError:
        return False


def has_atspi_bus() -> bool:
    """True when a D-Bus session bus and AT-SPI launcher/service are reachable."""
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return False
    launchers = (
        "/usr/libexec/at-spi-bus-launcher",
        "/usr/lib/at-spi2-core/at-spi-bus-launcher",
        "/usr/lib/at-spi-bus-launcher",
    )
    if any(Path(p).is_file() for p in launchers):
        return True
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip() == "at-spi-bus-laun":
                return True
        except OSError:
            continue
    return False
