"""路径与目录管理。

所有可变数据（配置、历史、收藏缩略图缓存）默认放在
``%APPDATA%\\Zemiok`` 下；如果程序目录旁边存在 ``portable`` 文件或
``data`` 目录，则切换为绿色便携模式，数据写在程序目录内。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME

_IS_WINDOWS = os.name == "nt"


def app_dir() -> Path:
    """程序所在目录（打包成 exe 后是 exe 所在目录）。"""
    if getattr(sys, "frozen", False):  # PyInstaller 等打包环境
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _portable() -> bool:
    base = app_dir()
    return (base / "portable").exists() or (base / "data").is_dir()


def data_dir() -> Path:
    """可写数据目录。"""
    if _portable():
        return app_dir() / "data"
    if _IS_WINDOWS:
        root = os.environ.get("APPDATA") or os.path.expanduser("~")
        return Path(root) / APP_NAME
    return Path(os.path.expanduser("~")) / (".%s" % APP_NAME.lower())


def ensure_layout() -> dict:
    """创建所有需要的目录，返回路径字典。"""
    base = data_dir()
    thumbs = base / "thumbs"
    logs = base / "logs"
    for d in (base, thumbs, logs):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return {
        "base": base,
        "thumbs": thumbs,
        "logs": logs,
        "config": base / "config.json",
        "history": base / "history.json",
        "favorites": base / "favorites.json",
        "state": base / "state.json",
        "logfile": logs / "zemiok.log",
    }


def default_pictures_dir() -> Path:
    """系统“图片”文件夹，找不到时退回用户主目录。"""
    home = Path(os.path.expanduser("~"))
    if _IS_WINDOWS:
        candidate = home / "Pictures"
        if candidate.is_dir():
            return candidate
        # 极少数情况下“图片”文件夹被移动过：尝试从注册表读取实际位置
        try:
            import winreg

            key_path = (r"Software\Microsoft\Windows\CurrentVersion"
                        r"\Explorer\User Shell Folders")
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, "My Pictures")
            resolved = Path(os.path.expandvars(value))
            if resolved.is_dir():
                return resolved
        except Exception:
            pass
    return home


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024.0 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (num, unit)
        num /= 1024.0
    return "%.1f GB" % num
