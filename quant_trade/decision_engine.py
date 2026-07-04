"""A股量化交易决策引擎 (Quant Trading Decision Engine)

专注于短中线趋势交易。不预测涨跌，只做三件事：
  1. 基于技术信号筛选高概率交易机会
  2. 计算交易"赔率(收益/风险比)"
  3. 输出明确可执行的交易计划(买/卖/持/观望)

输出严格 JSON:
{
  "holdings": [{"symbol","action","reason","risk_level"}],
  "buy_candidates": [{"symbol","strategy","buy_price_a","buy_price_b",
                      "stop_loss","expected_return","risk_reward_ratio","decision"}],
  "summary": {"market_bias","cash_allocation","top_setup"}
}

核心决策逻辑:
  ① 持仓决策: 卖出条件满足任意2条 -> SELL; 走弱但未触发 -> WATCH; 否则 HOLD
     卖出条件: MACD死叉 / 跌破MA20 / 跌破布林中轨 / 亏损>-8% / 趋势结构破坏(高点降低)
  ② 选股逻辑:
     策略A 突破买入: 放量突破前高 或 突破MA20/MA60 或 布林上轨突破
                    确认: 量>1.2倍均量 且 5日涨幅<15%
     策略B 仙人指路(回踩买): 上升趋势未破 + 回踩MA5/MA10/MA20 + 缩量回调
                    确认: 不破前低 且 MACD仍多头
  ③ 赔率模型: 赔率 = 预期收益 / 最大风险
     预期收益: 突破目标=最近高点+8%~20%; 回踩目标=前高/结构顶部
     风险: 止损=-3%(固定) 或 跌破MA20/布林中轨
     赔率>=2.5 强买(BUY) | 1.8~2.5 可买(BUY) | <1.8 放弃(SKIP)
  ④ 买点设计(双价格): A突破买点 + B回踩买点, 各带止损
  ⑤ 卖出逻辑: MACD死叉 / 跌破MA20 / 跌破趋势结构 / 亏损>-8% / 目标达到止盈

依赖: indicators.py (技术指标) / db.py (持仓) / westock-data (K线)
"""
import json
import subprocess
import os
import sys
from typing import Optional

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from indicators import calc_macd, calc_ma, calc_boll, calc_atr, find_swing_points, find_resistance_levels

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"

# ===== 全局参数 =====
TOTAL_CAPITAL = 2_000_000          # 总资金
RISK_PER_TRADE = 0.02              # 单笔风险2%
FIXED_STOP_PCT = -3.0              # 固定止损 -3%
HARD_STOP_PCT = -8.0               # 硬止损 -8%
STRONG_BUY_ODD = 2.5               # 强买赔率阈值
BUY_ODD = 1.8                      # 可买赔率阈值
VOLUME_UP_THRESHOLD = 1.2          # 放量确认: 量比>1.2
CHASE_LIMIT_5D = 15.0              # 5日涨幅追高上限


# ============================================================
# 数据层: 拉K线
# ============================================================
def fetch_kline(code: str, limit: int = 250) -> list[dict]:
    """拉日K线 (旧→新)"""
    try:
        result = subprocess.run(
            [NODE, WESTOCK_DATA, "kline", code, "--period", "day", "--limit", str(limit), "--raw"],
            capture_output=True, text=True, encoding="utf-8", timeout=30
        )
        if result.returncode != 0:
            return []
        data = json.loads(result.stdout)
        data.reverse()
        return data
    except Exception:
        return []


