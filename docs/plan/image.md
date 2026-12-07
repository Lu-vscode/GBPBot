# 图片编辑插件（image）· 实现设计文档

> 依据：`docs/design/image.md`（用户明确要求按该文档开发）。
> 本文档由 agent 编写，是本次实现（image 插件包 + credits 跨插件服务 + 签到集成 + 运维 CLI）的完整设计记录，供审核后执行；设计文档未明确、由本次实现决定的细节均记录在此。

## 1. 背景与目标

在群聊中提供图片编辑服务：用户引用一条包含图片的消息并发送 `/image.symmetry`，机器人下载图片、用 Pillow 做镜像对称处理、压缩到 credits 预算内、经 moderation 插件审核后把结果发回群聊。每次编辑按最终图片大小消耗用户持有的 credits（1 credit = 100 KB），credits 按群聊-用户隔离保存在 SQLite 中，每日签到获得 10 credits，`/image.credits` 查看余额。

初版只实现对称编辑（nonebot-plugin-image-symmetry 的升级版），但框架按“可继续扩展编辑功能”的方式组织：参数解析、图片处理、压缩、审核、计费、发送各自独立，后续新增编辑指令时复用同一条流水线。

## 2. 已确认的关键决策

| # | 问题 | 决策 |
| --- | --- | --- |
| D1 | 输出是否保留源区域之外的原图 | **不保留**：输出只含源区域及其镜像副本，源区域之外的原图内容全部丢弃；画布尺寸 = 源区域 + 副本的包围盒（单方向 2×区域、双方向 2×2 区域），不裁切副本、不限制占比（用户已确认） |
| D2 | 预算超过持有余额时如何处理 | **直接报错**：预算（含默认 10）大于持有 credits 时终止并提示；要求用户显式指定不超过余额的预算（用户已确认） |
| D3 | 签到获得 credits 是否写进签到文案 | **代码内拼接**：签到文案由 sign 按实际发放的奖励拼接，credits 片段仅在发放成功时追加；文案不再经 env 配置（用户已确认显示，后续改为字符串拼接） |
| D4 | 输出图片格式 | **有透明通道用 PNG，否则用 JPEG**；PNG 保留 alpha，JPEG 质量 85、渐进式；只处理静态图片，动图按 D12 拒绝（用户已确认格式） |
| D5 | 1 credit 对应多少字节 | **100 KiB = 102 400 字节**（与 moderation 默认 10 MiB 上限对齐：100 credits ≈ 9.77 MiB） |
| D6 | credits 按什么大小计算 | **送审的最终图片字节数**（压缩后）；消耗 = `max(1, ceil(字节数 / 102400))` |
| D7 | 何时扣费 | 审核通过或审核拦截后扣费；审核不可用、下载/处理失败不扣费；图片发送失败时尽力退回本次消耗 |
| D8 | credits 服务由谁提供、sign 如何依赖 | **image 插件**提供 `ImageCreditsService`；sign 对 duel/item/image 均为可选依赖，每次签到惰性 `get_service`，缺失/失败时跳过对应奖励；credits 数量由 sign 的 `SIGN_CREDITS` 配置持有 |
| D9 | 图片如何发送 | 以 `MessageSegment.image(bytes)` 转 base64 经 `send_group_msg` 发送；不使用 localstore 临时文件（NapCat 在 Docker 内，宿主临时路径不可见） |
| D10 | 图片处理如何避免阻塞/撑爆 2 GiB 服务器 | Pillow 处理全部 `asyncio.to_thread`；全局并发按系统可用内存动态调整（上限 3，内存紧张时降到 1 或拒绝）；限制下载字节、输入像素、输出像素；按用户串行化 |
| D11 | 输出画布是否需要空白填充 | **不需要**：画布只由源区域与镜像副本铺满（单方向 2 块、双方向 4 块），没有原图其余部分，也没有空白区 |
| D12 | 动图与 EXIF | **拒绝动图**（GIF/WebP/APNG 等多帧图，`n_frames > 1`），提示仅支持静态图片且不扣费；处理前按 EXIF Orientation 转正，避免手机照片方向错误 |
| D13 | 生产环境如何调整 credits | 新增 `scripts/data/edit credits` 子命令（get/list/add/set/del），遵守“生产数据只能经数据编辑 CLI 修改”的项目约定 |
| D14 | 是否新增常驻测试 | 不新增 `tests/` 常驻用例；按开发规范写一次性临时验证脚本，验证后连同临时数据删除 |
| D15 | 插件依赖方向 | image 只 require moderation；image 不 require item/duel/sign；sign 不 require duel/item/image，全部惰性 `get_service`；996 补签卡在 item 内 `require("src.plugins.sign")` + `require_service(SignMakeUpService)` 形成硬依赖 |
| D16 | 测试群与 credits 增加指令 | `ITEM_TEST_GROUPS` 改为共享 `TEST_GROUPS`（`_shared/config/test_groups.py`）；新增隐藏 `/image.credits.add`，仅 SUPERUSER 在测试群可用，条件不符/参数非法静默失败，不写入 README/help_manual |

## 3. 总体架构

