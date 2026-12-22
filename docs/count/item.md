# 道具数量统计

<!-- 致 agent：开发道具（src/plugins/item/items/ 下的模块）时必须同步维护本文件，
     新增、移除道具或修改道具品质、分类后更新下方全部统计表与明细表。 -->

本文件统计道具系统中现存的全部道具，数据来源为 `src/plugins/item/items/`
下各模块经 `register_item` 注册的道具定义（框架见 `src/plugins/item/core/`：
定义与注册表在 `core/definition.py`、`core/registry.py`）。

## 维护约定

- 新增、移除道具或修改道具品质 / 分类后，同步更新本文件的统计表与明细表。
- 核对方式：对照各道具模块中 `register_item` 的调用逐件核对，或与启动日志中
  的"道具已注册"记录比对。
- 明细表中的定义模块为相对链接，道具模块重命名或移动后须同步更新对应链接。

## 总览

- 道具总数：79

## 品质统计

| 品质 | 道具数 |
| --- | ---: |
| 金色传说 | 8 |
| 紫色史诗 | 9 |
| 蓝色稀有 | 10 |
| 绿色精良 | 14 |
| 白色普通 | 12 |
| 灰色垃圾 | 18 |
| 黑色诅咒 | 8 |
| 合计 | 79 |

注：黑色诅咒品质与诅咒型分类在框架中互为充要条件，黑色诅咒道具均为诅咒型
（定义中可省略 kind，由品质派生）。

## 分类统计

| 分类 | 道具数 |
| --- | ---: |
| 消耗型 | 16 |
| 可选型 | 20 |
| 诅咒型 | 8 |
| 复合型 | 16 |
| 耐久型 | 1 |
| Buff型 | 12 |
| 永久型 | 6 |
| 合计 | 79 |

## 道具明细

按编号升序；定义模块位于 `src/plugins/item/items/` 下，模块名可点击跳转到源码。

