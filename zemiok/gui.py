"""Zemiok 图形界面（tkinter）。

界面结构：
* 顶部工具栏：立即换一张 / 暂停继续 / 刷新 / 打开来源文件夹
* 中部 Notebook：图库、轮换设置、收藏夹、历史记录、关于
* 底部状态栏：轮换状态、下次切换倒计时、图片总数、当前壁纸

托盘事件在独立线程产生，统一通过 ``queue.Queue`` 交给主线程处理。
"""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Optional

from . import APP_TITLE, __version__
from .config import Store, scan_folder
from .engine import WallpaperEngine, format_time
from .imageutil import HAS_PIL, describe, is_video
from .paths import data_dir, default_pictures_dir, ensure_layout, human_size
from .winapi import (
    STYLE_ORDER,
    TrayIcon,
    autostart_enabled,
    ensure_app_icon,
    set_autostart,
    style_label,
)

log = logging.getLogger("zemiok.gui")

THUMB_W, THUMB_H = 168, 96
TAB_NAMES = ["图库", "轮换设置", "收藏夹", "历史记录", "关于"]


# --------------------------------------------------------------------------
# 缩略图缓存
# --------------------------------------------------------------------------
class ThumbCache:
    """把图片转成 tkinter 可用的 PhotoImage，并按 LRU 限制数量。"""

    def __init__(self, limit: int = 240) -> None:
        self.limit = limit
        self._cache: "dict[tuple[str, int, int], Any]" = {}
        self._order: list[tuple[str, int, int]] = []
        self._available = HAS_PIL
        self._image_tk = None
        if HAS_PIL:
            try:
                from PIL import ImageTk  # noqa: F401

                self._image_tk = ImageTk
            except Exception:
                self._available = False

    @property
    def available(self) -> bool:
        return self._available

    def get(self, path: str, box: tuple[int, int] = (THUMB_W, THUMB_H)):
        if not self._available:
            return None
        key = (path, box[0], box[1])
        if key in self._cache:
            return self._cache[key]
        from .imageutil import thumbnail

        im = thumbnail(path, box)
        if im is None:
            self._cache[key] = None
            return None
        try:
            photo = self._image_tk.PhotoImage(im)
        except Exception:
            return None
        self._cache[key] = photo
        self._order.append(key)
        while len(self._order) > self.limit:
            old = self._order.pop(0)
            self._cache.pop(old, None)
        return photo

    def clear(self) -> None:
        self._cache.clear()
        self._order.clear()


