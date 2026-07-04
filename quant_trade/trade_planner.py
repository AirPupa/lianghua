"""交易计划引擎 - 完整的买卖决策系统

输入: 股票代码 + 信号类型
输出: 完整交易计划
  - ATR自适应止损
  - 斐波那契多级目标位(T1/T2/T3)
  - 2%风险反推仓位
  - 多级赔率评估
  - 买入价/止损价/目标价/手数/最大亏损
  - 赔率<2:1自动剔除

核心逻辑:
  止损 = 买入价 - 2×ATR
  仓位 = (总资金×2%) ÷ (2×ATR)  反推股数
  目标 = 斐波那契投影 T1/T2/T3 + 前高阻力
  赔率 = 目标盈利% ÷ 止损亏损%
  分批止盈: T1减半, T2再减, T3清仓
"""
import json
import subprocess
import sys
import os
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from indicators import (calc_macd, calc_ma, calc_boll, calc_atr,
                        find_swing_points, fib_projection, find_resistance_levels,
                        calc_odd_ratios)

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"

# 默认配置
TOTAL_CAPITAL = 2_000_000
RISK_PER_TRADE = 0.02  # 单笔风险2%
MIN_ODD_RATIO = 2.0    # 最低赔率2:1


def fetch_kline(code: str, limit: int = 250) -> list[dict]:
    """拉日K线"""
    result = subprocess.run(
        [NODE, WESTOCK_DATA, "kline", code, "--period", "day", "--limit", str(limit), "--raw"],
        capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    if result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout)
        data.reverse()  # 旧→新
        return data
    except json.JSONDecodeError:
        return []