# ============================================================
# 指标层: 统一计算一只股票的全部技术面
# ============================================================
def compute_indicators(klines: list[dict]) -> Optional[dict]:
    """计算一只股票的全部技术指标。返回None表示数据不足。"""
    if len(klines) < 60:
        return None

    closes = [float(k["last"]) for k in klines]
    highs = [float(k["high"]) for k in klines]
    lows = [float(k["low"]) for k in klines]
    volumes = [float(k["volume"]) for k in klines]
    n = len(closes)
    price = closes[-1]

    macd = calc_macd(closes)
    ma = calc_ma(closes)
    boll = calc_boll(closes)
    atr = calc_atr(highs, lows, closes, 20)

    # 涨跌幅
    chg_today = (price / closes[-2] - 1) * 100 if n >= 2 else 0
    chg_5d = (price / closes[-6] - 1) * 100 if n >= 6 else 0
    chg_20d = (price / closes[-21] - 1) * 100 if n >= 21 else 0

    # 量比
    vol_avg5 = sum(volumes[-6:-1]) / 5 if n >= 6 else volumes[-1]
    vol_ratio = volumes[-1] / vol_avg5 if vol_avg5 > 0 else 1.0
    is_volume_up = vol_ratio >= VOLUME_UP_THRESHOLD
    is_volume_shrink = vol_ratio < 0.8  # 缩量

    # 连阳
    consecutive_up = 0
    for i in range(n - 1, 0, -1):
        if closes[i] > closes[i - 1]:
            consecutive_up += 1
        else:
            break

    # 偏离均线
    dev_ma5_pct = (price / ma["ma5"] - 1) * 100 if ma["ma5"] else 0

    # 前高/阻力位
    resistances = find_resistance_levels(highs, 250)
    prev_high_20 = max(highs[-20:]) if n >= 20 else max(highs)
    prev_high_60 = max(highs[-60:]) if n >= 60 else max(highs)
    prev_high = resistances[0]["price"] if resistances else prev_high_60

    # 前低(20日)
    prev_low_20 = min(lows[-20:]) if n >= 20 else min(lows)

    # 波段点(用于斐波那契/结构判断)
    swing = find_swing_points(closes, 60)

    # 趋势结构: 高点是否降低(结构破坏)
    # 取最近3个波段高点比较
    structure_broken = _check_structure_broken(highs, n)

    # 突破判定
    breakout_prev_high = price > prev_high_20 and closes[-2] <= prev_high_20
    breakout_ma20 = price > ma["ma20"] and closes[-2] <= ma["ma20"]
    breakout_ma60 = price > ma["ma60"] and closes[-2] <= ma["ma60"]
    breakout_boll_upper = price > boll["upper"] and closes[-2] <= boll["upper"]
    is_breakout = breakout_prev_high or breakout_ma20 or breakout_ma60 or breakout_boll_upper

    # 回踩判定(仙人指路B): 上升途中回踩均线且缩量
    uptrend = ma["ma_bull"] and macd["is_golden"]
    pullback_ma5 = abs(price - ma["ma5"]) / ma["ma5"] * 100 < 1.5 if ma["ma5"] else False
    pullback_ma10 = abs(price - ma["ma10"]) / ma["ma10"] * 100 < 1.5 if ma["ma10"] else False
    pullback_ma20 = abs(price - ma["ma20"]) / ma["ma20"] * 100 < 2.0 if ma["ma20"] else False
    not_break_prev_low = price > prev_low_20
    is_pullback = uptrend and (pullback_ma5 or pullback_ma10 or pullback_ma20) and not_break_prev_low

    return {
        "price": round(price, 2),
        "ma": ma, "macd": macd, "boll": boll, "atr": round(atr, 3),
        "chg_today": round(chg_today, 2), "chg_5d": round(chg_5d, 2), "chg_20d": round(chg_20d, 2),
        "vol_ratio": round(vol_ratio, 2), "is_volume_up": is_volume_up,
        "is_volume_shrink": is_volume_shrink, "consecutive_up": consecutive_up,
        "dev_ma5_pct": round(dev_ma5_pct, 2),
        "prev_high_20": round(prev_high_20, 2), "prev_high_60": round(prev_high_60, 2),
        "prev_high": round(prev_high, 2), "prev_low_20": round(prev_low_20, 2),
        "swing": swing, "structure_broken": structure_broken,
        "breakout_prev_high": breakout_prev_high, "breakout_ma20": breakout_ma20,
        "breakout_ma60": breakout_ma60, "breakout_boll_upper": breakout_boll_upper,
        "is_breakout": is_breakout, "is_pullback": is_pullback,
        "uptrend": uptrend,
        "resistances": resistances[:3],
        "volumes": volumes, "closes": closes, "highs": highs, "lows": lows,
    }


