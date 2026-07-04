"""双策略选股器 - 突破买入 + 仙人指路

每天收盘后运行，扫描全市场：
  策略1: 突破买入 (布林带上轨突破 + 跳空向上 + 均线多头上轨)
  策略2: 仙人指路 (长上影洗盘形态)

每个策略最多推荐8只股票，生成HTML报告。

用法:
  python dual_strategy_picker.py              # 完整选股+生成报告
  python dual_strategy_picker.py --breakout # 仅突破买入
  python dual_strategy_picker.py --xianren   # 仅仙人指路
  python dual_strategy_picker.py --report    # 仅生成报告（从DB读取）
"""
import json
import subprocess
import sys
import os
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from indicators import calc_macd, calc_ma, calc_boll, calc_atr, calc_odd_ratios
from xianren import detect_xianren, fetch_kline as fetch_kline_xianren

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_TOOL = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-tool\scripts\index.js"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"

OUTPUT_DIR = Path(__file__).parent.parent / "outputs"
MAX_PER_STRATEGY = 8
TOTAL_CAPITAL = 2_000_000
BUDGET_PER_STOCK = 250_000


def run_westock_tool(*args) -> str:
    result = subprocess.run(
        [NODE, WESTOCK_TOOL] + list(args),
        capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    return result.stdout if result.returncode == 0 else result.stderr


def fetch_kline(code: str, limit: int = 60) -> list[dict]:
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


def scan_breakout_candidates() -> list[dict]:
    """扫描突破买入候选：布林上轨突破 + 跳空向上 + 均线多头上轨"""
    print("\n" + "=" * 55)
    print("  扫描突破买入候选")
    print("=" * 55)

    strategies = [
        ("boll_bt_upper", "布林上轨突破"),
        ("rise_big_up", "跳空向上"),
        ("ma_long_boll_bt_mid", "均线多头上轨"),
    ]

    all_codes = set()
    candidate_map = {}  # code -> {name, signals: [], details}

    for strat_code, strat_name in strategies:
        print(f"  扫描 {strat_name}...", end=" ")
        output = run_westock_tool("strategy", strat_code, "--limit", "15", "--raw")
        try:
            data = json.loads(output)
            for item in data:
                code = item.get("code", "")
                name = item.get("name", "")
                if code not in candidate_map:
                    candidate_map[code] = {"code": code, "name": name, "signals": []}
                candidate_map[code]["signals"].append(strat_name)
                all_codes.add(code)
            print(f"{len(data)}只")
        except json.JSONDecodeError:
            print("解析失败")

    candidates = list(candidate_map.values())
    print(f"  去重后候选: {len(candidates)} 只")

    # 详细分析每只候选
    results = []
    for i, c in enumerate(candidates):
        code, name = c["code"], c["name"]
        print(f"  [{i+1}/{len(candidates)}] {name}({code})...", end=" ")
        klines = fetch_kline(code, 60)
        if len(klines) < 30:
            print("数据不足")
            continue

        closes = [k["last"] for k in klines]
        highs = [k["high"] for k in klines]
        lows = [k["low"] for k in klines]
        volumes = [k["volume"] for k in klines]
        price = closes[-1]
        n = len(closes)

        ma = calc_ma(closes)
        macd = calc_macd(closes)
        boll = calc_boll(closes)
        atr = calc_atr(highs, lows, closes, 20)

        # 突破强度评分
        score = 0
        reasons = []

        # 1. 收盘价突破上轨 (30分)
        if price > boll["upper"]:
            score += 30
            reasons.append("突破布林上轨")

        # 2. 放量 (20分)
        vol_avg5 = sum(volumes[-6:-1]) / 5 if n >= 6 else volumes[-1]
        vol_ratio = volumes[-1] / vol_avg5 if vol_avg5 > 0 else 1
        if vol_ratio >= 2.0:
            score += 20
            reasons.append(f"放量{vol_ratio:.1f}倍")
        elif vol_ratio >= 1.5:
            score += 15
            reasons.append(f"温和放量{vol_ratio:.1f}倍")
        elif vol_ratio >= 1.0:
            score += 8
            reasons.append(f"持平")

        # 3. MACD金叉状态 (15分)
        if macd["is_golden"]:
            score += 15
            reasons.append("MACD金叉")

        # 4. 均线多头排列 (15分)
        if ma["ma_bull"]:
            score += 15
            reasons.append("均线多头")
        elif ma["ma5"] > ma["ma10"] > ma["ma20"]:
            score += 10
            reasons.append("短中期多头")

        # 5. 股价位置 (10分) - 非高位
        chg_20d = (price / closes[-21] - 1) * 100 if n >= 21 else 0
        if 0 < chg_20d < 30:
            score += 10
            reasons.append(f"20日涨{chg_20d:.0f}% 非高位")
        elif chg_20d >= 30:
            score += 3
            reasons.append(f"20日涨{chg_20d:.0f}% 偏高")

        # 6. ATR合理 (10分)
        atr_pct = atr / price * 100
        if 1.5 < atr_pct < 5:
            score += 10
            reasons.append(f"波动率适中")

        # 突破位/止损/目标
        breakout_level = max(boll["upper"], max(highs[-20:]))
        stop_loss = round(price - 2 * atr, 2)
        stop_pct = round((stop_loss / price - 1) * 100, 1)
        risk_amount = TOTAL_CAPITAL * 0.02
        stop_dist = price - stop_loss
        shares = int(risk_amount / stop_dist / 100) * 100 if stop_dist > 0 else 1000
        lots = shares // 100

        # 赔率
        odd_ratios = calc_odd_ratios(closes, highs, lows, price)
        conservative_odd = odd_ratios.get("recommended_odd", 0)

        # 推荐买入方式
        if price > breakout_level * 0.98 and vol_ratio >= 1.5:
            buy_action = "直接突破买入"
            buy_action_color = "#c62828"
        elif price > breakout_level * 0.95:
            buy_action = "接近突破，待确认"
            buy_action_color = "#e65100"
        else:
            buy_action = "等回踩突破位"
            buy_action_color = "#1976d2"

        results.append({
            "code": code, "name": name,
            "strategy": "突破买入",
            "signal_types": ", ".join(c["signals"]),
            "price": round(price, 2),
            "score": score,
            "score_label": _score_label(score),
            "reasons": reasons,
            "ma5": ma["ma5"], "ma10": ma["ma10"], "ma20": ma["ma20"], "ma60": ma["ma60"],
            "macd_golden": macd["is_golden"],
            "boll_upper": boll["upper"], "boll_mid": boll["mid"], "boll_pos": boll["pos"],
            "atr": round(atr, 3), "atr_pct": round(atr_pct, 2),
            "vol_ratio": round(vol_ratio, 2),
            "chg_20d": round(chg_20d, 1),
            "breakout_level": round(breakout_level, 2),
            "stop_loss": stop_loss, "stop_pct": stop_pct,
            "shares": shares, "lots": lots,
            "position_value": round(price * shares, 0),
            "max_loss": round((stop_loss - price) * shares, 0),
            "conservative_odd": conservative_odd,
            "buy_action": buy_action, "buy_action_color": buy_action_color,
            "odd_ratios": odd_ratios,
        })
        print(f"评分{score} {'OK' if score >= 60 else 'no'}")

    # 按评分排序，取前8
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:MAX_PER_STRATEGY]


