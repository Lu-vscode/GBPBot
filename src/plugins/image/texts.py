"""图片编辑插件的全部用户可见文案。

文案全部内置、不经 env 配置；格式化函数负责拼接可变量（预算、余额、
审核类别等）。预期失败由 errors.ImageEditError 携带这些文本抛出，指令层
直接发送。
"""

# 指令用法（参数错误时统一附在错误提示后）
USAGE = (
    "用法：/image.symmetry [<预算>] [l|left [<占比>]] [r|right [<占比>]] "
    "[u|up [<占比>]] [d|down [<占比>]]，需引用一条包含图片的消息。"
)

BUDGET_INVALID = "credits 预算必须是 1~100 的正整数。"
BUDGET_TOO_LARGE = "credits 预算最大为 100。"
HORIZONTAL_CONFLICT = "l|left 与 r|right 互斥，只能选择一个。"
VERTICAL_CONFLICT = "u|up 与 d|down 互斥，只能选择一个。"
RATIO_INVALID = "占比必须是 (0,1] 之间的小数，如 0.5。"

NO_REPLY = "请引用一条包含图片的消息，再发送本指令。"
NO_IMAGE = "引用的消息中没有图片。"
DOWNLOAD_FAILED = "下载图片失败，本次未消耗 credits，请稍后再试。"
UNSUPPORTED_IMAGE = (
    "无法处理这张图片（支持静态 PNG、JPEG、GIF、WebP、BMP），本次未消耗 credits。"
)
ANIMATED_IMAGE = "暂不支持动图，请发送静态图片。本次未消耗 credits。"
TOO_SMALL = "图片尺寸太小，无法进行对称处理。本次未消耗 credits。"
PIXELS_TOO_LARGE = "图片像素过多，本次未消耗 credits。"
MODERATION_UNAVAILABLE = "内容审核暂不可用，本次未消耗 credits，请稍后再试。"
SPEND_FAILED = "credits 不足，本次未发送图片。"
PROCESS_FAILED = "图片处理失败，本次未消耗 credits，请稍后再试。"
BUSY = "当前图片处理繁忙（服务器内存紧张），请稍后再试，本次未消耗 credits。"


def budget_over_balance(budget: int, balance: int) -> str:
    """预算超过持有余额时的提示（余额为 0 时提示签到）。"""
    if balance <= 0:
        return "你当前没有 credits，发送 /sign 签到可获得 credits。"
    return (
        f"credits 预算 {budget} 超过你持有的 {balance} credits。"
        f"可发送 /sign 签到获取，或指定不超过 {balance} 的预算。"
    )


def duplicate_direction(direction: str) -> str:
    """同一方向重复指定时的提示。"""
    return f"方向 {direction} 重复指定。"


def unknown_argument(argument: str) -> str:
    """无法识别的参数提示。"""
    return f"无法识别的参数 {argument}。\n{USAGE}"


def image_too_large(limit_bytes: int) -> str:
    """下载图片超过字节上限时的提示。"""
    limit_mib = limit_bytes / 1024 / 1024
    return f"图片过大（超过 {limit_mib:.0f} MiB），本次未消耗 credits。"


def compress_failed(budget: int) -> str:
    """无法把图片压进预算时的提示。"""
    return f"图片无法压缩到 {budget} credits 的预算内，请提高预算。"


def blocked(cost: int, categories: tuple[str, ...], reason: str) -> str:
    """审核不通过时的提示（附类别/理由与实际消耗）。"""
    details: list[str] = []
    if categories:
        details.append(f"类别：{'、'.join(categories)}")
    if reason:
        details.append(f"理由：{reason}")
    detail_text = f"（{'；'.join(details)}）" if details else ""
    return f"图片未通过内容审核{detail_text}。本次消耗 {cost} credits。"


def credits_status(balance: int) -> str:
    """`/image.credits` 的余额展示文案。"""
    return (
        f"你当前拥有 {balance} credits（1 credit = 100 KB）。\n"
        "发送 /image.symmetry 引用图片进行对称编辑；每日签到可获得 credits。"
    )