# --------------------------------------------------------------------------
# 主窗口
# --------------------------------------------------------------------------
class ZemiokApp:
    #: 全屏检测线程的运行开关（实例化后会重新赋值，这里给个初值）
    _fs_check_running: bool = True

    def __init__(self) -> None:
        self.store = Store()
        self.engine = WallpaperEngine(self.store)
        self.paths = self.store.paths
        self.thumbs = ThumbCache()
        self.commands: "queue.Queue[str]" = queue.Queue()
        self.tray: Optional[TrayIcon] = None
        self.quitting = False
        self._icon_path = ensure_app_icon(self.paths["base"] / "zemiok.ico")
        self._library_paths: list[str] = []
        self._preview_photo = None
        self._tray_command_map = {
            "show": self.show_window,
            "next": lambda: self.engine.skip_to_next(),
            "toggle": self.toggle_rotation,
            "favorite": self.favorite_current,
            "open_folder": self.open_current_folder,
            "exit": self.quit_app,
        }

        self.root = tk.Tk()
        self.root.title("%s  v%s" % (APP_TITLE, __version__))
        self._setup_root()
        self._build_styles()
        self._build_toolbar()
        self._build_notebook()
        self._build_statusbar()
        self._bind_events()
        self._bind_engine()
        self._start_tray()
        self.refresh_all()
        self.root.after(200, self._pump_commands)
        self.root.after(500, self._tick)

        self._paused_by_fullscreen = False
        threading.Thread(target=self._fullscreen_watch, name="zemiok-fs", daemon=True).start()

        if self.store.get("auto_start_rotation", True):
            self.root.after(400, self.engine.start)

    # ------------------------------------------------------------------ 外观
    def _setup_root(self) -> None:
        self.root.minsize(920, 620)
        geom = self.store.get("window_geometry") or "1040x680"
        try:
            self.root.geometry(geom)
        except tk.TclError:
            self.root.geometry("1040x680")
        if self._icon_path:
            try:
                self.root.iconbitmap(default=self._icon_path)
            except Exception:
                try:
                    self.root.iconbitmap(self._icon_path)
                except Exception:
                    pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

    def _build_styles(self) -> None:
        style = ttk.Style()
        for theme in ("vista", "winnative", "clam"):
            if theme in style.theme_names():
                try:
                    style.theme_use(theme)
                    break
                except tk.TclError:
                    continue
        try:
            style.configure("Treeview", rowheight=24)
            style.configure("TButton", padding=(8, 3))
            style.configure("Accent.TButton", font=("Microsoft YaHei UI", 9, "bold"))
            style.configure("Hint.TLabel", foreground="#666666")
            style.configure("Status.TLabel", padding=(6, 3))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 工具栏
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(8, 6, 8, 4))
        bar.pack(side=tk.TOP, fill=tk.X)

        self.btn_next = ttk.Button(bar, text="立即换一张", style="Accent.TButton",
                                   command=self.on_next)
        self.btn_next.pack(side=tk.LEFT)
        self.btn_pause = ttk.Button(bar, text="暂停轮换", command=self.toggle_rotation)
        self.btn_pause.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_prev = ttk.Button(bar, text="上一张", command=self.on_previous)
        self.btn_prev.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_fav = ttk.Button(bar, text="收藏当前", command=self.favorite_current)
        self.btn_fav.pack(side=tk.LEFT, padx=(6, 0))
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        self.btn_refresh = ttk.Button(bar, text="重新扫描", command=self.refresh_all)
        self.btn_refresh.pack(side=tk.LEFT)
        self.btn_folder = ttk.Button(bar, text="打开壁纸文件夹", command=self.open_current_folder)
        self.btn_folder.pack(side=tk.LEFT, padx=(6, 0))

        self.lbl_countdown = ttk.Label(bar, text="", style="Hint.TLabel")
        self.lbl_countdown.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------ 主体
    def _build_notebook(self) -> None:
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=(0, 4))
        self.tab_library = ttk.Frame(self.nb)
        self.tab_settings = ttk.Frame(self.nb)
        self.tab_fav = ttk.Frame(self.nb)
        self.tab_history = ttk.Frame(self.nb)
        self.tab_about = ttk.Frame(self.nb)
        for tab, name in zip((self.tab_library, self.tab_settings, self.tab_fav,
                              self.tab_history, self.tab_about), TAB_NAMES):
            self.nb.add(tab, text="  %s  " % name)
        self._build_library_tab()
        self._build_settings_tab()
        self._build_favorites_tab()
        self._build_history_tab()
        self._build_about_tab()
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    # ---------------------------------------------------------------- 图库页
    def _build_library_tab(self) -> None:
        tab = self.tab_library
        top = ttk.Frame(tab, padding=(8, 8, 8, 4))
        top.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(top, text="壁纸来源文件夹").pack(side=tk.LEFT)
        ttk.Button(top, text="添加文件夹…", command=self.add_folder).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(top, text="移除选中", command=self.remove_selected_folder).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="使用系统图片文件夹", command=self.add_pictures_folder).pack(side=tk.LEFT, padx=(6, 0))
        self.var_recursive = tk.BooleanVar(value=bool(self.store.get("recursive", False)))
        ttk.Checkbutton(top, text="包含子文件夹", variable=self.var_recursive,
                        command=self.on_recursive_changed).pack(side=tk.LEFT, padx=(12, 0))

        body = ttk.Panedwindow(tab, orient=tk.HORIZONTAL)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=4)

        left = ttk.Frame(body)
        right = ttk.Frame(body)
        body.add(left, weight=3)
        body.add(right, weight=2)

        # 文件夹列表
        self.lst_folders = tk.Listbox(left, height=5, activestyle="none",
                                      selectmode=tk.EXTENDED, exportselection=False)
        self.lst_folders.pack(side=tk.TOP, fill=tk.X)
        self.lst_folders.bind("<Double-Button-1>", lambda e: self.open_selected_folder())
        self.lst_folders.bind("<Delete>", lambda e: self.remove_selected_folder())

        mid = ttk.Frame(left, padding=(0, 6, 0, 4))
        mid.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(mid, text="图片列表").pack(side=tk.LEFT)
        ttk.Label(mid, text="搜索:").pack(side=tk.LEFT, padx=(12, 2))
        self.var_search = tk.StringVar()
        ent = ttk.Entry(mid, textvariable=self.var_search, width=18)
        ent.pack(side=tk.LEFT)
        ent.bind("<KeyRelease>", lambda e: self.root.after(150, self.refresh_library))
        ttk.Button(mid, text="清除", width=5,
                   command=lambda: (self.var_search.set(""), self.refresh_library())).pack(side=tk.LEFT, padx=(4, 0))

        wrap = ttk.Frame(left)
        wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        cols = ("name", "size", "info")
        self.tree_lib = ttk.Treeview(wrap, columns=cols, show="headings",
                                     selectmode="browse")
        self.tree_lib.heading("name", text="文件名")
        self.tree_lib.heading("size", text="大小")
        self.tree_lib.heading("info", text="尺寸")
        self.tree_lib.column("name", width=280, anchor=tk.W)
        self.tree_lib.column("size", width=90, anchor=tk.E, stretch=False)
        self.tree_lib.column("info", width=110, anchor=tk.CENTER, stretch=False)
        vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.tree_lib.yview)
        self.tree_lib.configure(yscrollcommand=vsb.set)
        self.tree_lib.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_lib.bind("<<TreeviewSelect>>", self._on_lib_select)
        self.tree_lib.bind("<Double-Button-1>", lambda e: self.apply_selected())
        self.tree_lib.bind("<Return>", lambda e: self.apply_selected())
        self._lib_menu = tk.Menu(self.root, tearoff=0)
        self._lib_menu.add_command(label="设为桌面壁纸", command=self.apply_selected)
        self._lib_menu.add_command(label="收藏 / 取消收藏", command=self.toggle_selected_favorite)
        self._lib_menu.add_separator()
        self._lib_menu.add_command(label="打开所在文件夹", command=self.open_selected_folder)
        self._lib_menu.add_command(label="复制完整路径",
                                   command=lambda: self.copy_to_clipboard(self._selected_lib()))
        self.tree_lib.bind("<Button-3>", self._popup_lib_menu)

        # 预览
        pv = ttk.LabelFrame(right, text="预览", padding=6)
        pv.pack(side=tk.TOP, fill=tk.X)
        self.canvas_lib = tk.Canvas(pv, width=THUMB_W, height=THUMB_H, bg="#1f2430",
                                    highlightthickness=0)
        self.canvas_lib.pack()
        self.lbl_lib_info = ttk.Label(pv, text="选中一张图片查看预览", style="Hint.TLabel",
                                      wraplength=220, justify=tk.LEFT)
        self.lbl_lib_info.pack(side=tk.TOP, anchor=tk.W, pady=(6, 0))

        stat = ttk.Frame(right, padding=(0, 8, 0, 0))
        stat.pack(side=tk.TOP, fill=tk.X)
        self.lbl_lib_stat = ttk.Label(stat, text="", style="Hint.TLabel")
        self.lbl_lib_stat.pack(side=tk.TOP, anchor=tk.W)
        if not self.thumbs.available:
            ttk.Label(stat, text="提示：未检测到 Pillow，预览不可用。\n"
                                 "安装后可用：pip install Pillow",
                      style="Hint.TLabel", foreground="#b45309").pack(side=tk.TOP, anchor=tk.W, pady=(4, 0))

    # ------------------------------------------------------------ 轮换设置页
    def _build_settings_tab(self) -> None:
        tab = self.tab_settings
        outer = ttk.Frame(tab, padding=12)
        outer.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        box = ttk.LabelFrame(outer, text="切换规则", padding=12)
        box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        box.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(box, text="切换间隔").grid(row=row, column=0, sticky=tk.W, pady=6)
        fr = ttk.Frame(box)
        fr.grid(row=row, column=1, sticky=tk.W, pady=6)
        self.var_interval = tk.StringVar(value=str(self.store.get("interval_minutes", 30)))
        self.spin_interval = ttk.Spinbox(fr, from_=1, to=1440, width=6,
                                         textvariable=self.var_interval,
                                         command=self.on_interval_changed)
        self.spin_interval.pack(side=tk.LEFT)
        self.spin_interval.bind("<FocusOut>", lambda e: self.on_interval_changed())
        self.spin_interval.bind("<Return>", lambda e: self.on_interval_changed())
        ttk.Label(fr, text="分钟").pack(side=tk.LEFT, padx=(4, 10))
        for label, minutes in (("1 分钟", 1), ("5 分钟", 5), ("30 分钟", 30),
                               ("1 小时", 60), ("1 天", 1440)):
            ttk.Button(fr, text=label, width=7,
                       command=lambda m=minutes: self.set_interval(m)).pack(side=tk.LEFT, padx=2)

        row += 1
        ttk.Label(box, text="切换顺序").grid(row=row, column=0, sticky=tk.W, pady=6)
        fr2 = ttk.Frame(box)
        fr2.grid(row=row, column=1, sticky=tk.W, pady=6)
        self.var_mode = tk.StringVar(value=self.store.get("mode", "random"))
        ttk.Radiobutton(fr2, text="随机", value="random", variable=self.var_mode,
                        command=self.on_mode_changed).pack(side=tk.LEFT)
        ttk.Radiobutton(fr2, text="按文件名顺序", value="sequential", variable=self.var_mode,
                        command=self.on_mode_changed).pack(side=tk.LEFT, padx=(12, 0))

        row += 1
        ttk.Label(box, text="填充方式").grid(row=row, column=0, sticky=tk.W, pady=6)
        self.var_style = tk.StringVar(value=style_label(self.store.get("style", "fill")))
        cmb = ttk.Combobox(box, textvariable=self.var_style, state="readonly", width=12,
                           values=[style_label(k) for k in STYLE_ORDER])
        cmb.grid(row=row, column=1, sticky=tk.W, pady=6)
        cmb.bind("<<ComboboxSelected>>", lambda e: self.on_style_changed())

        row += 1
        self.var_avoid = tk.BooleanVar(value=bool(self.store.get("avoid_repeat", True)))
        ttk.Checkbutton(box, text="尽量避免刚换过的图片重复出现",
                        variable=self.var_avoid,
                        command=lambda: self.set_option("avoid_repeat", self.var_avoid.get())
                        ).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=6)

        row += 1
        self.var_shuffle = tk.BooleanVar(value=bool(self.store.get("shuffle_round", True)))
        ttk.Checkbutton(box, text="顺序模式下每轮重新打乱起点",
                        variable=self.var_shuffle,
                        command=lambda: self.set_option("shuffle_round", self.var_shuffle.get())
                        ).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=6)

        row += 1
        self.var_notify = tk.BooleanVar(value=bool(self.store.get("notify", False)))
        ttk.Checkbutton(box, text="每次切换后弹出通知",
                        variable=self.var_notify,
                        command=lambda: self.set_option("notify", self.var_notify.get())
                        ).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=6)

        # 右侧：当前壁纸 + 状态
        side = ttk.LabelFrame(outer, text="当前壁纸", padding=12)
        side.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0))
        self.canvas_cur = tk.Canvas(side, width=THUMB_W * 2, height=THUMB_H * 2,
                                    bg="#1f2430", highlightthickness=0)
        self.canvas_cur.pack()
        self.lbl_cur = ttk.Label(side, text="尚未设置壁纸", style="Hint.TLabel",
                                 wraplength=THUMB_W * 2, justify=tk.LEFT)
        self.lbl_cur.pack(side=tk.TOP, anchor=tk.W, pady=(8, 0))
        btns = ttk.Frame(side, padding=(0, 8, 0, 0))
        btns.pack(side=tk.TOP, anchor=tk.W)
        ttk.Button(btns, text="立即切换", command=self.on_next).pack(side=tk.LEFT)
        ttk.Button(btns, text="收藏", command=self.favorite_current).pack(side=tk.LEFT, padx=(6, 0))
        self.lbl_settings_stat = ttk.Label(side, text="", style="Hint.TLabel")
        self.lbl_settings_stat.pack(side=tk.TOP, anchor=tk.W, pady=(8, 0))

    # ---------------------------------------------------------------- 收藏页
    def _build_favorites_tab(self) -> None:
        tab = self.tab_fav
        top = ttk.Frame(tab, padding=(8, 8, 8, 4))
        top.pack(side=tk.TOP, fill=tk.X)
        self.lbl_fav_count = ttk.Label(top, text="收藏夹：0 张")
        self.lbl_fav_count.pack(side=tk.LEFT)
        ttk.Button(top, text="刷新", command=self.refresh_favorites).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(top, text="打开收藏目录",
                   command=lambda: self.open_in_explorer(self.paths["base"])
                   ).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(top, text="双击图片即可设为壁纸；右键查看更多操作。",
                  style="Hint.TLabel").pack(side=tk.RIGHT)

        wrap = ttk.Frame(tab)
        wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.fav_canvas = tk.Canvas(wrap, bg="#ffffff", highlightthickness=0)
        vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.fav_canvas.yview)
        self.fav_canvas.configure(yscrollcommand=vsb.set)
        self.fav_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.fav_inner = ttk.Frame(self.fav_canvas)
        self._fav_window = self.fav_canvas.create_window((0, 0), window=self.fav_inner,
                                                         anchor=tk.NW)
        self.fav_inner.bind("<Configure>", lambda e: self.fav_canvas.configure(
            scrollregion=self.fav_canvas.bbox("all")))
        self.fav_canvas.bind("<Configure>", lambda e: self.fav_canvas.itemconfigure(
            self._fav_window, width=e.width))
        self.fav_canvas.bind("<MouseWheel>", self._on_fav_wheel)
        self._fav_menu = tk.Menu(self.root, tearoff=0)
        self._fav_menu.add_command(label="设为桌面壁纸", command=lambda: self._fav_action("apply"))
        self._fav_menu.add_command(label="取消收藏", command=lambda: self._fav_action("remove"))
        self._fav_menu.add_separator()
        self._fav_menu.add_command(label="打开所在文件夹", command=lambda: self._fav_action("open"))
        self._fav_menu.add_command(label="复制完整路径", command=lambda: self._fav_action("copy"))
        self._fav_selected: Optional[str] = None
        self._fav_tiles: list[tk.Widget] = []

    def _on_fav_wheel(self, event) -> None:
        self.fav_canvas.yview_scroll(int(-event.delta / 120), "units")

    # ---------------------------------------------------------------- 历史页
    def _build_history_tab(self) -> None:
        tab = self.tab_history
        top = ttk.Frame(tab, padding=(8, 8, 8, 4))
        top.pack(side=tk.TOP, fill=tk.X)
        self.lbl_hist_count = ttk.Label(top, text="历史记录：0 条")
        self.lbl_hist_count.pack(side=tk.LEFT)
        ttk.Button(top, text="刷新", command=self.refresh_history).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(top, text="重新应用选中", command=self.apply_selected_history).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="收藏选中", command=self.favorite_selected_history).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="清空历史", command=self.clear_history).pack(side=tk.LEFT, padx=(6, 0))

        wrap = ttk.Frame(tab)
        wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        cols = ("time", "name", "reason", "style", "path")
        self.tree_hist = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        heads = {"time": ("时间", 150), "name": ("文件", 220), "reason": ("方式", 90),
                 "style": ("填充", 70), "path": ("完整路径", 420)}
        for key, (text, width) in heads.items():
            self.tree_hist.heading(key, text=text)
            self.tree_hist.column(key, width=width, anchor=tk.W,
                                  stretch=(key == "path"))
        vsb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.tree_hist.yview)
        self.tree_hist.configure(yscrollcommand=vsb.set)
        self.tree_hist.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree_hist.bind("<Double-Button-1>", lambda e: self.apply_selected_history())

    # ------------------------------------------------------------------ 关于页
    def _build_about_tab(self) -> None:
        tab = self.tab_about
        fr = ttk.Frame(tab, padding=16)
        fr.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.var_autostart = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(fr, text="开机自动启动（写入当前用户启动项）",
                        variable=self.var_autostart,
                        command=self.on_autostart_changed).pack(side=tk.TOP, anchor=tk.W)

        self.var_start_min = tk.BooleanVar(value=bool(self.store.get("start_minimized", False)))
        ttk.Checkbutton(fr, text="启动后直接最小化到系统托盘",
                        variable=self.var_start_min,
                        command=lambda: self.set_option("start_minimized", self.var_start_min.get())
                        ).pack(side=tk.TOP, anchor=tk.W, pady=(6, 0))

        self.var_auto_rotate = tk.BooleanVar(value=bool(self.store.get("auto_start_rotation", True)))
        ttk.Checkbutton(fr, text="程序启动后自动开始轮换",
                        variable=self.var_auto_rotate,
                        command=lambda: self.set_option("auto_start_rotation", self.var_auto_rotate.get())
                        ).pack(side=tk.TOP, anchor=tk.W, pady=(6, 0))

        mpv_row = ttk.Frame(fr)
        mpv_row.pack(side=tk.TOP, fill=tk.X, pady=(12, 0))
        ttk.Label(mpv_row, text="MPV 程序：").pack(side=tk.LEFT)
        self.var_mpv_path = tk.StringVar(value=self.store.get("mpv_path", ""))
        mpv_entry = ttk.Entry(mpv_row, textvariable=self.var_mpv_path, width=64)
        mpv_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 6))
        mpv_entry.bind("<FocusOut>", lambda _e: self.on_mpv_path_changed())
        mpv_entry.bind("<Return>", lambda _e: self.on_mpv_path_changed())
        ttk.Button(mpv_row, text="浏览…", command=self.choose_mpv).pack(side=tk.LEFT)
        ttk.Label(fr, text="支持 MP4 视频壁纸和淡出/淡入过渡；未指定时会从系统 PATH 查找 MPV。",
                  style="Hint.TLabel").pack(side=tk.TOP, anchor=tk.W, pady=(4, 0))

        info = (
            "%s  v%s\n\n"
            "一个轻量的 Windows 桌面壁纸轮换工具：支持多文件夹、随机/顺序切换、\n"
            "收藏夹与历史记录，关闭窗口后继续在系统托盘里运行。\n\n"
            "数据目录：%s\n"
            "配置文件：%s\n"
            "日志文件：%s\n\n"
            "快捷键：Ctrl+N 下一张 · Ctrl+B 上一张 · 空格 暂停/继续 · F5 重新扫描 · Ctrl+Q 退出"
            % (APP_TITLE, __version__, self.paths["base"], self.paths["config"], self.paths["logfile"])
        )
        ttk.Label(fr, text=info, justify=tk.LEFT, wraplength=760).pack(side=tk.TOP,
                                                                       anchor=tk.W, pady=(16, 0))

        btns = ttk.Frame(fr, padding=(0, 16, 0, 0))
        btns.pack(side=tk.TOP, anchor=tk.W)
        ttk.Button(btns, text="打开数据目录",
                   command=lambda: self.open_in_explorer(self.paths["base"])).pack(side=tk.LEFT)
        ttk.Button(btns, text="打开配置文件",
                   command=lambda: self.open_in_explorer(self.paths["config"])).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(btns, text="查看日志",
                   command=lambda: self.open_in_explorer(self.paths["logfile"])).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(btns, text="打开项目文件夹",
                   command=lambda: self.open_in_explorer(data_dir())).pack(side=tk.LEFT, padx=(6, 0))

        deps = "Pillow：%s" % ("已安装（支持图片预览与 WebP 等格式）" if HAS_PIL
                              else "未安装（图片预览不可用）")
        ttk.Label(fr, text=deps, style="Hint.TLabel").pack(side=tk.TOP, anchor=tk.W, pady=(16, 0))

    # ------------------------------------------------------------------ 状态栏
    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self.root, relief=tk.SUNKEN, borderwidth=1)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.lbl_status = ttk.Label(bar, text="就绪", style="Status.TLabel")
        self.lbl_status.pack(side=tk.LEFT)
        self.lbl_current = ttk.Label(bar, text="", style="Status.TLabel")
        self.lbl_current.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------ 事件
    def _bind_events(self) -> None:
        self.root.bind("<Control-n>", lambda e: self.on_next())
        self.root.bind("<Control-b>", lambda e: self.on_previous())
        self.root.bind("<space>", lambda e: self.toggle_rotation())
        self.root.bind("<F5>", lambda e: self.refresh_all())
        self.root.bind("<Control-q>", lambda e: self.quit_app())

    def _bind_engine(self) -> None:
        self.engine.on_applied = self._engine_applied
        self.engine.on_state = lambda: self.commands.put("__state__")
        self.engine.on_error = lambda msg: self.commands.put("__error__:%s" % msg)
        self.engine.on_sources = lambda n: self.commands.put("__sources__:%d" % n)

    def _start_tray(self) -> None:
        try:
            self.tray = TrayIcon("%s · %s" % (APP_TITLE, self.engine.status_text()),
                                 self._icon_path, on_command=self._on_tray_command)
            if not self.tray.start():
                self.tray = None
                log.warning("系统托盘不可用")
        except Exception:
            log.exception("启动托盘失败")
            self.tray = None

    # ------------------------------------------------------------------ 轮询
    def _pump_commands(self) -> None:
        try:
            while True:
                cmd = self.commands.get_nowait()
                self._handle_command(cmd)
        except queue.Empty:
            pass
        if not self.quitting:
            self.root.after(200, self._pump_commands)

    def _handle_command(self, cmd: str) -> None:
        if cmd == "__state__" or cmd == "__sources__":
            self.update_status()
            self._sync_pause_button()
            if cmd == "__sources__":
                self.refresh_library()
        elif cmd.startswith("__error__:"):
            self.set_status("⚠ " + cmd[len("__error__:"):])
        elif cmd == "__applied__":
            self.update_status()
            self._sync_pause_button()
            self.refresh_library_highlight()
            self.refresh_history()
            self.show_current_preview()
        else:
            handler = self._tray_command_map.get(cmd)
            if handler:
                try:
                    handler()
                except Exception:
                    log.exception("处理托盘命令失败: %s", cmd)

    def _on_tray_command(self, cmd: str) -> None:
        """在托盘线程里被调用，只能入队。"""
        self.commands.put(cmd)

    def _engine_applied(self, path: str, info: dict) -> None:
        self.commands.put("__applied__")

    # ------------------------------------------------------------------ 定时
    def _tick(self) -> None:
        if self.quitting:
            return
        self.update_status()
        self.root.after(1000, self._tick)

    def _fullscreen_watch(self) -> None:
        """检测全屏程序（游戏/视频），自动暂停轮换；退出全屏后恢复。"""
        self._paused_by_fullscreen = False
        while self._fs_check_running and not self.quitting:
            time.sleep(5)
            try:
                fs = self._is_foreground_fullscreen()
            except Exception:
                fs = False
            try:
                if fs and not self._paused_by_fullscreen:
                    self._paused_by_fullscreen = True
                    self.engine.pause("检测到全屏程序")
                elif not fs and self._paused_by_fullscreen:
                    self._paused_by_fullscreen = False
                    self.engine.resume()
            except Exception:
                log.exception("全屏检测处理失败")

    @staticmethod
    def _is_foreground_fullscreen() -> bool:
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if sw <= 0 or sh <= 0:
            return False
        covers = (rect.right - rect.left) >= sw and (rect.bottom - rect.top) >= sh
        if not covers:
            return False
        shell = user32.GetShellWindow()
        desktop = user32.GetDesktopWindow()
        return hwnd not in (shell, desktop)

    # ------------------------------------------------------------------ 操作
    def on_next(self) -> None:
        if not self.engine.next_wallpaper(reason="manual"):
            self.set_status(self.engine.last_error or "切换失败")

    def on_previous(self) -> None:
        if not self.engine.apply_previous():
            self.set_status("没有更早的历史记录")

    def toggle_rotation(self) -> None:
        running = self.engine.toggle()
        self.set_status("已开始轮换" if running else "已暂停轮换")
        self._sync_pause_button()

    def refresh_all(self) -> None:
        self.engine.rescan(force=True)
        self.refresh_folders()
        self.refresh_library()
        self.refresh_favorites()
        self.refresh_history()
        self.show_current_preview()
        self.update_status()
        self.set_status("已重新扫描，共 %d 张图片" % len(self.engine.sources))

    def refresh_folders(self) -> None:
        self.lst_folders.delete(0, tk.END)
        for folder in self.store.config.get("folders") or []:
            n = len(scan_folder(folder, bool(self.store.get("recursive"))))
            self.lst_folders.insert(tk.END, "%s   （%d 张）" % (folder, n))

    def refresh_library(self) -> None:
        keyword = (self.var_search.get() or "").strip().lower()
        paths = self.store.all_sources()
        if keyword:
            paths = [p for p in paths if keyword in os.path.basename(p).lower()
                     or keyword in p.lower()]
        self._library_paths = paths
        self.tree_lib.delete(*self.tree_lib.get_children())
        for p in paths[:4000]:
            try:
                size = human_size(os.path.getsize(p))
            except OSError:
                size = "-"
            star = "★ " if self.store.is_favorite(p) else ""
            # 尺寸信息在选中预览时才计算，避免刷新列表时打开上千个文件
            self.tree_lib.insert("", tk.END, iid=p,
                                 values=("%s%s" % (star, os.path.basename(p)), size, ""))
        total = len(paths)
        folders = len(self.store.config.get("folders") or [])
        extra = "（列表仅显示前 4000 张）" if total > 4000 else ""
        self.lbl_lib_stat.configure(
            text="来源文件夹 %d 个 · 共 %d 张图片%s" % (folders, total, extra))

    def refresh_library_highlight(self) -> None:
        current = self.engine.last_applied
        if not current:
            return
        try:
            if self.tree_lib.exists(current):
                self.tree_lib.see(current)
        except tk.TclError:
            pass

    def refresh_favorites(self) -> None:
        for w in self._fav_tiles:
            w.destroy()
        self._fav_tiles = []
        favs = self.store.favorite_paths()
        self.lbl_fav_count.configure(text="收藏夹：%d 张" % len(favs))
        if not favs:
            lbl = ttk.Label(self.fav_inner, text="还没有收藏。在图库里右键图片即可加入收藏。",
                            style="Hint.TLabel")
            lbl.grid(row=0, column=0, sticky=tk.W, padx=12, pady=12)
            self._fav_tiles.append(lbl)
            return

        per_row = 5
        for idx, path in enumerate(favs):
            r, c = divmod(idx, per_row)
            card = ttk.Frame(self.fav_inner, relief=tk.GROOVE, borderwidth=1, padding=4)
            card.grid(row=r, column=c, padx=6, pady=6, sticky=tk.NW)
            canvas = tk.Canvas(card, width=THUMB_W, height=THUMB_H, bg="#20242e",
                               highlightthickness=0)
            canvas.pack()
            photo = self.thumbs.get(path)
            if photo is not None:
                canvas.create_image(THUMB_W // 2, THUMB_H // 2, image=photo)
                canvas.image = photo  # 防止被回收
            else:
                canvas.create_text(THUMB_W // 2, THUMB_H // 2, text="无预览",
                                   fill="#9aa4b2")
            name = os.path.basename(path)
            if not os.path.isfile(path):
                name = "⚠ " + name
            label = ttk.Label(card, text=name if len(name) <= 24 else name[:21] + "…",
                              wraplength=THUMB_W, justify=tk.CENTER)
            label.pack(pady=(4, 0))
            tip = ttk.Label(card, text=describe(path) if os.path.isfile(path) else "文件已丢失",
                            style="Hint.TLabel")
            tip.pack()

            for widget in (card, canvas, label, tip):
                widget.bind("<Double-Button-1>", lambda e, p=path: self.engine.apply(p, "favorite"))
                widget.bind("<Button-3>", lambda e, p=path: self._show_fav_menu(e, p))
            self._fav_tiles.append(card)

    def _show_fav_menu(self, event, path: str) -> None:
        self._fav_selected = path
        try:
            self._fav_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._fav_menu.grab_release()

    def _fav_action(self, action: str) -> None:
        path = self._fav_selected
        if not path:
            return
        if action == "apply":
            self.engine.apply(path, "favorite")
        elif action == "remove":
            self.store.remove_favorite(path)
            self.refresh_favorites()
            self.refresh_library()
        elif action == "open":
            self.open_in_explorer(path)
        elif action == "copy":
            self.copy_to_clipboard(path)

    def refresh_history(self) -> None:
        self.tree_hist.delete(*self.tree_hist.get_children())
        for idx, entry in enumerate(self.store.history[:2000]):
            path = entry.get("path", "")
            self.tree_hist.insert(
                "", tk.END, iid="h%d" % idx,
                values=(format_time(entry.get("time", 0)),
                        os.path.basename(path) or path,
                        self._reason_label(entry.get("mode", "")),
                        style_label(entry.get("style", "fill")),
                        path))
        self.lbl_hist_count.configure(text="历史记录：%d 条" % len(self.store.history))

    @staticmethod
    def _reason_label(mode: str) -> str:
        return {"auto": "自动", "manual": "手动", "start": "启动",
                "favorite": "收藏", "history": "历史回放"}.get(mode, mode or "-")

    def update_status(self) -> None:
        sources = len(self.engine.sources)
        self.lbl_status.configure(text="%s · 图片 %d 张" % (self.engine.status_text(), sources))
        current = self.engine.last_applied
        self.lbl_current.configure(
            text=("当前：%s" % os.path.basename(current)) if current else "当前：未设置")
        remain = self.engine.next_due_in()
        if self.engine.is_running and remain:
            self.lbl_countdown.configure(text="下次切换：%02d:%02d" % divmod(remain, 60))
        else:
            self.lbl_countdown.configure(text="")
        self.lbl_settings_stat.configure(
            text="间隔：%s 分钟 · 顺序：%s · 填充：%s"
                 % (self.store.get("interval_minutes"),
                    "随机" if self.store.get("mode") == "random" else "按顺序",
                    style_label(self.store.get("style", "fill"))))
        if self.tray:
            self.tray.set_tooltip("%s · %s" % (APP_TITLE, self.engine.status_text()))

    def _sync_pause_button(self) -> None:
        running = self.engine.is_running
        self.btn_pause.configure(text="暂停轮换" if running else "开始轮换")
        if self.tray:
            self.tray.set_checked(not running)

    def set_status(self, text: str) -> None:
        self.lbl_status.configure(text=text)

    # ------------------------------------------------------------------ 预览
    def _on_lib_select(self, _event=None) -> None:
        path = self._selected_lib()
        if not path:
            return
        if is_video(path):
            self.canvas_lib.delete("all")
            self.canvas_lib.create_text(
                THUMB_W // 2, THUMB_H // 2, text="MP4 视频", fill="#9aa4b2",
            )
        else:
            self._draw_preview(self.canvas_lib, path)
        fav = "已收藏" if self.store.is_favorite(path) else "未收藏"
        self.lbl_lib_info.configure(text="%s\n%s\n%s" % (os.path.basename(path),
                                                        describe(path), fav))

    def show_current_preview(self) -> None:
        path = self.engine.last_applied
        if not path or not os.path.isfile(path):
            self.lbl_cur.configure(text="尚未设置壁纸")
            return
        if is_video(path):
            self.canvas_cur.delete("all")
            self.canvas_cur.create_text(
                THUMB_W, THUMB_H, text="MP4 视频壁纸", fill="#9aa4b2",
                font=("Microsoft YaHei UI", 13),
            )
        else:
            self._draw_preview(self.canvas_cur, path, big=True)
        self.lbl_cur.configure(text="%s\n%s" % (path, describe(path)))

    def _draw_preview(self, canvas: tk.Canvas, path: str, big: bool = False) -> None:
        canvas.delete("all")
        box = (THUMB_W * 2, THUMB_H * 2) if big else (THUMB_W, THUMB_H)
        photo = self.thumbs.get(path, box)
        if photo is None:
            canvas.create_text(box[0] // 2, box[1] // 2, text="无预览", fill="#9aa4b2")
            return
        canvas.create_image(box[0] // 2, box[1] // 2, image=photo)
        canvas.image = photo  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ 图库操作
    def _selected_lib(self) -> str:
        sel = self.tree_lib.selection()
        return sel[0] if sel else ""

    def _popup_lib_menu(self, event) -> None:
        row = self.tree_lib.identify_row(event.y)
        if row:
            self.tree_lib.selection_set(row)
        try:
            self._lib_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._lib_menu.grab_release()

    def apply_selected(self) -> None:
        path = self._selected_lib()
        if path:
            self.engine.apply(path, "manual")

    def toggle_selected_favorite(self) -> None:
        path = self._selected_lib()
        if not path:
            return
        state = self.store.toggle_favorite(path)
        self.set_status("已收藏：%s" % os.path.basename(path) if state
                        else "已取消收藏：%s" % os.path.basename(path))
        self.refresh_library()
        self.refresh_favorites()

    def add_folder(self) -> None:
        initial = self.store.get("last_folder") or str(default_pictures_dir())
        folder = filedialog.askdirectory(title="选择包含壁纸图片的文件夹", initialdir=initial)
        if not folder:
            return
        if self.store.add_folder(folder):
            self.store.set("last_folder", folder)
            self.set_status("已添加文件夹：%s" % folder)
        else:
            self.set_status("该文件夹已在列表中")
        self.refresh_all()

    def add_pictures_folder(self) -> None:
        pics = default_pictures_dir()
        if self.store.add_folder(str(pics)):
            self.set_status("已添加：%s" % pics)
        else:
            self.set_status("已在列表中：%s" % pics)
        self.refresh_all()

    def remove_selected_folder(self) -> None:
        sel = list(self.lst_folders.curselection())
        if not sel:
            messagebox.showinfo(APP_TITLE, "请先在列表中选择要移除的文件夹。")
            return
        folders = list(self.store.config.get("folders") or [])
        removed = []
        for idx in sel:
            if 0 <= idx < len(folders):
                removed.append(folders[idx])
        if not removed:
            return
        if not messagebox.askyesno(APP_TITLE,
                                   "确定要从来源中移除这 %d 个文件夹吗？\n（不会删除硬盘上的图片）"
                                   % len(removed)):
            return
        for folder in removed:
            self.store.remove_folder(folder)
        self.refresh_all()
        self.set_status("已移除 %d 个文件夹" % len(removed))

    def open_selected_folder(self) -> None:
        """图库页：打开选中图片（或选中来源文件夹）的位置。"""
        path = self._selected_lib()
        if path:
            self.open_in_explorer(path)
            return
        sel = self.lst_folders.curselection()
        if sel:
            text = self.lst_folders.get(sel[0])
            folder = text.split("   （")[0]
            self.open_in_explorer(folder)

    def on_recursive_changed(self) -> None:
        self.set_option("recursive", self.var_recursive.get())
        self.refresh_all()

    # ------------------------------------------------------------------ 设置操作
    def set_option(self, key: str, value: Any) -> None:
        self.store.set(key, value)
        self.update_status()

    def choose_mpv(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 MPV 程序",
            filetypes=[("MPV 程序", "mpv.exe"), ("可执行文件", "*.exe")],
        )
        if path:
            self.var_mpv_path.set(path)
            self.on_mpv_path_changed()

    def on_mpv_path_changed(self) -> None:
        path = self.var_mpv_path.get().strip()
        self.store.set("mpv_path", path)
        self.set_status("MPV 程序路径已更新" if path else "MPV 将从系统 PATH 自动查找")

    def on_interval_changed(self) -> None:
        raw = (self.var_interval.get() or "").strip()
        try:
            minutes = float(raw)
        except ValueError:
            minutes = float(self.store.get("interval_minutes", 30))
        minutes = max(1.0 / 60.0, min(1440.0, minutes))
        self.var_interval.set(self._fmt_minutes(minutes))
        self.store.set("interval_minutes", minutes)
        self.engine.restart_interval()
        self.update_status()

    @staticmethod
    def _fmt_minutes(minutes: float) -> str:
        if abs(minutes - round(minutes)) < 1e-9:
            return str(int(round(minutes)))
        return ("%.4f" % minutes).rstrip("0").rstrip(".")

    def set_interval(self, minutes: float) -> None:
        self.var_interval.set(self._fmt_minutes(minutes))
        self.on_interval_changed()

    def on_mode_changed(self) -> None:
        self.store.set("mode", self.var_mode.get())
        self.engine.restart_interval()
        self.set_status("切换顺序已改为：%s" % ("随机" if self.var_mode.get() == "random" else "按文件名顺序"))

    def on_style_changed(self) -> None:
        label = self.var_style.get()
        key = "fill"
        for k in STYLE_ORDER:
            if style_label(k) == label:
                key = k
                break
        self.store.set("style", key)
        self.set_status("填充方式：%s（下一张生效）" % label)
        self.update_status()

    def on_autostart_changed(self) -> None:
        enable = self.var_autostart.get()
        ok = set_autostart(enable, self.store.autostart_command())
        if not ok:
            self.var_autostart.set(not enable)
            messagebox.showwarning(APP_TITLE, "写入开机启动项失败，请检查系统权限。")
        else:
            self.store.set("autostart", enable)
            self.set_status("已%s开机自启动" % ("开启" if enable else "关闭"))

    def _on_tab_changed(self, _event=None) -> None:
        try:
            idx = self.nb.index(self.nb.select())
        except tk.TclError:
            return
        if idx == 0:
            self.refresh_library()
        elif idx == 2:
            self.refresh_favorites()
        elif idx == 3:
            self.refresh_history()
        elif idx == 4:
            try:
                self.var_autostart.set(autostart_enabled())
            except Exception:
                pass

    # ------------------------------------------------------------------ 历史操作
    def _selected_history_path(self) -> str:
        sel = self.tree_hist.selection()
        if not sel:
            return ""
        values = self.tree_hist.item(sel[0], "values")
        return values[4] if len(values) > 4 else ""

    def apply_selected_history(self) -> None:
        path = self._selected_history_path()
        if not path:
            self.set_status("请先在历史列表中选择一条记录")
            return
        if not os.path.isfile(path):
            messagebox.showwarning(APP_TITLE, "该文件已不存在：\n%s" % path)
            return
        self.engine.apply(path, "history")

    def favorite_selected_history(self) -> None:
        path = self._selected_history_path()
        if not path:
            return
        if self.store.add_favorite(path):
            self.set_status("已收藏：%s" % os.path.basename(path))
        else:
            self.set_status("已在收藏夹中")
        self.refresh_favorites()
        self.refresh_library()

    def clear_history(self) -> None:
        if not self.store.history:
            return
        if messagebox.askyesno(APP_TITLE, "确定要清空全部历史记录吗？"):
            self.store.clear_history()
            self.refresh_history()
            self.set_status("历史记录已清空")

    # ------------------------------------------------------------------ 其他
    def favorite_current(self) -> None:
        path = self.engine.last_applied
        if not path:
            self.set_status("当前还没有壁纸")
            return
        state = self.store.toggle_favorite(path)
        self.set_status(("已收藏：%s" if state else "已取消收藏：%s") % os.path.basename(path))
        self.refresh_favorites()
        self.refresh_library()

    def open_current_folder(self) -> None:
        path = self.engine.last_applied
        if not path:
            folders = self.store.config.get("folders") or []
            if folders:
                self.open_in_explorer(folders[0])
            return
        self.open_in_explorer(path)

    def open_in_explorer(self, path: str) -> None:
        """用资源管理器打开文件所在目录，或直接打开文件/文件夹。"""
        if not path:
            return
        p = Path(path)
        try:
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            elif p.is_dir():
                os.startfile(str(p))  # type: ignore[attr-defined]
            else:
                parent = p.parent
                if parent.is_dir():
                    os.startfile(str(parent))  # type: ignore[attr-defined]
                else:
                    self.set_status("路径不存在：%s" % path)
        except Exception as exc:
            self.set_status("打开失败：%s" % exc)

    def copy_to_clipboard(self, text: str) -> None:
        if not text:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.set_status("已复制：%s" % text)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 窗口
    def hide_window(self) -> None:
        """关闭窗口 = 隐藏到托盘（托盘不可用时才真正退出）。"""
        if not self.tray:
            self.quit_app()
            return
        try:
            norm = self.root.winfo_normalgeometry()
            if norm:
                self.store.set("window_geometry", norm, save=True)
        except Exception:
            pass
        self.root.withdraw()
        if self.store.get("notify"):
            self.tray.balloon(APP_TITLE, "程序仍在后台运行，双击托盘图标可重新打开。")

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def quit_app(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        self._fs_check_running = False
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.engine.shutdown()
            try:
                norm = self.root.winfo_normalgeometry()
                if norm:
                    self.store.set("window_geometry", norm, save=False)
            except Exception:
                pass
            self.store.save_all()
        except Exception:
            log.exception("退出时保存数据失败")
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 启动
    def run(self, minimized: bool = False) -> None:
        if minimized and self.tray:
            self.root.withdraw()
        elif minimized:
            self.root.iconify()
        if self.store.get("start_minimized", False) and self.tray:
            self.root.withdraw()
        try:
            self.root.mainloop()
        finally:
            if not self.quitting:
                self.quit_app()


def run_gui(minimized: bool = False) -> int:
    try:
        app = ZemiokApp()
    except Exception as exc:  # pragma: no cover
        log.exception("界面初始化失败")
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(APP_TITLE, "启动失败：\n%s" % exc)
        except Exception:
            pass
        return 1
    app.run(minimized=minimized)
    return 0