def scan_xianren_candidates() -> list[dict]:
    """扫描仙人指路候选"""
    print("\n" + "=" * 55)
    print("  扫描仙人指路候选")
    print("=" * 55)

    print("  扫描 xianrenzhilu...", end=" ")
    output = run_westock_tool("strategy", "xianrenzhilu", "--limit", "20", "--raw")
    candidates = []
    try:
        data = json.loads(output)
        for item in data:
            candidates.append({
                "code": item.get("code", ""),
                "name": item.get("name", ""),
            })
        print(f"{len(candidates)}只")
    except json.JSONDecodeError:
        print("解析失败")
        return []

    results = []
    for i, c in enumerate(candidates):
        code, name = c["code"], c["name"]
        print(f"  [{i+1}/{len(candidates)}] {name}({code})...", end=" ")
        klines = fetch_kline_xianren(code, 30)
        if not klines:
            print("无数据")
            continue

        result = detect_xianren(klines, lookback=3)
        if not result or not result.get("match"):
            print(f"不符: {result.get('reason', '未知') if result else '无数据'}")
            continue

        # 已拉升的跳过
        if result.get("already_pumped"):
            print(f"已拉升{result['pump_pct']}% 跳过")
            continue

        # 综合评分
        score = 0
        reasons = []

        # 1. 形态质量 (30分)
        upper_shadow = result.get("upper_shadow", 0)
        body = result.get("body", 1)
        ratio = upper_shadow / body if body > 0 else 0
        if ratio >= 2.5:
            score += 30
            reasons.append(f"上影极强({ratio:.1f}x)")
        elif ratio >= 1.5:
            score += 25
            reasons.append(f"上影强({ratio:.1f}x)")
        else:
            score += 15
            reasons.append(f"上影一般({ratio:.1f}x)")

        # 2. 量价配合 (20分)
        vol_ratio = result.get("vol_ratio", 1)
        if vol_ratio < 0.8:
            score += 20
            reasons.append("缩量洗盘")
        elif vol_ratio < 1.0:
            score += 15
            reasons.append("轻微缩量")
        elif vol_ratio < 1.3:
            score += 10
            reasons.append("量持平")
        else:
            score += 5
            reasons.append("量稍大")

        # 3. 趋势背景 (20分)
        chg_5d = result.get("chg_5d", 0)
        if 3 <= chg_5d <= 8:
            score += 20
            reasons.append(f"小阳攀升({chg_5d:.1f}%)")
        elif 2 <= chg_5d < 3:
            score += 15
            reasons.append(f"温和上涨({chg_5d:.1f}%)")
        elif 8 < chg_5d <= 12:
            score += 12
            reasons.append(f"涨幅偏大({chg_5d:.1f}%)")
        else:
            score += 5
            reasons.append(f"涨幅异常({chg_5d:.1f}%)")

        # 4. MACD状态 (15分)
        if result.get("macd_golden"):
            score += 15
            reasons.append("MACD金叉")
        elif result.get("macd_dif", 0) > 0:
            score += 10
            reasons.append("DIF正值")
        else:
            score += 5
            reasons.append("DIF偏弱")

        # 5. 赔率 (15分)
        odd = result.get("odd", 0)
        if odd >= 3:
            score += 15
            reasons.append(f"赔率极佳({odd}:1)")
        elif odd >= 2:
            score += 12
            reasons.append(f"赔率良好({odd}:1)")
        elif odd >= 1.5:
            score += 8
            reasons.append(f"赔率一般({odd}:1)")
        else:
            score += 3
            reasons.append(f"赔率偏低({odd}:1)")

        # 止损/目标/仓位
        c_price = result.get("close", result.get("latest_price", 0))
        stop_loss = result.get("stop_loss", round(c_price * 0.97, 2))
        target = result.get("target", round(c_price * 1.08, 2))
        stop_dist = c_price - stop_loss
        risk_amount = TOTAL_CAPITAL * 0.02
        shares = int(risk_amount / stop_dist / 100) * 100 if stop_dist > 0 else 1000
        lots = shares // 100

        results.append({
            "code": code, "name": name,
            "strategy": "仙人指路",
            "signal_types": "仙人指路",
            "price": round(c_price, 2),
            "score": score,
            "score_label": _score_label(score),
            "reasons": reasons,
            "upper_shadow": round(upper_shadow, 2),
            "body": round(body, 2),
            "shadow_ratio": round(ratio, 1),
            "vol_ratio": round(vol_ratio, 2),
            "chg_5d": round(chg_5d, 1),
            "macd_golden": result.get("macd_golden", False),
            "macd_dif": result.get("macd_dif", 0),
            "ma5": result.get("ma5", 0),
            "ma20": result.get("ma20", 0),
            "stop_loss": stop_loss,
            "stop_pct": round((stop_loss / c_price - 1) * 100, 1),
            "target": target,
            "odd": odd,
            "conservative_odd": result.get("conservative_odd", odd),
            "shares": shares, "lots": lots,
            "position_value": round(c_price * shares, 0),
            "max_loss": round((stop_loss - c_price) * shares, 0),
            "buy_action": "次日高开+放量跟进",
            "buy_action_color": "#c62828",
            "days_ago": result.get("days_ago", 0),
            "date": result.get("date", ""),
            "latest_price": result.get("latest_price", c_price),
        })
        print(f"评分{score} OK")

    # 按评分排序，取前8
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:MAX_PER_STRATEGY]


