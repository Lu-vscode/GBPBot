"""道具模块的自动发现与导入。

本包（items/）下的每个模块负责注册一件（或一组）道具：模块在导入时
调用 core 包的 register_item 完成注册。新增道具只需在本目录下新建
模块文件（文件名建议使用道具的英文助记名），无需修改其它代码。

单个道具模块导入或注册失败时记录 warning 并忽略该道具，不影响其它
道具与整个插件包的加载；导入结束后输出一条汇总日志（发现/成功/丢失
清单），便于在启动日志里一眼看出是否有道具被静默丢弃。
"""

import importlib
import pkgutil

from nonebot import logger

from src.plugins.item.core import iter_items

# 道具模块加载失败的捕获集合：单个道具的注册错误不影响其它道具
_ITEM_MODULE_ERRORS = (Exception,)


def _import_item_modules() -> tuple[int, list[str]]:
    """导入本包下全部子模块（跳过下划线开头的模块）。

    返回（发现的模块数, 丢失的模块名清单）；单个模块导入或注册失败时
    记录 warning 并忽略该道具。
    """
    discovered = 0
    failures: list[str] = []
    for module_info in pkgutil.iter_modules(__path__):
        if module_info.name.startswith("_"):
            continue
        discovered += 1
        try:
            importlib.import_module(f"{__name__}.{module_info.name}")
        except _ITEM_MODULE_ERRORS as exc:
            logger.warning(
                f"道具模块 {__name__}.{module_info.name} 加载失败，"
                f"已忽略该道具：{exc!r}"
            )
            failures.append(module_info.name)
            continue
        logger.debug(f"已导入道具模块 {__name__}.{module_info.name}")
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