def _check_structure_broken(highs: list[float], n: int) -> bool:
    """趋势结构破坏: 最近高点降低(高点序列下降)。
    取最近20日内的高点峰值，与前20日的高点峰值比较。
    """
    if n < 40:
        return False
    recent_high = max(highs[-20:])
    prev_high = max(highs[-40:-20])
    # 最近高点低于前高 且 当前价不在最近高点附近(已回落)
    return recent_high < prev_high * 0.97


# ============================================================
# ① 持仓决策: HOLD / SELL / WATCH
# ============================================================
def decide_holding(symbol: str, name: str, cost_price: float,
                   signal_type: str = "") -> dict:
    """单只持仓决策。

    卖出条件(满足任意2条即SELL):
      1. MACD死叉
      2. 跌破MA20
      3. 跌破布林中轨
      4. 亏损 > -8%
      5. 趋势结构破坏(高点降低)
    WATCH: 1条触发但未达2条(走弱预警)
    HOLD: 0条触发 + 均线多头/MACD金叉/未破支撑
    """
    klines = fetch_kline(symbol, 250)
    ind = compute_indicators(klines)
    if ind is None:
        return {"symbol": symbol, "action": "WATCH",
                "reason": "数据不足，人工确认",
                "risk_level": "high"}

    price = ind["price"]
    ma = ind["ma"]; macd = ind["macd"]; boll = ind["boll"]

    # 盈亏
    pnl_pct = (price / cost_price - 1) * 100 if cost_price and cost_price > 0 else None

    # === 5条卖出条件逐条判定 ===
    cond_macd_death = bool(macd["is_death_today"]) or (not macd["is_golden"])
    cond_below_ma20 = price < ma["ma20"]
    cond_below_boll_mid = bool(boll["below_mid"])
    cond_hard_stop = (pnl_pct is not None and pnl_pct <= HARD_STOP_PCT)
    cond_structure_broken = bool(ind["structure_broken"])

    sell_conditions = []
    if cond_macd_death:
        sell_conditions.append("MACD死叉")
    if cond_below_ma20:
        sell_conditions.append(f"跌破MA20({ma['ma20']})")
    if cond_below_boll_mid:
        sell_conditions.append(f"跌破布林中轨({boll['mid']})")
    if cond_hard_stop:
        sell_conditions.append(f"亏损{pnl_pct:.1f}%超-8%")
    if cond_structure_broken:
        sell_conditions.append("趋势结构破坏(高点降低)")

    hit_count = len(sell_conditions)

    # === 决策 ===
    if hit_count >= 2:
        action = "SELL"
        reason = f"触发{hit_count}条卖出条件: " + " / ".join(sell_conditions)
        risk_level = "high"
    elif hit_count == 1:
        action = "WATCH"
        reason = f"预警(1条): {sell_conditions[0]}，密切关注"
        risk_level = "medium"
    else:
        # 0条触发 → 看是否健康持有
        healthy_signals = []
        if ma["ma_bull"]:
            healthy_signals.append("均线多头排列")
        if macd["is_golden"]:
            healthy_signals.append("MACD金叉")
        if price > ma["ma20"]:
            healthy_signals.append("站稳MA20")
        if pnl_pct is not None and pnl_pct >= 5:
            healthy_signals.append(f"盈利{pnl_pct:.1f}%")

        if healthy_signals:
            action = "HOLD"
            reason = "持有(" + "、".join(healthy_signals) + ")"
            risk_level = "low" if len(healthy_signals) >= 2 else "medium"
        else:
            action = "WATCH"
            reason = "技术面走平，无明显信号"
            risk_level = "medium"

    return {
        "symbol": symbol,
        "name": name,
        "action": action,
        "reason": reason,
        "risk_level": risk_level,
        # 附加明细(便于报告，不影响JSON Schema)
        "detail": {
            "price": price,
            "cost_price": round(cost_price, 2) if cost_price else None,
            "pnl_pct": round(pnl_pct, 1) if pnl_pct is not None else None,
            "ma5": ma["ma5"], "ma20": ma["ma20"], "ma60": ma["ma60"],
            "macd_golden": bool(macd["is_golden"]),
            "boll_pos": boll["pos"],
            "sell_conditions_hit": sell_conditions,
        }
    }


