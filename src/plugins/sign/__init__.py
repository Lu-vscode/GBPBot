"""签到插件（主模块）。

在群聊中发送 `/sign` 进行每日签到：每人每天在本群可签到一次（以本地
时区的自然日为准，0 点后重置）。签到记录落在数据库表 `gbp_sign_record`，
以 `(群号, 成员 QQ 号, 签到日期)` 唯一约束保证当天只有一条记录（并发
签到由插入冲突判定，不依赖进程内同步段）。

决斗、道具与图片编辑都是可选依赖：签到成功时按各服务是否已注册决定
发放哪些奖励，缺失的服务只跳过对应奖励，不影响签到本身；签到文案由
代码按实际发放的奖励拼接，不再经环境变量配置。每次签到的基础决斗
分数由 SIGN_SCORE 配置（默认 1），图片编辑 credits 由 SIGN_CREDITS
配置（默认 30，图片编辑插件可用时生效）。

与决斗、道具、图片编辑插件的交互通过跨插件服务实现（见
_shared/services/）：签到时惰性 get_service 取用分数服务（基础分数与
道具加成之和）、道具服务（随机道具，签到时经 grant_sign_reward 可被
道具效果改写；黑色诅咒由道具服务在签到文案之后完成信息播报与自动使用）
与图片编辑 credits 服务。

本插件同时对外提供补签服务（SignMakeUpService）：供「补签卡」等道具
为成员补上指定日期的签到。补签写入与签到相同的记录，奖励复用签到
本身的流程，不复制判定逻辑，因此补签获得的奖励始终以签到当刻的判定
为准。

`/sign.record` 可按日期由近到远查看自己的签到记录（含每次获得的道具
编号），以合并转发的聊天记录形式发送：首条为累计次数、最近签到日期与
道具抽取运气（最近至多 1000 次抽取的运气评分与档位），其余节点按页分条。

本插件为包子包结构（由原单文件 sign.py 拆分而来），本模块只负责插件
元数据、依赖声明、服务/指令导入与启动日志：

- config/：配置模型与解析后的数值（model.py、values.py）；
- texts.py：内置文案与签到记录的展示参数；
- models.py：签到记录的数据库模型（gbp_sign_record）；
- storage.py：签到记录的数据库读写原语；
- rewards.py：签到奖励发放（决斗分数、随机道具、图片编辑 credits）与
  结果文案片段拼接；
- flow.py：签到主流程（写入记录 → 发放奖励 → 日志）；
- luck.py：签到道具抽取的运气评分（概率生成函数法计算分布与档位）；
- services.py：补签服务（SignMakeUpService）的实现与注册；
- commands/：`/sign` 与 `/sign.record` 指令（args.py 公共显示名）。
"""

from nonebot import logger
from nonebot.plugin import PluginMetadata, require

require("nonebot_plugin_orm")

from src.plugins.sign import commands, models, services
from src.plugins.sign.config import CREDITS_GAIN, SCORE_GAIN

__plugin_meta__ = PluginMetadata(
    name="签到",
    description=(
        "群聊每日签到，每人每天一次，按已加载的插件发放决斗分数、"
        "随机道具与图片编辑 credits"
    ),
    usage=(
        "/sign：在本群签到（每人每天一次），按已加载的插件发放决斗分数、"
        "随机道具与图片编辑 credits；"
        "/sign.record：以合并转发查看自己的签到记录"
    ),
    type="application",
    supported_adapters={"~onebot.v11"},
)

# commands 与 services 在导入时注册指令与补签服务；models 在导入时完成
# ORM 模型注册
__all__ = ["commands", "models", "services"]

logger.info(
    f"签到已启用，基础决斗分数+{SCORE_GAIN}、图片编辑 credits+{CREDITS_GAIN}；"
    "决斗、道具、图片编辑奖励按对应插件是否加载发放"
)
