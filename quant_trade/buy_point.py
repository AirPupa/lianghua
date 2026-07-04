"""买点评估模块 v2 - 双策略决策卡

对每只候选股同时给出两种买法:
  A. 突破位买法(激进): 放量突破阻力位时买，止损在突破位下方3%
  B. 回踩位买法(稳健): 回踩5日/10日均线时买，止损在均线下方3%

白天盯盘时，两种情况都能应对:
  - 盘中放量突破 → 用A方案
  - 盘中回踩均线 → 用B方案

用法:
  python buy_point.py              # 评估8只候选
  from buy_point import evaluate_buy_point
  card = evaluate_buy_point('sh600489', '中金黄金', 'MACD+布林')
"""
import json
import subprocess

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"


def fetch_kline(code: str, limit: int = 30) -> list[dict]:
    result = subprocess.run(
        [NODE, WESTOCK_DATA, "kline", code, "--period", "day", "--limit", str(limit), "--raw"],
        capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    if result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout)
        data.reverse()
        return data
    except json.JSONDecodeError:
        return []


def evaluate_buy_point(code: str, name: str, signal_type: str, budget: float = 250000) -> dict:
    """评估买点，返回双策略决策卡"""
    klines = fetch_kline(code, 30)
    if len(klines) < 20:
        return {"code": code, "name": name, "error": "数据不足"}

    closes = [k["last"] for k in klines]
    volumes = [k["volume"] for k in klines]
    highs = [k["high"] for k in klines]
    price = closes[-1]
    n = len(closes)

    ma5 = sum(closes[-5:]) / 5
    ma10 = sum(closes[-10:]) / 10
    ma20 = sum(closes[-20:]) / 20

    chg_today = (price / closes[-2] - 1) * 100 if n >= 2 else 0
    chg_5d = (price / closes[-6] - 1) * 100 if n >= 6 else 0

    vol_today = volumes[-1]
    vol_avg5 = sum(volumes[-6:-1]) / 5 if n >= 6 else volumes[-1]
    vol_ratio = vol_today / vol_avg5 if vol_avg5 > 0 else 1
    is_volume_up = vol_ratio >= 1.5

    consecutive_up = 0
    for i in range(n - 1, 0, -1):
        if closes[i] > closes[i - 1]:
            consecutive_up += 1
        else:
            break

    std20 = (sum((c - ma20) ** 2 for c in closes[-20:]) / 20) ** 0.5
    boll_upper = ma20 + 2 * std20
    high20 = max(highs[-20:])
    breakout_level = min(boll_upper, high20)

    above_breakout = price > breakout_level
    near_breakout = abs(price - breakout_level) / breakout_level < 0.02
    dev_ma5_pct = (price / ma5 - 1) * 100

    # 追高风险
    if chg_5d > 15:
        chase_risk = "高"
    elif chg_5d > 8:
        chase_risk = "中高"
    elif chg_5d > 4:
        chase_risk = "中"
    else:
        chase_risk = "低"

    # === 策略A: 突破位买法 ===
    if consecutive_up >= 3 or chg_today > 7:
        plan_a = {"action": "不追", "buy_price": None, "stop_loss": None,
                  "reason": f"今日涨{chg_today:.1f}%/连{consecutive_up}阳，追高风险极大"}
    elif above_breakout and is_volume_up:
        plan_a = {"action": "可买", "buy_price": round(price, 2),
                  "stop_loss": round(breakout_level * 0.97, 2),
                  "reason": "放量站稳突破位上方"}
    elif near_breakout:
        plan_a = {"action": "待突破", "buy_price": round(breakout_level, 2),
                  "stop_loss": round(breakout_level * 0.97, 2),
                  "reason": "接近突破位，等放量确认"}
    else:
        plan_a = {"action": "等突破", "buy_price": round(breakout_level, 2),
                  "stop_loss": round(breakout_level * 0.97, 2),
                  "reason": f"离突破位{(price/breakout_level-1)*100:.1f}%，等接近"}

    # === 策略B: 回踩位买法 ===
    # 优先回踩5日线，偏离太大用10日线
    if dev_ma5_pct > 8:
        # 偏离5日线太远，回踩10日线更现实
        plan_b_buy = round(ma10, 2)
        plan_b_label = "10日线"
        plan_b_reason = f"偏离5日线{dev_ma5_pct:.1f}%，等回踩10日线{ma10:.2f}"
    else:
        plan_b_buy = round(ma5, 2)
        plan_b_label = "5日线"
        plan_b_reason = f"等回踩5日线{ma5:.2f}"
    plan_b = {"action": "等回踩", "label": plan_b_label,
              "buy_price": plan_b_buy,
              "stop_loss": round(plan_b_buy * 0.97, 2),
              "reason": plan_b_reason}

    # 计算最大亏损
    for plan in [plan_a, plan_b]:
        if plan["buy_price"] and plan["stop_loss"]:
            plan["max_loss_pct"] = round((plan["stop_loss"] / plan["buy_price"] - 1) * 100, 1)
            lots = int(budget / plan["buy_price"] / 100)
            plan["max_loss_amt"] = round((plan["stop_loss"] - plan["buy_price"]) * lots * 100, 0)
            plan["lots"] = lots
        else:
            plan["max_loss_pct"] = None
            plan["max_loss_amt"] = None
            plan["lots"] = None

    # 综合建议
    if plan_a["action"] in ("不追",) or chg_today > 7:
        overall = "等回调（策略B）"
        overall_color = "#1976d2"
    elif plan_a["action"] == "可买":
        overall = "可买（策略A）"
        overall_color = "#2e7d32"
    else:
        overall = "待确认"
        overall_color = "#ff9800"

    warnings = []
    if chg_5d > 10:
        warnings.append(f"近5日涨{chg_5d:.1f}%")
    if consecutive_up >= 3:
        warnings.append(f"连{consecutive_up}阳")
    if dev_ma5_pct > 8:
        warnings.append(f"偏离5日线{dev_ma5_pct:.1f}%")

    return {
        "code": code, "name": name, "signal_type": signal_type,
        "price": round(price, 2),
        "chg_today": round(chg_today, 1), "chg_5d": round(chg_5d, 1),
        "ma5": round(ma5, 2), "ma10": round(ma10, 2), "ma20": round(ma20, 2),
        "breakout_level": round(breakout_level, 2),
        "vol_ratio": round(vol_ratio, 2), "is_volume_up": is_volume_up,
        "consecutive_up": consecutive_up, "chase_risk": chase_risk,
        "dev_ma5_pct": round(dev_ma5_pct, 1),
        "plan_a": plan_a, "plan_b": plan_b,
        "overall": overall, "overall_color": overall_color,
        "budget": budget, "warnings": warnings,
    }