```
src/plugins/
├── _shared/
│   ├── config/
│   │   └── test_groups.py         # 新增：共享 TEST_GROUPS（测试群群号）
│   ├── onebot/
│   │   ├── messaging.py           # 修改：新增 send_group_image
│   │   └── __init__.py            # 修改：导出 send_group_image
│   └── services/
│       ├── image.py               # 新增：ImageCreditsService 契约
│       └── __init__.py            # 修改：汇总导出
├── image/                         # 新增：图片编辑插件包
│   ├── __init__.py                # 插件元数据、require、服务注册、启动日志
│   ├── config.py                  # IMAGE_* 配置模型与解析结果 SETTINGS
│   ├── texts.py                   # 全部用户可见文案与格式化函数
│   ├── errors.py                  # 预期异常类型（ImageEditError 及子类）
│   ├── runtime.py                 # 自适应内存限流 + 按用户锁
│   ├── storage/
│   │   ├── __init__.py
│   │   ├── models.py              # ImageCredit（gbp_image_credit）
│   │   └── credits.py             # get/add/spend 原子读写
│   ├── processing/
│   │   ├── __init__.py
│   │   ├── params.py              # /image.symmetry 参数解析（纯函数）
│   │   ├── download.py            # 引用消息解析、图片段提取与下载
│   │   ├── symmetry.py            # 对称区域计算与 Pillow 合成（纯函数）
│   │   └── compress.py            # 透明判断、格式选择、预算压缩（纯函数）
│   ├── pipeline.py                # 下载→处理→压缩→审核→扣费的编排
│   ├── services.py                # ImageCreditsService 实现与注册
│   └── commands.py                # /image.symmetry、/image.credits
├── sign.py                        # 修改：签到发放 credits、文案、补签结果
└── item/items/make_up_sign_in.py  # 修改：硬依赖 sign + 拼接文案

scripts/data/edit/
├── __main__.py                    # 修改：注册 credits 子命令
└── _image_credits.py              # 新增：gbp_image_credit 的运维读写

migrations/versions/<rev>_add_image_credits.py  # 新增：建表迁移
```

包内依赖方向单向：`config/texts → storage/processing → services/pipeline → commands → __init__`；`processing/` 只做纯函数（Pillow 除外），不导入 storage/services；`__init__.py` 只做装配。

插件加载依赖：

- `image`：`require("nonebot_plugin_orm")`、`require("moderation")`，导入期 `require_service(ImageModerationService)`；
- `sign`：不 require duel/item/image，每次签到用 `get_service` 惰性取用各服务；缺失的服务只跳过对应奖励，签到其余流程照常；
- `image` 不 require sign/item/duel；996 补签卡所在的 item 插件在 `make_up_sign_in.py` 导入期 `require("src.plugins.sign")` + `require_service(SignMakeUpService)`，对 sign 形成硬依赖。

## 4. 跨插件服务：ImageCreditsService

契约放在 `src/plugins/_shared/services/image.py`，由 `_shared/services/__init__.py` 汇总导出：

```python
@runtime_checkable
class ImageCreditsService(Protocol):
    async def get_balance(self, group_id: int, user_id: int) -> int:
        """返回成员在本群持有的 credits；无记录时返回 0。"""
        ...

    async def add_credits(self, group_id: int, user_id: int, amount: int) -> int:
        """增加 credits 并返回增加后的余额。

        amount 必须为正整数；超出部分不清零、不设上限。
        """
        ...

    async def spend_credits(self, group_id: int, user_id: int, amount: int) -> bool:
        """原子扣除 credits，余额不足时不扣除并返回 False。"""
        ...
```

- 实现位于 `image/services.py`，插件加载时 `register_service(ImageCreditsService, _ImageCreditsService())`。
- sign 侧只调用 `add_credits`（数量由 sign 的 `SIGN_CREDITS` 配置）；图片编辑流程内部直接调用 `storage/credits.py` 的 `spend_credits`（语义与契约一致）。
- 所有方法均按 `(group_id, user_id)` 隔离；无记录一律视为 0，不要求先建行。

## 5. 数据与存储

### 5.1 表结构

由 nonebot-plugin-orm 管理，落在 `data/nonebot_plugin_orm/db.sqlite3`：

```sql
CREATE TABLE gbp_image_credit (
    group_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    credits  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (group_id, user_id),
    CONSTRAINT ck_gbp_image_credit_credits CHECK (credits >= 0)
);
```

模型 `ImageCredit` 定义在 `image/storage/models.py`（类名避免与未来的业务值对象重名），表名统一 `gbp_` 前缀。

### 5.2 读写原语（`image/storage/credits.py`）

- `get_credits(group_id, user_id) -> int`：单条 `SELECT`，无记录返回 0。
- `add_credits(group_id, user_id, amount) -> int`：`INSERT ... ON CONFLICT (group_id, user_id) DO UPDATE SET credits = credits + excluded.credits`，同一事务内读回余额；用于签到发放与运维 CLI 之外的服务调用。
- `spend_credits(group_id, user_id, amount) -> bool`：
  `UPDATE gbp_image_credit SET credits = credits - :amount WHERE group_id = :g AND user_id = :u AND credits >= :amount`；
  `rowcount == 0` 表示余额不足（含无记录），不产生任何扣减。
- 每个函数自开事务（`async with get_session() as session, session.begin():`）；没有“调用方已开事务”的第二种形态，避免半开半闭。
- 余额为 0 时保留行（不删除），便于运维查看与后续累加；`CHECK` 约束兜底下推数据库。

### 5.3 迁移

- 生成：`python -m scripts.data.orm revision -m "add image credits"`（默认 autogenerate；先确保当前库在 `68117ac7adf9 (head)`，否则会混入无关差异）。
- 检查生成的 revision 只包含 `gbp_image_credit` 建表与检查约束，手工确认后保留；`revision`/`check` 会按 `pyproject.toml` 加载全部插件以扫描模型。
- 开发验证一律用临时库（`SQLALCHEMY_DATABASE_URL` 指向 `tempfile.mkdtemp()`），先 `upgrade head` 再加载插件；不写工作区 `data/`，不触碰 `data/prod`。
- 生产升级流程（由用户执行）：停服 → `pip install -e .`（新增 Pillow）→ `python -m scripts.data.orm upgrade head` → 启服。

