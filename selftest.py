"""自检脚本：不打开界面，检查程序各模块是否正常工作。

直接运行：  python selftest.py
它不会修改你的桌面壁纸，只做只读检查。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

OK = "[ OK ]"
WARN = "[WARN]"
FAIL = "[FAIL]"

results: list[tuple[str, str, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn()
        results.append((OK, name, detail or ""))
    except Exception as exc:
        results.append((FAIL, name, "%s: %s" % (type(exc).__name__, exc)))


def main() -> int:
    print("Zemiok 自检  Python", sys.version.split()[0], "on", sys.platform)
    print("-" * 68)

    def _imports():
        import zemiok  # noqa: F401
        from zemiok import config, engine, gui, imageutil, paths, video, winapi  # noqa: F401
        return "全部模块导入成功（版本 %s）" % __import__("zemiok").__version__

    def _paths():
        from zemiok.paths import ensure_layout

        p = ensure_layout()
        return "数据目录 %s" % p["base"]

    def _store():
        from zemiok.config import Store

        s = Store()
        return "来源文件夹 %d 个，历史 %d 条，收藏 %d 张" % (
            len(s.config.get("folders") or []), len(s.history), len(s.favorites))

    def _video_support():
        from zemiok.imageutil import is_video, scanner_exts

        if not is_video("sample.MP4") or ".mp4" not in scanner_exts():
            raise RuntimeError("MP4 未纳入媒体扫描")
        return "MP4 可识别并纳入轮换扫描"

    def _scan():
        from zemiok.config import Store

        s = Store()
        n = len(s.all_sources())
        if n == 0:
            return "当前没有可用图片（请在界面里添加壁纸文件夹）"
        return "扫描到 %d 张图片，例如：%s" % (n, os.path.basename(s.all_sources()[0]))

    def _pillow():
        from zemiok.imageutil import HAS_PIL

        if not HAS_PIL:
            raise RuntimeError("未安装 Pillow —— 预览与 WebP 转换不可用（可选）")
        import PIL

        return "Pillow %s" % getattr(PIL, "__version__", "?")

    def _tk():
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        ver = root.tk.call("info", "patchlevel")
        root.destroy()
        return "tkinter 可用，Tcl/Tk %s" % ver

    def _icon():
        from zemiok.paths import ensure_layout
        from zemiok.winapi import ensure_app_icon

        p = ensure_app_icon(ensure_layout()["base"] / "zemiok.ico")
        if not p:
            raise RuntimeError("图标生成失败")
        return "图标已生成：%s（%d 字节）" % (p, os.path.getsize(p))

    def _winapi():
        from zemiok import winapi

        if not winapi.IS_WINDOWS:
            raise RuntimeError("当前不是 Windows 系统")
        styles = ", ".join(winapi.style_label(k) for k in winapi.STYLE_ORDER)
        return "填充方式：%s" % styles

    def _registry():
        from zemiok.winapi import autostart_enabled

        return "开机自启当前为 %s" % ("开启" if autostart_enabled() else "关闭")

    def _engine():
        from zemiok.config import Store
        from zemiok.engine import WallpaperEngine

        e = WallpaperEngine(Store())
        text = e.status_text()
        n = len(e.sources)
        e.shutdown()
        return "引擎就绪（%d 张图片），状态：%s" % (n, text)

    def _tray():
        from zemiok.paths import ensure_layout
        from zemiok.winapi import TrayIcon, ensure_app_icon

        icon = ensure_app_icon(ensure_layout()["base"] / "zemiok.ico")
        t = TrayIcon("Zemiok 自检", icon, on_command=lambda cmd: None)
        if not t.start():
            raise RuntimeError("托盘图标创建失败")
        t.set_tooltip("Zemiok 自检 · 正常")
        t.stop()
        return "托盘图标可正常创建/更新/销毁"

    import platform  # noqa: F401

    check("模块导入", _imports)
    check("数据目录", _paths)
    check("配置读写", _store)
    check("MP4 媒体识别", _video_support)
    check("图片扫描", _scan)
    check("Pillow（可选）", _pillow)
    check("tkinter 界面", _tk)
    check("程序图标生成", _icon)
    check("Windows 壁纸接口", _winapi)
    check("开机自启状态", _registry)
    check("轮换引擎", _engine)
    check("系统托盘", _tray)

    width = max(len(n) for _s, n, _d in results)
    for status, name, detail in results:
        print("%s  %-*s  %s" % (status, width, name, detail))

    failed = [r for r in results if r[0] == FAIL]
    warned = [r for r in results if r[0] == WARN]
    print("-" * 68)
    print("通过 %d 项，失败 %d 项，提示 %d 项。" % (len(results) - len(failed) - len(warned),
                                                len(failed), len(warned)))
    if failed:
        print("\n注意：有项目未通过。如果只是缺少 Pillow，可执行：pip install Pillow")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
