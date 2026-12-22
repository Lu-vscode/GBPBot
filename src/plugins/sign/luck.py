"""签到道具抽取的运气评分计算。

评分定义：对成员最近至多 1000 次签到抽取道具，按当前 env 中的抽取概率
（与道具插件共用同一份解析结果）和相互独立的抽取假设，计算其道具总价值
在 n 次独立抽取分布中的分位：

    L = 100 * (P(S_n < s) + 0.5 * P(S_n = s))

其中黑色诅咒价值为 -1、灰色垃圾为 1，白色普通到金色传说每高一级价值
乘以 7/3。为避免浮点误差，价值统一换算为 1/243 的整数单位表示（各品质
的价值恰好都是整数）。

分布计算使用概率生成函数（PGF）方法，按抽取次数分段采用两种等价算法，
把 CPU 与内存控制在很小的范围内：

- 抽取次数较少（n < 220）：按多项式展开对蓝色、紫色、金色三种品质的
  出现次数求和；剩余的黑/灰/白/绿四类位于 2/9 格点上，用增量卷积精确
  计算其分布，并缓存累积分布（缓存上限按控制在几 MB 内设置）。
- 抽取次数较多（n >= 220）：对紫色、金色两种稀有品质的出现次数求和；
  其余五类位于 2/27 格点上，由特征函数（概率生成函数在单位圆上的值）
  在模平方的主峰附近做高斯-勒让德数值积分，求中间累积概率与点概率。
  其余频率成分随次数指数衰减，误差远小于 0.01 分的精度要求。

结果按 (抽取次数, 总价值, 概率配置) 做有上限的 LRU 缓存，重复查询同一
成员记录时直接命中；内存占用有确定上限。
"""

import cmath
import math
from array import array
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate

# 各品质的道具价值（以 1/243 为单位的整数）：
# 黑色诅咒 -1，灰色垃圾 1，白色普通起每高一级乘以 7/3
QUALITY_UNITS: dict[int, int] = {
    -1: -243,  # 黑色诅咒
    0: 243,  # 灰色垃圾
    1: 567,  # 白色普通
    2: 1323,  # 绿色精良
    3: 3087,  # 蓝色稀有
    4: 7203,  # 紫色史诗
    5: 16807,  # 金色传说
}

# 参与运气评分的最近抽取次数上限
MAX_DRAW_COUNT = 1000

# 低于该抽取次数时用基础四类 + 精确卷积，否则用基础五类 + 特征函数积分
_QUADRATURE_MIN_DRAWS = 220

# 高斯-勒让德积分节点数与积分上限（按标准差缩放后的变量范围）
_QUADRATURE_NODES = 128
_QUADRATURE_V_MAX = 18.0

# 特征函数积分中超过该标准差倍数时视为概率为 0 / 1（尾部质量可忽略）
_QUADRATURE_Z_LIMIT = 12.0

# 二项分布截断阈值（单项概率低于该值的计数组合忽略，累积误差远小于 1e-10）
_PROBABILITY_EPSILON = 1e-14

# 高斯-勒让德节点求根收敛阈值
_NEWTON_TOLERANCE = 1e-15

# 结果缓存条目上限与基础四类分布表缓存配置数上限（控制内存占用）
_RESULT_CACHE_SIZE = 256
_TABLE_CACHE_SIZE = 2

# 品质等级：黑色诅咒到金色传说
_BLACK = -1
_GRAY = 0
_WHITE = 1
_GREEN = 2
_BLUE = 3
_PURPLE = 4
_GOLD = 5

# 基础四类（黑/灰/白/绿）与基础五类（再加蓝）的格点坐标：
# 基础四类价值（1/243 单位）= 27 * (1 + 2Y)，Y ∈ {-5, 4, 10, 24}；
# 基础五类价值（1/243 单位）= 9 * (1 + 2Y)，Y ∈ {-14, 13, 31, 73, 171}
_BASE4_QUALITIES = (_BLACK, _GRAY, _WHITE, _GREEN)
_BASE4_Y = (-5, 4, 10, 24)
_BASE5_QUALITIES = (_BLACK, _GRAY, _WHITE, _GREEN, _BLUE)
_BASE5_Y = (-14, 13, 31, 73, 171)

