"""道具组「魔女」的子包入口。

本组围绕“魔女因子”（613 魔女化产生、413 特雷德基姆中和）组织，收录
《魔法少女的魔女审判》设定的魔女道具及附属道具。随着后续拓展至 13 位
魔女，组内按如下约定组织，新增条目无需修改本入口：

- 组级核心：``factor.py`` 注册所有魔女共享的 613 魔女化（获取“魔女因子”）
  与 413 特雷德基姆（中和“魔女因子”与“残骸”）；组内共享的常量与辅助
  函数（魔女因子读取/校验、613 诅咒发放、决斗消息发送）在 ``_common.py``，
  不注册道具，自动加载时跳过。
- 每位魔女占本包下的一个条目：实现简单、没有附属道具时可用单文件模块
  （如 ``margo.py``，664 宝生玛格）；需要按文件拆分实现或带有附属道具时
  使用同名子包。附属道具与对应魔女放在同一子包中：
  - ``arisa/``：666 紫藤亚里沙与附属道具 566 原谅；
  - ``coco/``：669 泽渡可可与附属道具 569 躲藏；
  - ``die/``：659 二阶堂希罗（快照与回溯指令拆分实现）；
  - ``meruru/``：670 冰上梅露露（三条群指令与钩子拆分实现）。
- 子包入口只做装配，内部模块从 core 包或本组内导入；每个道具在其定义
  模块中调用 register_item 完成注册。
- 本入口以与 items/ 加载器相同的 pkgutil 发现规则导入本包下的全部条目
  （跳过下划线开头的共享模块）；单个条目导入失败只记录 warning 并清理
  其已加载子模块，不影响其它魔女条目。

魔女因子、残骸的跨模块共享状态声明（FACTOR_STATE、REMAINS_STATE、
FACTOR_LAYER_LIMIT）仍定义在 core/state_defs.py，供本组与组外道具
（如 125 五谷丰登、044 自刎归天）共同读取。
"""

import importlib
import pkgutil
import sys

from nonebot import logger

# 魔女组条目的统一捕获集合：单个条目的注册错误不影响其它魔女条目
_GROUP_MODULE_ERRORS = (Exception,)


def _purge_failed_module(module_name: str) -> None:
    """清除导入失败的条目及其已加载子模块的 sys.modules 记录。"""
    prefix = f"{module_name}."
    for name in [
        name for name in sys.modules if name == module_name or name.startswith(prefix)
    ]:
        sys.modules.pop(name, None)


def _import_group_entries() -> None:
    """导入本包下的全部条目（单文件魔女与魔女子包，跳过下划线开头的共享模块）。"""
    for module_info in pkgutil.iter_modules(__path__):
        if module_info.name.startswith("_"):
            continue
        module_name = f"{__name__}.{module_info.name}"
        try:
            importlib.import_module(module_name)
        except _GROUP_MODULE_ERRORS as exc:
            _purge_failed_module(module_name)
            logger.warning(f"魔女组条目 {module_name} 加载失败，已忽略：{exc!r}")
            continue
        kind = "子包" if module_info.ispkg else "模块"
        logger.debug(f"已导入魔女组{kind} {module_name}")


_import_group_entries()