| 编号 | 名称 | 品质 | 分类 | 定义模块 |
| --- | --- | --- | --- | --- |
| 000 | 归零者 | 金色传说 | 永久型 | [zero.py](../../src/plugins/item/items/zero.py) |
| 002 | 篡天 | 金色传说 | 可选型 | [rule.py](../../src/plugins/item/items/rule.py) |
| 025 | 先验卜辞 | 紫色史诗 | 复合型 | [prophecy.py](../../src/plugins/item/items/prophecy.py) |
| 044 | 自刎归天 | 灰色垃圾 | 消耗型 | [negative.py](../../src/plugins/item/items/negative.py) |
| 060 | 一次性纸箱 | 白色普通 | 永久型 | [carton.py](../../src/plugins/item/items/carton.py) |
| 094 | 庸夫之怒 | 灰色垃圾 | 消耗型 | [wrath.py](../../src/plugins/item/items/wrath.py) |
| 095 | 天子之怒 | 紫色史诗 | 复合型 | [wrath.py](../../src/plugins/item/items/wrath.py) |
| 096 | 布衣之怒 | 白色普通 | 可选型 | [wrath.py](../../src/plugins/item/items/wrath.py) |
| 100 | 复制（金） | 金色传说 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 101 | 复制（紫） | 紫色史诗 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 102 | 复制（蓝） | 蓝色稀有 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 103 | 复制（绿） | 绿色精良 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 104 | 复制（白） | 白色普通 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 105 | 复制（灰） | 灰色垃圾 | 可选型 | [copy.py](../../src/plugins/item/items/copy.py) |
| 106 | 反转 | 紫色史诗 | 可选型 | [negative.py](../../src/plugins/item/items/negative.py) |
| 107 | 涅槃 | 蓝色稀有 | 消耗型 | [negative.py](../../src/plugins/item/items/negative.py) |
| 108 | 挑衅 | 绿色精良 | 可选型 | [provoke.py](../../src/plugins/item/items/provoke.py) |
| 109 | 低级抽奖券 | 灰色垃圾 | 消耗型 | [lottery.py](../../src/plugins/item/items/lottery.py) |
| 110 | -1 | 黑色诅咒 | 诅咒型 | [minus_one.py](../../src/plugins/item/items/minus_one.py) |
| 111 | +1 | 灰色垃圾 | 消耗型 | [plus_one.py](../../src/plugins/item/items/plus_one.py) |
| 112 | 中级抽奖券 | 白色普通 | 消耗型 | [lottery.py](../../src/plugins/item/items/lottery.py) |
| 113 | 高级抽奖券 | 绿色精良 | 消耗型 | [lottery.py](../../src/plugins/item/items/lottery.py) |
| 114 | 被诅咒的抽奖券 | 黑色诅咒 | 诅咒型 | [lottery.py](../../src/plugins/item/items/lottery.py) |
| 115 | 分裂（白） | 白色普通 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 116 | 分裂（绿） | 绿色精良 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 117 | 分裂（蓝） | 蓝色稀有 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 118 | 分裂（紫） | 紫色史诗 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 119 | 分裂（金） | 金色传说 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 120 | 减半 | 灰色垃圾 | 可选型 | [double.py](../../src/plugins/item/items/double.py) |
| 121 | 原始力量 | 绿色精良 | Buff型 | [gesture.py](../../src/plugins/item/items/gesture.py) |
| 122 | 剪刀手 | 绿色精良 | Buff型 | [gesture.py](../../src/plugins/item/items/gesture.py) |
| 123 | 以柔克刚 | 绿色精良 | Buff型 | [gesture.py](../../src/plugins/item/items/gesture.py) |
| 124 | 平胜 | 绿色精良 | Buff型 | [gesture.py](../../src/plugins/item/items/gesture.py) |
| 125 | 五谷丰登 | 白色普通 | 消耗型 | [harvest.py](../../src/plugins/item/items/harvest.py) |
| 126 | 分裂（灰） | 灰色垃圾 | 消耗型 | [fission.py](../../src/plugins/item/items/fission.py) |
| 127 | 强塞 | 灰色垃圾 | 可选型 | [foist.py](../../src/plugins/item/items/foist.py) |
| 128 | 投降 | 灰色垃圾 | 复合型 | [surrender.py](../../src/plugins/item/items/surrender.py) |
| 130 | 识之律者 | 蓝色稀有 | 复合型 | [rename.py](../../src/plugins/item/items/rename.py) |
| 131 | 存档 | 紫色史诗 | 永久型 | [checkpoint.py](../../src/plugins/item/items/checkpoint.py) |
| 132 | 保险（灰） | 灰色垃圾 | 复合型 | [insurance.py](../../src/plugins/item/items/insurance.py) |
| 133 | 保险（白） | 白色普通 | 复合型 | [insurance.py](../../src/plugins/item/items/insurance.py) |
| 134 | 保险（绿） | 绿色精良 | 复合型 | [insurance.py](../../src/plugins/item/items/insurance.py) |
| 135 | 保险（蓝） | 蓝色稀有 | 复合型 | [insurance.py](../../src/plugins/item/items/insurance.py) |
| 136 | 保险（紫） | 紫色史诗 | 复合型 | [insurance.py](../../src/plugins/item/items/insurance.py) |
| 184 | 储蓄罐 | 绿色精良 | Buff型 | [save.py](../../src/plugins/item/items/save.py) |
| 200 | 加倍 | 白色普通 | 可选型 | [double.py](../../src/plugins/item/items/double.py) |
| 201 | 无菌王 | 黑色诅咒 | 诅咒型 | [sterilize.py](../../src/plugins/item/items/sterilize.py) |
| 250 | 挑戰數學有趣的難題 | 黑色诅咒 | 诅咒型 | [math.py](../../src/plugins/item/items/math.py) |
| 251 | 華為手錶 | 灰色垃圾 | 耐久型 | [math.py](../../src/plugins/item/items/math.py) |
| 314 | 衔尾蛇 | 金色传说 | Buff型 | [ouroboros.py](../../src/plugins/item/items/ouroboros.py) |
| 325 | 复得之轮 | 金色传说 | 复合型 | [regain.py](../../src/plugins/item/items/regain.py) |
| 400 | 超级加倍 | 绿色精良 | 可选型 | [double.py](../../src/plugins/item/items/double.py) |
| 404 | Not Found | 黑色诅咒 | 诅咒型 | [not_found.py](../../src/plugins/item/items/not_found.py) |
| 406 | 无懈可击 | 绿色精良 | Buff型 | [invulnerable.py](../../src/plugins/item/items/invulnerable.py) |
| 411 | +1 | 蓝色稀有 | 永久型 | [plus_one_permanent.py](../../src/plugins/item/items/plus_one_permanent.py) |
| 413 | 特雷德基姆 | 灰色垃圾 | 消耗型 | [witch.py](../../src/plugins/item/items/witch.py) |
| 444 | 阎王 | 蓝色稀有 | 可选型 | [negative.py](../../src/plugins/item/items/negative.py) |
| 566 | 原谅 | 灰色垃圾 | 可选型 | [forgive.py](../../src/plugins/item/items/forgive.py) |
| 569 | 躲藏 | 白色普通 | Buff型 | [coco.py](../../src/plugins/item/items/coco.py) |
| 613 | 魔女化 | 黑色诅咒 | 诅咒型 | [witch.py](../../src/plugins/item/items/witch.py) |
| 659 | 二阶堂希罗 | 金色传说 | Buff型 | [die.py](../../src/plugins/item/items/die.py) |
| 664 | 宝生玛格 | 绿色精良 | 复合型 | [margo.py](../../src/plugins/item/items/margo.py) |
| 666 | 紫藤亚里沙 | 紫色史诗 | 复合型 | [arisa.py](../../src/plugins/item/items/arisa.py) |
| 669 | 泽渡可可 | 绿色精良 | Buff型 | [coco.py](../../src/plugins/item/items/coco.py) |
| 670 | 冰上梅露露 | 金色传说 | 永久型 | [meruru.py](../../src/plugins/item/items/meruru.py) |
| 677 | 区从天降 | 白色普通 | 消耗型 | [worm.py](../../src/plugins/item/items/worm.py) |
| 678 | ！？区区？！ | 黑色诅咒 | 诅咒型 | [worm.py](../../src/plugins/item/items/worm.py) |
| 679 | 狂区之怒 | 灰色垃圾 | 可选型 | [worm.py](../../src/plugins/item/items/worm.py) |
| 680 | 化区成龙 | 灰色垃圾 | 永久型 | [worm.py](../../src/plugins/item/items/worm.py) |
| 711 | 隔断 | 灰色垃圾 | 复合型 | [partition.py](../../src/plugins/item/items/partition.py) |
| 712 | 强运 | 蓝色稀有 | Buff型 | [luck.py](../../src/plugins/item/items/luck.py) |
| 714 | 夺心魄 | 紫色史诗 | 可选型 | [control.py](../../src/plugins/item/items/control.py) |
| 720 | 魂迁 | 蓝色稀有 | 可选型 | [switch.py](../../src/plugins/item/items/switch.py) |
| 722 | 晨昏颠倒 | 灰色垃圾 | 复合型 | [time_zone.py](../../src/plugins/item/items/time_zone.py) |
| 723 | 坚如磐石 | 灰色垃圾 | Buff型 | [stone.py](../../src/plugins/item/items/stone.py) |
| 886 | 逃之夭夭 | 蓝色稀有 | 复合型 | [flee.py](../../src/plugins/item/items/flee.py) |
| 924 | 击鼓传花 | 白色普通 | 复合型 | [bubble.py](../../src/plugins/item/items/bubble.py) |
| 925 | 烫手山芋 | 黑色诅咒 | 诅咒型 | [bubble.py](../../src/plugins/item/items/bubble.py) |
| 996 | 补签卡 | 白色普通 | 可选型 | [make_up_sign_in.py](../../src/plugins/item/items/make_up_sign_in.py) |
