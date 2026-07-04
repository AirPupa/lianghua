"""持仓信号检测器 - 每日收盘后跑，判断持仓是否该卖出

工作流程:
  1. 从 trade.db 读取所有 open 状态持仓
  2. 用 westock-data 拉每只股票最近60根日K
  3. 计算 MACD(12,26,9) / 均线(5,10,20,60) / 布林带(20,2)
  4. 按卖出规则判断(自动匹配买入信号类型) + 8%止损
  5. 结果写入 daily_signals 表
  6. 生成 HTML 报告

卖出规则:
  - MACD类买入 → MACD死叉卖出
  - 均线多头买入 → 5日下穿20日均线卖出
  - 布林突破买入 → 跌破布林中轨卖出
  - 通用：亏损8%无条件止损

用法:
  python hold_check.py                # 检测DB中所有持仓
  python hold_check.py sh601677       # 临时检测指定股票(不写DB)
"""
import sys
import os
import json
import subprocess
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db
from indicators import calc_odd_ratios

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_DATA = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-data\scripts\index.js"

OUTPUT_DIR = Path(__file__).parent.parent / "outputs"
DEFAULT_STOP_LOSS = -8.0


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


def calc_macd(closes: np.ndarray):
    n = len(closes)
    if n < 30:
        return 0, 0, 0, False, False, False
    ema12 = np.zeros(n)
    ema26 = np.zeros(n)
    ema12[0] = closes[0]
    ema26[0] = closes[0]
    for i in range(1, n):
        ema12[i] = closes[i] * 2 / 13 + ema12[i - 1] * 11 / 13
        ema26[i] = closes[i] * 2 / 27 + ema26[i - 1] * 25 / 27
    dif = ema12 - ema26
    dea = np.zeros(n)
    dea[0] = dif[0]
    for i in range(1, n):
        dea[i] = dif[i] * 2 / 10 + dea[i - 1] * 8 / 10
    macd = (dif - dea) * 2
    is_golden = dif[-1] > dea[-1]
    is_death_today = dif[-1] < dea[-1] and dif[-2] >= dea[-2]
    red_shrink = macd[-1] < macd[-2] and macd[-1] > 0
    return dif[-1], dea[-1], macd[-1], is_golden, is_death_today, red_shrink


def analyze_stock(code: str, name: str, buy_price: float = None,
                  signal_type: str = None, stop_loss_pct: float = DEFAULT_STOP_LOSS) -> dict:
    klines = fetch_kline(code)
    if len(klines) < 30:
        return {"code": code, "name": name, "error": f"数据不足({len(klines)}根)"}

    closes = np.array([k["last"] for k in klines])
    highs = [k["high"] for k in klines]
    lows = [k["low"] for k in klines]
    price = float(closes[-1])
    n = len(closes)

    ma5 = float(closes[-5:].mean())
    ma10 = float(closes[-10:].mean())
    ma20 = float(closes[-20:].mean())
    ma60 = float(closes[-60:].mean()) if n >= 60 else float(closes.mean())
    ma_bull = ma5 > ma10 > ma20 > ma60

    prev_ma5 = float(closes[-6:-1].mean())
    prev_ma20 = float(closes[-21:-1].mean())
    ma_death_cross = prev_ma5 > prev_ma20 and ma5 < ma20

    dif, dea, macd_bar, macd_golden, macd_death, red_shrink = calc_macd(closes)

    mid = ma20
    std = float(closes[-20:].std())
    upper = mid + 2 * std
    lower = mid - 2 * std
    boll_pos = (price - lower) / (upper - lower) * 100 if upper != lower else 50
    below_mid = price < mid

    # 止损
    stop_loss = False
    pnl_pct = None
    if buy_price and buy_price > 0:
        pnl_pct = (price - buy_price) / buy_price * 100
        if pnl_pct <= stop_loss_pct:
            stop_loss = True

    # 按买入信号类型匹配卖出规则
    sell_signals = []
    sig = (signal_type or "").upper()
    if "MACD" in sig or not signal_type:
        if macd_death:
            sell_signals.append("MACD死叉(DIF下穿DEA)")
    if "均线" in sig or not signal_type:
        if ma_death_cross:
            sell_signals.append("均线死叉(5日下穿20日)")
    if "布林" in sig or not signal_type:
        if below_mid:
            sell_signals.append("跌破布林中轨")
    if red_shrink and macd_golden:
        sell_signals.append("MACD红柱缩短(预警)")
    if stop_loss:
        sell_signals.append(f"止损(亏损{pnl_pct:.1f}%)")

    # 综合建议
    strong_sell = bool(sell_signals and not sell_signals[-1].endswith("(预警)")) or stop_loss
    only_warn = bool(sell_signals) and not strong_sell
    if strong_sell:
        action, action_color = "卖出", "#e94560"
    elif only_warn:
        action, action_color = "观望/减仓", "#ff9800"
    else:
        action, action_color = "持有", "#2e7d32"

    # === 持仓赔率评估(以现价为基准，评估继续持有的价值) ===
    odd_eval = calc_odd_ratios(closes, highs, lows, price)

    return {
        "code": code, "name": name, "price": round(price, 2),
        "ma5": round(ma5, 2), "ma10": round(ma10, 2),
        "ma20": round(ma20, 2), "ma60": round(ma60, 2),
        "ma_bull": ma_bull, "ma_death_cross": ma_death_cross,
        "dif": round(float(dif), 3), "dea": round(float(dea), 3),
        "macd_bar": round(float(macd_bar), 3),
        "macd_golden": macd_golden, "macd_death": macd_death, "red_shrink": red_shrink,
        "boll_upper": round(upper, 2), "boll_mid": round(mid, 2), "boll_lower": round(lower, 2),
        "boll_pos": round(boll_pos, 0), "below_mid": below_mid,
        "buy_price": buy_price, "pnl_pct": round(pnl_pct, 1) if pnl_pct is not None else None,
        "stop_loss": stop_loss,
        "sell_signals": sell_signals, "action": action, "action_color": action_color,
        "signal_type": signal_type,
        "odd_eval": odd_eval,
        "hold_odd": odd_eval.get("recommended_odd", 0),
        "chg_5d": round((price / float(closes[-6]) - 1) * 100, 2) if n >= 6 else 0,
        "chg_20d": round((price / float(closes[-21]) - 1) * 100, 2) if n >= 21 else 0,
    }


