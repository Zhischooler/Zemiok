"""图片处理工具。

Pillow 是可选依赖：
* 有 Pillow 时，可生成缩略图预览，并把 PNG/WebP 等格式转换为 BMP 供壁纸使用；
* 没有 Pillow 时，程序仍可正常轮换 Windows 原生支持的 jpg/jpeg/bmp/gif 等格式，
  只是界面上不显示预览图。
"""

from __future__ import annotations

import os
from pathlib import Path

try:  # 可选依赖
    from PIL import Image, ImageOps  # type: ignore

    HAS_PIL = True

    # 打开一张图就能确认 Pillow 的可用性
    try:
        Image.MAX_IMAGE_PIXELS = 300_000_000
    except Exception:
        pass
except Exception:  # pragma: no cover - 无 Pillow 环境
    Image = None  # type: ignore
    ImageOps = None  # type: ignore
    HAS_PIL = False


#: 常规格式：Windows 壁纸接口（SystemParametersInfo）能直接使用
COMMON_EXTS = {".jpg", ".jpeg", ".jpe", ".jfif", ".bmp", ".dib", ".png", ".gif", ".tif", ".tiff"}
#: 仅 Pillow 能读取、需要先转成 BMP 的格式
PIL_ONLY_EXTS = {".webp", ".avif", ".heic", ".heif", ".jxl", ".jp2", ".ico"}
#: 视频格式由 MPV 播放，不经过 Pillow 或 Windows 壁纸接口
VIDEO_EXTS = {".mp4"}
#: 无需转换即可直接设为壁纸的格式
NATIVE_EXTS = set(COMMON_EXTS)

IMAGE_EXTS = COMMON_EXTS | PIL_ONLY_EXTS
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS


def is_image(path: str | os.PathLike) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def is_video(path: str | os.PathLike) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


def scanner_exts() -> set[str]:
    """扫描文件夹时使用的图片和视频扩展名集合。"""
    return set(MEDIA_EXTS)


def _open(path):
    if not HAS_PIL:
        raise RuntimeError("未安装 Pillow，无法处理该图片格式")
    im = Image.open(path)
    # 尊重 EXIF 方向
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    return im


def thumbnail(path: str, box: tuple[int, int] = (160, 90)):
    """返回一张不超过 box 尺寸的缩略图（PIL.Image），失败返回 None。"""
    if not HAS_PIL:
        return None
    try:
        with _open(path) as im:
            im = im.convert("RGB")
            im.thumbnail(box, Image.LANCZOS)
            return im.copy()
    except Exception:
        return None


def prepare_for_wallpaper(path: str, cache_dir: Path) -> str:
    """返回一个可以直接传给 SystemParametersInfo 的文件路径。

    * 原生格式（jpg/png/bmp/gif/tif）：直接返回原文件路径；
    * 其他格式（webp/avif/heic…）：用 Pillow 转成 24 位 BMP 存进 ``cache_dir``，
      文件名是“源路径 + 大小 + 修改时间”的哈希，源文件变了会自动重新生成。
    """
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in NATIVE_EXTS:
        return str(p)
    if not HAS_PIL:
        raise RuntimeError(
            "格式 %s 需要 Pillow 支持，请先执行： pip install Pillow" % (suffix or "未知")
        )

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    import hashlib

    stat = p.stat()  # 文件不存在时抛出 FileNotFoundError，由调用方处理
    key = "%s|%d|%d" % (str(p).lower(), stat.st_size, int(stat.st_mtime))
    name = hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()[:20] + ".bmp"
    target = cache_dir / name
    if target.exists() and target.stat().st_size > 0:
        return str(target)

    with _open(p) as im:
        im = im.convert("RGB")
        im.save(str(target), format="BMP")
    _prune_cache(cache_dir, keep=target.name, limit=40)
    return str(target)


def _prune_cache(cache_dir: Path, keep: str, limit: int = 40) -> None:
    """只保留最近使用的 ``limit`` 个转换结果，其余删掉。"""
    try:
        files = [f for f in cache_dir.glob("*.bmp") if f.name != keep]
        if len(files) <= limit:
            return
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[limit:]:
            try:
                f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def describe(path: str) -> str:
    """给出一行图片信息：尺寸 + 大小。"""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    from .paths import human_size

    dims = ""
    if HAS_PIL:
        try:
            with Image.open(p) as im:
                dims = "%d×%d  " % im.size
        except Exception:
            dims = ""
    return "%s%s" % (dims, human_size(size))