def _score_label(score: int) -> str:
    if score >= 85:
        return "S级"
    elif score >= 70:
        return "A级"
    elif score >= 55:
        return "B级"
    elif score >= 40:
        return "C级"
    else:
        return "D级"


def _score_color(score: int) -> str:
    if score >= 85:
        return "#c62828"
    elif score >= 70:
        return "#e65100"
    elif score >= 55:
        return "#2e7d32"
    elif score >= 40:
        return "#1976d2"
    else:
        return "#888"


def generate_html(breakout_results: list, xianren_results: list, today: str) -> str:
    """生成HTML报告"""

    def _make_breakout_rows():
        rows = ""
        for r in breakout_results:
            odd_color = "#c62828" if r["conservative_odd"] >= 3 else "#e65100" if r["conservative_odd"] >= 2 else "#888"
            rows += f"""
    <tr>
      <td><b>{r['name']}</b><br><span class="code">{r['code']}</span></td>
      <td><span class="tag" style="background:{_score_color(r['score'])}20;color:{_score_color(r['score'])}">{r['score_label']} ({r['score']}分)</span></td>
      <td class="price">{r['price']}</td>
      <td>{r['vol_ratio']}</td>
      <td class="price">{'金叉' if r['macd_golden'] else '—'}</td>
      <td>{'多头' if r['ma5'] > r['ma10'] > r['ma20'] else '—'}</td>
      <td class="price">{r['breakout_level']}</td>
      <td class="price" style="color:{odd_color}">{r['conservative_odd']}:1</td>
      <td>{r['buy_action']}</td>
      <td>
        <div class="reasons">{'; '.join(r['reasons'][:4])}</div>
      </td>
    </tr>"""
        return rows

    def _make_xianren_rows():
        rows = ""
        for r in xianren_results:
            odd_color = "#c62828" if r["odd"] >= 3 else "#e65100" if r["odd"] >= 2 else "#888"
            rows += f"""
    <tr>
      <td><b>{r['name']}</b><br><span class="code">{r['code']}</span></td>
      <td><span class="tag" style="background:{_score_color(r['score'])}20;color:{_score_color(r['score'])}">{r['score_label']} ({r['score']}分)</span></td>
      <td class="price">{r['price']}</td>
      <td>{r['vol_ratio']}</td>
      <td class="price">{r['upper_shadow']}/{r['body']} ({r['shadow_ratio']}x)</td>
      <td class="price">{r['chg_5d']}%</td>
      <td class="price">{r['stop_loss']}</td>
      <td class="price" style="color:{odd_color}">{r['odd']}:1</td>
      <td>{r['buy_action']}</td>
      <td>
        <div class="reasons">{'; '.join(r['reasons'][:4])}</div>
      </td>
    </tr>"""
        return rows

    def _make_breakout_detail_cards():
        cards = ""
        for r in breakout_results:
            cards += f"""
<div class="card">
  <div class="card-header">
    <span class="card-title">{r['name']} {r['code']}</span>
    <span class="tag" style="background:{_score_color(r['score'])}20;color:{_score_color(r['score'])};border:1px solid {_score_color(r['score'])}40">{r['score_label']} · {r['score']}分</span>
  </div>
  <div class="card-body">
    <div class="metrics">
      <div><span>现价</span><span class="price">{r['price']}</span></div>
      <div><span>20日涨幅</span><span>{r['chg_20d']}%</span></div>
      <div><span>量比</span><span>{r['vol_ratio']}</span></div>
      <div><span>ATR</span><span>{r['atr']} ({r['atr_pct']}%)</span></div>
      <div><span>MA5/10/20/60</span><span>{r['ma5']}/{r['ma10']}/{r['ma20']}/{r['ma60']}</span></div>
      <div><span>MACD</span><span>{'金叉' if r['macd_golden'] else '死叉'}</span></div>
      <div><span>布林位置</span><span>{r['boll_pos']}%</span></div>
      <div><span>突破位</span><span class="price">{r['breakout_level']}</span></div>
    </div>
    <div class="plan-box">
      <div class="plan-row">
        <div class="plan-label">买入方式</div>
        <div class="plan-value" style="color:{r['buy_action_color']}"><b>{r['buy_action']}</b></div>
      </div>
      <div class="plan-row">
        <div class="plan-label">止损价</div>
        <div class="plan-value">{r['stop_loss']} ({r['stop_pct']}%)</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">仓位</div>
        <div class="plan-value">{r['lots']}手 ({r['shares']}股) ≈ {r['position_value']:,.0f}元</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">最大亏损</div>
        <div class="plan-value" style="color:#c62828">{r['max_loss']:,.0f}元</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">保守赔率</div>
        <div class="plan-value" style="color:{odd_color}"><b>{r['conservative_odd']}:1</b></div>
      </div>
    </div>
    <div class="reasons">{' · '.join(r['reasons'])}</div>
  </div>
</div>"""
        return cards

    def _make_xianren_detail_cards():
        cards = ""
        for r in xianren_results:
            odd_color = "#c62828" if r["odd"] >= 3 else "#e65100" if r["odd"] >= 2 else "#888"
            cards += f"""
<div class="card">
  <div class="card-header">
    <span class="card-title">{r['name']} {r['code']}</span>
    <span class="tag" style="background:{_score_color(r['score'])}20;color:{_score_color(r['score'])};border:1px solid {_score_color(r['score'])}40">{r['score_label']} · {r['score']}分</span>
  </div>
  <div class="card-body">
    <div class="metrics">
      <div><span>现价</span><span class="price">{r['price']}</span></div>
      <div><span>5日涨幅</span><span>{r['chg_5d']}%</span></div>
      <div><span>量比</span><span>{r['vol_ratio']}</span></div>
      <div><span>上影/实体</span><span>{r['upper_shadow']}/{r['body']} ({r['shadow_ratio']}x)</span></div>
      <div><span>MA5/MA20</span><span>{r['ma5']}/{r['ma20']}</span></div>
      <div><span>MACD</span><span>{'金叉' if r['macd_golden'] else 'DIF=' + str(r['macd_dif'])}</span></div>
      <div><span>形态日</span><span>{r['date']} ({r['days_ago']}天前)</span></div>
      <div><span>最新价</span><span class="price">{r['latest_price']}</span></div>
    </div>
    <div class="plan-box">
      <div class="plan-row">
        <div class="plan-label">买入条件</div>
        <div class="plan-value" style="color:{r['buy_action_color']}"><b>{r['buy_action']}</b></div>
      </div>
      <div class="plan-row">
        <div class="plan-label">止损价</div>
        <div class="plan-value">{r['stop_loss']} ({r['stop_pct']}%)</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">目标位</div>
        <div class="plan-value">{r['target']}</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">仓位</div>
        <div class="plan-value">{r['lots']}手 ({r['shares']}股) ≈ {r['position_value']:,.0f}元</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">最大亏损</div>
        <div class="plan-value" style="color:#c62828">{r['max_loss']:,.0f}元</div>
      </div>
      <div class="plan-row">
        <div class="plan-label">赔率</div>
        <div class="plan-value" style="color:{odd_color}"><b>{r['odd']}:1</b></div>
      </div>
    </div>
    <div class="reasons">{' · '.join(r['reasons'])}</div>
  </div>
</div>"""
        return cards

    odd_color = "#c62828"

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>每日双策略选股 - {today}</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:'Microsoft YaHei','PingFang SC',Arial,sans-serif; background:#f0f2f5; color:#222; line-height:1.6; padding:16px; }}
.container {{ max-width:1100px; margin:0 auto; background:#fff; border-radius:12px; padding:28px; box-shadow:0 2px 12px rgba(0,0,0,0.06); }}
h1 {{ font-size:22px; font-weight:600; border-bottom:3px solid #c62828; padding-bottom:10px; margin-bottom:8px; color:#1a1a2e; }}
h2 {{ font-size:16px; font-weight:500; color:#1a1a2e; margin-top:28px; margin-bottom:12px; padding-left:8px; border-left:4px solid #c62828; }}
h2.strategy2 {{ border-left-color: #1976d2; }}
.meta {{ color:#888; font-size:13px; margin-bottom:20px; }}
.summary {{ background:#f8f9fa; border-radius:8px; padding:14px 18px; margin:14px 0; font-size:13px; line-height:1.8; }}
.summary strong {{ color:#1a1a2e; }}

.tag {{ display:inline-block; padding:2px 10px; border-radius:4px; font-size:12px; font-weight:500; }}
.tag-dual {{ background:#fce4ec; color:#c62828; }}
.tag-strategy {{ background:#e3f2fd; color:#1565c0; }}

.alert {{ background:#fff8e1; border:1px solid #ffc107; border-radius:8px; padding:12px 16px; margin:14px 0; font-size:13px; line-height:1.8; }}
.alert-red {{ background:#fdecea; border:1px solid #e94560; }}
.alert-green {{ background:#e8f5e9; border:1px solid #2e7d32; }}

.step {{ display:flex; gap:12px; margin:8px 0; align-items:flex-start; }}
.step-num {{ background:#c62828; color:#fff; width:24px; height:24px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:12px; flex-shrink:0; font-weight:500; }}
.step-num.blue {{ background:#1976d2; }}
.step-content {{ font-size:13px; padding-top:2px; }}

/* 表格样式 */
table {{ width:100%; border-collapse:collapse; margin:12px 0; font-size:12px; }}
th {{ background:#1a1a2e; color:#fff; padding:10px 8px; text-align:left; font-weight:500; font-size:12px; }}
td {{ padding:10px 8px; border-bottom:1px solid #eee; vertical-align:top; }}
tr:nth-child(even) {{ background:#fafbfc; }}
tr:hover {{ background:#f0f4ff; }}
.price {{ font-family:Consolas,'Courier New',monospace; font-weight:500; }}
.code {{ font-size:11px; color:#888; }}
.reasons {{ font-size:11px; color:#666; line-height:1.5; }}

/* 卡片样式 */
.cards {{ display:grid; grid-template-columns:1fr; gap:14px; margin:14px 0; }}
.card {{ border:1px solid #e8e8e8; border-radius:10px; overflow:hidden; }}
.card-header {{ background:#fafbfc; padding:12px 16px; display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #e8e8e8; }}
.card-title {{ font-size:15px; font-weight:500; color:#1a1a2e; }}
.card-body {{ padding:14px 16px; }}
.metrics {{ display:grid; grid-template-columns:repeat(4,1fr); gap:6px 12px; margin-bottom:12px; padding-bottom:12px; border-bottom:1px solid #eee; }}
.metrics div {{ font-size:12px; }}
.metrics div span:first-child {{ color:#888; display:block; font-size:11px; margin-bottom:2px; }}
.metrics div span:last-child {{ font-family:Consolas,monospace; font-weight:500; }}
.plan-box {{ background:#f8f9fa; border-radius:6px; padding:10px 12px; margin:10px 0; }}
.plan-row {{ display:flex; justify-content:space-between; padding:4px 0; font-size:12px; border-bottom:1px dashed #e0e0e0; }}
.plan-row:last-child {{ border-bottom:none; }}
.plan-label {{ color:#666; }}
.plan-value {{ font-family:Consolas,monospace; font-weight:500; }}

.footer {{ margin-top:28px; padding-top:14px; border-top:1px solid #eee; color:#aaa; font-size:11px; line-height:1.8; }}

@media(max-width:768px) {{
  .container {{ padding:14px; }}
  .metrics {{ grid-template-columns:1fr 1fr; }}
  table {{ font-size:11px; }}
  th, td {{ padding:6px 4px; }}
}}
</style>
</head>
<body>
<div class="container">

<h1>每日双策略选股报告</h1>
<div class="meta">生成时间：{today} | 数据基准：{today}收盘 | 每个策略最多8只 | 单票预算约25万</div>

<div class="summary">
  <strong>策略1：突破买入</strong> — 扫描布林上轨突破 + 跳空向上 + 均线多头上轨，筛选放量+趋势良好+非高位的标的<br>
  <strong>策略2：仙人指路</strong> — 扫描长上影洗盘形态，筛选缩量+小阳攀升+MACD配合的标的<br>
  <strong>执行方式：</strong>收盘后看报告 → 次日9:30开盘按条件执行（或挂条件单）→ 白天不盯盘
</div>

<h2>一、突破买入候选（{len(breakout_results)}只）</h2>
<table>
  <thead>
    <tr>
      <th>股票</th>
      <th>评分</th>
      <th>现价</th>
      <th>量比</th>
      <th>MACD</th>
      <th>均线</th>
      <th>突破位</th>
      <th>赔率</th>
      <th>买入方式</th>
      <th>核心逻辑</th>
    </tr>
  </thead>
  <tbody>
    {_make_breakout_rows()}
  </tbody>
</table>

<div class="alert">
  <strong>突破买入执行要点：</strong><br>
  1. <b>直接突破买入</b>：次日开盘即突破昨日收盘价+1%，且量比>1.5 → 9:35前市价买入<br>
  2. <b>待确认</b>：接近突破位但未确认 → 挂条件单（突破位+0.5%自动买入）<br>
  3. <b>等回踩</b>：未突破 → 不操作，等回踩到突破位附近再考虑<br>
  4. <b>止损同步挂</b>：买入同时挂止损单，跌破即走
</div>

<h2>二、仙人指路候选（{len(xianren_results)}只）</h2>
<table>
  <thead>
    <tr>
      <th>股票</th>
      <th>评分</th>
      <th>现价</th>
      <th>量比</th>
      <th>上影/实体</th>
      <th>5日涨幅</th>
      <th>止损</th>
      <th>赔率</th>
      <th>买入条件</th>
      <th>核心逻辑</th>
    </tr>
  </thead>
  <tbody>
    {_make_xianren_rows()}
  </tbody>
</table>

<div class="alert alert-green">
  <strong>仙人指路执行要点：</strong><br>
  1. <b>次日高开+放量</b>：开盘价比昨日收盘高1%以上，且量比>1.5 → 9:35前跟进<br>
  2. <b>低开或平开</b>：放弃，不追（洗盘后低开说明主力还没准备好）<br>
  3. <b>买入即设止损</b>：上影低点-2%为止损位，跌破立即走<br>
  4. <b>目标位分批止盈</b>：到达目标位平半仓，剩余移动止盈
</div>

<h2>三、突破买入详细交易计划</h2>
<div class="cards">
    {_make_breakout_detail_cards()}
</div>

<h2 class="strategy2">四、仙人指路详细交易计划</h2>
<div class="cards">
    {_make_xianren_detail_cards()}
</div>

<div class="alert alert-red">
  <strong>通用止损铁律：</strong><br>
  • 任何买入的票，亏损达到 <b>单笔风险上限（约4万/2%）</b> 无条件止损，不等信号<br>
  • 突破买入止损：买入价下方 2×ATR 或 5%（取小）<br>
  • 仙人指路止损：上影低点下方 2%<br>
  • 买入后录入持仓系统，每日收盘自动检测卖出信号
</div>

<div class="summary">
  <strong>每日操作流程：</strong><br>
  <div class="step"><div class="step-num">1</div><div class="step-content"><strong>收盘后（15:30）</strong>：运行选股程序 → 生成本报告</div></div>
  <div class="step"><div class="step-num">2</div><div class="step-content"><strong>晚上看报告</strong>：标记想买的票，计算手数，准备次日条件单</div></div>
  <div class="step"><div class="step-num">3</div><div class="step-content"><strong>次日9:30</strong>：按报告执行买入/不操作，2分钟搞定</div></div>
  <div class="step"><div class="step-num">4</div><div class="step-content"><strong>次日收盘后</strong>：检测持仓卖出信号 + 再次选股，循环往复</div></div>
</div>

<div class="footer">
  双策略选股器 v1.0 | 数据源：腾讯自选股(westock-tool) | 信号有滞后性，实盘收益会低于回测<br>
  突破买入策略：boll_bt_upper + rise_big_up + ma_long_boll_bt_mid | 仙人指路策略：xianrenzhilu<br>
  投资有风险，决策需谨慎。本报告仅供参考，不构成投资建议。
</div>

</div>
</body>
</html>"""

    return html


def main():
    import argparse
    parser = argparse.ArgumentParser(description="双策略选股器")
    parser.add_argument("--breakout", action="store_true", help="仅运行突破买入")
    parser.add_argument("--xianren", action="store_true", help="仅运行仙人指路")
    parser.add_argument("--report", action="store_true", help="仅生成报告（从已有结果）")
    args = parser.parse_args()

    today = datetime.now().strftime("%Y-%m-%d")
    OUTPUT_DIR.mkdir(exist_ok=True)

    breakout_results = []
    xianren_results = []

    if not args.report:
        if not args.xianren:
            breakout_results = scan_breakout_candidates()
        if not args.breakout:
            xianren_results = scan_xianren_candidates()

    # 生成HTML
    html = generate_html(breakout_results, xianren_results, today)
    html_path = OUTPUT_DIR / f"dual_strategy_{today}.html"
    html_path.write_text(html, encoding="utf-8")

    print(f"\n{'='*55}")
    print(f"  报告已生成: {html_path}")
    print(f"  突破买入: {len(breakout_results)} 只")
    print(f"  仙人指路: {len(xianren_results)} 只")
    print(f"{'='*55}")

    return breakout_results, xianren_results, html_path


if __name__ == "__main__":
    main()