# ============================================================
# ②③④ 候选股决策: 双价格买点 + 赔率模型 + BUY/SKIP
# ============================================================
def decide_candidate(symbol: str, name: str, source_signal: str = "",
                     signal_group: str = "") -> dict:
    """候选股决策: 输出双价格买点(A突破+B回踩) + 赔率 + BUY/SKIP。

    策略A 突破买入: 放量突破前高 / MA20 / MA60 / 布林上轨
                  确认: 量>1.2倍均量 且 5日涨幅<15%
    策略B 仙人指路(回踩): 上升趋势未破 + 回踩MA5/MA10/MA20 + 缩量
                       确认: 不破前低 且 MACD多头
    赔率 = 预期收益 / 最大风险
       >=2.5 强买(BUY) | 1.8~2.5 可买(BUY) | <1.8 放弃(SKIP)
    """
    klines = fetch_kline(symbol, 250)
    ind = compute_indicators(klines)
    if ind is None:
        return {
            "symbol": symbol, "name": name, "strategy": "skip",
            "buy_price_a": 0, "buy_price_b": 0, "stop_loss": 0,
            "expected_return": "0%", "risk_reward_ratio": 0,
            "decision": "SKIP", "reason": "数据不足"
        }

    price = ind["price"]
    ma = ind["ma"]; macd = ind["macd"]; boll = ind["boll"]

    # === 策略匹配 ===
    strat_a_ok = ind["is_breakout"] and ind["is_volume_up"] and (ind["chg_5d"] < CHASE_LIMIT_5D)
    strat_b_ok = ind["is_pullback"] and ind["is_volume_shrink"] and macd["is_golden"]

    # 优先级: 两个都满足取赔率高的；都不满足按source_signal/signal_group倾向判定
    if strat_a_ok and strat_b_ok:
        strategy = "breakout" if ind["is_breakout"] else "pullback"
    elif strat_a_ok:
        strategy = "breakout"
    elif strat_b_ok:
        strategy = "pullback"
    else:
        # 信号未确认，按 signal_group / source_signal 倾向路由
        if signal_group == "breakout":
            strategy = "breakout"
        elif signal_group == "pullback":
            strategy = "pullback"
        else:
            src = (source_signal or "").upper()
            if "回踩" in src or "仙人" in src or "PULL" in src:
                strategy = "pullback"
            else:
                strategy = "breakout"  # 默认按突破算

    # === A: 突破买点 ===
    # 突破价 = max(前高20, 布林上轨, MA20, MA60) 突破确认位
    breakout_level = max(ind["prev_high_20"], boll["upper"], ma["ma20"], ma["ma60"])
    buy_price_a = round(breakout_level, 2)
    # A止损: 突破位下方3%(固定) 或 跌破MA20 取较近(保守)
    stop_a_fixed = round(breakout_level * (1 + FIXED_STOP_PCT / 100), 2)
    stop_a_ma20 = round(ma["ma20"], 2)
    stop_loss_a = max(stop_a_fixed, stop_a_ma20)  # 较高=较近=更保守
    # A目标: 前高 + 8%~20% (取前高×1.1 作为T1)
    target_a = round(max(ind["prev_high"] * 1.10, buy_price_a * 1.10), 2)

    # === B: 回踩买点 ===
    # 回踩支撑 = MA5/MA10/MA20 中最接近现价的(回踩位)
    ma_candidates = [("MA5", ma["ma5"]), ("MA10", ma["ma10"]), ("MA20", ma["ma20"])]
    ma_candidates.sort(key=lambda x: abs(x[1] - price))
    pullback_label, buy_price_b = ma_candidates[0]
    buy_price_b = round(buy_price_b, 2)
    # B止损: 回踩位下方3%(固定) 或 跌破布林中轨 取较近
    stop_b_fixed = round(buy_price_b * (1 + FIXED_STOP_PCT / 100), 2)
    stop_b_boll_mid = round(boll["mid"], 2)
    stop_loss_b = max(stop_b_fixed, stop_b_boll_mid)
    # B目标: 前高 / 结构顶部
    target_b = round(max(ind["prev_high"], ind["swing"]["swing_high"]), 2)
    if target_b <= buy_price_b:
        target_b = round(buy_price_b * 1.08, 2)

    # === 赔率模型(核心) ===
    # 按选定策略计算主赔率；同时给出双价格的赔率
    def _odd(entry, stop, target):
        risk = entry - stop
        reward = target - entry
        if risk <= 0:
            return 0.0
        return round(reward / risk, 2)

    odd_a = _odd(buy_price_a, stop_loss_a, target_a)
    odd_b = _odd(buy_price_b, stop_loss_b, target_b)

    # 主赔率取选定策略的；若另一策略赔率更高，备注
    if strategy == "breakout":
        primary_odd = odd_a
        primary_entry, primary_stop, primary_target = buy_price_a, stop_loss_a, target_a
        alt_odd, alt_entry, alt_stop = odd_b, buy_price_b, stop_loss_b
    else:
        primary_odd = odd_b
        primary_entry, primary_stop, primary_target = buy_price_b, stop_loss_b, target_b
        alt_odd, alt_entry, alt_stop = odd_a, buy_price_a, stop_loss_a

    # 主止损取选定策略止损
    stop_loss = primary_stop

    # 预期收益%
    expected_return_pct = round((primary_target / primary_entry - 1) * 100, 1)
    # 最大风险%
    max_risk_pct = round((primary_stop / primary_entry - 1) * 100, 1)

    # === 决策: 赔率阈值 ===
    # 还要叠加确认条件(放量/缩量/5日涨幅)
    confirmed = strat_a_ok if strategy == "breakout" else strat_b_ok
    if not confirmed:
        # 未确认，赔率要更高才考虑
        threshold = STRONG_BUY_ODD
    else:
        threshold = BUY_ODD

    if primary_odd >= STRONG_BUY_ODD and confirmed:
        decision = "BUY"
        decision_label = "强买"
    elif primary_odd >= threshold and confirmed:
        decision = "BUY"
        decision_label = "可买"
    elif primary_odd >= BUY_ODD and not confirmed:
        decision = "SKIP"
        decision_label = "待确认"
    else:
        decision = "SKIP"
        decision_label = "赔率不足"

    # 追高风险过滤
    chase_warning = ""
    if ind["chg_5d"] >= CHASE_LIMIT_5D:
        decision = "SKIP"
        decision_label = "追高放弃"
        chase_warning = f"5日涨{ind['chg_5d']:.1f}%超{CHASE_LIMIT_5D}%上限"
    if ind["consecutive_up"] >= 4:
        decision = "SKIP"
        decision_label = "连阳过多"
        chase_warning = f"连{ind['consecutive_up']}阳追高风险大"

    expected_return_str = f"{expected_return_pct}% (目标{primary_target})"

    return {
        "symbol": symbol,
        "name": name,
        "strategy": strategy,
        "buy_price_a": buy_price_a,           # 突破买点
        "buy_price_b": buy_price_b,           # 回踩买点
        "stop_loss": stop_loss,               # 主止损(选定策略)
        "stop_loss_a": stop_loss_a,           # A止损
        "stop_loss_b": stop_loss_b,           # B止损
        "target": primary_target,
        "expected_return": expected_return_str,
        "max_risk_pct": max_risk_pct,
        "risk_reward_ratio": primary_odd,      # 主赔率
        "odd_a": odd_a, "odd_b": odd_b,        # 双价格赔率
        "alt_odd": alt_odd,
        "decision": decision,
        "decision_label": decision_label,
        "confirmed": confirmed,
        "chase_warning": chase_warning,
        "reason": _build_candidate_reason(ind, strategy, confirmed, primary_odd, chase_warning),
        # 附加明细
        "detail": {
            "price": price,
            "vol_ratio": ind["vol_ratio"],
            "chg_5d": ind["chg_5d"],
            "macd_golden": bool(macd["is_golden"]),
            "ma_bull": bool(ma["ma_bull"]),
            "prev_high": ind["prev_high"],
            "pullback_label": pullback_label,
        }
    }