## 6. 指令与参数

### 6.1 `/image.symmetry`

```
/image.symmetry [<credits预算>] [l|left [<占比>]] [r|right [<占比>]] [u|up [<占比>]] [d|down [<占比>]]
```

解析规则（`processing/params.py`，纯函数，返回 `SymmetryRequest` 或抛 `UsageError`）：

1. 以空白切分参数（兼容中文全角空格）；第一项若为数字（含正负号、小数等数字写法），一律按 credits 预算解析，不是 1~100 的整数时报预算错误；否则视为方向。
2. 预算：默认 10；必须是 1~100 的正整数；大于持有余额时报错（见 §8.2）；预算只允许写在最前。
3. 方向：`l`/`left` 左、`r`/`right` 右、`u`/`up` 上、`d`/`down` 下，大小写不敏感；同一方向重复、`l` 与 `r` 同时出现、`u` 与 `d` 同时出现均报用法错误。
4. 方向后若紧跟一个可解析的数字，作为该方向占比；否则占比默认 0.5。占比范围为 `(0, 1]`，`0`、负数、`NaN`、无穷大、非数字均报错。
5. 未指定任何方向时等价于 `l 0.5`（左半边镜像到右侧）。
6. 最多两个方向（一横一纵）；其余情况均为用法错误。
7. 参数顺序除预算必须在最前外不限制方向顺序，如 `l 0.3 d 0.2` 与 `d 0.2 l 0.3` 等价。

方向的语义是“**源区域在哪一侧**，镜像贴到相反一侧”：

- `l`：取左侧区域，左右镜像后贴在其右侧；
- `r`：取右侧区域，左右镜像后贴在其左侧；
- `u`：取上方区域，上下镜像后贴在其下方；
- `d`：取下方区域，上下镜像后贴在其上方；
- 同时给横纵方向时，源区域是两者的交集（角区域），并额外生成“横纵都镜像”的第三份副本。

### 6.2 `/image.credits`

仅群聊可用，无参数；回复当前 credits 与获取方式，引用触发消息。文案见 §6.4。

### 6.3 用法与错误文案（`texts.py`）

| 场景 | 文案 |
| --- | --- |
| 通用用法 | `用法：/image.symmetry [<预算>] [l|left [<占比>]] [r|right [<占比>]] [u|up [<占比>]] [d|down [<占比>]]，需引用一条包含图片的消息。` |
| 预算非正整数 | `credits 预算必须是 1~100 的正整数。` |
| 预算超过上限 | `credits 预算最大为 100。` |
| 预算超过余额（余额 > 0） | `credits 预算 <预算> 超过你持有的 <余额> credits。可发送 /sign 签到获取，或指定不超过 <余额> 的预算。` |
| 预算超过余额（余额 = 0） | `你当前没有 credits，发送 /sign 签到可获得 credits。` |
| 横方向冲突 | `l|left 与 r|right 互斥，只能选择一个。` |
| 纵方向冲突 | `u|up 与 d|down 互斥，只能选择一个。` |
| 方向重复 | `方向 <方向> 重复指定。` |
| 占比非法 | `占比必须是 (0,1] 之间的小数，如 0.5。` |
| 未知参数 | `无法识别的参数 <参数>。` + 通用用法 |
| 未引用消息 | `请引用一条包含图片的消息，再发送本指令。` |
| 引用消息无图片 | `引用的消息中没有图片。` |
| 下载失败 | `下载图片失败，本次未消耗 credits，请稍后再试。` |
| 格式不支持/损坏 | `无法处理这张图片（支持 PNG、JPEG、GIF、WebP、BMP），本次未消耗 credits。` |
| 动图 | `暂不支持动图，请发送静态图片。本次未消耗 credits。` |
| 图片过大 | `图片过大（超过 <上限> MiB），本次未消耗 credits。` |
| 无法压进预算 | `图片无法压缩到 <预算> credits 的预算内，请提高预算。` |
| 审核不可用 | `内容审核暂不可用，本次未消耗 credits，请稍后再试。` |
| 审核不通过 | `图片未通过内容审核（类别：<类别>；理由：<理由>）。本次消耗 <消耗> credits。`（类别/理由为空时省略对应部分） |
| 扣费时余额不足 | `credits 不足，本次未发送图片。` |
| 内存繁忙 | `当前图片处理繁忙（服务器内存紧张），请稍后再试，本次未消耗 credits。` |
| 未知处理失败 | `图片处理失败，本次未消耗 credits，请稍后再试。` |

成功时发送“引用 + 图片”，并在同一消息中附带“本次消耗 N credits，当前剩余 M credits。”（读取余额失败时只提示消耗）；与设计文档“直接发送图片”相比仅多一行消耗提示。

### 6.4 `/image.credits` 文案

```
你当前拥有 <credits> credits（1 credit = 100 KB）。
发送 /image.symmetry 引用图片进行对称编辑；每日签到可获得 credits。
```

### 6.5 隐藏测试指令 `/image.credits.add`

仅 SUPERUSER 在共享配置 `TEST_GROUPS` 中可用；参数为一个正整数，增加自己的 credits。条件不符（非超级用户/非测试群）或参数非法时静默返回、不发送任何消息；成功回复“已增加 N credits，当前 M credits。”。不写入 README/help_manual，也不出现在插件元数据 usage 中。

## 7. 图片处理

### 7.1 引用消息与下载（`processing/download.py`）

