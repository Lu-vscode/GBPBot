"""补签服务的实现与注册（契约见 _shared/services/sign.py）。

其他插件（如「补签卡」）经服务注册中心调用 SignMakeUpService：记录写入
与奖励发放复用签到本身的流程（见 flow.try_sign），不复制分数判定与道具
抽取，因此补签获得的奖励总是以签到当刻的判定为准。
"""

from src.plugins._shared.services import (
    MakeUpResult,
    SignMakeUpService,
    register_service,
)
from src.plugins.sign.flow import try_sign
from src.plugins.sign.storage import has_record


class _SignMakeUpService(SignMakeUpService):
    """补签服务的实现：其他插件（如「补签卡」）经服务注册中心调用。"""

    async def has_record(self, group_id: int, user_id: int, date: str) -> bool:
        """返回成员是否已有指定日期的签到记录。"""
        return await has_record(group_id, user_id, date)

    async def make_up(
        self, group_id: int, user_id: int, name: str, date: str
    ) -> MakeUpResult:
        """为成员补上指定日期的签到并发放签到奖励（已签到时不算补签）。"""
        result = await try_sign(group_id, user_id, name, date, makeup=True)
        return MakeUpResult(
            signed=result.signed,
            score_gain=result.score_gain,
            granted=result.granted,
            credits_gain=result.credits_gain,
        )


# 补签服务实例：由插件主模块导入本模块时完成注册，供「补签卡」等道具使用
sign_make_up_service = _SignMakeUpService()
register_service(SignMakeUpService, sign_make_up_service)
