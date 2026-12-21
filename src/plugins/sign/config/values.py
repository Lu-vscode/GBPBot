"""签到插件的数值配置解析结果。

配置项见 model.py；本模块把原始配置归一为插件运行期使用的模块级常量
（每次签到的基础决斗分数与图片编辑 credits）。缺失或无效时使用默认值
并记录日志，不会因配置错误导致插件加载失败。
"""

from nonebot import logger

from src.plugins.sign.config.model import plugin_config

# 每次签到获得的决斗分数默认值
_DEFAULT_SCORE_GAIN = 1

# 每次签到发放的图片编辑 credits 默认值
_DEFAULT_CREDITS_GAIN = 30


def _positive_or_default(value: int | None, default: int, name: str) -> int:
    """返回配置的正整数；未配置或非正数时记 warning 并使用默认值。"""
    if value is None:
        return default
    if value < 1:
        logger.warning(
            f"签到配置 {name}={value} 无效（需为正整数），已使用默认值 {default}"
        )
        return default
    return value


# 每次签到获得的决斗分数
SCORE_GAIN = _positive_or_default(
    plugin_config.sign_score, _DEFAULT_SCORE_GAIN, "SIGN_SCORE"
)

# 每次签到发放的图片编辑 credits
CREDITS_GAIN = _positive_or_default(
    plugin_config.sign_credits, _DEFAULT_CREDITS_GAIN, "SIGN_CREDITS"
)
