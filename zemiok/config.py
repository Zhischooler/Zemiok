"""配置、历史记录、收藏夹的读写。

所有数据都是 UTF-8 JSON 文件，方便用户手工修改与备份。
写盘采用“先写临时文件再替换”的方式，避免程序中途退出导致文件损坏。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import APP_ID, APP_TITLE
from .paths import default_pictures_dir, ensure_layout

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "folders": [],                 # 壁纸来源文件夹列表
    "recursive": False,            # 是否包含子文件夹
    "interval_minutes": 30,        # 轮换间隔（分钟）
    "mode": "random",              # random=随机 / sequential=按顺序
    "style": "fill",               # 填充方式，见 winapi.STYLE_PRESETS
    "mpv_path": "",                # MPV 可执行文件路径；留空时从 PATH 自动查找
    "autostart": False,            # 开机自动启动
    "start_minimized": False,      # 启动后最小化到托盘
    "auto_start_rotation": True,   # 启动后自动开始轮换
    "avoid_repeat": True,          # 尽量避免短时间内重复同一张
    "shuffle_round": True,         # 顺序模式下，一轮播完后重新打乱顺序
    "history_limit": 500,          # 历史记录条数上限
    "notify": False,               # 每次切换后弹出通知
    "window_geometry": "",         # 上次窗口位置
    "last_folder": "",             # 上次浏览的文件夹
}

LOCK = threading.RLock()


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fallback


class Store:
    """统一的数据仓库：配置 + 历史 + 收藏。"""

    def __init__(self) -> None:
        self.paths = ensure_layout()
        self.config: dict[str, Any] = dict(DEFAULT_CONFIG)
        self.history: list[dict[str, Any]] = []
        self.favorites: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {}
        self.first_run = not self.paths["config"].exists()
        self.load()
        if not self.config.get("folders"):
            # 首次运行或用户清空了全部来源：默认使用系统“图片”文件夹
            self._seed_defaults()
            if self.config.get("folders"):
                self.save_config()

    # ------------------------------------------------------------------ 载入
    def load(self) -> None:
        cfg = _read_json(self.paths["config"], {})
        if isinstance(cfg, dict):
            for k, v in cfg.items():
                self.config[k] = v
        else:
            self._seed_defaults()

        hist = _read_json(self.paths["history"], [])
        self.history = [h for h in hist if isinstance(h, dict)] if isinstance(hist, list) else []

        favs = _read_json(self.paths["favorites"], [])
        self.favorites = [f for f in favs if isinstance(f, dict)] if isinstance(favs, list) else []

        state = _read_json(self.paths["state"], {})
        self.state = state if isinstance(state, dict) else {}

    def _seed_defaults(self) -> None:
        """首次运行：把“图片”文件夹作为默认来源。"""
        pics = default_pictures_dir()
        if pics.is_dir():
            self.config["folders"] = [str(pics)]

    # ------------------------------------------------------------------ 保存
    def save_config(self) -> None:
        with LOCK:
            self.config["version"] = 1
            _atomic_write(self.paths["config"], self.config)

    def save_history(self) -> None:
        with LOCK:
            limit = int(self.config.get("history_limit") or 500)
            if len(self.history) > limit:
                del self.history[limit:]
            _atomic_write(self.paths["history"], self.history)

    def save_favorites(self) -> None:
        with LOCK:
            _atomic_write(self.paths["favorites"], self.favorites)

    def save_state(self) -> None:
        with LOCK:
            _atomic_write(self.paths["state"], self.state)

    def save_all(self) -> None:
        self.save_config()
        self.save_history()
        self.save_favorites()
        self.save_state()

    # ------------------------------------------------------------------ 配置
    def get(self, key: str, default: Any = None) -> Any:
        return self.config.get(key, DEFAULT_CONFIG.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self.config[key] = value
        if save:
            self.save_config()

    def update(self, **kw: Any) -> None:
        self.config.update(kw)
        self.save_config()

    # ------------------------------------------------------------ 来源文件夹
    def add_folder(self, folder: str) -> bool:
        folder = str(Path(folder))
        if not os.path.isdir(folder):
            return False
        folders = list(self.config.get("folders") or [])
        if folder in folders:
            return False
        folders.append(folder)
        self.config["folders"] = folders
        self.save_config()
        return True

    def remove_folder(self, folder: str) -> bool:
        folders = [f for f in (self.config.get("folders") or []) if f != folder]
        changed = len(folders) != len(self.config.get("folders") or [])
        self.config["folders"] = folders
        if changed:
            self.save_config()
        return changed

    # ---------------------------------------------------------------- 历史
    def push_history(self, path: str, mode: str = "", style: str = "") -> dict[str, Any]:
        entry = {
            "path": str(path),
            "time": time.time(),
            "mode": mode,
            "style": style,
        }
        with LOCK:
            self.history.insert(0, entry)
            limit = int(self.config.get("history_limit") or 500)
            del self.history[limit:]
        self.save_history()
        return entry

    def clear_history(self) -> None:
        with LOCK:
            self.history = []
        self.save_history()

    # ---------------------------------------------------------------- 收藏
    def is_favorite(self, path: str) -> bool:
        key = _norm(path)
        return any(_norm(f.get("path", "")) == key for f in self.favorites)

    def add_favorite(self, path: str) -> bool:
        key = _norm(path)
        if self.is_favorite(path):
            return False
        try:
            st = os.stat(path)
            size, mtime = st.st_size, st.st_mtime
        except OSError:
            size, mtime = 0, 0
        self.favorites.insert(0, {
            "path": str(path),
            "added": time.time(),
            "size": size,
            "mtime": mtime,
        })
        self.save_favorites()
        return True

    def remove_favorite(self, path: str) -> bool:
        key = _norm(path)
        before = len(self.favorites)
        self.favorites = [f for f in self.favorites if _norm(f.get("path", "")) != key]
        changed = len(self.favorites) != before
        if changed:
            self.save_favorites()
        return changed

    def toggle_favorite(self, path: str) -> bool:
        """返回切换后的状态：True 表示已在收藏中。"""
        if self.is_favorite(path):
            self.remove_favorite(path)
            return False
        self.add_favorite(path)
        return True

    def favorite_paths(self) -> list[str]:
        return [str(f.get("path", "")) for f in self.favorites if f.get("path")]

    # ---------------------------------------------------------------- 路径集合
    def all_sources(self) -> list[str]:
        """收藏夹中的图片 + 来源文件夹中的图片（已排序、去重）。"""
        seen: dict[str, None] = {}
        for p in self.favorite_paths():
            if os.path.isfile(p):
                seen.setdefault(_norm(p), None)
        for p in scan_folders(self.config.get("folders") or [],
                            bool(self.config.get("recursive"))):
            seen.setdefault(_norm(p), None)
        return list(seen.keys())

    # ---------------------------------------------------------------- 起始状态
    def autostart_command(self) -> str:
        """开机自启需要执行的完整命令行（带引号，可直接写进注册表）。"""
        return build_launch_command(minimized=True)


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def sys_executable_windowless() -> str:
    """优先返回 pythonw.exe，避免出现黑色控制台窗口。"""
    import sys

    exe = sys.executable or "python.exe"
    if exe.lower().endswith("python.exe"):
        cand = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            return cand
    return exe


def main_script_path() -> str:
    from .paths import app_dir
    return str(app_dir() / "main.pyw")


def build_launch_command(minimized: bool = False) -> str:
    """构造启动命令行。

    * 打包成 exe：``"Zemiok.exe" --minimized``
    * 源码运行：优先用 pythonw.exe（不弹控制台），再指向 main.pyw
    """
    import sys

    tail = " --minimized" if minimized else ""
    if getattr(sys, "frozen", False):
        return '"%s"%s' % (sys.executable, tail)
    exe = sys_executable_windowless()
    script = main_script_path()
    return '"%s" "%s"%s' % (exe, script, tail)


def scan_folders(folders: list[str], recursive: bool = False) -> list[str]:
    """扫描文件夹中的图片，返回排序后的路径列表。"""
    from .imageutil import scanner_exts

    exts = scanner_exts()
    found: list[str] = []
    for folder in folders:
        try:
            root = Path(folder)
            if not root.is_dir():
                continue
            it = root.rglob("*") if recursive else root.glob("*")
            for entry in it:
                try:
                    if entry.is_file() and entry.suffix.lower() in exts:
                        found.append(str(entry))
                except OSError:
                    continue
        except OSError:
            continue
    return sorted(found, key=lambda s: s.lower())


def scan_folder(folder: str, recursive: bool = False) -> list[str]:
    return scan_folders([folder], recursive)


# 便于在别处引用
__all__ = [
    "Store", "DEFAULT_CONFIG", "scan_folders", "scan_folder",
    "sys_executable_windowless", "main_script_path", "build_launch_command",
    "APP_ID", "APP_TITLE",
]