1. 优先取 `event.reply.message`；为空时从消息段中找 `reply` 段，用 `get_msg` 重新拉取被引用消息（与 `react.py` 的补偿逻辑一致）。
2. 取被引用消息中**第一张** `image` 段；没有则提示“没有图片”。
3. 下载优先级：
   - 图片段的 `url`（仅允许 `http`/`https`）：`httpx.AsyncClient(follow_redirects=True, timeout=IMAGE_DOWNLOAD_TIMEOUT)` 流式下载，先看 `Content-Length`，再边读边累计，超过 `IMAGE_MAX_DOWNLOAD_BYTES` 立即中止；
   - 没有 `url` 时调用 `bot.call_api("get_image", file=file)`，只有返回路径在宿主可读时才读取（NapCat 在 Docker 中时该路径通常不可读，此时按下载失败处理并记日志）。
4. 全程内存中处理，不落盘、不建 localstore 临时目录；下载失败、HTTP 非 2xx、超限分别给出对应文案。

### 7.2 解码与预处理

在 `asyncio.to_thread` 中执行：

- `Image.open(BytesIO(data))` 后先检查 `is_animated` / `n_frames`：多帧图（GIF、WebP、APNG 等）直接拒绝，提示仅支持静态图片（不扣费）；再 `seek(0)` → `load()`；捕获 `UnidentifiedImageError`、`OSError`、`DecompressionBombError`；
- `ImageOps.exif_transpose` 转正；只处理静态图片，单帧 GIF/WebP 可以正常处理；
- 透明判断：模式为 `RGBA`/`LA`，或 `P` 模式且 `img.info` 含 `transparency` → 视为有透明通道，统一转 `RGBA`；否则转 `RGB`；
- 输入像素超过 `IMAGE_MAX_INPUT_PIXELS`（默认 16 MP）时先等比缩小到该上限；
- 单边或总像素超过硬上限（`2 × IMAGE_MAX_INPUT_PIXELS`，默认 32 MP）直接拒绝（防解压炸弹与内存尖峰），不扣费；
- 设置 `Image.MAX_IMAGE_PIXELS` 为同一硬上限，作为 Pillow 自身的兜底。

### 7.3 对称算法（`processing/symmetry.py`）

设原图宽高为 `w`、`h`，横/纵占比为 `ratio_h`、`ratio_v`（未指定方向时按 `l 0.5` 处理）。**输出只包含源区域及其镜像副本，源区域之外的原图内容全部丢弃**；源区域本身作为镜像基准保留。

- 源区域（从原图中裁出）：
  - 横：`rw = max(1, int(w * ratio_h))`；`l` 时 `x0 = 0`，`r` 时 `x0 = w - rw`；
  - 纵：`rh_px = max(1, int(h * ratio_v))`；`u` 时 `y0 = 0`，`d` 时 `y0 = h - rh_px`；
  - 只有横方向时 `y0 = 0`、`rh_px = h`；只有纵方向时 `x0 = 0`、`rw = w`；
  - 无方向：要求 `w >= 2`，`rw = w // 2`（向下取整）、`rh_px = h`、`x0 = y0 = 0`，按 `l` 处理；`w < 2` 时报“图片尺寸太小”。只有显式方向才用 `max(1, ...)` 保证区域至少 1 像素。
- 输出画布尺寸（只由源区域与副本组成）：
  - 只有横方向：`out_w = 2*rw`，`out_h = rh_px`（即原图高）；
  - 只有纵方向：`out_w = rw`（即原图宽），`out_h = 2*rh_px`；
  - 横纵都有：`out_w = 2*rw`，`out_h = 2*rh_px`；
  - 无方向按“只有横方向”处理。
- 铺放位置（画布坐标；`l`/`u` 时源区域在左上，`r`/`d` 时源区域在右下）：
  - 只有横方向：`l` → 源在 `(0,0)`、横副本在 `(rw,0)`；`r` → 横副本在 `(0,0)`、源在 `(rw,0)`；
  - 只有纵方向：`u` → 源在 `(0,0)`、纵副本在 `(0,rh_px)`；`d` → 纵副本在 `(0,0)`、源在 `(0,rh_px)`；
  - 横纵都有：源区域在对角角落，横副本、纵副本、横纵副本填满其余三个象限：
    - `l+u`：源左上、横副本右上、纵副本左下、横纵副本右下；
    - `l+d`：源左下、横副本右下、纵副本左上、横纵副本右上；
    - `r+u`：源右上、横副本左上、纵副本右下、横纵副本左下；
    - `r+d`：源右下、横副本左下、纵副本右上、横纵副本左上。
- 画布大小正好等于“源区域 + 副本”的包围盒，两块/四块区域无缝铺满，**没有空白区，不需要背景填充**；源区域之外的原图内容（如 `l 0.6` 时原图右侧 0.4 宽）直接丢弃。
- 整数与边界：
  - 占比按 `int()` 向下取整，至少 1 像素；
  - 奇数尺寸不做特殊补齐：无方向时输出宽 = `2*(w//2)`，如 5 像素宽输出 4 像素；
  - 输出任一边超过 65500 像素时按比例缩小源区域（JPEG 的 65535 限制），保持效果；
  - 处理后的图片像素超过 `IMAGE_MAX_OUTPUT_PIXELS`（默认 24 MP）时，先按 `sqrt(上限/预计输出像素)` 缩小源图再裁切/对称，保证结果不超过上限。
- 示例：
  - 无参数：源为左半边（`w//2` × h），输出 = 左半边 + 其镜像，宽 `2*(w//2)`、高 h；原图右半边丢弃；
  - `l 0.6`：源为左侧 0.6 宽 × 全高，输出 = 源 + 其左右镜像，宽 1.2 倍、高不变；原图右侧 0.4 宽丢弃；
  - `r 0.6`：源为右侧 0.6 宽 × 全高，输出 = 其左右镜像 + 源，宽 1.2 倍、高不变；原图左侧 0.4 宽丢弃；
  - `u 0.3`：源为上方 0.3 高 × 全宽，输出 = 源 + 其上下镜像，高 0.6 倍、宽不变；原图下方 0.7 高丢弃；
  - `d 0.2`：源为下方 0.2 高 × 全宽，输出 = 其上下镜像 + 源，高 0.4 倍、宽不变；原图上方 0.8 高丢弃；
  - `l 0.6 d 0.2`：源为左下 0.6×0.2，输出 = 源 + 右/上/右上三份副本，宽 1.2 倍、高 0.4 倍；原图其余部分丢弃。

