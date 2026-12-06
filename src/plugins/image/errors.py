"""图片编辑插件的异常类型。

预期内的失败统一用 ImageEditError 的子类表达，异常文本就是可以直接发给
用户的提示（不消耗 credits）；UsageError 只用于参数解析，由指令层换成
用法提示。未预期异常由指令层兜底并记日志。
"""


class ImageEditError(RuntimeError):
    """图片编辑的预期失败（异常文本可直接发送给用户）。"""


class UsageError(ValueError):
    """指令参数无法解析。"""


class AnimatedImageError(ImageEditError):
    """图片是多帧动图，当前版本拒绝处理。"""


class ImageTooLargeError(ImageEditError):
    """图片字节数或像素数超过上限。"""


class CompressionError(ImageEditError):
    """图片无法压缩到 credits 预算内。"""


class DownloadError(ImageEditError):
    """下载图片失败。"""


class UnsupportedImageError(ImageEditError):
    """图片格式无法识别或已损坏。"""


class ImageBusyError(ImageEditError):
    """等待内存槽超时，当前服务器内存紧张。"""
