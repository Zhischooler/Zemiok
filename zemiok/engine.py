"""轮换引擎：负责挑选下一张壁纸、调用 Windows 接口、维护历史与定时器。

线程模型：
* ``_timer`` 线程每秒醒来一次，检查是否到达下一次切换时间；
* 所有公开方法都可以从 tkinter 主线程调用，内部用锁保护共享状态；
* 状态变化通过回调通知界面（回调里不要再调用引擎的阻塞方法）。
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from . import APP_TITLE
from .config import Store, scan_folders
from .imageutil import is_video
from .winapi import STYLE_PRESETS, set_wallpaper, style_label
from .video import VideoWallpaper, find_mpv

log = logging.getLogger("zemiok.engine")

RESCAN_INTERVAL = 600  # 自动重新扫描文件夹的间隔（秒）


class WallpaperEngine:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._sources: list[str] = []
        self._deck: list[str] = []
        self._last_applied: Optional[str] = None
        self._last_error: Optional[str] = None
        self._running = False          # 轮换是否处于“播放”状态
        self._paused_reason = ""
        self._next_due = 0.0
        self._last_scan = 0.0
        self._stop_flag = False
        self._timer: Optional[threading.Thread] = None
        self._video = VideoWallpaper(lambda: find_mpv(self.store.get("mpv_path", "")))

        # 回调（界面上注册，全部在计时线程或调用线程中触发）
        self.on_applied: Optional[Callable[[str, dict], None]] = None
        self.on_state: Optional[Callable[[], None]] = None
        self.on_error: Optional[Callable[[str], None]] = None
        self.on_sources: Optional[Callable[[int], None]] = None

        self._restore_state()
        self._timer = threading.Thread(target=self._loop, name="zemiok-timer", daemon=True)
        self._timer.start()

    # ------------------------------------------------------------------ 属性
    @property
    def sources(self) -> list[str]:
        with self._lock:
            return list(self._sources)

    @property
    def last_applied(self) -> Optional[str]:
        with self._lock:
            return self._last_applied

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running and not self._paused_reason

    @property
    def paused_reason(self) -> str:
        with self._lock:
            return self._paused_reason

    def status_text(self) -> str:
        with self._lock:
            if self._paused_reason:
                return "已暂停（%s）" % self._paused_reason
            if not self._running:
                return "未启动"
            if not self._sources:
                return "没有可用图片"
            remain = max(0, int(self._next_due - time.time()))
            m, s = divmod(remain, 60)
            return "轮换中 · 下次 %02d:%02d" % (m, s)

    def next_due_in(self) -> int:
        with self._lock:
            return max(0, int(self._next_due - time.time()))

    # ------------------------------------------------------------------ 状态
    def _restore_state(self) -> None:
        st = self.store.state
        self._last_applied = st.get("last_wallpaper")
        if self._last_applied and not os.path.isfile(self._last_applied):
            self._last_applied = None
        self.rescan(force=True)

    def _persist_state(self) -> None:
        self.store.state["last_wallpaper"] = self._last_applied
        self.store.state["last_applied_at"] = time.time()
        self.store.save_state()

    # ------------------------------------------------------------------ 扫描
    def rescan(self, force: bool = False) -> int:
        """重新扫描来源文件夹 + 收藏夹，返回图片总数。"""
        with self._lock:
            now = time.time()
            if not force and now - self._last_scan < 2:
                return len(self._sources)
            self._last_scan = now
            folders = self.store.config.get("folders") or []
            recursive = bool(self.store.config.get("recursive"))
        # 扫描比较慢，放在锁外做
        found = scan_folders(folders, recursive)
        favs = [p for p in self.store.favorite_paths() if os.path.isfile(p)]

        merged: dict[str, str] = {}
        for p in found + favs:
            merged.setdefault(os.path.normcase(os.path.normpath(p)), p)
        sources = sorted(merged.values(), key=lambda s: s.lower())

        with self._lock:
            self._sources = sources
            # 牌堆里已经不存在的文件要剔除
            valid = set(merged.keys())
            self._deck = [p for p in self._deck
                          if os.path.normcase(os.path.normpath(p)) in valid]
            if self.on_sources:
                cb = self.on_sources
            else:
                cb = None
        if cb:
            try:
                cb(len(sources))
            except Exception:
                log.exception("on_sources 回调异常")
        return len(sources)

    # ------------------------------------------------------------------ 抽牌
    def _next_candidate(self) -> Optional[str]:
        """按当前模式挑下一张，返回 None 表示没有可用图片。"""
        with self._lock:
            sources = list(self._sources)
            mode = self.store.config.get("mode", "random")
            avoid_repeat = bool(self.store.config.get("avoid_repeat", True))
            if not sources:
                return None

            if not self._deck:
                self._deck = list(sources)
                if mode == "random":
                    random.shuffle(self._deck)
                elif bool(self.store.config.get("shuffle_round", True)) and len(self._deck) > 1:
                    # 顺序模式：一轮播完后再打乱，避免每次都从头开始
                    random.shuffle(self._deck)

            if len(self._deck) > 1 and avoid_repeat and self._last_applied:
                first = self._deck[0]
                if os.path.normcase(first) == os.path.normcase(self._last_applied):
                    self._deck.append(self._deck.pop(0))

            return self._deck.pop(0)

    # ------------------------------------------------------------------ 应用
    def apply(self, path: str, reason: str = "manual") -> bool:
        """应用指定图片，成功返回 True。"""
        style = self.store.config.get("style", "fill")
        if not os.path.isfile(path):
            msg = "文件不存在：%s" % path
            self._fail(msg)
            return False
        try:
            if is_video(path):
                used = self._video.show_video(path)
            else:
                used = self._video.show_image(lambda: set_wallpaper(path, style))
        except Exception as exc:
            self._fail("设置壁纸失败：%s" % exc)
            return False

        with self._lock:
            self._last_applied = path
            self._last_error = None
            self._schedule_next()
        self._persist_state()
        self.store.push_history(path, mode=reason, style=style)

        if self.on_applied:
            try:
                self.on_applied(path, {"reason": reason, "style": style, "used": used})
            except Exception:
                log.exception("on_applied 回调异常")
        log.info("已切换壁纸 [%s] %s (style=%s)", reason, path, style)
        if self.store.config.get("notify"):
            from .winapi import notify

            notify(APP_TITLE, "%s\n%s" % (Path(path).name, style_label(style)))
        self._fire_state()
        return True

    def next_wallpaper(self, reason: str = "manual") -> bool:
        """切换到下一张。"""
        path = self._next_candidate()
        if path is None:
            self._fail("没有可用的图片或视频，请先在“图库”里添加来源文件夹")
            return False
        return self.apply(path, reason=reason)

    def _fail(self, message: str) -> None:
        with self._lock:
            self._last_error = message
            self._schedule_next()
        log.warning(message)
        if self.on_error:
            try:
                self.on_error(message)
            except Exception:
                log.exception("on_error 回调异常")
        self._fire_state()

    def _fire_state(self) -> None:
        if self.on_state:
            try:
                self.on_state()
            except Exception:
                log.exception("on_state 回调异常")

    # ------------------------------------------------------------------ 控制
    def _schedule_next(self) -> None:
        minutes = float(self.store.config.get("interval_minutes") or 30)
        minutes = max(1.0 / 60.0, minutes)
        self._next_due = time.time() + minutes * 60.0
        self._cv.notify_all()

    def start(self) -> None:
        """开始轮换；如果从未设置过壁纸，立即应用一张。"""
        with self._lock:
            self._running = True
            self._paused_reason = ""
        self.rescan(force=True)
        if not self._last_applied:
            self.next_wallpaper(reason="start")
        elif is_video(self._last_applied):
            try:
                self._video.show_video(self._last_applied)
            except Exception as exc:
                self._fail("恢复视频壁纸失败：%s" % exc)
            else:
                with self._lock:
                    self._schedule_next()
        else:
            with self._lock:
                self._schedule_next()
        self._fire_state()

    def stop(self, reason: str = "手动暂停") -> None:
        with self._lock:
            self._running = False
            self._paused_reason = ""
            self._cv.notify_all()
        self._fire_state()

    def pause(self, reason: str = "手动暂停") -> None:
        with self._lock:
            self._paused_reason = reason
            self._cv.notify_all()
        self._fire_state()

    def resume(self) -> None:
        with self._lock:
            self._paused_reason = ""
            self._running = True
            self._schedule_next()
        self._fire_state()

    def toggle(self) -> bool:
        """在“轮换中”和“暂停”之间切换，返回切换后是否在轮换。"""
        running = self.is_running
        if running:
            self.stop()
        else:
            self.resume()
        return not running

    def restart_interval(self) -> None:
        """间隔或模式改变后重新排期。"""
        with self._lock:
            self._deck = []
            self._schedule_next()
        self._fire_state()

    def skip_to_next(self) -> bool:
        ok = self.next_wallpaper(reason="manual")
        with self._lock:
            self._schedule_next()
        self._fire_state()
        return ok

    def apply_previous(self) -> bool:
        """重新应用历史里的上一张（不写入新历史前先取）。"""
        with self._lock:
            current = self._last_applied
        prev = None
        for entry in self.store.history:
            p = entry.get("path")
            if p and os.path.isfile(p) and os.path.normcase(p) != os.path.normcase(current or ""):
                prev = p
                break
        if not prev:
            return False
        style = self.store.config.get("style", "fill")
        try:
            if is_video(prev):
                self._video.show_video(prev)
            else:
                self._video.show_image(lambda: set_wallpaper(prev, style))
        except Exception as exc:
            self._fail("恢复上一张失败：%s" % exc)
            return False
        with self._lock:
            self._last_applied = prev
            self._schedule_next()
        self._persist_state()
        self.store.push_history(prev, mode="history", style=style)
        if self.on_applied:
            try:
                self.on_applied(prev, {"reason": "history", "style": style, "used": prev})
            except Exception:
                log.exception("on_applied 回调异常")
        self._fire_state()
        return True

    def shutdown(self) -> None:
        with self._lock:
            self._stop_flag = True
            self._cv.notify_all()
        self._video.shutdown()

    # ------------------------------------------------------------------ 计时线程
    def _loop(self) -> None:
        while True:
            with self._cv:
                if self._stop_flag:
                    return
                if not self._running or self._paused_reason:
                    self._cv.wait(timeout=1.0)
                    continue
                if not self._next_due:
                    self._schedule_next()
                    continue
                now = time.time()
                if now < self._next_due:
                    # 最多睡 1 秒，保证暂停/改间隔能及时生效
                    self._cv.wait(timeout=min(1.0, self._next_due - now))
                    continue

            # 到点了：在锁外执行，避免长时间持锁
            self.next_wallpaper(reason="auto")
            with self._lock:
                self._schedule_next()

            if time.time() - self._last_scan > RESCAN_INTERVAL:
                try:
                    self.rescan(force=True)
                except Exception:
                    log.exception("定时重新扫描失败")


def format_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


__all__ = ["WallpaperEngine", "format_time", "STYLE_PRESETS", "style_label", "Any"]