### 7.4 格式选择与预算压缩（`processing/compress.py`）

- 格式：有透明通道 → PNG（`compress_level=6`）；否则 → JPEG（`quality=IMAGE_JPEG_QUALITY` 默认 85、`progressive=True`）。
- 预算字节：`budget_bytes = budget * 102400`。
- 压缩流程（在 `asyncio.to_thread` 中执行）：
  1. 先按当前尺寸编码；`len(data) <= budget_bytes` 则直接返回；
  2. 否则在缩放比例 `[0.01, 1.0]` 上二分查找（约 8 次编码），每次等比缩小后重新编码，记录“满足预算的最大候选”；
  3. PNG 体积对尺寸不严格单调，二分结果以“实际编码验证通过”为准；
  4. 最小缩放到总像素约 64（8×8）；仍超预算则报“无法压缩到预算内”，不扣费；
  5. 最终编码结果的字节数即计费依据，`cost = max(1, ceil(len / 102400))`，并断言 `cost <= budget`。
- 质量参数固定为配置值；预算只影响尺寸，不会为了花掉预算而提高质量。JPEG 编码前统一 `convert("RGB")`，PNG 保留 `RGBA`。
- 压缩与编码都会丢弃 EXIF、ICC 等元数据（Pillow 默认不写入），避免体积与隐私问题。

## 8. 命令流程与计费

### 8.1 流程顺序

`commands.py` 的 `/image.symmetry` handler：

1. 解析参数（`UsageError` → 回复用法，不进入后续流程）。
2. 取得群号、成员 QQ 号、显示名；读取余额，若 `budget > balance` → 回复提示（不扣费）。
3. 进入 `user_lock(group_id, user_id)` 与自适应内存限流 `memory_slot()`（先用户锁、后内存槽）：
   - 等待内存槽超过 `IMAGE_MEMORY_WAIT_TIMEOUT` → 回复“内存繁忙”文案（不扣费）；
4. `pipeline.run_edit(...)`：
   1. 解析引用消息、下载第一张图片；
   2. `asyncio.to_thread` 解码/转正/动图拒绝/透明判断/像素上限处理；
   3. `asyncio.to_thread` 对称合成 + 预算压缩，得到最终字节；
   4. 编码完成后立即释放下载原图、解码图与对称画布（只保留最终字节），再进入审核；
   5. `ImageModerationService.check_image(data, scene="图片对称")`；
      - `ModerationUnavailableError` → 返回“审核不可用”文案（不扣费）；
   6. 计算 `cost`；`spend_credits(group, user, cost)` 原子扣费；
      - 扣费失败（并发扣减导致余额不足）→ 返回“credits 不足，本次未发送图片”（不扣费、不发送）；
   7. 审核通过 → 返回图片结果；审核拦截 → 返回带类别/理由/消耗的文案。
5. 发送（仍在用户锁与内存槽内）：
   - 图片结果：`send_group_image(bot, group_id, data, reply_to=event.message_id, caption="本次消耗 ...")`；caption 由 `outcome.cost` 与扣费后的余额拼接（余额读取失败时只提示消耗）；发送失败且已扣费时，调用 `add_credits` 退回本次消耗并记 warning；
   - 文案结果：`send_group_text(..., reply_to=event.message_id)`；审核拦截文案发送失败不退回（审核已完成，按设计正常消耗）。
6. 记录日志：群号、成员、参数、输入/输出尺寸与字节数、消耗、耗时、审核结果、并发槽位；不记录图片内容。

### 8.2 预算与扣费语义

- 预算默认 10、最大 100；**预算必须 ≤ 当前持有余额**，否则在下载前直接报错（D2）；余额校验在进入内存限流前完成，最终扣费仍是原子操作。
- 实际消耗按最终图片字节数计算，可能小于预算；余额只扣实际消耗，不预扣预算。
- 余额为 0 时提示签到；不做负余额、不做透支。
- 扣费在审核之后、发送之前；审核不可用/下载/解码/压缩/参数错误均不扣费；审核拦截扣费（D7）。
- 同一用户的编辑流程用 `user_lock` 串行化；全局并发由自适应内存限流控制（见下），锁与内存槽都在发送完成后释放，保证排队中的图片不会堆在内存里。
- 扣费使用单条带 `credits >= amount` 条件的 `UPDATE`，即使多进程并发也不会出现负余额；并发扣减失败时按“本次未发送”处理。
- 自适应内存限流：
  - 每次获取内存槽时读取系统可用内存（Linux `/proc/meminfo` 的 `MemAvailable`，单位 MB），计算
    `limit = min(IMAGE_MAX_CONCURRENCY, floor((available_mb - IMAGE_MEMORY_RESERVE_MB) / IMAGE_MEMORY_PER_TASK_MB))`；
  - `available_mb` 充足时最多 `IMAGE_MAX_CONCURRENCY` 个编辑并发；可用内存下降时自动降到 2、1；`limit < 1` 时不启动新任务，等待内存回收；
  - 等待每 1 秒重新读取一次内存；超过 `IMAGE_MEMORY_WAIT_TIMEOUT` 仍未获得槽位 → 回复“内存繁忙”文案，不扣费；
  - 已经在运行的任务不会被强制中断，限制只作用于新任务；内存槽在发送完成后释放；
  - 非 Linux 或 `/proc/meminfo` 不可读时回退为固定上限 `IMAGE_MAX_CONCURRENCY`（开发环境），启动日志说明回退原因；
  - 以服务器 2 GiB、当前占用 35%~40% 为例：可用约 1.2~1.3 GiB，按默认 `RESERVE=256`、`PER_TASK=384` 计算，并发上限约 2；内存降到 30% 左右时升到 3，升到 60% 左右时降到 1，低于约 640 MB 时等待/拒绝；如需更激进可把 `IMAGE_MEMORY_PER_TASK_MB` 调到 320（当前内存下约 3 并发），代价是每任务安全余量变小。

