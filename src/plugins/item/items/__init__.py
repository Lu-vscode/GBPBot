"""道具模块的自动发现与导入。

本包（items/）下的每个道具模块负责注册一件（或一组）道具：模块在导入时
调用 core 包的 register_item 完成注册。新增道具只需在本目录下新建模块文件
或以 __init__.py 为入口的子包（名称建议使用道具的英文助记名），无需修改
其它代码。

子包形式的道具模块（如 items/worm/）以子包的 __init__.py 为唯一入口：
加载器按发现到的子包名导入入口，不进入子包内部；子包内拆分实现的子模块
（共享状态、单件道具的实现等）由子包入口自行导入，不会被当作独立的道具
模块加载。

单个道具模块（含子包）导入或注册失败时记录 warning 并忽略该道具，不影响
其它道具与整个插件包的加载；子包入口导入失败时，已加载的子模块会从
sys.modules 中清除，避免后续导入拿到半成品子包。导入结束后输出一条汇总
日志（发现/成功/丢失清单），便于在启动日志里一眼看出是否有道具被静默丢弃。
"""

import importlib
import pkgutil
import sys

from nonebot import logger

from src.plugins.item.core import iter_items

# 道具模块加载失败的捕获集合：单个道具的注册错误不影响其它道具
_ITEM_MODULE_ERRORS = (Exception,)


def _purge_failed_module(module_name: str) -> None:
    """清除导入失败的模块及其（子包的）已加载子模块的 sys.modules 记录。"""
    prefix = f"{module_name}."
    for name in [
        name for name in sys.modules if name == module_name or name.startswith(prefix)
    ]:
        sys.modules.pop(name, None)


def _import_item_modules() -> tuple[int, list[str]]:
    """导入本包下全部道具模块（单文件模块与子包，跳过下划线开头的条目）。

    子包只导入其入口 __init__.py，不递归进入子包内部。返回（发现的模块数,
    丢失的模块名清单）；单个模块导入或注册失败时记录 warning 并忽略该道具。
    """
    discovered = 0
    failures: list[str] = []
    for module_info in pkgutil.iter_modules(__path__):
        if module_info.name.startswith("_"):
            continue
        discovered += 1
        module_name = f"{__name__}.{module_info.name}"
        try:
            importlib.import_module(module_name)
        except _ITEM_MODULE_ERRORS as exc:
            _purge_failed_module(module_name)
            logger.warning(f"道具模块 {module_name} 加载失败，已忽略该道具：{exc!r}")
            failures.append(module_info.name)
            continue
        kind = "子包" if module_info.ispkg else "模块"
        logger.debug(f"已导入道具{kind} {module_name}")
    return discovered, failures


_discovered, _failures = _import_item_modules()

# 注册成功数来自注册表：单件道具的注册失败已在上面的循环里忽略，
# 这里给出“发现/成功/已注册件数”的对照，避免道具静默消失
if _failures:
    logger.warning(
        f"道具模块汇总：发现 {_discovered} 个模块，"
        f"成功 {_discovered - len(_failures)} 个，"
        f"已注册道具 {len(iter_items())} 件，丢失 {len(_failures)} 个："
        f"{'、'.join(_failures)}"
    )
else:
    logger.info(
        f"道具模块汇总：发现 {_discovered} 个模块，全部导入成功，"
        f"已注册道具 {len(iter_items())} 件"
    )
