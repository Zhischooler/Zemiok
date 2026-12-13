"""MPV-backed Windows desktop video wallpaper with a fade-through-black transition."""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

from .paths import app_dir

log = logging.getLogger("zemiok.video")

TRANSITION_SECONDS = 0.8


def _find_worker_window() -> int:
    if not sys.platform.startswith("win"):
        raise RuntimeError("MP4 视频壁纸仅支持 Windows")

    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.FindWindowExW.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
    ]
    user32.FindWindowExW.restype = ctypes.c_void_p
    user32.SendMessageTimeoutW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
        ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_void_p
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    progman = user32.FindWindowW("Progman", None)
    if progman:
        result = ctypes.c_size_t()
        user32.SendMessageTimeoutW(
            progman, 0x052C, 0, 0, 0x0002, 1000, ctypes.byref(result)
        )

    found = 0
    def find_worker(top, _lparam):
        nonlocal found
        view = user32.FindWindowExW(top, None, "SHELLDLL_DefView", None)
        if view:
            found = int(user32.FindWindowExW(None, top, "WorkerW", None) or 0)
            return False
        return True

    callback = callback_type(find_worker)
    user32.EnumWindows(callback, 0)
    if not found:
        raise RuntimeError("无法定位 Windows 桌面壁纸层，MP4 壁纸无法启动")
    return found


class VideoWallpaper:
    """Runs MPV inside the desktop wallpaper layer and transitions through black."""

    def __init__(self, executable: Callable[[], str]) -> None:
        self._get_executable = executable
        self._lock = threading.RLock()
        self._worker = 0
        self._overlay = 0
        self._process: Optional[subprocess.Popen] = None
        self._active_path: Optional[str] = None

    @property
    def active_path(self) -> Optional[str]:
        with self._lock:
            if self._process is not None and self._process.poll() is not None:
                self._process = None
                self._active_path = None
            return self._active_path

    def _ensure_overlay(self) -> None:
        if self._overlay:
            return
        self._worker = _find_worker_window()
        user32 = ctypes.windll.user32
        user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.GetClientRect.restype = ctypes.c_bool
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_bool
        rect = wintypes.RECT()
        if not user32.GetClientRect(self._worker, ctypes.byref(rect)):
            raise RuntimeError("无法读取桌面壁纸层尺寸")
        hwnd = user32.CreateWindowExW(
            0x00080000 | 0x00000020 | 0x08000000,  # layered, transparent, no-activate
            "STATIC", "", 0x50000000, 0, 0, rect.right, rect.bottom,
            self._worker, None, None, None,
        )
        if not hwnd:
            raise OSError("无法创建视频切换过渡层")
        user32.SetLayeredWindowAttributes.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_ubyte, ctypes.c_uint,
        ]
        user32.SetLayeredWindowAttributes.restype = ctypes.c_bool
        if not user32.SetLayeredWindowAttributes(hwnd, 0, 0, 0x00000002):
            user32.DestroyWindow(hwnd)
            raise OSError("无法初始化视频切换过渡层")
        self._overlay = int(hwnd)

    def _place_overlay_on_top(self) -> None:
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool
        rect = wintypes.RECT()
        if not user32.GetClientRect(self._worker, ctypes.byref(rect)):
            raise RuntimeError("无法读取桌面壁纸层尺寸")
        if not user32.SetWindowPos(
            self._overlay, 0, 0, 0, rect.right, rect.bottom, 0x0010 | 0x0040
        ):
            raise OSError("无法显示视频切换过渡层")

    def _set_alpha(self, alpha: int) -> None:
        if not ctypes.windll.user32.SetLayeredWindowAttributes(
            self._overlay, 0, max(0, min(255, alpha)), 0x00000002
        ):
            raise OSError("无法更新视频切换过渡层")

    def _fade(self, start: int, end: int) -> None:
        self._place_overlay_on_top()
        duration = TRANSITION_SECONDS
        began = time.monotonic()
        while True:
            ratio = min(1.0, (time.monotonic() - began) / duration)
            self._set_alpha(round(start + (end - start) * ratio))
            if ratio >= 1.0:
                return
            time.sleep(1.0 / 60.0)

    def _start_player(self, path: str) -> subprocess.Popen:
        executable = self._get_executable()
        command = [
            executable,
            "--no-border",
            "--no-osc",
            "--no-input-default-bindings",
            "--no-audio",
            "--force-window=yes",
            "--loop-file=inf",
            "--really-quiet",
            "--wid=%d" % self._worker,
            "--",
            path,
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=flags,
        )

    @staticmethod
    def _stop_process(process: Optional[subprocess.Popen]) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)

    def show_video(self, path: str) -> str:
        if not sys.platform.startswith("win"):
            raise RuntimeError("MP4 视频壁纸仅支持 Windows")
        if not os.path.isfile(path):
            raise FileNotFoundError("视频文件不存在：%s" % path)

        with self._lock:
            if self._active_path == path and self._process and self._process.poll() is None:
                return path
            self._ensure_overlay()
            old_process, old_path = self._process, self._active_path
            self._fade(0, 255)
            candidate = None
            try:
                candidate = self._start_player(path)
                time.sleep(0.25)
                if candidate.poll() is not None:
                    raise RuntimeError("MPV 启动失败，请检查 MPV 安装和视频编码格式")
                self._place_overlay_on_top()
                self._stop_process(old_process)
                self._process = candidate
                self._active_path = path
                self._fade(255, 0)
                log.info("已启动视频壁纸：%s", path)
                return path
            except Exception:
                self._stop_process(candidate)
                self._process, self._active_path = old_process, old_path
                self._fade(255, 0)
                raise

    def show_image(self, apply_image: Callable[[], str]) -> str:
        with self._lock:
            if not self._active_path:
                return apply_image()
            self._ensure_overlay()
            old_process, old_path = self._process, self._active_path
            self._fade(0, 255)
            self._stop_process(old_process)
            self._process = None
            self._active_path = None
            try:
                used = apply_image()
            except Exception:
                try:
                    if old_path and os.path.isfile(old_path):
                        self._process = self._start_player(old_path)
                        self._active_path = old_path
                        time.sleep(0.25)
                        if self._process.poll() is not None:
                            self._process = None
                            self._active_path = None
                            raise RuntimeError("无法恢复切换前的视频壁纸")
                except Exception:
                    log.exception("恢复切换前的视频壁纸失败")
                self._fade(255, 0)
                raise
            self._fade(255, 0)
            return used

    def shutdown(self) -> None:
        with self._lock:
            self._stop_process(self._process)
            self._process = None
            self._active_path = None
            if self._overlay:
                ctypes.windll.user32.DestroyWindow(self._overlay)
                self._overlay = 0


def find_mpv(configured_path: str = "") -> str:
    """Resolve the configured MPV executable, or search the system PATH."""
    configured_path = configured_path.strip()
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if candidate.is_file():
            return str(candidate)
        raise FileNotFoundError("指定的 MPV 程序不存在：%s" % configured_path)

    bundled = app_dir() / "mpv.exe"
    if bundled.is_file():
        return str(bundled)
    executable = shutil.which("mpv.exe") or shutil.which("mpv")
    if executable:
        return executable
    raise FileNotFoundError("未找到 MPV，请安装 MPV 或在“关于”页指定 mpv.exe")


__all__ = ["VideoWallpaper", "find_mpv"]
