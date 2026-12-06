"""图片编辑插件的存储层（包入口）。"""

from src.plugins.image.storage.credits import add_credits, get_credits, spend_credits
from src.plugins.image.storage.models import ImageCredit

__all__ = ["ImageCredit", "add_credits", "get_credits", "spend_credits"]
