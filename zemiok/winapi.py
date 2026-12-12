"""Windows 平台 API 封装：桌面壁纸、开机自启、通知、系统托盘图标。

全部使用 ctypes / winreg 直接调用系统接口，**不需要 pywin32**。
非 Windows 平台上导入本模块不会报错，但相关功能不可用（便于静态检查）。
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable, Optional

from . import APP_ID, APP_TITLE

log = logging.getLogger("zemiok.winapi")

IS_WINDOWS = sys.platform.startswith("win")

# --------------------------------------------------------------------------
# 壁纸填充方式
# --------------------------------------------------------------------------
# 注册表 HKCU\Control Panel\Desktop 的 WallpaperStyle / TileWallpaper 组合
STYLE_PRESETS: dict[str, tuple[str, str, str]] = {
    # key: (中文名, WallpaperStyle, TileWallpaper)
    "fill":    ("填充", "10", "0"),
    "fit":     ("适应", "6", "0"),
    "stretch": ("拉伸", "2", "0"),
    "tile":    ("平铺", "0", "1"),
    "center":  ("居中", "0", "0"),
    "span":    ("跨屏", "22", "0"),
}
STYLE_ORDER = ["fill", "fit", "stretch", "span", "center", "tile"]

SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def style_label(key: str) -> str:
    return STYLE_PRESETS.get(key, STYLE_PRESETS["fill"])[0]


# --------------------------------------------------------------------------
# 设置壁纸
# --------------------------------------------------------------------------
def _set_registry_style(style: str) -> None:
    try:
        import winreg
    except ImportError:
        return
    _, wstyle, tile = STYLE_PRESETS.get(style, STYLE_PRESETS["fill"])
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0,
                             winreg.KEY_SET_VALUE)
        try:
            winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, wstyle)
            winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, tile)
        finally:
            winreg.CloseKey(key)
    except OSError as exc:  # pragma: no cover
        log.debug("写入壁纸样式注册表失败: %s", exc)


def _spi_set_wallpaper(path: str) -> bool:
    try:
        spi = ctypes.windll.user32.SystemParametersInfoW
    except Exception as exc:  # pragma: no cover
        log.warning("SystemParametersInfoW 不可用: %s", exc)
        return False
    spi.restype = wintypes.BOOL
    spi.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
    ok = bool(spi(SPI_SETDESKWALLPAPER, 0, ctypes.c_wchar_p(path),
                  SPIF_UPDATEINIFILE | SPIF_SENDCHANGE))
    if not ok:
        log.debug("SystemParametersInfoW 返回 0，GetLastError=%s",
                  ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else "?")
    return ok


def set_wallpaper(path: str, style: str = "fill") -> str:
    """把图片设为桌面壁纸，返回实际使用的文件路径。

    原生格式（jpg/bmp/png/gif/tif）直接使用；其他格式经 Pillow 转成 BMP 缓存副本。
    若系统拒绝了非 BMP 文件，会自动转换后重试一次。
    """
    from .imageutil import NATIVE_EXTS, prepare_for_wallpaper

    src = Path(path)
    if not src.is_file():
        raise FileNotFoundError("壁纸文件不存在：%s" % path)

    _set_registry_style(style)

    target = str(src)
    if src.suffix.lower() not in NATIVE_EXTS:
        from .paths import ensure_layout

        target = prepare_for_wallpaper(str(src), ensure_layout()["thumbs"] / "bmp")

    if _spi_set_wallpaper(target):
        return target

    # 兜底：无论什么格式都转成 BMP 再试一次（SystemParametersInfo 只保证支持 BMP）
    from .paths import ensure_layout

    try:
        bmp = _force_bmp(str(src), ensure_layout()["thumbs"] / "bmp")
    except Exception as exc:
        raise RuntimeError("设置壁纸失败：%s" % exc) from exc
    if _spi_set_wallpaper(bmp):
        return bmp
    raise RuntimeError("Windows 拒绝设置壁纸（SystemParametersInfo 返回 0）")


def _force_bmp(src: str, cache_dir: Path) -> str:
    from PIL import Image  # type: ignore

    import hashlib

    p = Path(src)
    key = "%s|%s|%s" % (str(p).lower(), p.stat().st_size, int(p.stat().st_mtime))
    name = "f" + hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()[:19] + ".bmp"
    target = cache_dir / name
    cache_dir.mkdir(parents=True, exist_ok=True)
    if not (target.exists() and target.stat().st_size > 0):
        with Image.open(p) as im:
            im.convert("RGB").save(str(target), format="BMP")
    return str(target)


def refresh_desktop() -> None:
    """通知资源管理器重画桌面。"""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x0014, 0, None, 0)
    except Exception:
        pass


# --------------------------------------------------------------------------
# 开机自启
# --------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled(name: str = APP_ID) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, name)
            return True
    except OSError:
        return False


def set_autostart(enable: bool, command: str, name: str = APP_ID) -> bool:
    """写入/删除 HKCU Run 项，成功返回 True。"""
    if not IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        log.warning("设置开机自启失败: %s", exc)
        return False


# --------------------------------------------------------------------------
# 气泡通知
# --------------------------------------------------------------------------
def notify(title: str, message: str) -> bool:
    """通过托盘图标弹出气泡提示；没有托盘时返回 False。"""
    tray = _active_tray
    if tray is not None:
        return tray.balloon(title, message)
    return False


# --------------------------------------------------------------------------
# 系统托盘（纯 ctypes 实现，独立线程跑消息循环，不依赖 tkinter/pystray）
# --------------------------------------------------------------------------
if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint,
                                 wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_byte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
    NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x01, 0x02, 0x04, 0x10
    NIIF_NONE, NIIF_INFO, NIIF_WARNING, NIIF_ERROR = 0x00, 0x01, 0x02, 0x03
    NOTIFYICON_VERSION_4 = 4

    WM_APP = 0x8000
    WM_TRAYICON = WM_APP + 1
    WM_TRAY_UPDATE = WM_APP + 2
    WM_TRAY_BALLOON = WM_APP + 3
    WM_DESTROY, WM_CLOSE = 0x0002, 0x0010
    WM_COMMAND, WM_RBUTTONUP, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0111, 0x0205, 0x0202, 0x0203
    WM_CONTEXTMENU = 0x007B
    TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
    MF_STRING, MF_SEPARATOR, MF_CHECKED, MF_UNCHECKED, MF_GRAYED = 0x0, 0x800, 0x8, 0x0, 0x1
    IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x0010, 0x0040

    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.DefWindowProcW.restype = LRESULT
    user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                      wintypes.WPARAM, wintypes.LPARAM]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPCWSTR]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                      wintypes.LPVOID]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]


class TrayIcon:
    """系统托盘图标。

    在后台线程创建隐藏窗口并运行消息循环；菜单/双击等事件通过 ``on_command``
    回调抛给主线程（tkinter 主线程），回调里只做入队操作即可。
    """

    #: 菜单项 id -> 命令名
    MENU_ITEMS: list[tuple[int, str, str]] = [
        (1, "show", "打开主界面"),
        (2, "next", "立即换一张"),
        (3, "toggle", "暂停/继续轮换"),
        (4, "sep", ""),
        (5, "favorite", "收藏当前壁纸"),
        (6, "open_folder", "打开当前壁纸所在文件夹"),
        (7, "sep", ""),
        (8, "exit", "退出"),
    ]

    def __init__(self, tooltip: str, icon_path: Optional[str],
                 on_command: Callable[[str], None]) -> None:
        self.tooltip = tooltip[:120]
        self.icon_path = icon_path
        self.on_command = on_command
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._wndproc = WNDPROC(self._wnd_proc)  # 必须保留引用，否则会被 GC
        self._ready = threading.Event()
        self._menu_checked = False  # “暂停/继续”是否打勾
        self._alive = False
        self._balloon_queue: list[tuple[str, str]] = []

    # ------------------------------------------------------------- 生命周期
    def start(self) -> bool:
        if not IS_WINDOWS:
            return False
        self._thread = threading.Thread(target=self._run, name="zemiok-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5)
        return self._alive

    def stop(self) -> None:
        if not IS_WINDOWS or not self._hwnd:
            return
        try:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass

    def set_tooltip(self, text: str) -> None:
        self.tooltip = text[:120]
        self._post_update()

    def set_checked(self, checked: bool) -> None:
        self._menu_checked = bool(checked)
        self._post_update()

    def balloon(self, title: str, message: str) -> bool:
        self._balloon_queue.append((title, message))
        return self._post_update()

    def _post_update(self) -> bool:
        if not (IS_WINDOWS and self._hwnd):
            return False
        try:
            return bool(user32.PostMessageW(self._hwnd, WM_TRAY_UPDATE, 0, 0))
        except Exception:
            return False

    # ------------------------------------------------------------- 线程内部
    def _run(self) -> None:
        global _active_tray
        try:
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = "ZemiokTrayWnd"
            wc = WNDCLASSW()
            wc.style = 0
            wc.lpfnWndProc = self._wndproc
            wc.cbClsExtra = 0
            wc.cbWndExtra = 0
            wc.hInstance = hinst
            wc.hIcon = 0
            wc.hCursor = 0
            wc.hbrBackground = 0
            wc.lpszMenuName = None
            wc.lpszClassName = cls_name
            atom = user32.RegisterClassW(ctypes.byref(wc))
            if not atom:
                err = ctypes.get_last_error()
                if err not in (0, 1410):  # 1410 = 类已注册
                    log.warning("RegisterClassW 失败: %s", err)
            # HWND_MESSAGE(-3) 创建一个只收消息的窗口
            hwnd = user32.CreateWindowExW(0, cls_name, APP_TITLE, 0, 0, 0, 0, 0,
                                          wintypes.HWND(-3), None, hinst, None)
            if not hwnd:
                log.warning("CreateWindowExW 失败: %s", ctypes.get_last_error())
                self._ready.set()
                return
            self._hwnd = hwnd
            self._hicon = self._load_icon()
            self._alive = self._add_icon()
            _active_tray = self
            self._ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:  # pragma: no cover
            log.exception("托盘线程异常: %s", exc)
            self._ready.set()
        finally:
            _active_tray = None
            self._alive = False

    def _load_icon(self) -> int:
        if self.icon_path and os.path.exists(self.icon_path):
            handle = user32.LoadImageW(None, str(self.icon_path), IMAGE_ICON, 16, 16,
                                       LR_LOADFROMFILE)
            if not handle:
                handle = user32.LoadImageW(None, str(self.icon_path), IMAGE_ICON, 32, 32,
                                           LR_LOADFROMFILE)
            if handle:
                return handle
        # 退回到系统默认应用程序图标
        try:
            return user32.LoadIconW(None, ctypes.c_wchar_p(32512))  # IDI_APPLICATION
        except Exception:
            return 0

    def _make_nid(self) -> "NOTIFYICONDATAW":
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = self.tooltip
        return nid

    def _add_icon(self) -> bool:
        nid = self._make_nid()
        ok = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        if ok:
            nid.uVersion = NOTIFYICON_VERSION_4
            shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(nid))
        else:
            log.warning("添加托盘图标失败: %s", ctypes.get_last_error())
        return ok

    def _modify(self) -> None:
        if not self._hwnd:
            return
        nid = self._make_nid()
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _remove(self) -> None:
        if not self._hwnd:
            return
        nid = self._make_nid()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_balloon(self, title: str, message: str) -> None:
        if not self._hwnd:
            return
        nid = self._make_nid()
        nid.uFlags = NIF_INFO | NIF_ICON | NIF_TIP | NIF_MESSAGE
        nid.szInfoTitle = title[:60]
        nid.szInfo = message[:250]
        nid.dwInfoFlags = NIIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        # 恢复普通状态，避免之后每次 modify 都弹提示
        self._modify()

    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            for item_id, cmd, label in self.MENU_ITEMS:
                if cmd == "sep":
                    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                    continue
                flags = MF_STRING
                if cmd == "toggle" and self._menu_checked:
                    flags |= MF_CHECKED
                user32.AppendMenuW(menu, flags, item_id, label)
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            # 必须先让窗口进入前台，否则菜单不会自动关闭
            user32.SetForegroundWindow(self._hwnd)
            cmd_id = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                                           pt.x, pt.y, 0, self._hwnd, None)
            user32.PostMessageW(self._hwnd, 0, 0, 0)
            if cmd_id:
                for item_id, cmd, _label in self.MENU_ITEMS:
                    if item_id == cmd_id:
                        self._emit(cmd)
                        break
        finally:
            user32.DestroyMenu(menu)

    def _emit(self, cmd: str) -> None:
        try:
            self.on_command(cmd)
        except Exception:
            log.exception("托盘命令处理失败: %s", cmd)

    def _wnd_proc(self, hwnd, msg, wparam, lparam):  # noqa: C901
        try:
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF if lparam > 0xFFFF else lparam
                if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu()
                elif event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._emit("show")
                return 0
            if msg == WM_TRAY_UPDATE:
                self._modify()
                while self._balloon_queue:
                    title, message = self._balloon_queue.pop(0)
                    self._show_balloon(title, message)
                return 0
            if msg == WM_COMMAND:
                self._emit("command:%s" % (wparam & 0xFFFF))
                return 0
            if msg == WM_CLOSE:
                self._remove()
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("窗口过程异常")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


_active_tray: Optional[TrayIcon] = None


def active_tray() -> Optional[TrayIcon]:
    return _active_tray


# --------------------------------------------------------------------------
# 程序图标（运行时生成，无需附带二进制资源）
# --------------------------------------------------------------------------
def ensure_app_icon(icon_path: Path) -> Optional[str]:
    """确保存在一个 .ico 图标文件，返回路径。

    图标用纯 Python（zlib + struct）生成：蓝色渐变圆角方块 + 白色山峰 + 太阳。
    """
    try:
        if icon_path.exists() and icon_path.stat().st_size > 0:
            return str(icon_path)
        icon_path.parent.mkdir(parents=True, exist_ok=True)
        data = build_ico()
        icon_path.write_bytes(data)
        return str(icon_path)
    except Exception as exc:  # pragma: no cover
        log.debug("生成图标失败: %s", exc)
        return None


def build_ico(size: int = 64) -> bytes:
    """生成一个单尺寸 PNG 压缩的 ICO 文件内容。"""
    import struct
    import zlib

    px = _draw_icon_rgba(size)
    png = _png_encode(px, size, size)
    header = struct.pack("<HHH", 0, 1, 1)
    w = 0 if size >= 256 else size
    entry = struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(png), 6 + 16)
    return header + entry + png


def _draw_icon_rgba(size: int) -> bytes:
    """画一张 RGBA 图：圆角蓝底 + 山峰 + 太阳。"""
    import math

    r_out = size * 0.18  # 圆角半径
    rows = []
    sun_cx, sun_cy, sun_r = size * 0.68, size * 0.30, size * 0.10
    # 山峰：左右两条斜线组成三角
    peak_x, peak_y = size * 0.42, size * 0.34
    base_y = size * 0.78
    left_x, right_x = size * 0.10, size * 0.90

    for y in range(size):
        row = bytearray()
        for x in range(size):
            cx, cy = x + 0.5, y + 0.5
            # 圆角矩形遮罩
            dx = max(abs(cx - size / 2) - (size / 2 - r_out), 0.0)
            dy = max(abs(cy - size / 2) - (size / 2 - r_out), 0.0)
            dist = math.hypot(dx, dy)
            if dist > r_out:
                row += b"\x00\x00\x00\x00"
                continue
            alpha_edge = 255 if dist < r_out - 1.0 else int(255 * (r_out - dist))
            alpha_edge = max(0, min(255, alpha_edge))

            # 背景渐变：上浅蓝 -> 下深蓝
            t = cy / size
            r = int(58 + (20 - 58) * t)
            g = int(126 + (64 - 126) * t)
            b = int(196 + (140 - 196) * t)

            # 太阳
            if math.hypot(cx - sun_cx, cy - sun_cy) <= sun_r:
                r, g, b = 255, 226, 150

            # 山峰（三角形内部填充白色）
            if peak_y <= cy <= base_y:
                span = (cy - peak_y) / max(1e-6, (base_y - peak_y))
                lx = peak_x - span * (peak_x - left_x)
                rx = peak_x + span * (right_x - peak_x)
                if lx <= cx <= rx:
                    r, g, b = 250, 252, 255

            row += bytes((r, g, b, alpha_edge))
        rows.append(bytes(row))
    return b"".join(rows)


def _png_encode(rgba: bytes, width: int, height: int) -> bytes:
    import struct
    import zlib

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))
