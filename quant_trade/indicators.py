"""技术指标库 - 统一接口

包含: MACD / 均线 / 布林带 / ATR / 斐波那契投影
所有函数输入 list[float] 或 np.array，返回 dict
"""
import numpy as np
from typing import Sequence


def sma(closes: Sequence[float], period: int) -> np.ndarray:
    """简单移动平均"""
    arr = np.array(closes, dtype=float)
    if len(arr) < period:
        return np.full(len(arr), np.nan)
    return np.convolve(arr, np.ones(period) / period, mode='valid')
    # 注意：长度会缩短，调用方需自行对齐


def ema(values: Sequence[float], period: int) -> np.ndarray:
    """指数移动平均"""
    arr = np.array(values, dtype=float)
    result = np.zeros_like(arr)
    result[0] = arr[0]
    k = 2 / (period + 1)
    for i in range(1, len(arr)):
        result[i] = arr[i] * k + result[i - 1] * (1 - k)
    return result


def calc_macd(closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    """MACD指标
    返回: {dif, dea, macd_bar, is_golden, is_death_today, red_shrinking, dif_series, dea_series}
    """
    arr = np.array(closes, dtype=float)
    n = len(arr)
    if n < slow + signal:
        return {"dif": 0, "dea": 0, "macd_bar": 0, "is_golden": False,
                "is_death_today": False, "red_shrinking": False}

    ema_fast = ema(arr, fast)
    ema_slow = ema(arr, slow)
    dif = ema_fast - ema_slow
    dea = ema(dif, signal)
    macd_bar = (dif - dea) * 2

    is_golden = dif[-1] > dea[-1]
    is_death_today = dif[-1] < dea[-1] and dif[-2] >= dea[-2]
    red_shrinking = macd_bar[-1] < macd_bar[-2] and macd_bar[-1] > 0

    return {
        "dif": float(dif[-1]), "dea": float(dea[-1]),
        "macd_bar": float(macd_bar[-1]),
        "is_golden": is_golden, "is_death_today": is_death_today,
        "red_shrinking": red_shrinking,
        "dif_series": dif, "dea_series": dea, "macd_series": macd_bar,
    }


def calc_ma(closes: Sequence[float]) -> dict:
    """计算 MA5/10/20/60"""
    arr = np.array(closes, dtype=float)
    n = len(arr)

    def _ma(p):
        if n < p:
            return float(arr.mean())
        return float(arr[-p:].mean())

    ma5, ma10, ma20, ma60 = _ma(5), _ma(10), _ma(20), _ma(60)
    ma_bull = ma5 > ma10 > ma20 > ma60  # 多头排列

    # 5日下穿20日（死叉）
    if n >= 21:
        prev_ma5 = float(arr[-6:-1].mean())
        prev_ma20 = float(arr[-21:-1].mean())
        ma_death_cross = prev_ma5 > prev_ma20 and ma5 < ma20
    else:
        ma_death_cross = False

    return {
        "ma5": round(ma5, 2), "ma10": round(ma10, 2),
        "ma20": round(ma20, 2), "ma60": round(ma60, 2),
        "ma_bull": ma_bull, "ma_death_cross": ma_death_cross,
    }


def calc_boll(closes: Sequence[float], period: int = 20, dev: float = 2.0) -> dict:
    """布林带"""
    arr = np.array(closes, dtype=float)
    if len(arr) < period:
        mid = float(arr.mean())
        return {"upper": mid, "mid": mid, "lower": mid, "pos": 50, "below_mid": False}

    window = arr[-period:]
    mid = float(window.mean())
    std = float(window.std())
    upper = mid + dev * std
    lower = mid - dev * std
    price = float(arr[-1])
    pos = (price - lower) / (upper - lower) * 100 if upper != lower else 50
    below_mid = price < mid

    return {
        "upper": round(upper, 2), "mid": round(mid, 2),
        "lower": round(lower, 2), "pos": round(pos, 0),
        "below_mid": below_mid,
    }


def calc_atr(highs: Sequence[float], lows: Sequence[float],
             closes: Sequence[float], period: int = 20) -> float:
    """ATR 平均真实波幅
    TR = max(high-low, |high-prev_close|, |low-prev_close|)
    ATR = TR的MA
    """
    h = np.array(highs, dtype=float)
    l = np.array(lows, dtype=float)
    c = np.array(closes, dtype=float)
    n = len(c)
    if n < period + 1:
        return float(np.mean(h - l)) if n > 0 else 0

    tr = np.zeros(n)
    tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(
            h[i] - l[i],
            abs(h[i] - c[i - 1]),
            abs(l[i] - c[i - 1])
        )
    return float(tr[-period:].mean())


def find_swing_points(closes: Sequence[float], lookback: int = 60) -> dict:
    """找近期波段高低点（用于斐波那契投影）
    返回: {swing_low, swing_high, swing_start_idx}
    """
    arr = np.array(closes, dtype=float)
    n = len(arr)
    window = min(lookback, n)
    segment = arr[-window:]

    # 找窗口内最低点（波段起点）和之后的最高点（波段终点）
    low_idx = int(np.argmin(segment))
    swing_low = float(segment[low_idx])

    # 波段高点：从低点之后找最高
    if low_idx < len(segment) - 1:
        high_idx = low_idx + int(np.argmax(segment[low_idx:]))
        swing_high = float(segment[high_idx])
    else:
        swing_high = float(segment[-1])

    # 如果低点在高点之后（下跌波段），用最近的高点
    if swing_low >= swing_high:
        swing_high = float(np.max(segment))
        swing_low = float(np.min(segment))

    return {
        "swing_low": round(swing_low, 2),
        "swing_high": round(swing_high, 2),
        "swing_height": round(swing_high - swing_low, 2),
    }


def fib_projection(swing_low: float, swing_high: float, entry_price: float) -> dict:
    """斐波那契投影 - 计算突破后的多级目标位
    用于上升趋势的延伸目标
    T1 = entry + height × 0.272
    T2 = entry + height × 0.618
    T3 = entry + height × 1.0
    T4 = entry + height × 1.618 (强延伸)
    """
    height = swing_high - swing_low
    if height <= 0:
        return {"t1": entry_price, "t2": entry_price, "t3": entry_price, "t4": entry_price}

    return {
        "t1": round(entry_price + height * 0.272, 2),   # 1.272投影
        "t2": round(entry_price + height * 0.618, 2),   # 1.618投影
        "t3": round(entry_price + height * 1.0, 2),     # 2.0投影
        "t4": round(entry_price + height * 1.618, 2),   # 2.618投影
    }


def find_resistance_levels(highs: Sequence[float], period: int = 250) -> list[float]:
    """找多级阻力位（前高）
    返回从近到远的阻力位列表
    """
    arr = np.array(highs, dtype=float)
    n = len(arr)
    levels = []
    for p in [20, 60, 120, 250]:
        if n >= p:
            levels.append({"period": p, "price": round(float(arr[-p:].max()), 2)})
    return levels


def calc_odd_ratio_atr(closes: Sequence[float], highs: Sequence[float],
                        lows: Sequence[float], entry_price: float,
                        atr_period: int = 20) -> dict:
    """方法2: ATR波动率法（最科学）
    止损 = 买入价 - 2×ATR
    止盈 = 买入价 + 止损距离 × 1.5 (最低盈亏比1.5:1)
    赔率 = 止盈距离 / 止损距离 = 1.5

    逻辑: 根据每只票的波动率自适应设定止损止盈
    """
    atr = calc_atr(highs, lows, closes, atr_period)
    stop_distance = 2 * atr
    stop_loss = round(entry_price - stop_distance, 2)
    stop_pct = round((stop_loss / entry_price - 1) * 100, 1)

    # 止盈: 1.5倍止损距离
    target_distance = stop_distance * 1.5
    target = round(entry_price + target_distance, 2)
    target_pct = round((target / entry_price - 1) * 100, 1)
    odd = round(target_distance / stop_distance, 1)  # 固定1.5:1

    return {
        "method": "ATR波动率法",
        "atr": round(atr, 3),
        "stop_distance": round(stop_distance, 2),
        "stop_loss": stop_loss,
        "stop_pct": stop_pct,
        "target": target,
        "target_pct": target_pct,
        "odd": odd,
        "desc": f"止损=2×ATR({atr:.2f})={stop_distance:.2f}, 止盈=1.5×止损距离",
    }


def calc_odd_ratio_fib(closes: Sequence[float], entry_price: float,
                        swing_lookback: int = 60) -> dict:
    """方法3: 斐波那契投影法（最专业）
    找近期波段(低→高), 用波段高度做投影:
      T1 = entry + height × 0.272 (1.272投影)
      T2 = entry + height × 0.618 (1.618投影)
      T3 = entry + height × 1.0   (2.0投影)
    止损 = 波段低点下方2% 或 买入价-2×ATR(取小)

    逻辑: 突破后按斐波那契比例测算多级目标
    """
    swing = find_swing_points(closes, swing_lookback)
    height = swing["swing_height"]

    if height <= 0:
        return {
            "method": "斐波那契投影法",
            "error": "波段高度<=0，无法投影",
            "t1": entry_price, "t2": entry_price, "t3": entry_price,
            "odd_t1": 0, "odd_t2": 0, "odd_t3": 0,
        }

    # 止损: 波段低点下方2%
    stop_loss = round(swing["swing_low"] * 0.98, 2)
    stop_distance = entry_price - stop_loss
    stop_pct = round((stop_loss / entry_price - 1) * 100, 1)

    # 多级目标
    t1 = round(entry_price + height * 0.272, 2)
    t2 = round(entry_price + height * 0.618, 2)
    t3 = round(entry_price + height * 1.0, 2)

    # 多级赔率
    def _odd(target):
        gain = target - entry_price
        return round(gain / stop_distance, 1) if stop_distance > 0 else 0

    odd_t1 = _odd(t1)
    odd_t2 = _odd(t2)
    odd_t3 = _odd(t3)
    # 综合赔率(加权: T1平50% T2平30% T3平20%)
    composite = round(odd_t1 * 0.5 + odd_t2 * 0.3 + odd_t3 * 0.2, 1)

    return {
        "method": "斐波那契投影法",
        "swing_low": swing["swing_low"],
        "swing_high": swing["swing_high"],
        "swing_height": round(height, 2),
        "stop_loss": stop_loss,
        "stop_pct": stop_pct,
        "t1": t1, "t2": t2, "t3": t3,
        "odd_t1": odd_t1, "odd_t2": odd_t2, "odd_t3": odd_t3,
        "composite_odd": composite,
        "desc": f"波段{swing['swing_low']}→{swing['swing_high']}(高{height:.2f}), T1/T2/T3投影",
    }


def calc_odd_ratios(closes: Sequence[float], highs: Sequence[float],
                     lows: Sequence[float], entry_price: float) -> dict:
    """统一赔率计算 - 同时返回两种方法

    返回: {
        atr: ATR波动率法结果,
        fib: 斐波那契投影法结果,
        recommended: 推荐方法(取两者较低赔率为保守估计),
        summary: 文字摘要
    }
    """
    atr_result = calc_odd_ratio_atr(closes, highs, lows, entry_price)
    fib_result = calc_odd_ratio_fib(closes, entry_price)

    # 推荐用: 取两种方法的保守值(较低赔率)
    atr_odd = atr_result.get("odd", 0)
    fib_odd = fib_result.get("composite_odd", 0)
    recommended_odd = min(atr_odd, fib_odd) if atr_odd > 0 and fib_odd > 0 else max(atr_odd, fib_odd)

    # 综合止损: 取两者较近的(更保守)
    atr_stop = atr_result.get("stop_loss", entry_price * 0.95)
    fib_stop = fib_result.get("stop_loss", entry_price * 0.95)
    recommended_stop = max(atr_stop, fib_stop)  # 较高=较近=更保守

    return {
        "atr": atr_result,
        "fib": fib_result,
        "recommended_odd": round(recommended_odd, 1),
        "recommended_stop": recommended_stop,
        "entry_price": entry_price,
        "passed": recommended_odd >= 2.0,
        "summary": f"ATR法赔率{atr_odd}:1 | 斐波那契法赔率{fib_odd}:1 | 推荐(保守){recommended_odd}:1",
    }
