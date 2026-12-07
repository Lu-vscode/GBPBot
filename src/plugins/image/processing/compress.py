"""格式选择与 credits 预算压缩（纯函数，在线程中执行）。"""

from dataclasses import dataclass
from io import BytesIO
from math import ceil

from PIL import Image

from src.plugins.image import texts
from src.plugins.image.config import CREDIT_BYTES, CREDIT_SURCHARGE
from src.plugins.image.errors import CompressionError


@dataclass(frozen=True)
class EncodedImage:
    """一次编码结果。"""

    data: bytes
    """编码后的图片字节。"""

    image_format: str
    """输出格式（PNG / JPEG）。"""

    width: int
    """编码后的宽度。"""

    height: int
    """编码后的高度。"""


def cost_of(data: bytes) -> int:
    """按字节数计算 credits 消耗：向上取整（至少 1 credit），另加基础费用。"""
    return max(1, ceil(len(data) / CREDIT_BYTES)) + CREDIT_SURCHARGE


def _encode(image: Image.Image, *, has_alpha: bool, quality: int) -> tuple[bytes, str]:
    """按透明通道选择 PNG/JPEG 并编码，返回 (字节, 格式)。"""
    buffer = BytesIO()
    if has_alpha:
        image.save(buffer, format="PNG", compress_level=6)
        return buffer.getvalue(), "PNG"
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    rgb.save(buffer, format="JPEG", quality=quality, progressive=True, optimize=False)
    return buffer.getvalue(), "JPEG"


def _resize(image: Image.Image, scale: float) -> Image.Image:
    """按比例缩放图片（至少 1 像素）。"""
    width, height = image.size
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def fit_budget(
    image: Image.Image,
    *,
    has_alpha: bool,
    quality: int,
    budget: int,
) -> EncodedImage:
    """把图片压缩到预算扣除基础费用后的 `(budget - 6) * 100 KiB` 内，
    返回编码结果。

    预算包含固定的 credits 基础费用（CREDIT_SURCHARGE），只有剩余部分
    用于图片大小，因此最终扣费（`cost_of`）不会超过预算。PNG 体积对
    尺寸不严格单调，二分结果以实际编码验证通过为准；最小缩放到约
    8×8 后仍超预算时抛 CompressionError。

    异常:
        CompressionError: 无法压缩到预算内。
    """
    budget_bytes = max(1, budget - CREDIT_SURCHARGE) * CREDIT_BYTES
    data, image_format = _encode(image, has_alpha=has_alpha, quality=quality)
    if len(data) <= budget_bytes:
        return EncodedImage(data, image_format, image.width, image.height)

    best: tuple[bytes, str, Image.Image] | None = None
    low = 0.01
    high = 1.0
    for _ in range(8):
        scale = (low + high) / 2
        candidate = _resize(image, scale)
        candidate_data, candidate_format = _encode(
            candidate, has_alpha=has_alpha, quality=quality
        )
        if len(candidate_data) <= budget_bytes:
            best = (candidate_data, candidate_format, candidate)
            low = scale
        else:
            high = scale

    if best is None:
        min_scale = min(1.0, 8 / max(image.width, image.height, 1))
        candidate = _resize(image, max(min_scale, 0.001))
        candidate_data, candidate_format = _encode(
            candidate, has_alpha=has_alpha, quality=quality
        )
        if len(candidate_data) <= budget_bytes:
            best = (candidate_data, candidate_format, candidate)

    if best is None:
        raise CompressionError(texts.compress_failed(budget))
    best_data, best_format, best_image = best
    return EncodedImage(best_data, best_format, best_image.width, best_image.height)
