"""Zemiok 入口脚本。

用法（在项目目录下）：

    python main.pyw                # 启动图形界面
    python main.pyw --minimized    # 直接最小化到系统托盘
    python main.pyw --next         # 只切换一张壁纸，不打开界面（可做计划任务）
    python main.pyw --install-startup   # 安装开机自启
    python main.pyw --remove-startup    # 取消开机自启

用 ``pythonw.exe`` 运行（或者双击 ``启动壁纸工具.vbs`` / ``启动.bat``）不会出现黑色控制台窗口。
"""

from __future__ import annotations

import io
import logging
import os
import sys
from pathlib import Path

# 保证无论从哪个目录启动都能导入包
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


class _NullWriter(io.TextIOBase):
    """pythonw.exe 下 stdout/stderr 为 None，用空写入器兜底。"""

    def write(self, s):  # type: ignore[override]
        return len(s)

    def flush(self):  # type: ignore[override]
        return None


def _fix_std_streams() -> None:
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, _NullWriter())
    if getattr(sys, "stdin", None) is None:
        sys.stdin = io.StringIO("")


def setup_logging() -> None:
    from zemiok.paths import ensure_layout

    paths = ensure_layout()
    handlers: list[logging.Handler] = []
    try:
        handlers.append(logging.FileHandler(paths["logfile"], encoding="utf-8"))
    except OSError:
        pass
    if sys.stderr is not None and not isinstance(sys.stderr, _NullWriter):
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )
    logging.getLogger("zemiok").info("=== Zemiok 启动 pid=%s ===", os.getpid())


def main(argv: list[str] | None = None) -> int:
    _fix_std_streams()
    argv = list(sys.argv[1:] if argv is None else argv)

    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0

    setup_logging()
    log = logging.getLogger("zemiok.main")

    from zemiok import __version__
    log.info("版本 %s，参数：%s", __version__, argv)

    if "--next" in argv or "--once" in argv:
        # 无界面：只切换一张，适合放进 Windows 计划任务
        from zemiok.config import Store
        from zemiok.engine import WallpaperEngine

        store = Store()
        engine = WallpaperEngine(store)
        try:
            ok = engine.next_wallpaper(reason="auto")
        finally:
            engine.shutdown()
        return 0 if ok else 2

    if "--install-startup" in argv or "--remove-startup" in argv:
        from zemiok.config import Store
        from zemiok.winapi import set_autostart

        store = Store()
        enable = "--install-startup" in argv
        ok = set_autostart(enable, store.autostart_command())
        if ok:
            store.set("autostart", enable)
        print(("已%s开机自启" % ("安装" if enable else "移除")) if ok else "操作失败")
        return 0 if ok else 1

    if "--version" in argv:
        print(__version__)
        return 0

    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("未找到 tkinter，无法启动图形界面。请安装完整版 Python（勾选 tcl/tk）。",
              file=sys.stderr)
        return 3

    from zemiok.gui import run_gui

    return run_gui(minimized="--minimized" in argv or "--tray" in argv)


if __name__ == "__main__":
    sys.exit(main())