def make_trade_plan(code: str, name: str, signal_type: str = "通用",
                    total_capital: float = TOTAL_CAPITAL,
                    entry_price: float = None) -> dict:
    """生成完整交易计划

    Args:
        code: 股票代码
        name: 股票名称
        signal_type: 买入信号(MACD金叉/均线多头/布林突破)
        total_capital: 总资金
        entry_price: 指定买入价(None=用现价)
    """
    klines = fetch_kline(code, 250)
    if len(klines) < 60:
        return {"code": code, "name": name, "error": f"数据不足({len(klines)}根)"}

    closes = [k["last"] for k in klines]
    highs = [k["high"] for k in klines]
    lows = [k["low"] for k in klines]
    volumes = [k["volume"] for k in klines]
    n = len(closes)
    price = closes[-1]

    # === 技术指标 ===
    macd = calc_macd(closes)
    ma = calc_ma(closes)
    boll = calc_boll(closes)
    atr = calc_atr(highs, lows, closes, 20)

    # 追高风险评估
    chg_today = (price / closes[-2] - 1) * 100 if n >= 2 else 0
    chg_5d = (price / closes[-6] - 1) * 100 if n >= 6 else 0
    dev_ma5_pct = (price / ma["ma5"] - 1) * 100

    consecutive_up = 0
    for i in range(n - 1, 0, -1):
        if closes[i] > closes[i - 1]:
            consecutive_up += 1
        else:
            break

    vol_ratio = volumes[-1] / (sum(volumes[-6:-1]) / 5) if n >= 6 and sum(volumes[-6:-1]) > 0 else 1

    # === 买入价确定 ===
    if entry_price is None:
        # 默认用现价，但根据追高风险调整
        if chg_today > 5 or consecutive_up >= 3:
            # 追高风险大，用回踩价
            entry_price = ma["ma10"] if dev_ma5_pct > 8 else ma["ma5"]
            entry_mode = "回踩买入"
        else:
            entry_price = price
            entry_mode = "现价买入"
    else:
        entry_mode = "指定价买入"

    # === 止损: min(2×ATR, 5%) 自适应但有上限 ===
    atr_stop = 2 * atr
    pct_stop = entry_price * 0.05  # 最大5%
    stop_distance = min(atr_stop, pct_stop)
    stop_loss = round(entry_price - stop_distance, 2)
    stop_pct = (stop_loss / entry_price - 1) * 100

    # === 仓位: 2%风险反推 ===
    risk_amount = total_capital * RISK_PER_TRADE  # 单笔最大亏损金额
    shares = int(risk_amount / stop_distance / 100) * 100  # 向下取整到100股
    if shares <= 0:
        shares = 100
    lots = shares // 100
    position_value = entry_price * shares
    max_loss = stop_loss * shares - entry_price * shares  # 负数

    # === 目标位: 斐波那契投影 + 前高阻力 ===
    swing = find_swing_points(closes, 60)
    fib = fib_projection(swing["swing_low"], swing["swing_high"], entry_price)
    resistances = find_resistance_levels(highs, 250)

    # 多级目标: T1(前高×0.85) / T2(前高) / T3(前高×1.1) + 斐波那契参考
    # 前高取250日最高，打85折作为T1（到前高前会震荡）
    fib = fib_projection(swing["swing_low"], swing["swing_high"], entry_price)
    resistances = find_resistance_levels(highs, 250)
    prev_high = resistances[0]["price"] if resistances else round(entry_price * 1.2, 2)

    t1 = round(prev_high * 0.85, 2)   # 前高的85%
    t2 = prev_high                      # 前高
    t3 = round(prev_high * 1.1, 2)     # 突破前高后10%
    # 确保目标递增
    if t2 <= t1:
        t2 = round(t1 * 1.1, 2)
    if t3 <= t2:
        t3 = round(t2 * 1.15, 2)

    # === 多级赔率(前高法) ===
    def _odd(target):
        gain_pct = (target / entry_price - 1) * 100
        return round(abs(gain_pct / stop_pct), 1) if stop_pct != 0 else 0

    odd_t1 = _odd(t1)
    odd_t2 = _odd(t2)
    odd_t3 = _odd(t3)
    # 综合赔率: 加权(T1平半仓, T2平3成, T3平2成)
    composite_odd = round(odd_t1 * 0.5 + odd_t2 * 0.3 + odd_t3 * 0.2, 1)

    # === 双方法赔率(最科学+最专业) ===
    odd_ratios = calc_odd_ratios(closes, highs, lows, entry_price)

    # === 赔率筛选: 取三种方法的最低值(最保守) ===
    all_odds = [composite_odd, odd_ratios["atr"]["odd"], odd_ratios["fib"]["composite_odd"]]
    all_odds = [o for o in all_odds if o > 0]
    conservative_odd = min(all_odds) if all_odds else 0
    passed = conservative_odd >= MIN_ODD_RATIO

    # === 追高风险标记 ===
    chase_risk = "低"
    if chg_5d > 15:
        chase_risk = "高"
    elif chg_5d > 8:
        chase_risk = "中高"
    elif chg_5d > 4:
        chase_risk = "中"

    # === 买入建议 ===
    if consecutive_up >= 3 or chg_today > 7:
        buy_action = "不追"
    elif chg_today > 5:
        buy_action = "等回调"
    elif chg_today > 0 and vol_ratio >= 1.5 and macd["is_golden"]:
        buy_action = "可买"
    else:
        buy_action = "观察"

    # === 分批止盈计划 ===
    # T1平50% T2平30% T3平20%
    lots_t1 = lots // 2
    lots_t2 = int(lots * 0.3)
    lots_t3 = lots - lots_t1 - lots_t2

    return {
        "code": code, "name": name, "signal_type": signal_type,
        "price": round(price, 2),
        "entry_price": round(entry_price, 2), "entry_mode": entry_mode,
        "stop_loss": stop_loss, "stop_pct": round(stop_pct, 1),
        "atr": round(atr, 3), "stop_distance": round(stop_distance, 2),
        "shares": shares, "lots": lots,
        "position_value": round(position_value, 0),
        "max_loss": round(max_loss, 0),
        "risk_amount": round(risk_amount, 0),
        "t1": t1, "t2": t2, "t3": t3,
        "odd_t1": odd_t1, "odd_t2": odd_t2, "odd_t3": odd_t3,
        "composite_odd": composite_odd,
        "odd_ratios": odd_ratios,
        "conservative_odd": conservative_odd,
        "passed": passed,
        "ma": ma, "macd": macd, "boll": boll,
        "swing": swing, "resistances": resistances[:3],
        "chg_today": round(chg_today, 1), "chg_5d": round(chg_5d, 1),
        "dev_ma5_pct": round(dev_ma5_pct, 1),
        "vol_ratio": round(vol_ratio, 2),
        "consecutive_up": consecutive_up,
        "chase_risk": chase_risk,
        "buy_action": buy_action,
        "take_profit_plan": {
            "t1": {"price": t1, "lots": lots_t1, "pct": "50%"},
            "t2": {"price": t2, "lots": lots_t2, "pct": "30%"},
            "t3": {"price": t3, "lots": lots_t3, "pct": "20%"},
        },
        "total_capital": total_capital,
    }


