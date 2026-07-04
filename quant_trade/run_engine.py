"""量化交易决策引擎 - 运行入口

用法:
  python run_engine.py                              # 默认: 从DB读持仓 + 扫描全沪深市场候选
  python run_engine.py --no-scan                    # 仅持仓决策,不扫描候选
  python run_engine.py --scan-strategies breakout   # 只扫突破类策略源
  python run_engine.py --scan-strategies pullback   # 只扫回踩/仙人指路类策略源
  python run_engine.py --portfolio pos.json         # 自定义持仓(JSON文件)
  python run_engine.py --universe cand.json         # 自定义候选(JSON文件,跳过全市场扫描)
  python run_engine.py --json-only                  # 仅输出JSON,不生成HTML

全市场扫描策略源(沪沪深全市场):
  突破类(breakout): 布林上轨突破/布林中轨突破/跳空向上/均线多头上轨/长阳指路/出水芙蓉/涨停回马枪
  回踩类(pullback): 仙人指路/均线多头发散/MACD金叉/MACD红波/KDJ金叉/均线粘连/主力抢筹

输出:
  1. 终端打印严格JSON
  2. outputs/decision_<日期>.json  (JSON结果)
  3. outputs/decision_<日期>.html  (可视化报告)
"""
import sys
import os
import json
import argparse
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from decision_engine import (decide, TOTAL_CAPITAL, _scan_market,
                              SCAN_BREAKOUT_STRATEGIES, SCAN_PULLBACK_STRATEGIES)
import db

OUTPUT_DIR = Path(__file__).parent.parent / "outputs"


