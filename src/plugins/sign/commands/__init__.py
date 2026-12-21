"""签到指令（包入口）：导入各指令模块即完成命令注册。

- args.py：发送者的群内显示名；
- sign.py：`/sign` 每日签到（按已加载的插件发放奖励）；
- record.py：`/sign.record` 查看自己的签到记录（合并转发）。

各指令模块在导入时创建 matcher；插件主模块导入本包即完成全部注册。
"""

from src.plugins.sign.commands import args, record, sign

__all__ = ["args", "record", "sign"]