# 运气档位：按评分由高到低给出下界（含），低于最低下界即为天谴
# 普通档收紧为 [35, 65)，两侧的小欧 / 小非相应放宽以保持对称
_LUCK_TIERS = (
    (99.5, "阳寿"),
    (98.0, "大欧皇"),
    (90.0, "欧皇"),
    (65.0, "小欧"),
    (35.0, "普通"),
    (10.0, "小非"),
    (2.0, "非酋"),
    (0.5, "大非酋"),
)

# 低于最低档位下界时的档位名
_LOWEST_TIER = "天谴"


@dataclass(frozen=True)
class LuckResult:
    """一次签到记录的运气评分结果（用于展示）。"""

    score: float
    """运气评分（0~100，保留到 0.01 分，越高越欧）。"""

    tier: str
    """运气档位名（如“欧皇”“普通”“天谴”）。"""


@dataclass(frozen=True)
class _Base5Profile:
    """基础五类（黑/灰/白/绿/蓝）条件分布的特征函数计算参数。"""

    dist: tuple[tuple[float, int], ...]
    """条件分布：((概率, 格点坐标 Y), ...)。"""

    mean: float
    """单次抽取 Y 的均值。"""

    std: float
    """单次抽取 Y 的标准差（0 表示确定性分布）。"""

    single_y: int | None
    """确定性分布时的唯一 Y 值；非确定性时为 None。"""

    min_y: int
    """Y 的最小可能值（无有效基础品质时为 0）。"""

    max_y: int
    """Y 的最大可能值（无有效基础品质时为 0）。"""


def quality_units(quality: int) -> int | None:
    """返回品质等级对应的道具价值整数单位（1/243），未知品质返回 None。"""
    return QUALITY_UNITS.get(quality)


def luck_tier(score: float) -> str:
    """按运气评分返回对应档位名（评分越高越欧）。"""
    for threshold, name in _LUCK_TIERS:
        if score >= threshold:
            return name
    return _LOWEST_TIER


def compute_luck(
    draw_count: int, total_units: int, weights: Mapping[int, float]
) -> LuckResult | None:
    """计算道具抽取运气评分与档位；输入无效时返回 None。

    参数:
        draw_count: 参与评分的独立抽取次数（调用方负责限制在最近至多
            MAX_DRAW_COUNT 次）。
        total_units: 实际抽到的道具总价值（与 QUALITY_UNITS 相同的整数单位）。
        weights: 当前抽取概率：品质等级 -> 概率（总和不要求严格为 1，
            非有限值、负数与未知品质会被忽略，剩余概率归一化）。

    返回:
        评分与档位；无有效概率配置或抽取次数不为正时返回 None。
    """
    if draw_count < 1:
        return None
    normalized = _normalized_weights(weights)
    if not normalized:
        return None
    key = (draw_count, total_units, normalized)
    cached = _RESULT_CACHE.get(key)
    if cached is not None:
        _RESULT_CACHE.move_to_end(key)
        return cached
    if draw_count < _QUADRATURE_MIN_DRAWS:
        probability = _triple_probability(draw_count, total_units, normalized)
    else:
        probability = _quadrature_probability(draw_count, total_units, normalized)
    probability = min(1.0, max(0.0, probability))
    score = round(probability * 100.0, 2)
    result = LuckResult(score=score, tier=luck_tier(score))
    _RESULT_CACHE[key] = result
    while len(_RESULT_CACHE) > _RESULT_CACHE_SIZE:
        _RESULT_CACHE.popitem(last=False)
    return result


def _normalized_weights(weights: Mapping[int, float]) -> tuple[tuple[int, float], ...]:
    """过滤未知/非正/非有限概率并归一化，返回按品质升序的元组。"""
    values: list[tuple[int, float]] = []
    for quality, probability in weights.items():
        try:
            level = int(quality)
            value = float(probability)
        except (TypeError, ValueError):
            continue
        if level not in QUALITY_UNITS:
            continue
        if not math.isfinite(value) or value <= 0:
            continue
        values.append((level, value))
    total = sum(value for _, value in values)
    if total <= 0:
        return ()
    values.sort()
    return tuple((level, value / total) for level, value in values)


def _conditional_probability(probability: float, remaining: float) -> float:
    """返回在剩余概率 remaining 下的条件概率（夹取到 [0, 1]）。"""
    if remaining <= 0:
        return 0.0
    return min(1.0, max(0.0, probability / remaining))