def generate_html(results: list[dict], check_date: str) -> Path:
    html_path = OUTPUT_DIR / f"hold_check_{check_date}.html"
    rows = ""
    for r in results:
        if "error" in r:
            rows += f'<tr><td>{r["name"]}</td><td colspan="9" style="color:#999">{r["error"]}</td></tr>'
            continue
        sigs = r["sell_signals"]
        if sigs:
            signals_html = "<br>".join(
                f'<span style="color:#e94560">⚠ {s}</span>' if "预警" not in s
                else f'<span style="color:#ff9800">⚠ {s}</span>'
                for s in sigs
            )
        else:
            signals_html = '<span style="color:#2e7d32">无卖出信号</span>'
        pnl_html = (f'<span style="color:{"#e94560" if r["pnl_pct"]<0 else "#2e7d32"}">{r["pnl_pct"]:+.1f}%</span>'
                    if r["pnl_pct"] is not None else '<span style="color:#999">未填买入价</span>')
        ma_status = "多头✓" if r["ma_bull"] else "非多头✗"
        macd_status = "金叉✓" if r["macd_golden"] else "死叉✗"
        boll_status = "中轨上方✓" if not r["below_mid"] else "中轨下方✗"
        sig_type = r.get("signal_type") or "通用"
        rows += f"""
        <tr style="{'background:#fdecea' if r['action']=='卖出' else ('background:#fff8e1' if r['action']=='观望/减仓' else '')}">
          <td><strong>{r['name']}</strong><br><span style="color:#999;font-size:11px">{r['code']} | {sig_type}</span></td>
          <td class="price-cell">{r['price']:.2f}</td>
          <td>{pnl_html}</td>
          <td>{ma_status}<br><span style="font-size:11px;color:#888">MA5:{r['ma5']} MA20:{r['ma20']}</span></td>
          <td>{macd_status}<br><span style="font-size:11px;color:#888">DIF:{r['dif']} DEA:{r['dea']}</span></td>
          <td>{boll_status}<br><span style="font-size:11px;color:#888">位置:{r['boll_pos']}%</span></td>
          <td>{r['chg_5d']:+.1f}% / {r['chg_20d']:+.1f}%</td>
          <td>{signals_html}</td>
          <td><strong style="color:{r['action_color']}">{r['action']}</strong></td>
        </tr>"""

    sell_count = sum(1 for r in results if r.get("action") == "卖出")
    hold_count = sum(1 for r in results if r.get("action") == "持有")
    watch_count = sum(1 for r in results if r.get("action") == "观望/减仓")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>持仓信号检测 - {check_date}</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:'Microsoft YaHei',Arial,sans-serif; background:#f5f5f5; color:#222; line-height:1.6; padding:16px; }}