def _build_candidate_reason(ind: dict, strategy: str, confirmed: bool,
                            odd: float, chase: str) -> str:
    parts = []
    if strategy == "breakout":
        parts.append("突破买入")
        if ind["is_breakout"]:
            parts.append("已突破")
        else:
            parts.append("待突破")
        if ind["is_volume_up"]:
            parts.append(f"放量({ind['vol_ratio']}倍)")
    else:
        parts.append("仙人指路/回踩买入")
        if ind["is_pullback"]:
            parts.append("回踩确认")
        if ind["is_volume_shrink"]:
            parts.append("缩量")
    parts.append(f"赔率{odd}:1")
    if not confirmed:
        parts.append("信号未确认")
    if chase:
        parts.append(chase)
    return " / ".join(parts)


# ============================================================
# ⑤ 卖出逻辑(独立于持仓决策，用于持仓的止盈/止损触发判定)
# ============================================================
EXIT_RULES = [
    "MACD死叉", "跌破MA20", "跌破趋势结构", "亏损>-8%", "目标达到(止盈)"
]


# ============================================================
# 汇总层: 市场倾向 + 资金分配 + 最佳标的
# ============================================================
def build_summary(holdings_results: list[dict],
                  candidates_results: list[dict],
                  total_capital: float = TOTAL_CAPITAL) -> dict:
    """汇总: market_bias / cash_allocation / top_setup"""
    # market_bias: 看持仓健康度 + 候选股数量
    sell_count = sum(1 for h in holdings_results if h["action"] == "SELL")
    hold_count = sum(1 for h in holdings_results if h["action"] == "HOLD")
    buy_count = sum(1 for c in candidates_results if c["decision"] == "BUY")

    if sell_count > hold_count and buy_count == 0:
        market_bias = "bearish"
    elif buy_count >= 3 and sell_count == 0:
        market_bias = "bullish"
    else:
        market_bias = "neutral"

    # cash_allocation: 已用资金 / 可用资金
    import db
    db.init_db()
    open_holdings = db.list_holdings('open')
    used = sum((h.get("cost") or 0) for h in open_holdings)
    available = total_capital - used
    cash_allocation = f"已用{used:,.0f}({used/total_capital*100:.0f}%) / 可用{available:,.0f}({available/total_capital*100:.0f}%)"

    # top_setup: 赔率最高的BUY标的
    buy_list = [c for c in candidates_results if c["decision"] == "BUY"]
    if buy_list:
        top = max(buy_list, key=lambda x: x["risk_reward_ratio"])
        top_setup = f"{top['name']}({top['symbol']}) {top['strategy']} 赔率{top['risk_reward_ratio']}:1 买{top['buy_price_a']}/{top['buy_price_b']}"
    else:
        top_setup = "今日无合格标的，观望等信号"

    return {
        "market_bias": market_bias,
        "cash_allocation": cash_allocation,
        "top_setup": top_setup,
        "stats": {
            "holdings_total": len(holdings_results),
            "sell_count": sell_count,
            "watch_count": sum(1 for h in holdings_results if h["action"] == "WATCH"),
            "hold_count": hold_count,
            "candidates_total": len(candidates_results),
            "buy_count": buy_count,
            "skip_count": sum(1 for c in candidates_results if c["decision"] == "SKIP"),
        }
    }


