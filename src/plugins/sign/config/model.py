"""签到插件的配置模型与数值归一。

配置项在 Config 中声明，可在 `.env.{environment}` 文件中通过 `SIGN_*`
系列变量设置；缺失、为空或无法解析时回退默认行为。环境变量中的纯数字
会被 nonebot 全局配置 JSON 解码为数值或布尔值，本模块的解析层已做归一
兼容，避免变量留空或填写错误导致 pydantic 校验失败、插件加载失败。

解析后的模块级常量（基础决斗分数、图片编辑 credits）见 values.py；
文案见 texts.py。
"""

from typing import Any

from nonebot import get_plugin_config, logger
from pydantic import BaseModel, ValidationInfo, field_validator


class Config(BaseModel):
    """签到插件配置。

    可在 `.env.{environment}` 文件中通过 `SIGN_*` 系列变量配置，
    缺失或为空时使用默认行为（每次签到 1 分、30 credits；文案内置）。
    """

    sign_score: int | None = None
    """每次签到获得的决斗分数（正整数），默认 1。"""

    sign_credits: int | None = None
    """每次签到发放的图片编辑 credits（正整数），默认 30。"""

    @field_validator("sign_score", "sign_credits", mode="before")
    @classmethod
    def invalid_int_as_none(cls, value: Any, info: ValidationInfo) -> Any:
        """将空字符串或无法解析为整数的值视为未配置，避免插件加载失败。"""
        if isinstance(value, str):
            if not value.strip():
                return None
            try:
                return int(value)
            except ValueError:
                logger.warning(
                    f"签到配置 {info.field_name}={value!r} 无法解析为整数，"
                    f"已视为未配置并使用默认值"
                )
                return None
        return value


plugin_config = get_plugin_config(Config)