.container {{ max-width:1000px; margin:0 auto; background:#fff; border-radius:12px; padding:24px; box-shadow:0 2px 8px rgba(0,0,0,0.08); }}
h1 {{ font-size:20px; font-weight:500; border-bottom:3px solid #e94560; padding-bottom:10px; margin-bottom:8px; }}
.meta {{ color:#888; font-size:13px; margin-bottom:16px; }}
.summary {{ display:flex; gap:12px; margin:12px 0; flex-wrap:wrap; }}
.summary-item {{ padding:8px 16px; border-radius:8px; font-size:14px; }}
.summary-sell {{ background:#fdecea; color:#c62828; }}
.summary-hold {{ background:#e8f5e9; color:#2e7d32; }}
.summary-watch {{ background:#fff3e0; color:#e65100; }}
table {{ width:100%; border-collapse:collapse; margin:10px 0; font-size:13px; }}
th {{ background:#16213e; color:#fff; padding:10px 8px; text-align:left; font-weight:500; font-size:12px; }}
td {{ padding:10px 8px; border-bottom:1px solid #eee; vertical-align:top; }}
tr:nth-child(even) {{ background:#f9f9f9; }}
.price-cell {{ font-family:Consolas,monospace; }}
.alert {{ background:#fff3cd; border:1px solid #ffc107; border-radius:8px; padding:12px 16px; margin:12px 0; font-size:13px; }}
.footer {{ margin-top:24px; padding-top:12px; border-top:1px solid #eee; color:#aaa; font-size:11px; }}
</style>
</head>
<body>
<div class="container">
<h1>持仓信号检测</h1>
<div class="meta">检测日期：{check_date} | 数据截止：最新收盘 | 止损线：亏损8%</div>
<div class="summary">
  <div class="summary-item summary-sell">卖出：{sell_count} 只</div>
  <div class="summary-item summary-watch">观望/减仓：{watch_count} 只</div>
  <div class="summary-item summary-hold">持有：{hold_count} 只</div>
</div>
<table>
<thead><tr>
  <th>股票</th><th>最新价</th><th>盈亏</th><th>均线状态</th><th>MACD状态</th><th>布林状态</th><th>5日/20日涨跌</th><th>卖出信号</th><th>建议</th>
</tr></thead>
<tbody>
{rows}
</tbody>
</table>
<div class="alert">
<strong>卖出规则：</strong><br>
• MACD类买入 → MACD死叉(DIF下穿DEA)卖出<br>
• 均线多头买入 → 5日均线下穿20日均线卖出<br>
• 布林突破买入 → 收盘跌破布林中轨卖出<br>
• 通用止损 → 任何股票亏损8%无条件卖出<br>
• 预警 → MACD红柱缩短表示动能减弱，可减仓观望
</div>
<div class="footer">数据源：腾讯自选股(westock-data) | 信号检测已存入 trade.db | 投资有风险，决策需谨慎</div>
</div>
</body>
</html>"""
    html_path.write_text(html, encoding="utf-8")
    return html_path


def main():
    db.init_db()
    today = datetime.now().strftime("%Y-%m-%d")
    print(f"持仓信号检测 - {today}\n")

    # 临时检测模式（命令行传代码，不写DB）
    if len(sys.argv) > 1:
        codes = sys.argv[1:]
        stocks = [{"code": c, "name": c, "buy_price": None, "signal_type": None,
                   "id": None, "stop_loss_pct": DEFAULT_STOP_LOSS} for c in codes]
        write_db = False
    else:
        stocks = db.list_holdings('open')
        write_db = True
        if not stocks:
            print("数据库无持仓。用法: python hold_manager.py add sh601677 明泰铝业 ...")
            return

    print(f"检测 {len(stocks)} 只股票...\n")
    results = []
    for s in stocks:
        print(f"  分析 {s.get('name', s['code'])} ({s['code']})...", end=" ")
        r = analyze_stock(
            s["code"], s.get("name", s["code"]),
            buy_price=s.get("buy_price"),
            signal_type=s.get("signal_type"),
            stop_loss_pct=s.get("stop_loss_pct", DEFAULT_STOP_LOSS)
        )
        if "error" not in r:
            print(f"价格={r['price']}  建议={r['action']}  信号={r['sell_signals'] or '无'}")
            if write_db:
                db.add_daily_signal(
                    check_date=today, holding_id=s.get("id"),
                    code=s["code"], name=s.get("name", s["code"]),
                    price=r["price"], pnl_pct=r.get("pnl_pct"),
                    ma_bull=r["ma_bull"], ma_death_cross=r["ma_death_cross"],
                    macd_golden=r["macd_golden"], macd_death=r["macd_death"],
                    below_boll_mid=r["below_mid"], red_shrink=r["red_shrink"],
                    sell_signals=json.dumps(r["sell_signals"], ensure_ascii=False),
                    action=r["action"]
                )
        else:
            print(f"失败: {r['error']}")
        results.append(r)

    OUTPUT_DIR.mkdir(exist_ok=True)
    html_path = generate_html(results, today)
    print(f"\n报告已生成: {html_path}")

    print(f"\n{'='*55}")
    print(f"检测摘要 ({today})")
    print(f"{'='*55}")
    for r in results:
        if "error" in r:
            print(f"  {r.get('name','?'):6s} → {r['error']}")
            continue
        sig = (", ".join(r["sell_signals"]) if r["sell_signals"] else "信号正常")
        hold_odd = r.get("hold_odd", 0)
        odd_tag = f" 持仓赔率{hold_odd}:1" if hold_odd else ""
        print(f"  {r['name']:6s} {r['price']:>7.2f} → {r['action']:8s} | {sig}{odd_tag}")
    return results


if __name__ == "__main__":
    main()