## 9. 签到集成

### 9.1 sign 插件修改（duel/item/image 均为可选依赖）

- sign **不 require duel/item/image**；每次签到在 `_try_sign` 中惰性 `get_service` 取用 `DuelScoreService`、`SignScoreBonusService`、`ItemService`、`ImageCreditsService`，缺失的服务只跳过对应奖励。
- 签到文案内置在 `sign.py`，不再经 env 配置；成功文案用字符串片段拼接：有分数则 `决斗分数+N`，有道具则 `获得道具 ...`，道具服务存在但抽取失败则 `道具抽取失败`，有 credits 则 `credits+N`；缺失的依赖直接省略对应片段，重复签到文案为代码常量。
- `SIGN_SCORE`（默认 1）与 `SIGN_CREDITS`（默认 10）在 sign 的 env 中配置；`SIGN_CREDITS` 通过 `ImageCreditsService.add_credits` 发放，image 不再持有签到奖励数量。
- `_try_sign` 返回 `SignResult(signed, granted, score_gain, credits_gain, item_available)`；`MakeUpResult` 仍含 `credits_gain`。
- `.env.dev/.env.prod` 删除全部 `SIGN_TEXT_*`，新增 `SIGN_CREDITS`；`IMAGE_SIGN_CREDITS` 从 image 配置中移除。

### 9.2 补签

- `_shared/services/sign.py` 的 `MakeUpResult` 新增 `credits_gain: int = 0`（向后兼容；0 表示未发放）。
- `_SignMakeUpService.make_up` 把 `_try_sign` 返回的 credits 填入 `MakeUpResult`。
- `item/items/make_up_sign_in.py` 在导入期 `require("src.plugins.sign")` + `require_service(SignMakeUpService)`，签到服务不可用时道具模块加载失败（硬依赖），不再有运行期兜底；补签文案用字符串拼接，score/credits 为 0 时省略，道具抽取失败时写“道具抽取失败”。

## 10. 配置项（`.env.{environment}`，均可缺失）

| 变量 | 默认值 | 说明与解析 |
| --- | --- | --- |
| `IMAGE_DEFAULT_BUDGET` | 10 | `/image.symmetry` 未写预算时的默认值；1~100，无效/越界告警后用 10 |
| `IMAGE_MAX_DOWNLOAD_BYTES` | 20 MiB（20971520） | 单张图片下载字节上限；正整数，默认值需大于最大预算产物 |
| `IMAGE_MAX_INPUT_PIXELS` | 16 000 000 | 解码后超过该像素数先等比缩小；正整数 |
| `IMAGE_MAX_OUTPUT_PIXELS` | 24 000 000 | 对称结果像素上限；正整数 |
| `IMAGE_DOWNLOAD_TIMEOUT` | 15 | 下载超时秒数（含连接与读取）；正整数 |
| `IMAGE_JPEG_QUALITY` | 85 | JPEG 质量；1~95，越界告警后用 85 |
| `IMAGE_MAX_CONCURRENCY` | 3 | 并发硬上限；正整数 |
| `IMAGE_MEMORY_RESERVE_MB` | 256 | 为系统/QQ/机器人预留的内存（MB）；正整数 |
| `IMAGE_MEMORY_PER_TASK_MB` | 384 | 单个编辑任务的内存估算（MB），覆盖 24 MP 输出与编码缓冲；正整数 |
| `IMAGE_MEMORY_WAIT_TIMEOUT` | 15 | 内存不足时等待槽位的最长秒数；正整数 |

固定常量（不开放配置）：1 credit = 102 400 字节；预算上限 100；方向/占比语法；审核场景 `"图片对称"`；内存检查周期 1 秒。

共享配置 `TEST_GROUPS`（`_shared/config/test_groups.py`）：测试群群号列表，`/item.get` 与 `/image.credits.add` 仅对其中超级用户生效；原 `ITEM_TEST_GROUPS` 已移除。

签到 credits 数量由 sign 的 SIGN_CREDITS 配置（默认 10）；签到文案已内置代码，不再经 env 配置。

`pyproject.toml` 新增依赖 `pillow>=12.0.0`（Python 3.12/3.14 均有 wheel）；部署文档的 pip 清单同步加入 Pillow。

## 11. 运维 CLI 与部署

### 11.1 `scripts/data/edit credits`

新增 `_image_credits.py`，注册到 `_SUPPORTED_TABLES` 与 `verify`，遵守现有安全管线（服务运行中拒绝、确认、自动快照、`BEGIN IMMEDIATE` 单事务）：

```
gbpedit credits get  -g <群号> -u <QQ号>          # 查余额（无记录显示 0）
gbpedit credits list [-g <群号>]                   # 按群列出成员与余额；不带 -g 列出各群汇总
gbpedit credits add  -g <群号> -u <QQ号> --delta 10   # 增减（可为负；结果不能为负）
gbpedit credits set  -g <群号> -u <QQ号> --credits 50 # 直接设定（≥0）
gbpedit credits del  -g <群号> -u <QQ号>          # 删除记录
```

