"""仙人指路扫描器 - 长上影洗盘形态识别

形态定义:
  1. 当天出现长上影线(上影 > 实体 × 1.5)
  2. 当天缩量(量比 < 1.3，洗盘不是出货)
  3. 前5日小阳攀升(累计涨幅2-12%，没大涨过)
  4. 非下跌趋势(MA5 > MA20 或 近20日没破前低)

两档扫描:
  - 盘中预警(14:50): K线未定型，发现候选
  - 收盘确认(15:00后): K线定型，最终确认

用法:
  python xianren.py scan          # 收盘后确认扫描
  python xianren.py watch         # 盘中预警(14:50用)
  python xianren.py check sz301368 # 检查单只是否符合形态
"""
import sys
import os
import json
import subprocess
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db
from indicators import calc_ma, calc_macd, calc_odd_ratios
from indicators import calc_ma, calc_macd

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_TOOL = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-tool\scripts\index.js"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"

OUTPUT_DIR = Path(__file__).parent.parent / "outputs"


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


def run_westock_tool(*args) -> str:
    result = subprocess.run(
        [NODE, WESTOCK_TOOL] + list(args),
        capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    return result.stdout if result.returncode == 0 else result.stderr


def detect_xianren(klines: list[dict], lookback: int = 3) -> dict | None:
    """检测是否符合仙人指路形态
    lookback: 检查最近N根K线是否出现过形态(默认3天)
    返回: {符合, 上影, 实体, 量比, 前5日涨幅, 止损位, 买入条件} 或 None
    """
    if len(klines) < 10:
        return None

    closes = [k["last"] for k in klines]
    ma = calc_ma(closes)
    macd = calc_macd(closes)

    # 检查最近lookback天，是否有任何一天出现仙人指路
    for offset in range(lookback):
        idx = len(klines) - 1 - offset
        if idx < 6:
            continue

        today = klines[idx]
        o, h, l, c = today["open"], today["high"], today["low"], today["last"]
        vol = today["volume"]

        upper_shadow = h - max(o, c)
        body = abs(c - o)

        if body <= 0:
            continue

        # 上影必须 > 实体 × 1.5
        if upper_shadow < body * 1.5:
            continue

        # 量比: 当天量 / 前5日均量
        prev_vols = [klines[j]["volume"] for j in range(idx - 5, idx)]
        vol_avg5 = sum(prev_vols) / 5 if prev_vols else vol
        vol_ratio = vol / vol_avg5 if vol_avg5 > 0 else 1

        # 量比: 温和放量或缩量都算(量比<1.5)，放量过大才是出货
        if vol_ratio > 1.5:
            continue

        # 前5日涨幅: 小阳攀升2-12%
        chg_5d = (c / closes[idx - 5] - 1) * 100
        if chg_5d < 2 or chg_5d > 12:
            continue

        # 趋势: 近20日没创新低即可(底部转折初期也算)
        closes_to_idx = closes[:idx + 1]
        ma_check = calc_ma(closes_to_idx)
        if len(closes_to_idx) >= 20:
            low20 = min(closes_to_idx[-20:])
            if c < low20 * 1.02:  # 收盘接近20日最低，太弱
                continue

        # MACD: 金叉加分但不强制(底部转折期可能还没金叉)
        macd_check = calc_macd(closes_to_idx)
        # 只要DIF不是严重死叉往下就行
        if macd_check["dif"] < macd_check["dea"] and macd_check["macd_bar"] < -0.3:
            continue

        # === 符合形态 ===
        stop_loss = round(l * 0.98, 2)
        target = round(h + body, 2)
        risk = c - stop_loss
        reward = target - c
        odd = round(reward / risk, 1) if risk > 0 else 0

        # === 双方法赔率(ATR法+斐波那契法) ===
        closes_to_idx = closes[:idx + 1]
        highs_to_idx = [klines[j]["high"] for j in range(idx + 1)]
        lows_to_idx = [klines[j]["low"] for j in range(idx + 1)]
        odd_ratios = calc_odd_ratios(closes_to_idx, highs_to_idx, lows_to_idx, c)

        # 检查形态后是否已拉升(offset=0是今天，offset>0是前几天)
        already_pumped = False
        pump_pct = 0
        if offset > 0:
            # 从形态日次日开始，到最新收盘
            latest_close = closes[-1]
            pump_pct = (latest_close / c - 1) * 100
            if pump_pct > 5:
                already_pumped = True

        return {
            "match": True,
            "date": today["date"],
            "days_ago": offset,
            "open": o, "high": h, "low": l, "close": c,
            "upper_shadow": round(upper_shadow, 2),
            "body": round(body, 2),
            "vol_ratio": round(vol_ratio, 2),
            "chg_5d": round(chg_5d, 1),
            "stop_loss": stop_loss,
            "target": target,
            "odd": odd,
            "odd_ratios": odd_ratios,
            "atr_odd": odd_ratios["atr"]["odd"],
            "fib_odd": odd_ratios["fib"].get("composite_odd", 0),
            "conservative_odd": odd_ratios.get("conservative_odd", odd),
            "already_pumped": already_pumped,
            "pump_pct": round(pump_pct, 1),
            "latest_price": closes[-1],
            "ma5": ma_check["ma5"], "ma20": ma_check["ma20"],
            "macd_golden": macd_check["is_golden"],
            "macd_dif": round(macd_check["dif"], 3),
        }

    # 如果没匹配，返回最近一天的上影情况用于诊断
    today = klines[-1]
    o, h, l, c = today["open"], today["high"], today["low"], today["last"]
    upper_shadow = h - max(o, c)
    body = abs(c - o)
    return {"match": False, "reason": "最近3天无仙人指路形态",
            "upper_shadow": round(upper_shadow, 2), "body": round(body, 2)}


def scan_market(market="confirm"):
    """扫描全市场找仙人指路形态
    market: 'confirm'(收盘确认) 或 'watch'(盘中预警)
    """
    mode_label = "收盘确认" if market == "confirm" else "盘中预警"
    print(f"\n{'='*55}")
    print(f"  仙人指路扫描 - {mode_label}")
    print(f"{'='*55}")

    # 从几个信号池取候选股
    # 仙人指路常出现在：MACD金叉后初期、均线刚多头排列时
    print("获取候选股池(MACD金叉 + 均线多头)...")

    all_codes = set()
    for strat in ["macd_golden", "ma_long"]:
        output = run_westock_tool("strategy", strat, "--limit", "30", "--raw")
        try:
            data = json.loads(output)
            for item in data:
                all_codes.add((item["code"], item["name"], strat))
        except json.JSONDecodeError:
            continue

    candidates = list(all_codes)
    print(f"候选池: {len(candidates)} 只\n")

    matched = []
    for i, (code, name, strat) in enumerate(candidates):
        print(f"  [{i+1}/{len(candidates)}] {name}({code})...", end=" ")
        klines = fetch_kline(code, 30)
        if not klines:
            print("无数据")
            continue

        result = detect_xianren(klines)
        if result and result.get("match"):
            result["code"] = code
            result["name"] = name
            result["signal"] = strat
            matched.append(result)
            print(f"✓ 符合! 上影{result['upper_shadow']} 止损{result['stop_loss']} 赔率{result['odd']}:1")
        elif result:
            print(f"✗ {result.get('reason', '不符')}")
        else:
            print("✗ 数据不足")

    # 输出结果
    print(f"\n{'='*55}")
    print(f"  扫描结果: {len(matched)} 只符合仙人指路形态")
    print(f"{'='*55}")

    if not matched:
        print("  今日无符合标的")
        return []

    # 按赔率排序
    matched.sort(key=lambda x: x["odd"], reverse=True)

    rows = []
    for m in matched:
        rows.append([
            m["name"][:6], m["code"],
            str(m["close"]), str(m["high"]),
            str(m["upper_shadow"]), str(m["vol_ratio"]),
            f"{m['chg_5d']:+.1f}%",
            str(m["stop_loss"]), str(m["target"]),
            f"{m['odd']}:1"
        ])

    headers = ["名称", "代码", "现价", "上影高", "上影长", "量比", "5日涨", "止损", "目标", "赔率"]
    widths = [8, 12, 8, 8, 8, 6, 8, 8, 8, 8]
    # 打印表格
    sep = "+" + "+".join("-" * w for w in widths) + "+"
    print(sep)
    print("|" + "|".join(f" {h:<{w-2}} " for h, w in zip(headers, widths)) + "|")
    print(sep)
    for row in rows:
        print("|" + "|".join(f" {str(c):<{w-2}} " for c, w in zip(row, widths)) + "|")
    print(sep)

    # 操作提示
    print(f"\n操作提示:")
    print(f"  1. 明日9:30开盘观察这些票")
    print(f"  2. 高开+放量(量比>1.5) → 半路跟进")
    print(f"  3. 低开或平开 → 放弃，不追")
    print(f"  4. 买入即设止损(上影低点-2%)")
    print(f"  5. 目标位到达后分批止盈")

    # 保存到DB
    db.init_db()
    today = datetime.now().strftime("%Y-%m-%d")
    for m in matched:
        db.add_stock_pick(
            pick_date=today, code=m["code"], name=m["name"],
            signal_type="仙人指路", score=m["odd"],
            note=f"止损{m['stop_loss']} 目标{m['target']} 赔率{m['odd']}:1"
        )

    return matched


def check_single(code: str, name: str = None):
    """检查单只股票是否符合形态"""
    if not name:
        name = code
    print(f"\n检测 {name} {code}...")
    klines = fetch_kline(code, 30)
    if not klines:
        print("无数据")
        return

    result = detect_xianren(klines)
    if not result:
        print("数据不足或形态不符")
        return

    if result.get("match"):
        print(f"\n✓ 符合仙人指路形态!")
        print(f"  日期: {result['date']} ({result['days_ago']}天前)")
        print(f"  K线: 开{result['open']} 高{result['high']} 低{result['low']} 收{result['close']}")
        print(f"  上影线: {result['upper_shadow']} (实体{result['body']}的{result['upper_shadow']/result['body']:.1f}倍)")
        print(f"  量比: {result['vol_ratio']} (温和✓)")
        print(f"  前5日涨幅: {result['chg_5d']:+.1f}%")
        print(f"  MA5:{result['ma5']} MA20:{result['ma20']} MACD金叉:{'✓' if result['macd_golden'] else '✗'}")
        if result.get("already_pumped"):
            print(f"\n  ⚠ 形态后已拉升 {result['pump_pct']:+.1f}% (现价{result['latest_price']})")
            print(f"  → 错过最佳买点，等回踩或放弃")
        else:
            print(f"\n  ── 交易计划 ──")
            print(f"  止损位: {result['stop_loss']} (上影低点-2%)")
            print(f"  目标位: {result['target']}")
            print(f"  基础赔率: {result['odd']}:1")
            print(f"\n  ── 双方法赔率对比 ──")
            or_ = result.get("odd_ratios", {})
            if "atr" in or_:
                print(f"  【ATR波动率法】 赔率{or_['atr']['odd']}:1  止损{or_['atr']['stop_loss']} 目标{or_['atr']['target']}")
            if "fib" in or_ and "error" not in or_["fib"]:
                f = or_["fib"]
                print(f"  【斐波那契投影法】 赔率{f['composite_odd']}:1  T1={f['t1']} T2={f['t2']} T3={f['t3']}")
            print(f"  【保守综合】 赔率{result.get('conservative_odd', result['odd'])}:1")
            print(f"\n  买入条件: 次日高开+量比>1.5，半路跟进")
    else:
        print(f"\n✗ 不符合: {result.get('reason', '未知')}")
        print(f"  上影: {result.get('upper_shadow', 0)} 实体参考: {result.get('body', 0)}")


def main():
    db.init_db()

    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "scan":
            scan_market("confirm")
        elif cmd == "watch":
            scan_market("watch")
        elif cmd == "check" and len(sys.argv) > 2:
            code = sys.argv[2]
            name = sys.argv[3] if len(sys.argv) > 3 else code
            check_single(code, name)
        else:
            print("用法:")
            print("  python xianren.py scan          # 收盘后确认扫描")
            print("  python xianren.py watch         # 盘中预警(14:50)")
            print("  python xianren.py check <代码>   # 检查单只")
    else:
        print("用法:")
        print("  python xianren.py scan          # 收盘后确认扫描")
        print("  python xianren.py watch         # 盘中预警(14:50)")
        print("  python xianren.py check <代码>   # 检查单只")


if __name__ == "__main__":
    main()