# ============================================================
# 主引擎入口: 输入数据 → 严格JSON输出
# ============================================================
def decide(portfolio: list[dict] = None,
           universe: list[dict] = None,
           scan_market: bool = True,
           scan_strategies: str = "both",
           total_capital: float = TOTAL_CAPITAL) -> dict:
    """决策引擎主入口。

    Args:
        portfolio: 持仓列表 [{symbol,name,cost_price,signal_type}]
                   None=从DB读取open持仓
        universe:  候选股票列表 [{symbol,name,source_signal,signal_group}]
                   None 且 scan_market=True=全市场扫描(默认)
        scan_market: 是否扫描全市场(默认True，覆盖沪深全市场)
        scan_strategies: 全市场扫描策略组 "both"/"breakout"/"pullback"
        total_capital: 总资金

    Returns:
        严格JSON结构 {holdings, buy_candidates, summary}
    """
    # === 1. 持仓数据 ===
    if portfolio is None:
        import db
        db.init_db()
        db_holdings = db.list_holdings('open')
        portfolio = [{
            "symbol": h["code"],
            "name": h["name"],
            "cost_price": h.get("buy_price") or 0,
            "signal_type": h.get("signal_type") or "",
        } for h in db_holdings]

    # === 2. 候选股票 ===
    if universe is None and scan_market:
        universe = _scan_market(scan_strategies)
    elif universe is None:
        universe = []

    # === 3. 持仓决策 ===
    holdings_results = []
    for p in portfolio:
        r = decide_holding(p["symbol"], p.get("name", p["symbol"]),
                           p.get("cost_price", 0), p.get("signal_type", ""))
        holdings_results.append(r)

    # === 4. 候选股决策 ===
    candidates_results = []
    for c in universe:
        r = decide_candidate(c["symbol"], c.get("name", c["symbol"]),
                             c.get("source_signal", ""),
                             c.get("signal_group", ""))
        # 保留扫描元信息
        if "all_signals" in c:
            r["scan_signals"] = [n for _, n in c["all_signals"]]
        candidates_results.append(r)

    # 候选股排序: BUY在前，按赔率降序
    candidates_results.sort(
        key=lambda x: (x["decision"] != "BUY", -x["risk_reward_ratio"])
    )

    # === 5. 汇总 ===
    summary = build_summary(holdings_results, candidates_results, total_capital)

    # === 6. 输出严格JSON (按Schema) ===
    return {
        "holdings": [{
            "symbol": h["symbol"],
            "action": h["action"],
            "reason": h["reason"],
            "risk_level": h["risk_level"],
            # Schema外附加(便于报告)
            "name": h.get("name"),
            "detail": h.get("detail"),
        } for h in holdings_results],
        "buy_candidates": [{
            "symbol": c["symbol"],
            "strategy": c["strategy"],
            "buy_price_a": c["buy_price_a"],
            "buy_price_b": c["buy_price_b"],
            "stop_loss": c["stop_loss"],
            "expected_return": c["expected_return"],
            "risk_reward_ratio": c["risk_reward_ratio"],
            "decision": c["decision"],
            # Schema外附加
            "name": c.get("name"),
            "stop_loss_a": c.get("stop_loss_a"),
            "stop_loss_b": c.get("stop_loss_b"),
            "target": c.get("target"),
            "odd_a": c.get("odd_a"),
            "odd_b": c.get("odd_b"),
            "decision_label": c.get("decision_label"),
            "reason": c.get("reason"),
            "detail": c.get("detail"),
            "scan_signals": c.get("scan_signals"),  # 全市场扫描命中的策略源
        } for c in candidates_results],
        "summary": summary,
    }