- 模块直接用标准库 `sqlite3` 操作 `gbp_image_credit`，不导入插件代码；表名/列名变更时同步维护常量与 docstring。
- `add` 在记录不存在且 delta 为负时拒绝；`set` 要求 `credits >= 0`；`del` 记录不存在时按安全拒绝处理。
- `verify` 增加该表的校验（群号/QQ 号为正整数、credits 为非负整数）。

### 11.2 迁移与部署

- 开发/验证：临时库先 `upgrade head`；生成 revision 时确认库在 head，检查迁移只含新表。
- 生产：`pip install -e .` → 停服 → `python -m scripts.data.orm upgrade head` → 启服；`ALEMBIC_STARTUP_CHECK=true` 下未迁移会拒绝启动。
- 打包：`migrations/` 必须随包上传（现有部署流程已包含）。

## 12. 文档同步

| 文件 | 更新内容 |
| --- | --- |
| `README.md` | 首段说明加入“图片编辑类指令仅群聊可用”；指令表新增 `/image.symmetry`、`/image.credits`；新增“图片编辑”章节（credits 规则、对称用法与输出范围、审核与扣费边界）。隐藏 `/image.credits.add` 不写入 |
| `src/plugins/help_manual.txt` | 与 README 同步的纯文本镜像（指令表 +【图片编辑】章节） |
| `.env.dev` / `.env.prod` | 新增 `IMAGE_*` 配置；删除 `SIGN_TEXT_*`，新增 `SIGN_CREDITS`；移除 `IMAGE_SIGN_CREDITS`；`ITEM_TEST_GROUPS` 改为共享 `TEST_GROUPS`（两文件保持同步） |
| `docs/Help/deployment.md` | §6 pip 清单加入 `pillow>=12.0.0`；§10.8 数据表清单加入 `credits`（`gbp_image_credit`）；升级流程补充新迁移提示 |
| `docs/Help/operations.md` | 数据编辑工具支持表加入 `gbp_image_credit`；`gbpedit verify` 的“四张表”改为“五张表”；示例加入 `gbpedit credits ...` |
| `docs/design/image.md` | 不修改（按项目约定设计草案不随实现同步） |
| `docs/plan/image.md` | 本文档，作为实现与后续维护记录 |

## 13. 测试与验证

按开发规范写一次性临时脚本 `tests/_tmp/image_probe.py`，验证后删除脚本与临时数据；不更新、不运行 `legacy/stress`：

1. **环境隔离**：`import nonebot` 前设置 `LOCALSTORE_DATA_DIR` 与 `SQLALCHEMY_DATABASE_URL` 到 `tempfile.mkdtemp()`；临时库先 `upgrade head`；对工作区 `data/` 做前后快照，确认未写入（含 `data/prod`）。
2. **参数解析**：默认值、预算边界（1/100/101/0/非整数）、余额不足分支、方向别名与大小写、重复/互斥方向、占比边界（0、1、1.1、NaN、非数字）、方向任意顺序。
3. **对称算法**：用小尺寸合成图逐像素验证无参数、`l/r/u/d`、`l+d` 角区域、奇数尺寸、画布尺寸（单方向 2×区域、双方向 2×2 区域）、源区域之外的原图内容被丢弃、无空白区、输出像素上限与单边 65500 限制。
4. **格式与压缩**：不透明图输出 JPEG、带 alpha 图输出 PNG；预算 1/10 时输出字节 ≤ 预算且 cost = ceil；min 尺寸兜底；EXIF Orientation 转正；多帧 GIF/WebP 被拒绝且不扣费，单帧 GIF/WebP 正常处理。
5. **存储与服务**：无记录返回 0；add 叠加；spend 原子扣减；并发 20 次 spend 1 恰好成功余额次数；跨群隔离；`add_credits` 发放 `SIGN_CREDITS` 并增加余额。
6. **并发限流**：用可控的内存读数替换 `/proc/meminfo` 读取，验证可用内存充足时取 `IMAGE_MAX_CONCURRENCY`、中等时取 2/1、低于 `RESERVE+PER_TASK` 时取 0 并等待；等待超时返回“内存繁忙”且不扣费；release 唤醒等待者且活动数不超过上限；非 Linux 回退为固定上限。
7. **命令流程**：用 Adapter 替身与假事件验证——
   - 未引用/引用无图片/多图取第一张；
   - 余额不足、预算超余额、预算超上限；
   - 审核通过发送图片+消耗提示并扣费；审核拦截扣费并发送类别/理由；审核不可用不扣费；
   - 下载失败/格式损坏/压缩失败不扣费；
   - 图片发送失败时退回已扣 credits；
   - 同一用户并发命令不超扣、不重复发送。
8. **签到集成**：先仅加载 orm / sign，验证无依赖时文案为“签到成功！”；再依次加载 duel、item，验证分数/道具片段逐项出现；最后加载 moderation / image，验证 credits+<SIGN_CREDITS> 与余额；另在独立进程中仅加载 orm / duel / item，验证 996 补签卡通过 require("src.plugins.sign") 形成硬依赖。
9. **迁移与 CLI**：临时库 `upgrade head` 后 `current` 为新 head、`check` 无差异；`credits get/list/add/set/del` 冒烟；负余额被拒绝。
10. **共享测试群与隐藏指令**：`TEST_GROUPS` 解析为共享集合，item 配置复用同一集合；`/image.credits.add` 非超级用户/非测试群/非法参数静默且不改余额，测试群超级用户成功增加并回复；`/item.get` 使用共享集合。
11. **静态检查**：`ruff check`、`ruff format --check`、`pyright`（仅报告本次新增/修改文件的新错误，既有基线噪音不处理）。

