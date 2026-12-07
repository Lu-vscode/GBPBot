"""图片编辑插件（主模块）。

群成员引用一条包含图片的消息并发送 `/image.symmetry`，机器人下载图片、
用 Pillow 做镜像对称处理、压缩到 credits 预算内、经内容审核插件审核后
把结果发回群聊；每次编辑按最终图片大小消耗 credits（1 credit = 100 KB，
另加 6 credits 基础费用），`/image.credits` 查看余额，每日签到获得 credits。

本插件经跨插件服务注册中心（见 _shared/services/）对外提供
ImageCreditsService：签到插件惰性获取该服务发放签到 credits。图片审核经
ImageModerationService 完成，审核不可用或处理失败不扣费。

本插件为包子包结构，本模块只负责插件元数据、依赖声明、服务/指令导入与
启动日志：

- config.py：配置模型与解析结果 SETTINGS；
- texts.py / errors.py：用户文案与预期异常；
- storage/：credits 的数据库模型与读写原语；
- processing/：参数解析、引用下载、对称合成与预算压缩；
- runtime.py：按系统可用内存动态调整的并发限流与按用户锁；
- pipeline.py：下载→处理→压缩→审核→扣费的编排；
- services.py：ImageCreditsService 的实现与注册；
- commands.py：/image.symmetry、/image.credits 与隐藏测试指令 /image.credits.add
  （仅测试群超级用户，不写入用户手册）。
"""

from nonebot import logger
from nonebot.plugin import PluginMetadata, require

require("nonebot_plugin_orm")
# 使用完整模块名：单插件加载（未经 load_from_toml 预先注册插件 ID）时也能解析
require("src.plugins.moderation")

from src.plugins.image.config import SETTINGS
from src.plugins.image.runtime import memory_limiter

__plugin_meta__ = PluginMetadata(
    name="图片编辑",
    description="群聊图片编辑：引用图片进行对称处理，按最终图片大小另加基础费用"
    "消耗 credits",
    usage=(
        "/image.symmetry [<预算>] [l|left [<占比>]] [r|right [<占比>]] "
        "[u|up [<占比>]] [d|down [<占比>]]：引用图片进行对称编辑\n"
        "/image.credits：查看自己在本群的 credits"
    ),
    type="application",
    supported_adapters={"~onebot.v11"},
)

# 导入指令与服务（各模块在导入时完成指令注册、服务注册与模型注册）
from src.plugins.image import commands, services

__all__ = ["commands", "services"]

_available, _limit = memory_limiter.snapshot()
if _available is None:
    logger.info(
        f"图片编辑已启用：默认预算 {SETTINGS.default_budget}；"
        "签到 credits 由 sign 的 SIGN_CREDITS 配置；"
        f"未读取到系统可用内存（非 Linux），使用固定并发上限 {_limit}"
    )
else:
    logger.info(
        f"图片编辑已启用：默认预算 {SETTINGS.default_budget}；"
        "签到 credits 由 sign 的 SIGN_CREDITS 配置；"
        f"可用内存 {_available} MB，并发上限 {_limit}/{SETTINGS.max_concurrency}"
        f"（预留 {SETTINGS.memory_reserve_mb} MB，"
        f"单任务 {SETTINGS.memory_per_task_mb} MB）"
    )