# ===== 全市场扫描策略源 =====
# 策略A 突破买入类: 放量突破前高/MA20/MA60/布林上轨/跳空/长阳指路等
SCAN_BREAKOUT_STRATEGIES = [
    ("boll_bt_upper", "布林上轨突破"),
    ("boll_bt_mid", "布林中轨突破"),
    ("rise_big_up", "跳空向上"),
    ("ma_long_boll_bt_mid", "均线多头上轨"),
    ("long_red_show_road", "长阳指路"),
    ("hibiscus_out_of_water", "出水芙蓉"),
    ("zthmq", "涨停回马枪"),
]
# 策略B 仙人指路/回踩类: 仙人指路形态 + 均线多头 + MACD/KDJ金叉(回踩启动信号)
SCAN_PULLBACK_STRATEGIES = [
    ("xianrenzhilu", "仙人指路"),
    ("ma_long", "均线多头发散"),
    ("macd_golden", "MACD金叉"),
    ("macd_red_wave", "MACD红波"),
    ("kdj_golden", "KDJ金叉"),
    ("ma_stick", "均线粘连"),
    ("major_force", "主力抢筹"),
]
# 默认扫描的每策略返回数(限制单策略股票数,避免过多重复)
SCAN_LIMIT_PER_STRATEGY = 15