## 14. 边界与风险

| 场景/风险 | 处理 |
| --- | --- |
| 引用消息是合并转发/无图片 | 只查直接图片段，提示“没有图片”；不递归解析转发内容 |
| 引用消息带多张图片 | 只取第一张 |
| 动图（多帧 GIF/WebP/APNG） | 拒绝处理，提示仅支持静态图片，不扣费；单帧 GIF/WebP 正常处理 |
| 手机照片 EXIF 方向 | `exif_transpose` 转正后再对称 |
| 超大图片/解压炸弹 | 下载字节上限、输入像素软上限、硬上限（2×软上限）、`Image.MAX_IMAGE_PIXELS` 四层兜底；超限不扣费 |
| 超长/超宽截图 | 输出单边限制 65500，按比例缩小；避免 JPEG 编码失败 |
| 源区域之外的原图内容 | 直接丢弃，不参与输出；输出只含源区域与镜像副本（§7.3） |
| 透明 PNG 无法压进预算 | 报“无法压缩到预算内”，不扣费；不静默转 JPEG 丢透明 |
| 审核模型未配置/超时 | 不扣费，提示稍后再试；moderation 插件自身的启动 warning 已提示配置问题 |
| 审核接口大小上限小于最大预算产物 | 默认 10 MiB 与 100 credits 对齐（100×100 KiB≈9.77 MiB）；若调小 `MODERATION_IMAGE_MAX_BYTES`，高预算图片会按“审核不可用”处理，需自行调高该配置 |
| NapCat 在 Docker，宿主临时文件不可见 | 统一 base64 发送；不依赖 localstore 临时目录；`get_image` 路径仅在宿主可读时兜底 |
| 发送被频率限制排队 | 计入现有发送节流；内存槽在发送完成后释放，排队图片不会同时占用内存 |
| 扣费后发送失败 | 尽力 `add_credits` 退回并在日志记录；用户未收到图片，不应扣费 |
| 审核拦截文案发送失败 | 不退回（审核已实际执行，按设计拦截也消耗） |
| 同用户并发编辑 | 用户锁 + 自适应内存限流 + 原子扣费；多进程下最终扣费仍不会为负 |
| 系统可用内存读取失败 | 非 Linux 或 `/proc/meminfo` 不可读时回退为固定上限 `IMAGE_MAX_CONCURRENCY`；生产 Linux 正常读取 `MemAvailable` |
| 内存紧张 | 动态上限降到 0 时等待最多 `IMAGE_MEMORY_WAIT_TIMEOUT` 秒，仍不足则回复“内存繁忙”、不扣费 |
| 图片处理内存峰值 | 单任务按 384 MB 保守估算；若实际峰值逼近预留线，调高 `IMAGE_MEMORY_PER_TASK_MB` 或调低 `IMAGE_MAX_CONCURRENCY` |
| 图片处理后 RSS 回落慢 | Pillow/C 缓冲区释放后可能留在 Python/glibc 线程 arena，RSS 不会立即下降；编码后已提前释放大对象，若仍高可调低像素上限/并发或为服务设置 `GLIBC_TUNABLES`（arena_max/mmap_threshold/trim_threshold） |
| 签到 credits 发放失败或 image 未加载 | 只记 error/跳过，签到记录/分数/道具不受影响，省略 credits 片段 |
| image 插件加载失败/未加载 | sign 不 require image，签到照常但不发放 credits；/image.* 指令不可用；Pillow 缺失时按部署依赖处理 |
| 996 补签卡硬依赖 sign | item 的 make_up_sign_in.py 导入期 require("src.plugins.sign") + require_service(SignMakeUpService)，签到插件缺失时该道具模块加载失败 |
| 隐藏 /image.credits.add | 非超级用户、非测试群或参数非法时静默返回，不发送消息、不改余额；仅测试群超级用户成功增加并回复 |
| 生产旧库未迁移 | `ALEMBIC_STARTUP_CHECK=true` 会拒绝启动；部署流程必须先 `upgrade head` |

## 15. 实施顺序

1. `pyproject.toml` 加入 `pillow>=12.0.0` 并在 `.venv` 安装，确认 Python 3.14 可导入。
2. 新增 `_shared/services/image.py` 契约并导出；`_shared/onebot/messaging.py` 新增 `send_group_image` 并导出。
3. 新增 `image/storage/models.py`、`credits.py`；生成并检查 `migrations/versions/<rev>_add_image_credits.py`；临时库 `upgrade head` 验证。
4. 新增 `image/config.py`、`texts.py`、`processing/*`、`runtime.py`（自适应内存限流）、`pipeline.py`、`services.py`、`commands.py`、`__init__.py`。
5. 修改 `sign.py`（对 duel/item/image 全部惰性 `get_service`、`_try_sign`/`SignResult`、字符串拼接文案、SIGN_CREDITS、日志）与 `_shared/services/sign.py` 的 `MakeUpResult`；`make_up_sign_in.py` 改为对 sign 硬依赖（require src.plugins.sign + require_service）与拼接文案。
6. 新增 `scripts/data/edit/_image_credits.py` 并注册到 CLI；新增共享 `TEST_GROUPS`（`_shared/config/test_groups.py`），item 改用共享配置，image 新增隐藏 `/image.credits.add`。
7. 更新 README、`help_manual.txt`、`.env.dev`/`.env.prod`、`docs/Help/deployment.md`、`docs/Help/operations.md`。
8. 编写并运行 `tests/_tmp/image_probe.py`；修复问题后删除脚本与临时数据。
9. `ruff check`、`ruff format --check`、`pyright` 通过；报告改动清单、迁移与生产部署步骤，等待你执行生产升级。