if __name__ == "__main__":
    candidates = [
        ("sh600489", "中金黄金", "MACD+布林双共振"),
        ("sz001337", "四川黄金", "MACD金叉"),
        ("sh600150", "中国船舶", "MACD金叉"),
        ("sh601899", "紫金矿业", "MACD金叉"),
        ("sz002600", "领益智造", "均线多头"),
        ("sz000938", "紫光股份", "均线多头"),
        ("sh600276", "恒瑞医药", "均线多头"),
        ("sz300487", "蓝晓科技", "布林突破"),
    ]
    for code, name, sig in candidates:
        card = evaluate_buy_point(code, name, sig)
        if "error" in card:
            print(f"{name}: {card['error']}")
            continue
        print(f"{'='*55}")
        print(f"{card['name']} {card['code']} | {card['signal_type']}")
        print(f"现价:{card['price']} 今日:{card['chg_today']:+.1f}% 5日:{card['chg_5d']:+.1f}%")
        print(f"MA5:{card['ma5']} MA10:{card['ma10']} 突破位:{card['breakout_level']}")
        print(f"量比:{card['vol_ratio']} 连阳:{card['consecutive_up']} 追高风险:{card['chase_risk']}")
        print(f"  [A突破] {card['plan_a']['action']} 买:{card['plan_a']['buy_price']} 止损:{card['plan_a']['stop_loss']} 亏:{card['plan_a']['max_loss_pct']}%")
        print(f"  [B回踩] {card['plan_b']['action']}({card['plan_b']['label']}) 买:{card['plan_b']['buy_price']} 止损:{card['plan_b']['stop_loss']} 亏:{card['plan_b']['max_loss_pct']}%")
        print(f"  >> 综合: {card['overall']}")
        if card['warnings']:
            print(f"  ⚠ {'; '.join(card['warnings'])}")
        print()
