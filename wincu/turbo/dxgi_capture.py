"""Zero-disk DXGI Desktop Duplication + hardware DirtyRects + fast in-memory mss fallback & Dynamic ROI."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import io
import time
from typing import Any

import mss
import numpy as np
from PIL import Image

from .. import state, win32_core

# ---- DXGI / D3D11 COM constants & structs ----

D3D_DRIVER_TYPE_HARDWARE = 1
D3D11_SDK_VERSION = 7
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1

DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027
DXGI_ERROR_ACCESS_LOST = 0x887A0026
DXGI_ERROR_INVALID_CALL = 0x887A0001
S_OK = 0


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "GUID":
        s = s.strip("{}").replace("-", "")
        d1 = int(s[0:8], 16)
        d2 = int(s[8:12], 16)
        d3 = int(s[12:16], 16)
        d4 = (ctypes.c_ubyte * 8)(*[int(s[16 + i * 2 : 18 + i * 2], 16) for i in range(8)])
        return cls(d1, d2, d3, d4)


IID_IDXGIDevice = GUID.from_str("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_IDXGIOutput1 = GUID.from_str("00cddea8-939b-4b83-a340-a685226666cc")
IID_ID3D11Texture2D = GUID.from_str("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class DXGI_SAMPLE_DESC(ctypes.Structure):
    _fields_ = [("Count", wintypes.UINT), ("Quality", wintypes.UINT)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [
        ("Width", wintypes.UINT),
        ("Height", wintypes.UINT),
        ("MipLevels", wintypes.UINT),
        ("ArraySize", wintypes.UINT),
        ("Format", wintypes.UINT),
        ("SampleDesc", DXGI_SAMPLE_DESC),
        ("Usage", wintypes.UINT),
        ("BindFlags", wintypes.UINT),
        ("CPUAccessFlags", wintypes.UINT),
        ("MiscFlags", wintypes.UINT),
    ]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [
        ("pData", ctypes.c_void_p),
        ("RowPitch", wintypes.UINT),
        ("DepthPitch", wintypes.UINT),
    ]


class DXGI_OUTDUPL_POINTER_POSITION(ctypes.Structure):
    _fields_ = [("Position", win32_core.POINT), ("Visible", wintypes.BOOL)]


class DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):
    _fields_ = [
        ("LastPresentTime", ctypes.c_int64),
        ("LastMouseUpdateTime", ctypes.c_int64),
        ("AccumulatedFrames", wintypes.UINT),
        ("RectsCoalesced", wintypes.BOOL),
        ("ProtectedContentMaskedOut", wintypes.BOOL),
        ("PointerPosition", DXGI_OUTDUPL_POINTER_POSITION),
        ("TotalMetadataBufferSize", wintypes.UINT),
        ("PointerShapeBufferSize", wintypes.UINT),
    ]


class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [
        ("DeviceName", wintypes.WCHAR * 32),
        ("DesktopCoordinates", win32_core.RECT),
        ("AttachedToDesktop", wintypes.BOOL),
        ("Rotation", wintypes.UINT),
        ("Monitor", wintypes.HMONITOR),
    ]


def _vtable_fn(com_ptr: ctypes.c_void_p, index: int, restype: Any, *argtypes: Any) -> Any:
    vtable = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtable[index])


def _com_release(ptr: ctypes.c_void_p | None) -> None:
    if ptr and getattr(ptr, "value", None):
        try:
            _vtable_fn(ptr, 2, wintypes.ULONG)(ptr)
        except Exception:
            pass


@dataclass
class RectBox:
    x: int
    y: int
    width: int
    height: int

    def as_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)


@dataclass
class FramePacket:
    """In-memory captured screen frame with hardware or vectorized dirty rects."""

    rgb: np.ndarray  # H x W x 3 uint8
    origin_x: int
    origin_y: int
    width: int
    height: int
    dirty_rects: list[RectBox] = field(default_factory=list)
    timestamp_ms: float = 0.0
    capture_ms: float = 0.0
    backend: str = "mss_diff"
    frame_seq: int = 0
    changed_pixels: int = 0

    @property
    def has_change(self) -> bool:
        """True when DXGI dirty rects or vectorized diff detected any pixel change on this frame."""
        return bool(self.dirty_rects or self.changed_pixels > 0)

    def merged_dirty_roi(self, pad: int = 48, min_size: int = 384) -> RectBox | None:
        """Merge dirty rects into one padded ROI box suitable for Dynamic ROI VLM encoding."""
        if not self.dirty_rects:
            return None
        x1 = min(r.x for r in self.dirty_rects)
        y1 = min(r.y for r in self.dirty_rects)
        x2 = max(r.x + r.width for r in self.dirty_rects)
        y2 = max(r.y + r.height for r in self.dirty_rects)

        x1 = max(0, x1 - pad)
        y1 = max(0, y1 - pad)
        x2 = min(self.width, x2 + pad)
        y2 = min(self.height, y2 + pad)

        # Expand to at least min_size centered on dirty region so VLM sees surrounding context
        w = x2 - x1
        h = y2 - y1
        if w < min_size:
            extra = (min_size - w) // 2
            x1 = max(0, x1 - extra)
            x2 = min(self.width, x1 + min_size)
            x1 = max(0, x2 - min_size)
        if h < min_size:
            extra = (min_size - h) // 2
            y1 = max(0, y1 - extra)
            y2 = min(self.height, y1 + min_size)
            y1 = max(0, y2 - min_size)

        return RectBox(x=x1, y=y1, width=max(1, x2 - x1), height=max(1, y2 - y1))

    def crop_image(self, roi: RectBox | None = None) -> tuple[Image.Image, dict[str, int]]:
        """Return PIL RGB image cropped to optional monitor-relative ROI + absolute screen rect."""
        if roi is None:
            return (
                Image.fromarray(self.rgb, mode="RGB"),
                {"x": self.origin_x, "y": self.origin_y, "width": self.width, "height": self.height},
            )
        x1 = max(0, min(self.width - 1, roi.x))
        y1 = max(0, min(self.height - 1, roi.y))
        x2 = max(x1 + 1, min(self.width, roi.x + roi.width))
        y2 = max(y1 + 1, min(self.height, roi.y + roi.height))
        sub = self.rgb[y1:y2, x1:x2]
        return (
            Image.fromarray(sub, mode="RGB"),
            {"x": self.origin_x + x1, "y": self.origin_y + y1, "width": x2 - x1, "height": y2 - y1},
        )


def compute_fast_dirty_rects(
    prev_rgb: np.ndarray | None,
    curr_rgb: np.ndarray,
    block_size: int = 32,
    diff_threshold: int = 12,
) -> tuple[list[RectBox], int]:
    """Vectorized block-based frame diff (~0.8-2.0 ms on 1080p/1440p numpy array)."""
    h, w, _ = curr_rgb.shape
    if prev_rgb is None or prev_rgb.shape != curr_rgb.shape:
        return [RectBox(0, 0, w, h)], w * h

    # Subsample by 4x on both axes for sub-millisecond change detection
    s_prev = prev_rgb[::4, ::4, :].astype(np.int16)
    s_curr = curr_rgb[::4, ::4, :].astype(np.int16)
    diff_mask = np.max(np.abs(s_curr - s_prev), axis=2) > diff_threshold
    changed_sub = int(np.count_nonzero(diff_mask))
    if changed_sub == 0:
        return [], 0

    changed_pixels = changed_sub * 16
    sh, sw = diff_mask.shape
    bs = max(4, block_size // 4)
    gh = (sh + bs - 1) // bs
    gw = (sw + bs - 1) // bs

    # Pad to block grid and find active blocks
    pad_h = gh * bs - sh
    pad_w = gw * bs - sw
    if pad_h or pad_w:
        padded = np.pad(diff_mask, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=False)
    else:
        padded = diff_mask
    blocks = padded.reshape(gh, bs, gw, bs).any(axis=(1, 3))
    ys, xs = np.nonzero(blocks)
    if len(xs) == 0:
        return [], 0

    # Merge contiguous horizontal runs into clean bounding boxes (or single bbox if scattered)
    if len(xs) > 48:
        x1 = int(xs.min()) * block_size
        y1 = int(ys.min()) * block_size
        x2 = min(w, (int(xs.max()) + 1) * block_size)
        y2 = min(h, (int(ys.max()) + 1) * block_size)
        return [RectBox(x1, y1, x2 - x1, y2 - y1)], changed_pixels

    rects: list[RectBox] = []
    for by in np.unique(ys):
        row_xs = xs[ys == by]
        run_start = int(row_xs[0])
        prev_x = run_start
        for cx in row_xs[1:]:
            cx_i = int(cx)
            if cx_i != prev_x + 1:
                x1 = run_start * block_size
                y1 = int(by) * block_size
                x2 = min(w, (prev_x + 1) * block_size)
                y2 = min(h, (int(by) + 1) * block_size)
                rects.append(RectBox(x1, y1, x2 - x1, y2 - y1))
                run_start = cx_i
            prev_x = cx_i
        x1 = run_start * block_size
        y1 = int(by) * block_size
        x2 = min(w, (prev_x + 1) * block_size)
        y2 = min(h, (int(by) + 1) * block_size)
        rects.append(RectBox(x1, y1, x2 - x1, y2 - y1))
    return rects, changed_pixels


class _DXGIDuplicator:
    """Native Win32 COM vtable wrapper around IDXGIOutputDuplication with hardware GetFrameDirtyRects."""

    def __init__(self, output_index: int = 0) -> None:
        self.output_index = output_index
        self.device = ctypes.c_void_p()
        self.context = ctypes.c_void_p()
        self.dupl = ctypes.c_void_p()
        self.staging = ctypes.c_void_p()
        self.origin_x = 0
        self.origin_y = 0
        self.width = 0
        self.height = 0
        self._last_rgb: np.ndarray | None = None
        self._init_dxgi()

    def _init_dxgi(self) -> None:
        d3d11 = ctypes.WinDLL("d3d11", use_last_error=True)
        d3d11.D3D11CreateDevice.argtypes = [
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.HMODULE,
            wintypes.UINT,
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        d3d11.D3D11CreateDevice.restype = ctypes.c_long

        hr = d3d11.D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            None,
            0,
            None,
            0,
            D3D11_SDK_VERSION,
            ctypes.byref(self.device),
            None,
            ctypes.byref(self.context),
        )
        if hr != S_OK or not self.device.value:
            raise RuntimeError(f"D3D11CreateDevice failed: 0x{hr & 0xFFFFFFFF:08X}")

        dxgi_dev = ctypes.c_void_p()
        adapter = ctypes.c_void_p()
        output = ctypes.c_void_p()
        output1 = ctypes.c_void_p()
        try:
            # IUnknown::QueryInterface (vtable 0)
            hr = _vtable_fn(self.device, 0, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
                self.device, ctypes.byref(IID_IDXGIDevice), ctypes.byref(dxgi_dev)
            )
            if hr != S_OK:
                raise RuntimeError(f"QI IDXGIDevice failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IDXGIDevice::GetAdapter (vtable 7)
            hr = _vtable_fn(dxgi_dev, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
                dxgi_dev, ctypes.byref(adapter)
            )
            if hr != S_OK:
                raise RuntimeError(f"GetAdapter failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IDXGIAdapter::EnumOutputs (vtable 7)
            hr = _vtable_fn(adapter, 7, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                adapter, self.output_index, ctypes.byref(output)
            )
            if hr != S_OK:
                raise RuntimeError(f"EnumOutputs({self.output_index}) failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IDXGIOutput::GetDesc (vtable 7)
            desc = DXGI_OUTPUT_DESC()
            hr = _vtable_fn(output, 7, ctypes.c_long, ctypes.POINTER(DXGI_OUTPUT_DESC))(
                output, ctypes.byref(desc)
            )
            if hr == S_OK:
                r = desc.DesktopCoordinates
                self.origin_x = int(r.left)
                self.origin_y = int(r.top)
                self.width = int(r.right - r.left)
                self.height = int(r.bottom - r.top)

            # QI IDXGIOutput1 (vtable 0)
            hr = _vtable_fn(output, 0, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
                output, ctypes.byref(IID_IDXGIOutput1), ctypes.byref(output1)
            )
            if hr != S_OK:
                raise RuntimeError(f"QI IDXGIOutput1 failed: 0x{hr & 0xFFFFFFFF:08X}")

            # IDXGIOutput1::DuplicateOutput (vtable 22)
            hr = _vtable_fn(output1, 22, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                output1, self.device, ctypes.byref(self.dupl)
            )
            if hr != S_OK or not self.dupl.value:
                raise RuntimeError(f"DuplicateOutput failed: 0x{hr & 0xFFFFFFFF:08X}")
        finally:
            _com_release(output1)
            _com_release(output)
            _com_release(adapter)
            _com_release(dxgi_dev)

    def _ensure_staging(self, tex_ptr: ctypes.c_void_p) -> None:
        if self.staging.value:
            return
        desc = D3D11_TEXTURE2D_DESC()
        # ID3D11Texture2D::GetDesc (vtable 10)
        _vtable_fn(tex_ptr, 10, None, ctypes.POINTER(D3D11_TEXTURE2D_DESC))(tex_ptr, ctypes.byref(desc))
        self.width = int(desc.Width)
        self.height = int(desc.Height)
        desc.Usage = D3D11_USAGE_STAGING
        desc.BindFlags = 0
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ
        desc.MiscFlags = 0
        # ID3D11Device::CreateTexture2D (vtable 5)
        hr = _vtable_fn(
            self.device,
            5,
            ctypes.c_long,
            ctypes.POINTER(D3D11_TEXTURE2D_DESC),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(self.device, ctypes.byref(desc), None, ctypes.byref(self.staging))
        if hr != S_OK or not self.staging.value:
            raise RuntimeError(f"CreateTexture2D staging failed: 0x{hr & 0xFFFFFFFF:08X}")

    def acquire(self, timeout_ms: int = 16) -> tuple[np.ndarray | None, list[RectBox], bool]:
        """Acquire next DXGI frame. Returns (rgb_array_or_cached, dirty_rects, got_new_frame)."""
        frame_info = DXGI_OUTDUPL_FRAME_INFO()
        desktop_res = ctypes.c_void_p()
        # IDXGIOutputDuplication::AcquireNextFrame (vtable 8)
        hr = _vtable_fn(
            self.dupl,
            8,
            ctypes.c_long,
            wintypes.UINT,
            ctypes.POINTER(DXGI_OUTDUPL_FRAME_INFO),
            ctypes.POINTER(ctypes.c_void_p),
        )(self.dupl, int(timeout_ms), ctypes.byref(frame_info), ctypes.byref(desktop_res))

        u_hr = hr & 0xFFFFFFFF
        if u_hr == DXGI_ERROR_WAIT_TIMEOUT:
            return self._last_rgb, [], False
        if u_hr != S_OK:
            raise RuntimeError(f"AcquireNextFrame failed: 0x{u_hr:08X}")

        dirty_rects: list[RectBox] = []
        tex_ptr = ctypes.c_void_p()
        try:
            # Hardware dirty rects via IDXGIOutputDuplication::GetFrameDirtyRects (vtable 9)
            meta_bytes = int(frame_info.TotalMetadataBufferSize)
            if meta_bytes > 0:
                max_rects = max(1, meta_bytes // ctypes.sizeof(win32_core.RECT))
                rect_buf = (win32_core.RECT * max_rects)()
                req_bytes = wintypes.UINT(0)
                hr_d = _vtable_fn(
                    self.dupl,
                    9,
                    ctypes.c_long,
                    wintypes.UINT,
                    ctypes.POINTER(win32_core.RECT),
                    ctypes.POINTER(wintypes.UINT),
                )(self.dupl, ctypes.sizeof(rect_buf), rect_buf, ctypes.byref(req_bytes))
                if hr_d == S_OK and req_bytes.value > 0:
                    count = int(req_bytes.value) // ctypes.sizeof(win32_core.RECT)
                    for i in range(count):
                        r = rect_buf[i]
                        rw = int(r.right - r.left)
                        rh = int(r.bottom - r.top)
                        if rw > 0 and rh > 0:
                            dirty_rects.append(RectBox(int(r.left), int(r.top), rw, rh))

            # QI ID3D11Texture2D
            hr_q = _vtable_fn(desktop_res, 0, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
                desktop_res, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex_ptr)
            )
            if hr_q != S_OK:
                raise RuntimeError(f"QI ID3D11Texture2D failed: 0x{hr_q & 0xFFFFFFFF:08X}")

            self._ensure_staging(tex_ptr)

            # ID3D11DeviceContext::CopyResource (vtable 47)
            _vtable_fn(self.context, 47, None, ctypes.c_void_p, ctypes.c_void_p)(
                self.context, self.staging, tex_ptr
            )

            # ID3D11DeviceContext::Map (vtable 14)
            mapped = D3D11_MAPPED_SUBRESOURCE()
            hr_m = _vtable_fn(
                self.context,
                14,
                ctypes.c_long,
                ctypes.c_void_p,
                wintypes.UINT,
                wintypes.UINT,
                wintypes.UINT,
                ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE),
            )(self.context, self.staging, 0, D3D11_MAP_READ, 0, ctypes.byref(mapped))
            if hr_m != S_OK:
                raise RuntimeError(f"Map staging texture failed: 0x{hr_m & 0xFFFFFFFF:08X}")

            try:
                pitch = int(mapped.RowPitch)
                total_bytes = pitch * self.height
                raw_buf = (ctypes.c_ubyte * total_bytes).from_address(mapped.pData)
                arr = np.frombuffer(raw_buf, dtype=np.uint8).reshape((self.height, pitch))
                bgra = arr[:, : self.width * 4].reshape((self.height, self.width, 4))
                # Zero-disk BGRA -> contiguous RGB
                rgb = np.ascontiguousarray(bgra[:, :, 2::-1])
                self._last_rgb = rgb
            finally:
                # ID3D11DeviceContext::Unmap (vtable 15)
                _vtable_fn(self.context, 15, None, ctypes.c_void_p, wintypes.UINT)(
                    self.context, self.staging, 0
                )

            return self._last_rgb, dirty_rects, True
        finally:
            _com_release(tex_ptr)
            _com_release(desktop_res)
            # IDXGIOutputDuplication::ReleaseFrame (vtable 14)
            _vtable_fn(self.dupl, 14, ctypes.c_long)(self.dupl)

    def close(self) -> None:
        _com_release(self.staging)
        _com_release(self.dupl)
        _com_release(self.context)
        _com_release(self.device)
        self.staging = ctypes.c_void_p()
        self.dupl = ctypes.c_void_p()
        self.context = ctypes.c_void_p()
        self.device = ctypes.c_void_p()


class TurboScreenStream:
    """Zero-disk desktop capture stream: DXGI Desktop Duplication with automatic fast mss+numpy fallback."""

    def __init__(self, monitor_index: int = 1, prefer_dxgi: bool = True) -> None:
        win32_core.enable_dpi_awareness()
        self.monitor_index = monitor_index
        self.prefer_dxgi = prefer_dxgi
        self._dxgi: _DXGIDuplicator | None = None
        self._dxgi_error: str | None = None
        self._sct: Any = None
        self._mss_box: dict[str, int] | None = None
        self._prev_rgb: np.ndarray | None = None
        self._last_packet: FramePacket | None = None
        self._seq = 0
        self.backend = "uninitialized"
        self._setup()

    def _setup(self) -> None:
        if self.prefer_dxgi:
            try:
                self._dxgi = _DXGIDuplicator(output_index=max(0, self.monitor_index - 1))
                self.backend = "dxgi"
                return
            except Exception as exc:
                self._dxgi_error = str(exc)
                self._dxgi = None

        mss_cls = getattr(mss, "MSS", mss.mss)
        self._sct = mss_cls()
        idx = self.monitor_index if self.monitor_index < len(self._sct.monitors) else 0
        m = self._sct.monitors[idx]
        self._mss_box = {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
        self.backend = "mss_diff"

    @property
    def dxgi_fallback_reason(self) -> str | None:
        return self._dxgi_error

    def grab(self, timeout_ms: int = 16) -> FramePacket:
        """Capture latest screen frame purely in RAM, returning dirty rects and timing."""
        desktop = win32_core.check_input_desktop()
        if not desktop["accessible"]:
            if desktop.get("isolated_desktop"):
                raise PermissionError(
                    f"Isolated desktop '{desktop.get('thread_desktop')}' instead of '{desktop.get('desktop')}'."
                )
            raise PermissionError("Windows Secure Desktop (UAC or Lock Screen) is active.")

        t0 = time.perf_counter()
        if self._dxgi is not None:
            try:
                rgb, hw_dirty, is_new = self._dxgi.acquire(timeout_ms=timeout_ms)
                if rgb is None:
                    # First frame timed out before desktop presented; retry briefly or fallback once
                    rgb, hw_dirty, is_new = self._dxgi.acquire(timeout_ms=max(50, timeout_ms))
                if rgb is not None:
                    t1 = time.perf_counter()
                    if is_new and not hw_dirty and self._prev_rgb is not None:
                        hw_dirty, changed_px = compute_fast_dirty_rects(self._prev_rgb, rgb)
                    else:
                        changed_px = sum(r.area for r in hw_dirty)
                    if is_new:
                        self._prev_rgb = rgb
                        self._seq += 1
                    pkt = FramePacket(
                        rgb=rgb,
                        origin_x=self._dxgi.origin_x,
                        origin_y=self._dxgi.origin_y,
                        width=self._dxgi.width,
                        height=self._dxgi.height,
                        dirty_rects=hw_dirty,
                        timestamp_ms=t1 * 1000.0,
                        capture_ms=round((t1 - t0) * 1000.0, 3),
                        backend="dxgi",
                        frame_seq=self._seq,
                        changed_pixels=changed_px,
                    )
                    self._last_packet = pkt
                    return pkt
            except Exception as exc:
                self._dxgi_error = str(exc)
                try:
                    self._dxgi.close()
                except Exception:
                    pass
                self._dxgi = None
                self._setup_mss_only()

        return self._grab_mss(t0)

    def _setup_mss_only(self) -> None:
        if self._sct is None:
            mss_cls = getattr(mss, "MSS", mss.mss)
            self._sct = mss_cls()
        idx = self.monitor_index if self.monitor_index < len(self._sct.monitors) else 0
        m = self._sct.monitors[idx]
        self._mss_box = {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
        self.backend = "mss_diff"

    def _grab_mss(self, t0: float) -> FramePacket:
        if self._sct is None or self._mss_box is None:
            self._setup_mss_only()
        raw = self._sct.grab(self._mss_box)
        bgra = np.frombuffer(raw.bgra, dtype=np.uint8).reshape((raw.height, raw.width, 4))
        rgb = np.ascontiguousarray(bgra[:, :, 2::-1])
        dirty, changed_px = compute_fast_dirty_rects(self._prev_rgb, rgb)
        self._prev_rgb = rgb
        self._seq += 1
        t1 = time.perf_counter()
        pkt = FramePacket(
            rgb=rgb,
            origin_x=self._mss_box["left"],
            origin_y=self._mss_box["top"],
            width=raw.width,
            height=raw.height,
            dirty_rects=dirty,
            timestamp_ms=t1 * 1000.0,
            capture_ms=round((t1 - t0) * 1000.0, 3),
            backend="mss_diff",
            frame_seq=self._seq,
            changed_pixels=changed_px,
        )
        self._last_packet = pkt
        return pkt

    def wait_for_dirty(
        self,
        timeout_ms: int = 800,
        min_changed_pixels: int = 64,
        poll_ms: int = 8,
    ) -> dict[str, Any]:
        """Event-driven screen change wait: returns the millisecond the UI reacts (replaces blind sleep)."""
        t0 = time.perf_counter()
        deadline = t0 + max(0.01, timeout_ms / 1000.0)
        # Ensure we have a baseline frame before waiting
        if self._prev_rgb is None:
            self.grab(timeout_ms=16)

        while True:
            if state.is_stopped():
                raise RuntimeError("STOPPED_BY_USER")
            pkt = self.grab(timeout_ms=max(4, poll_ms))
            if pkt.dirty_rects and pkt.changed_pixels >= min_changed_pixels:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                roi = pkt.merged_dirty_roi()
                return {
                    "changed": True,
                    "elapsed_ms": elapsed_ms,
                    "backend": pkt.backend,
                    "changed_pixels": pkt.changed_pixels,
                    "dirty_count": len(pkt.dirty_rects),
                    "roi": roi.as_dict() if roi else None,
                    "frame": pkt,
                }
            if time.perf_counter() >= deadline:
                return {
                    "changed": False,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "backend": pkt.backend,
                    "changed_pixels": 0,
                    "dirty_count": 0,
                    "roi": None,
                    "frame": pkt,
                }
            if self._dxgi is None:
                time.sleep(poll_ms / 1000.0)

    def close(self) -> None:
        if self._dxgi is not None:
            self._dxgi.close()
            self._dxgi = None
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    def __enter__(self) -> "TurboScreenStream":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


def encode_image_b64(
    img: Image.Image,
    target_width: int | None = None,
    target_height: int | None = None,
    jpeg_quality: int = 80,
    fast_resize: bool = True,
) -> tuple[str, dict[str, Any]]:
    """Resize in-memory and JPEG-encode to base64 with zero disk I/O."""
    t0 = time.perf_counter()
    orig_w, orig_h = img.size
    out = img
    if target_width and target_height:
        if (orig_w, orig_h) != (target_width, target_height):
            resample = Image.Resampling.BILINEAR if fast_resize else Image.Resampling.LANCZOS
            out = img.resize((target_width, target_height), resample)
    elif target_width and orig_w > target_width:
        ratio = target_width / float(orig_w)
        new_h = max(1, int(round(orig_h * ratio)))
        resample = Image.Resampling.BILINEAR if fast_resize else Image.Resampling.LANCZOS
        out = img.resize((target_width, new_h), resample)

    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=jpeg_quality, subsampling=0 if jpeg_quality >= 90 else 2)
    raw_bytes = buf.getvalue()
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    enc_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return b64, {
        "orig_size": [orig_w, orig_h],
        "encoded_size": [out.size[0], out.size[1]],
        "bytes": len(raw_bytes),
        "encode_ms": enc_ms,
    }
