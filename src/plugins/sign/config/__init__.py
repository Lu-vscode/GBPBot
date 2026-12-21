"""签到插件配置（包入口）。

- model.py：Config 模型与数值归一（`SIGN_*` 环境变量）；
- values.py：解析后的数值常量（基础决斗分数 SCORE_GAIN、图片编辑 credits
  CREDITS_GAIN）。

包内其它模块统一从本包导入配置，不直接依赖具体子模块。
"""

from src.plugins.sign.config.model import plugin_config
from src.plugins.sign.config.values import CREDITS_GAIN, SCORE_GAIN

__all__ = ["CREDITS_GAIN", "SCORE_GAIN", "plugin_config"]