def _scan_market(strategies: str = "both", limit_per_strategy: int = SCAN_LIMIT_PER_STRATEGY) -> list[dict]:
    """调westock-tool扫描全沪深市场候选。

    Args:
        strategies: "both"=突破+回踩全扫 / "breakout"=只扫突破类 / "pullback"=只扫回踩类
        limit_per_strategy: 每个策略源返回的股票数上限

    Returns:
        去重后的全市场候选 [{symbol,name,source_signal,signal_group}]
        signal_group: "breakout" 或 "pullback" 用于引擎路由
    """
    WESTOCK_TOOL = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-tool\scripts\index.js"

    scan_groups = []
    if strategies in ("both", "breakout"):
        scan_groups.append(("breakout", SCAN_BREAKOUT_STRATEGIES))
    if strategies in ("both", "pullback"):
        scan_groups.append(("pullback", SCAN_PULLBACK_STRATEGIES))

    universe = []
    seen = set()  # code -> signal_group 列表(同一只票可能命中多个策略源)
    code_signals = {}  # code -> [(group, signal_name), ...]

    for group, strat_list in scan_groups:
        for strat_code, strat_name in strat_list:
            try:
                result = subprocess.run(
                    [NODE, WESTOCK_TOOL, "strategy", strat_code,
                     "--limit", str(limit_per_strategy), "--raw"],
                    capture_output=True, text=True, encoding="utf-8", timeout=60
                )
                if result.returncode != 0:
                    continue
                data = json.loads(result.stdout)
                for item in data:
                    code = item.get("code", "")
                    name = item.get("name", code)
                    if not code:
                        continue
                    if code not in code_signals:
                        code_signals[code] = {"name": name, "signals": []}
                    code_signals[code]["signals"].append((group, strat_name))
            except Exception:
                continue

    # 合并: 同一只票若命中多个信号源,取主信号组(突破优先,因为突破更激进)
    for code, info in code_signals.items():
        groups = set(g for g, _ in info["signals"])
        if "breakout" in groups:
            primary_group = "breakout"
        else:
            primary_group = "pullback"
        # 拼接信号源名(去重,保序)
        sig_names = list(dict.fromkeys([n for _, n in info["signals"]]))
        universe.append({
            "symbol": code,
            "name": info["name"],
            "source_signal": "+".join(sig_names),
            "signal_group": primary_group,
            "all_signals": info["signals"],  # [(group, name), ...]
        })

    return universe


# ============================================================
# CLI
# ============================================================
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="量化交易决策引擎")
    parser.add_argument("--scan", action="store_true", default=True,
                        help="扫描全沪深市场候选(默认开启)")
    parser.add_argument("--no-scan", dest="scan", action="store_false",
                        help="不扫描候选,仅持仓决策")
    parser.add_argument("--scan-strategies", type=str, default="both",
                        choices=["both", "breakout", "pullback"],
                        help="全市场扫描策略组: both=突破+回踩(默认) / breakout=只扫突破类 / pullback=只扫回踩类")
    parser.add_argument("--portfolio", type=str, default=None,
                        help="持仓JSON文件路径(不传则从DB读)")
    parser.add_argument("--universe", type=str, default=None,
                        help="候选股票JSON文件路径(传了则跳过全市场扫描)")
    parser.add_argument("--pretty", action="store_true", help="美化输出")
    args = parser.parse_args()

    portfolio = None
    if args.portfolio:
        with open(args.portfolio, "r", encoding="utf-8") as f:
            portfolio = json.load(f)

    universe = None
    if args.universe:
        with open(args.universe, "r", encoding="utf-8") as f:
            universe = json.load(f)

    result = decide(portfolio=portfolio, universe=universe,
                    scan_market=args.scan,
                    scan_strategies=args.scan_strategies)
    indent = 2 if args.pretty else None
    print(json.dumps(result, ensure_ascii=False, indent=indent))