def _binomial_counts(trials: int, probability: float) -> list[tuple[int, float]]:
    """返回二项分布中概率不低于截断阈值的 (成功次数, 概率) 列表。"""
    if trials <= 0:
        return [(0, 1.0)]
    p = min(1.0, max(0.0, probability))
    if p <= 0:
        return [(0, 1.0)]
    if p >= 1:
        return [(trials, 1.0)]
    log_p = math.log(p)
    log_q = math.log1p(-p)
    log_n = math.lgamma(trials + 1)
    threshold = math.log(_PROBABILITY_EPSILON)
    counts: list[tuple[int, float]] = []
    for k in range(trials + 1):
        log_probability = (
            log_n
            - math.lgamma(k + 1)
            - math.lgamma(trials - k + 1)
            + k * log_p
            + (trials - k) * log_q
        )
        if log_probability >= threshold:
            counts.append((k, math.exp(log_probability)))
    return counts


class _Base4Table:
    """基础四类道具（黑/灰/白/绿）在 2/9 格点上的累积分布表（惰性扩展）。"""

    def __init__(self, conditional_probs: tuple[float, ...]) -> None:
        active = [
            (y, p) for y, p in zip(_BASE4_Y, conditional_probs, strict=True) if p > 0
        ]
        if active:
            self._min_y = min(y for y, _ in active)
            self._max_y = max(y for y, _ in active)
        else:
            self._min_y = 0
            self._max_y = 0
        self._width = self._max_y - self._min_y
        self._deltas = tuple((y - self._min_y, p) for y, p in active)
        self._pmf: list[float] = [1.0]
        self._cdfs = [array("d", [1.0])]
        self._count = 0

    @property
    def count(self) -> int:
        """已构建到的抽取次数。"""
        return self._count

    def extend(self, target: int) -> None:
        """把分布表增量扩展到 target 次抽取（只追加，不保留独立概率数组）。"""
        while self._count < target:
            current = self._pmf
            if not self._deltas:
                # 基础品质概率全为 0 时理论上只会查询 0 次抽取；保留安全兜底
                new = list(current)
            else:
                new = [0.0] * (len(current) + self._width)
                for delta, probability in self._deltas:
                    if delta == 0:
                        for index, weight in enumerate(current):
                            if weight:
                                new[index] += weight * probability
                    else:
                        for index, weight in enumerate(current):
                            if weight:
                                new[index + delta] += weight * probability
            self._pmf = new
            self._cdfs.append(array("d", accumulate(new)))
            self._count += 1

    def mid_cdf_units(self, draws: int, residual_units: int) -> float:
        """返回基础四类 draws 次抽取的中间累积概率 P(S<x)+0.5P(S=x)。

        residual_units 为总价值阈值（1/243 单位）减去稀有品质的确定贡献。
        """
        if draws > self._count:
            self.extend(draws)
        cdf = self._cdfs[draws]
        offset = residual_units - 27 * draws
        low_y = self._min_y * draws
        high_y = self._max_y * draws

        def cdf_le(y: int) -> float:
            if y < low_y:
                return 0.0
            if y >= high_y:
                return 1.0
            return cdf[y - low_y]

        def pmf_at(y: int) -> float:
            if y < low_y or y > high_y:
                return 0.0
            index = y - low_y
            return cdf[index] - (cdf[index - 1] if index > 0 else 0.0)

        if offset % 54 == 0:
            y = offset // 54
            return cdf_le(y) - 0.5 * pmf_at(y)
        return cdf_le(offset // 54)


# 基础四类分布表缓存（键为归一化后的条件概率元组，容量有限以控制内存）
_BASE4_TABLES: OrderedDict[tuple[float, ...], _Base4Table] = OrderedDict()


def _get_base4_table(conditional_probs: tuple[float, ...]) -> _Base4Table:
    """获取（必要时创建）基础四类分布表，并按 LRU 限制缓存数量。"""
    table = _BASE4_TABLES.get(conditional_probs)
    if table is not None:
        _BASE4_TABLES.move_to_end(conditional_probs)
        return table
    table = _Base4Table(conditional_probs)
    _BASE4_TABLES[conditional_probs] = table
    while len(_BASE4_TABLES) > _TABLE_CACHE_SIZE:
        _BASE4_TABLES.popitem(last=False)
    return table


def _triple_probability(
    draw_count: int, total_units: int, normalized: tuple[tuple[int, float], ...]
) -> float:
    """n < 阈值时：对蓝/紫/金计数展开，基础四类用精确卷积求概率。"""
    weights = dict(normalized)
    p_blue = weights.get(_BLUE, 0.0)
    p_purple = weights.get(_PURPLE, 0.0)
    p_gold = weights.get(_GOLD, 0.0)
    base_probs = tuple(weights.get(q, 0.0) for q in _BASE4_QUALITIES)
    p_base = sum(base_probs)
    conditional = tuple(p / p_base if p_base > 0 else 0.0 for p in base_probs)
    table = _get_base4_table(conditional)

    pairs: list[tuple[int, int, float]] = []
    remaining_after_blue = 1.0 - p_blue
    remaining_after_purple = 1.0 - p_blue - p_purple
    for count_blue, weight_blue in _binomial_counts(draw_count, p_blue):
        rem1 = draw_count - count_blue
        cond_purple = _conditional_probability(p_purple, remaining_after_blue)
        for count_purple, weight_purple in _binomial_counts(rem1, cond_purple):
            rem2 = rem1 - count_purple
            weight_prefix = weight_blue * weight_purple
            cond_gold = _conditional_probability(p_gold, remaining_after_purple)
            for count_gold, weight_gold in _binomial_counts(rem2, cond_gold):
                weight = weight_prefix * weight_gold
                if weight <= 0:
                    continue
                remaining_draws = rem2 - count_gold
                if remaining_draws > 0 and p_base <= 0:
                    continue
                residual = (
                    total_units
                    - count_blue * QUALITY_UNITS[_BLUE]
                    - count_purple * QUALITY_UNITS[_PURPLE]
                    - count_gold * QUALITY_UNITS[_GOLD]
                )
                pairs.append((remaining_draws, residual, weight))

    if not pairs:
        return 0.0
    table.extend(max(draws for draws, _, _ in pairs))
    probability = 0.0
    for draws, residual, weight in pairs:
        probability += weight * table.mid_cdf_units(draws, residual)
    return probability


@lru_cache(maxsize=1)
def _quadrature_nodes() -> tuple[tuple[float, float], ...]:
    """返回 [0, V] 上高斯-勒让德积分的 (v, 权重) 节点（惰性计算一次）。"""
    n = _QUADRATURE_NODES
    half = (n + 1) // 2
    roots: list[float] = []
    weights: list[float] = []
    for i in range(1, half + 1):
        z = math.cos(math.pi * (i - 0.25) / (n + 0.5))
        derivative = 1.0
        for _ in range(100):
            p1 = 1.0
            p2 = 0.0
            for j in range(1, n + 1):
                p3 = p2
                p2 = p1
                p1 = ((2.0 * j - 1.0) * z * p2 - (j - 1.0) * p3) / j
            derivative = n * (z * p1 - p2) / (z * z - 1.0)
            new_z = z - p1 / derivative
            if abs(new_z - z) < _NEWTON_TOLERANCE:
                z = new_z
                break
            z = new_z
        roots.append(z)
        weights.append(2.0 / ((1.0 - z * z) * derivative * derivative))

    nodes: list[tuple[float, float]] = []
    for index in range(half):
        x = roots[index]
        weight = weights[index]
        nodes.append((x, weight))
        if not (n % 2 and index == half - 1):
            nodes.append((-x, weight))
    scale = _QUADRATURE_V_MAX * 0.5
    return tuple(((x + 1.0) * scale, weight * scale) for x, weight in nodes)


@lru_cache(maxsize=2)
def _base5_profile(conditional_probs: tuple[float, ...]) -> _Base5Profile:
    """构造基础五类条件分布的特征函数参数。"""
    dist = tuple(
        (probability, y)
        for y, probability in zip(_BASE5_Y, conditional_probs, strict=True)
        if probability > 0
    )
    if not dist:
        return _Base5Profile(
            dist=(), mean=0.0, std=0.0, single_y=None, min_y=0, max_y=0
        )
    mean = sum(probability * y for probability, y in dist)
    variance = sum(probability * (y - mean) ** 2 for probability, y in dist)
    single_y = dist[0][1] if len(dist) == 1 else None
    return _Base5Profile(
        dist=dist,
        mean=mean,
        std=math.sqrt(max(variance, 0.0)),
        single_y=single_y,
        min_y=min(y for _, y in dist),
        max_y=max(y for _, y in dist),
    )


def _quadrature_probability(
    draw_count: int, total_units: int, normalized: tuple[tuple[int, float], ...]
) -> float:
    """n >= 阈值时：对紫/金计数展开，基础五类用特征函数积分求概率。"""
    weights = dict(normalized)
    p_purple = weights.get(_PURPLE, 0.0)
    p_gold = weights.get(_GOLD, 0.0)
    base_probs = tuple(weights.get(q, 0.0) for q in _BASE5_QUALITIES)
    p_base = sum(base_probs)
    conditional = tuple(p / p_base if p_base > 0 else 0.0 for p in base_probs)
    profile = _base5_profile(conditional)

    probability = 0.0
    groups: dict[int, list[tuple[int, float, bool]]] = {}
    remaining_after_purple = 1.0 - p_purple
    cond_gold = _conditional_probability(p_gold, remaining_after_purple)
    for count_purple, weight_purple in _binomial_counts(draw_count, p_purple):
        rem = draw_count - count_purple
        for count_gold, weight_gold in _binomial_counts(rem, cond_gold):
            weight = weight_purple * weight_gold
            if weight <= 0:
                continue
            draws = rem - count_gold
            threshold_base = (
                total_units
                - count_purple * QUALITY_UNITS[_PURPLE]
                - count_gold * QUALITY_UNITS[_GOLD]
            )
            if draws == 0 or profile.std <= 0:
                single_y = profile.single_y or 0
                base_units = 0 if draws == 0 else draws * (9 + 18 * single_y)
                if base_units < threshold_base:
                    mid = 1.0
                elif base_units == threshold_base:
                    mid = 0.5
                else:
                    mid = 0.0
                probability += weight * mid
                continue
            residual = threshold_base - 9 * draws
            groups.setdefault(draws, []).append(
                (residual // 18, weight, residual % 18 == 0)
            )

    for draws, entries in groups.items():
        probability += _quadrature_group(profile, draws, entries)
    return probability


def _quadrature_group(
    profile: _Base5Profile,
    draws: int,
    entries: list[tuple[int, float, bool]],
) -> float:
    """对固定抽取次数的一组阈值，用特征函数积分求中间累积概率。"""
    scale = profile.std * math.sqrt(draws)
    mean = profile.mean * draws
    nodes: list[tuple[float, float, float, float, float]] = []
    for v, weight in _quadrature_nodes():
        u = v / scale
        chi = sum(
            probability * cmath.exp(1j * u * y) for probability, y in profile.dist
        )
        power = chi**draws
        cot = math.cos(u * 0.5) / math.sin(u * 0.5)
        nodes.append((u, weight / scale, power.real, power.imag, cot))

    low_support = profile.min_y * draws
    high_support = profile.max_y * draws
    total = 0.0
    for k, weight, exact in entries:
        if k < low_support:
            continue
        if k > high_support:
            total += weight
            continue
        z_score = (k - mean) / scale
        if z_score > _QUADRATURE_Z_LIMIT:
            total += weight
            continue
        if z_score < -_QUADRATURE_Z_LIMIT:
            continue
        sgn_sum = 0.0
        pmf_sum = 0.0
        for u, node_weight, real, imag, cot in nodes:
            angle = u * k
            cos_angle = math.cos(angle)
            sin_angle = math.sin(angle)
            pmf_sum += node_weight * (real * cos_angle + imag * sin_angle)
            sgn_sum += node_weight * cot * (sin_angle * real - cos_angle * imag)
        pmf = min(1.0, max(0.0, pmf_sum / math.pi))
        mid = min(1.0, max(0.0, 0.5 + 0.5 * sgn_sum / math.pi))
        value = mid if exact else min(1.0, mid + 0.5 * pmf)
        total += weight * value
    return total


# 结果 LRU 缓存（条目小、容量有限）
_RESULT_CACHE: OrderedDict[
    tuple[int, int, tuple[tuple[int, float], ...]], LuckResult
] = OrderedDict()