def load_json_file(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def gen_html_report(result: dict, today: str) -> Path:
    """生成可视化HTML报告"""
    holdings = result["holdings"]
    candidates = result["buy_candidates"]
    summary = result["summary"]

    # === 持仓表 ===
    hold_rows = ""
    for h in holdings:
        action = h["action"]
        color = {"SELL": "#e94560", "WATCH": "#ff9800", "HOLD": "#2e7d32"}.get(action, "#666")
        bg = {"SELL": "#fdecea", "WATCH": "#fff8e1", "HOLD": "#e8f5e9"}.get(action, "")
        d = h.get("detail") or {}
        pnl = d.get("pnl_pct")
        pnl_html = (f'<span style="color:{"#e94560" if pnl<0 else "#2e7d32"}">{pnl:+.1f}%</span>'
                    if pnl is not None else "—")
        sell_conds = " / ".join(d.get("sell_conditions_hit", [])) or '<span style="color:#2e7d32">无</span>'
        hold_rows += f"""
        <tr style="background:{bg}">
          <td><strong>{h.get('name','')}</strong><br><span style="color:#999;font-size:11px">{h['symbol']}</span></td>
          <td class="price">{d.get('price','—')}</td>
          <td>{pnl_html}</td>
          <td>{'多头✓' if d.get('macd_golden') else '死叉✗'}</td>
          <td>{sell_conds}</td>
          <td><strong style="color:{color}">{action}</strong></td>
          <td style="font-size:12px;color:#555">{h['reason']}</td>
        </tr>"""

    # === 候选股表 ===
    cand_rows = ""
    for c in candidates:
        decision = c["decision"]
        dec_color = {"BUY": "#2e7d32", "SKIP": "#999"}.get(decision, "#666")
        dec_bg = "#e8f5e9" if decision == "BUY" else ""
        strat_label = "突破买入" if c["strategy"] == "breakout" else "仙人指路/回踩"
        odd = c["risk_reward_ratio"]
        odd_color = "#2e7d32" if odd >= 2.5 else ("#ff9800" if odd >= 1.8 else "#e94560")
        # 扫描来源(命中了哪些策略源)
        scan_src = c.get("scan_signals") or []
        scan_html = ("<br><span style='font-size:10px;color:#1976d2'>来源:" + "+".join(scan_src[:3]) + "</span>") if scan_src else ""
        cand_rows += f"""
        <tr style="background:{dec_bg}">
          <td><strong>{c.get('name','')}</strong><br><span style="color:#999;font-size:11px">{c['symbol']}</span>{scan_html}</td>
          <td>{strat_label}</td>
          <td class="price">{c['buy_price_a']}</td>
          <td class="price">{c['buy_price_b']}</td>
          <td class="price" style="color:#e94560">{c['stop_loss']}</td>
          <td>{c['expected_return']}</td>
          <td><strong style="color:{odd_color}">{odd}:1</strong></td>
          <td><strong style="color:{dec_color}">{decision}</strong><br><span style="font-size:11px;color:#888">{c.get('decision_label','')}</span></td>
          <td style="font-size:11px;color:#555">{c.get('reason','')}</td>
        </tr>"""

    # === 汇总卡片 ===
    bias = summary["market_bias"]
    bias_label = {"bullish": "看多", "neutral": "中性", "bearish": "看空"}.get(bias, bias)
    bias_color = {"bullish": "#2e7d32", "neutral": "#ff9800", "bearish": "#e94560"}.get(bias, "#666")
    stats = summary.get("stats", {})

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>量化交易决策报告 - {today}</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:'Microsoft YaHei',Arial,sans-serif; background:#f5f5f5; color:#222; line-height:1.6; padding:16px; }}
.container {{ max-width:1100px; margin:0 auto; background:#fff; border-radius:12px; padding:24px; box-shadow:0 2px 8px rgba(0,0,0,.08); }}
h1 {{ font-size:22px; font-weight:600; border-bottom:3px solid #e94560; padding-bottom:10px; margin-bottom:8px; }}
.meta {{ color:#888; font-size:13px; margin-bottom:16px; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin:16px 0; }}
.card {{ padding:14px 16px; border-radius:10px; border-left:4px solid; }}
.card-bias {{ background:#f0f4ff; border-color:#3f51b5; }}
.card-cash {{ background:#fff8e1; border-color:#ff9800; }}
.card-hold {{ background:#e8f5e9; border-color:#2e7d32; }}
.card-buy {{ background:#e3f2fd; border-color:#1976d2; }}
.card-title {{ font-size:12px; color:#888; margin-bottom:4px; }}
.card-value {{ font-size:16px; font-weight:600; }}
h2 {{ font-size:17px; color:#16213e; margin:24px 0 10px; padding-left:8px; border-left:4px solid #e94560; }}
table {{ width:100%; border-collapse:collapse; margin:8px 0; font-size:13px; }}
th {{ background:#16213e; color:#fff; padding:10px 8px; text-align:left; font-weight:500; font-size:12px; }}
td {{ padding:10px 8px; border-bottom:1px solid #eee; vertical-align:top; }}
tr:nth-child(even) {{ background:#f9f9f9; }}
.price {{ font-family:Consolas,monospace; }}
.top {{ background:#fff3cd; border:1px solid #ffc107; border-radius:8px; padding:14px 16px; margin:16px 0; font-size:14px; }}
.top b {{ color:#e65100; }}
.alert {{ background:#fdecea; border:1px solid #e94560; border-radius:8px; padding:12px 16px; margin:12px 0; font-size:13px; }}
.footer {{ margin-top:24px; padding-top:12px; border-top:1px solid #eee; color:#aaa; font-size:11px; }}
.legend {{ font-size:12px; color:#888; margin:8px 0; }}
</style>
</head>
<body>
<div class="container">
<h1>🧠 量化交易决策报告</h1>
<div class="meta">日期：{today} | 总资金：¥{TOTAL_CAPITAL:,} | 单笔风险：2% | 赔率阈值：≥2.5强买 / 1.8~2.5可买 / &lt;1.8放弃</div>

<div class="cards">
  <div class="card card-bias"><div class="card-title">市场倾向</div><div class="card-value" style="color:{bias_color}">{bias_label}</div></div>
  <div class="card card-hold"><div class="card-title">持仓</div><div class="card-value">卖{stats.get('sell_count',0)} / 观{stats.get('watch_count',0)} / 持{stats.get('hold_count',0)}</div></div>
  <div class="card card-buy"><div class="card-title">候选</div><div class="card-value">买{stats.get('buy_count',0)} / 弃{stats.get('skip_count',0)}</div></div>
  <div class="card card-cash"><div class="card-title">资金分配</div><div class="card-value" style="font-size:13px">{summary['cash_allocation']}</div></div>
</div>

<div class="top">🎯 <b>最佳标的：</b>{summary['top_setup']}</div>

<h2>① 持仓决策 (HOLD / SELL / WATCH)</h2>
<div class="legend">卖出规则：满足任意<b>2条</b>即SELL → MACD死叉 / 跌破MA20 / 跌破布林中轨 / 亏损&gt;-8% / 趋势结构破坏</div>
<table>
<thead><tr><th>股票</th><th>现价</th><th>盈亏</th><th>MACD</th><th>卖出条件</th><th>建议</th><th>理由</th></tr></thead>
<tbody>
{hold_rows if hold_rows else '<tr><td colspan="7" style="color:#999;text-align:center">无持仓</td></tr>'}
</tbody>
</table>

<h2>② 候选股决策 (BUY / SKIP)</h2>
<div class="legend">双价格买点：A=突破买点 / B=回踩买点 | 赔率=预期收益/最大风险 | 止损=-3%固定或跌破MA20/布林中轨</div>
<table>
<thead><tr><th>股票</th><th>策略</th><th>A突破买</th><th>B回踩买</th><th>止损</th><th>预期收益</th><th>赔率</th><th>决策</th><th>理由</th></tr></thead>
<tbody>
{cand_rows if cand_rows else '<tr><td colspan="9" style="color:#999;text-align:center">无候选</td></tr>'}
</tbody>
</table>

<div class="alert">
<strong>操作流程：</b><br>
1. 开盘先处理 <b style="color:#e94560">SELL</b> 持仓，无条件卖出<br>
2. <b style="color:#ff9800">WATCH</b> 持仓减半仓观察<br>
3. <b style="color:#2e7d32">HOLD</b> 持仓不动<br>
4. 候选股 <b style="color:#2e7d32">BUY</b> 的按A/B买点挂单，止损严格执行<br>
5. 亏损<b>-3%</b>预警，<b>-8%</b>无条件止损
</div>

<div class="footer">量化交易决策引擎 v1.0 | 数据：腾讯自选股(westock) | 卖出：2条触发制 | 赔率：≥2.5强买 | 投资有风险，决策需谨慎</div>
</div>
</body>
</html>"""
    html_path = OUTPUT_DIR / f"decision_{today}.html"
    html_path.write_text(html, encoding="utf-8")
    return html_path


def main():
    parser = argparse.ArgumentParser(description="量化交易决策引擎 - 运行入口")
    parser.add_argument("--scan", action="store_true", default=True,
                        help="扫描全沪深市场候选(默认开启)")
    parser.add_argument("--no-scan", dest="scan", action="store_false",
                        help="不扫描候选,仅持仓决策")
    parser.add_argument("--scan-strategies", type=str, default="both",
                        choices=["both", "breakout", "pullback"],
                        help="全市场扫描策略组: both=突破+回踩(默认) / breakout=只扫突破类 / pullback=只扫回踩类")
    parser.add_argument("--portfolio", type=str, default=None,
                        help="持仓JSON文件 [{symbol,name,cost_price,signal_type}]")
    parser.add_argument("--universe", type=str, default=None,
                        help="候选股票JSON文件(传了则跳过全市场扫描)")
    parser.add_argument("--json-only", action="store_true",
                        help="仅输出JSON,不生成HTML")
    parser.add_argument("--pretty", action="store_true", help="美化JSON输出")
    args = parser.parse_args()

    today = datetime.now().strftime("%Y-%m-%d")
    OUTPUT_DIR.mkdir(exist_ok=True)

    portfolio = load_json_file(args.portfolio) if args.portfolio else None
    universe = load_json_file(args.universe) if args.universe else None

    print(f"{'='*60}")
    print(f"  量化交易决策引擎 v1.1 | {today}")
    print(f"  总资金 ¥{TOTAL_CAPITAL:,} | 单笔风险 2% | 赔率 ≥2.5强买")
    print(f"{'='*60}")

    # 持仓来源说明
    if portfolio:
        print(f"  持仓来源: 自定义文件({len(portfolio)}只)")
    else:
        db.init_db()
        n = len(db.list_holdings('open'))
        print(f"  持仓来源: 数据库({n}只)")

    # 候选来源说明
    if universe:
        print(f"  候选来源: 自定义文件({len(universe)}只)")
    elif args.scan:
        # 显示扫描策略源
        if args.scan_strategies in ("both", "breakout"):
            print(f"  候选来源: 全沪深市场扫描 [突破类×{len(SCAN_BREAKOUT_STRATEGIES)}策略]")
            for code, name in SCAN_BREAKOUT_STRATEGIES:
                print(f"    · {name}({code})")
        if args.scan_strategies in ("both", "pullback"):
            print(f"  候选来源: 全沪深市场扫描 [回踩/仙人指路类×{len(SCAN_PULLBACK_STRATEGIES)}策略]")
            for code, name in SCAN_PULLBACK_STRATEGIES:
                print(f"    · {name}({code})")
        print(f"\n  开始扫描全沪深市场(每策略限15只)...")
        scanned = _scan_market(args.scan_strategies)
        print(f"  扫描完成: 去重后 {len(scanned)} 只候选")
        # 把扫描结果当universe传给引擎(避免重复扫描)
        universe = scanned
    else:
        print(f"  候选来源: 无(--no-scan)")

    print(f"\n  开始决策(持仓+候选股赔率筛选)...\n")

    result = decide(portfolio=portfolio, universe=universe, scan_market=False)

    # 输出JSON
    indent = 2 if args.pretty else None
    json_str = json.dumps(result, ensure_ascii=False, indent=indent)
    print(json_str)

    # 保存JSON
    json_path = OUTPUT_DIR / f"decision_{today}.json"
    json_path.write_text(json_str, encoding="utf-8")
    print(f"\n[OK] JSON 已保存: {json_path}")

    # 生成HTML
    if not args.json_only:
        html_path = gen_html_report(result, today)
        print(f"[OK] HTML 报告: {html_path}")

    # 终端摘要
    s = result["summary"]
    print(f"\n{'='*55}")
    print(f"  决策摘要")
    print(f"{'='*55}")
    print(f"  市场倾向: {s['market_bias']}")
    print(f"  资金分配: {s['cash_allocation']}")
    print(f"  最佳标的: {s['top_setup']}")
    stats = s.get("stats", {})
    print(f"  持仓: 卖{stats.get('sell_count',0)} 观{stats.get('watch_count',0)} 持{stats.get('hold_count',0)}")
    print(f"  候选: 买{stats.get('buy_count',0)} 弃{stats.get('skip_count',0)}")


if __name__ == "__main__":
    main()