def format_plan(p: dict) -> str:
    """格式化交易计划为文本"""
    if "error" in p:
        return f"{p['name']}: {p['error']}"

    lines = [
        f"{'='*60}",
        f"  {p['name']} {p['code']} | {p['signal_type']}",
        f"{'='*60}",
        f"  现价: {p['price']}  今日:{p['chg_today']:+.1f}%  5日:{p['chg_5d']:+.1f}%",
        f"  MA5:{p['ma']['ma5']} MA10:{p['ma']['ma10']} MA20:{p['ma']['ma20']} MA60:{p['ma']['ma60']}",
        f"  MACD:{'金叉✓' if p['macd']['is_golden'] else '死叉✗'} 量比:{p['vol_ratio']} 连阳:{p['consecutive_up']} 追高风险:{p['chase_risk']}",
        f"",
        f"  ── 买入 ─────────────────────────",
        f"  买入价: {p['entry_price']}  ({p['entry_mode']})",
        f"  买入建议: {p['buy_action']}",
        f"",
        f"  ── 止损(ATR自适应) ──────────────",
        f"  ATR(20): {p['atr']}  止损距离: 2×ATR = {p['stop_distance']}",
        f"  止损价: {p['stop_loss']}  ({p['stop_pct']:.1f}%)",
        f"",
        f"  ── 仓位(2%风险反推) ─────────────",
        f"  单笔风险: {p['risk_amount']:,.0f} (总资金2%)",
        f"  买入股数: {p['shares']}股 ({p['lots']}手)",
        f"  仓位金额: {p['position_value']:,.0f}",
        f"  最大亏损: {p['max_loss']:,.0f}",
        f"",
        f"  ── 目标位(前高阻力法) ───────────",
        f"  T1(前高85%): {p['t1']}  赔率 {p['odd_t1']}:1  → 平50% ({p['take_profit_plan']['t1']['lots']}手)",
        f"  T2(前高):    {p['t2']}  赔率 {p['odd_t2']}:1  → 平30% ({p['take_profit_plan']['t2']['lots']}手)",
        f"  T3(前高110%):{p['t3']}  赔率 {p['odd_t3']}:1  → 平20% ({p['take_profit_plan']['t3']['lots']}手)",
        f"  前高法综合赔率: {p['composite_odd']}:1",
        f"",
    ]

    # === 双方法赔率对比 ===
    if "odd_ratios" in p:
        or_ = p["odd_ratios"]
        atr = or_["atr"]
        fib = or_["fib"]
        lines += [
            f"  ── 赔率双方法对比 ───────────────",
            f"  【方法2·ATR波动率法(最科学)】",
            f"    ATR={atr['atr']}  止损={atr['stop_loss']}({atr['stop_pct']}%)  目标={atr['target']}({atr['target_pct']}%)",
            f"    赔率: {atr['odd']}:1  (止损2×ATR, 止盈1.5×止损距离)",
        ]
        if "error" not in fib:
            lines += [
                f"  【方法3·斐波那契投影法(最专业)】",
                f"    波段: {fib['swing_low']}→{fib['swing_high']} (高{fib['swing_height']})  止损={fib['stop_loss']}({fib['stop_pct']}%)",
                f"    T1(1.272)={fib['t1']} 赔率{fib['odd_t1']}:1 | T2(1.618)={fib['t2']} 赔率{fib['odd_t2']}:1 | T3(2.0)={fib['t3']} 赔率{fib['odd_t3']}:1",
                f"    综合赔率: {fib['composite_odd']}:1",
            ]
        lines += [
            f"  【保守综合】取三者最低: {p.get('conservative_odd', p['composite_odd'])}:1",
        ]

    lines += [
        f"",
        f"  ── 综合评估 ─────────────────────",
        f"  保守赔率: {p.get('conservative_odd', p['composite_odd'])}:1  {'✓ 合格' if p['passed'] else '✗ 赔率不足'}",
        f"  (最低要求 {MIN_ODD_RATIO}:1)",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    candidates = [
        ("sz001337", "四川黄金", "MACD金叉"),
        ("sh600150", "中国船舶", "MACD金叉"),
        ("sh601899", "紫金矿业", "MACD金叉"),
        ("sh600489", "中金黄金", "MACD+布林"),
        ("sz300926", "博俊科技", "用户关注"),
        ("sz000938", "紫光股份", "均线多头"),
        ("sh600276", "恒瑞医药", "均线多头"),
        ("sz002600", "领益智造", "均线多头"),
    ]
    print(f"\n交易计划引擎 v1.0 | 总资金{TOTAL_CAPITAL:,} | 单笔风险2% | 最低赔率{MIN_ODD_RATIO}:1\n")

    passed_list = []
    for code, name, sig in candidates:
        p = make_trade_plan(code, name, sig)
        if "error" in p:
            print(f"{name}: {p['error']}\n")
            continue
        print(format_plan(p))
        print()
        if p["passed"]:
            passed_list.append((name, p.get("conservative_odd", p["composite_odd"]), p["entry_price"], p["stop_loss"]))

    print(f"\n{'='*60}")
    print(f"赔率筛选结果 (≥{MIN_ODD_RATIO}:1)")
    print(f"{'='*60}")
    passed_list.sort(key=lambda x: x[1], reverse=True)
    for name, odd, entry, sl in passed_list:
        print(f"  {name:8s} 赔率{odd:>5.1f}:1  买{entry}  止损{sl}")
    if not passed_list:
        print("  无合格标的")
