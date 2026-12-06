"""图片处理（包入口）：参数解析、下载、对称合成与预算压缩。"""

from src.plugins.image.processing.compress import EncodedImage, cost_of, fit_budget
from src.plugins.image.processing.download import (
    ImageRef,
    download_image,
    resolve_image_ref,
)
from src.plugins.image.processing.params import SymmetryRequest, parse_request
from src.plugins.image.processing.symmetry import (
    PreparedImage,
    apply_symmetry,
    output_dimensions,
    prepare_image,
)

__all__ = [
    "EncodedImage",
    "ImageRef",
    "PreparedImage",
    "SymmetryRequest",
    "apply_symmetry",
    "cost_of",
    "download_image",
    "fit_budget",
    "output_dimensions",
    "parse_request",
    "prepare_image",
    "resolve_image_ref",
]
