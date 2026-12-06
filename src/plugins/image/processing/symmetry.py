"""对称处理：从原图裁出源区域，只输出源区域及其镜像副本。

输出不保留源区域之外的原图内容；画布尺寸正好等于源区域与副本的包围盒
（单方向 2 块、双方向 4 块），因此没有空白区、不需要背景填充。
"""

from dataclasses import dataclass
from io import BytesIO
from math import sqrt
from typing import NoReturn

from PIL import Image, ImageOps, UnidentifiedImageError

from src.plugins.image import texts
from src.plugins.image.config import MAX_OUTPUT_DIMENSION, SETTINGS, Settings
from src.plugins.image.errors import (
    AnimatedImageError,
    ImageEditError,
    ImageTooLargeError,
    UnsupportedImageError,
)
from src.plugins.image.processing.params import SymmetryRequest

# Pillow 自身的解压炸弹兜底：比软上限宽松，真正的拒绝由显式像素检查完成
Image.MAX_IMAGE_PIXELS = SETTINGS.max_input_pixels * 4

# 无方向（左半边镜像）时原图的最小宽度
_MIN_MIRROR_WIDTH = 2


@dataclass(frozen=True)
class PreparedImage:
    """解码、转正并统一色彩模式后的图片。"""

    image: Image.Image
    """待处理的图片（RGBA 或 RGB）。"""

    has_alpha: bool
    """是否含透明通道（决定输出 PNG 还是 JPEG）。"""

    original_width: int
    """解码后的原始宽度（转正、缩放前）。"""

    original_height: int
    """解码后的原始高度（转正、缩放前）。"""


def _has_alpha(image: Image.Image) -> bool:
    """判断图片是否含透明通道（含调色板透明度）。"""
    return "A" in image.getbands() or "transparency" in image.info


def _raise_animated() -> NoReturn:
    """抛出“不支持动图”的预期异常。"""
    raise AnimatedImageError(texts.ANIMATED_IMAGE)


def _raise_pixels_too_large() -> NoReturn:
    """抛出“像素过多”的预期异常。"""
    raise ImageTooLargeError(texts.PIXELS_TOO_LARGE)


def _downscale(image: Image.Image, max_pixels: int) -> Image.Image:
    """把图片等比缩小到不超过 max_pixels（已在上限内时原样返回）。"""
    width, height = image.size
    pixels = width * height
    if pixels <= max_pixels:
        return image
    scale = sqrt(max_pixels / pixels)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def prepare_image(data: bytes, settings: Settings = SETTINGS) -> PreparedImage:
    """解码图片并完成转正、动图拒绝、透明判断与输入像素上限处理。

    异常:
        AnimatedImageError: 多帧动图（当前版本拒绝处理）。
        ImageTooLargeError: 总像素超过硬上限（2 × IMAGE_MAX_INPUT_PIXELS）。
        UnsupportedImageError: 格式无法识别或文件损坏。
    """
    try:
        with Image.open(BytesIO(data)) as opened:
            if (
                getattr(opened, "is_animated", False)
                or getattr(opened, "n_frames", 1) > 1
            ):
                _raise_animated()
            width, height = opened.size
            if width * height > settings.max_input_pixels * 2:
                _raise_pixels_too_large()
            opened.seek(0)
            opened.load()
            transposed = ImageOps.exif_transpose(opened)
            image = (transposed if transposed is not None else opened).copy()
    except (AnimatedImageError, ImageTooLargeError):
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise UnsupportedImageError(texts.UNSUPPORTED_IMAGE) from exc

    has_alpha = _has_alpha(image)
    image = image.convert("RGBA" if has_alpha else "RGB")
    original_width, original_height = image.size
    image = _downscale(image, settings.max_input_pixels)
    return PreparedImage(
        image=image,
        has_alpha=has_alpha,
        original_width=original_width,
        original_height=original_height,
    )


def _source_box(
    width: int, height: int, request: SymmetryRequest
) -> tuple[int, int, int, int]:
    """返回源区域 (x0, y0, rw, rh)；未指定方向时要求宽度至少 2。"""
    if request.is_default:
        if width < _MIN_MIRROR_WIDTH:
            raise ImageEditError(texts.TOO_SMALL)
        return 0, 0, width // 2, height

    rw = width
    rh = height
    x0 = 0
    y0 = 0
    if request.horizontal is not None:
        rw = max(1, int(width * request.horizontal_ratio))
        if request.horizontal == "right":
            x0 = width - rw
    if request.vertical is not None:
        rh = max(1, int(height * request.vertical_ratio))
        if request.vertical == "down":
            y0 = height - rh
    return x0, y0, rw, rh


def output_dimensions(
    width: int, height: int, request: SymmetryRequest
) -> tuple[int, int]:
    """返回只由源区域与副本组成的输出画布尺寸。"""
    _x0, _y0, rw, rh = _source_box(width, height, request)
    out_w = 2 * rw if request.has_horizontal or request.is_default else rw
    out_h = 2 * rh if request.has_vertical else rh
    return out_w, out_h


def _fill_color(mode: str) -> tuple[int, ...]:
    """返回画布底色（源区域与副本会铺满，底色只作兜底）。"""
    return (0, 0, 0, 0) if mode == "RGBA" else (255, 255, 255)


def _resize_to_fit(
    image: Image.Image, request: SymmetryRequest, max_pixels: int
) -> Image.Image:
    """按输出像素上限与单边上限预先缩小源图。"""
    width, height = image.size
    out_w, out_h = output_dimensions(width, height, request)
    scale = 1.0
    if out_w * out_h > max_pixels:
        scale = min(scale, sqrt(max_pixels / (out_w * out_h)))
    if out_w > MAX_OUTPUT_DIMENSION:
        scale = min(scale, MAX_OUTPUT_DIMENSION / out_w)
    if out_h > MAX_OUTPUT_DIMENSION:
        scale = min(scale, MAX_OUTPUT_DIMENSION / out_h)
    if scale >= 1:
        return image
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def apply_symmetry(
    prepared: PreparedImage,
    request: SymmetryRequest,
    settings: Settings = SETTINGS,
) -> Image.Image:
    """裁出源区域并铺满输出画布，返回处理后的图片。"""
    image = _resize_to_fit(prepared.image, request, settings.max_output_pixels)
    width, height = image.size
    x0, y0, rw, rh = _source_box(width, height, request)
    out_w, out_h = output_dimensions(width, height, request)
    source = image.crop((x0, y0, x0 + rw, y0 + rh))

    source_x = rw if request.horizontal == "right" else 0
    source_y = rh if request.vertical == "down" else 0
    horizontal_x = rw - source_x
    vertical_y = rh - source_y

    canvas = Image.new(image.mode, (out_w, out_h), _fill_color(image.mode))
    canvas.paste(source, (source_x, source_y))
    if request.horizontal is not None:
        horizontal_copy = source.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        canvas.paste(horizontal_copy, (horizontal_x, source_y))
    if request.vertical is not None:
        vertical_copy = source.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        canvas.paste(vertical_copy, (source_x, vertical_y))
    if request.horizontal is not None and request.vertical is not None:
        diagonal_copy = source.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(
            Image.Transpose.FLIP_TOP_BOTTOM
        )
        canvas.paste(diagonal_copy, (horizontal_x, vertical_y))
    return canvas
