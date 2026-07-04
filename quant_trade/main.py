"""量化交易系统 v2.0 - 主入口

交互式菜单，集成全部功能:
  1. 全市场选股(信号扫描+赔率筛选)
  2. 买点评估(输入代码出交易计划)
  3. 查看当前持仓
  4. 持仓信号检测(该不该卖)
  5. 录入新持仓
  6. 平仓(卖出记录)
  7. 交易历史
  8. 生成今日综合报告

用法:
  python main.py              # 交互式菜单
  python main.py pick         # 直接选股
  python main.py plan sh601899 # 直接出交易计划
  python main.py check        # 直接检测持仓
"""
import sys
import os
import json
import subprocess
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db
from trade_planner import make_trade_plan, format_plan, TOTAL_CAPITAL, MIN_ODD_RATIO
from hold_check import analyze_stock, generate_html as gen_hold_html

NODE = r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.22.2\node.exe"
WESTOCK_TOOL = r"C:\Program Files\WorkBuddy\resources\app.asar.unpacked\resources\builtin-skills\westock-tool\scripts\index.js"
OUTPUT_DIR = Path(__file__).parent.parent / "outputs"


def run_westock_tool(*args) -> str:
    """调用westock-tool"""
    result = subprocess.run(
        [NODE, WESTOCK_TOOL] + list(args),
        capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    return result.stdout if result.returncode == 0 else result.stderr


def print_table(headers: list, rows: list, widths: list = None):
    """打印ASCII表格"""
    if not widths:
        widths = [max(len(str(h)), max((len(str(r[i])) for r in rows), default=10)) + 2
                  for i, h in enumerate(headers)]
    # 表头
    header_line = "|" + "|".join(f" {h:<{w-2}} " for h, w in zip(headers, widths)) + "|"
    sep_line = "+" + "+".join("-" * w for w in widths) + "+"
    print(sep_line)
    print(header_line)
    print(sep_line)
    for row in rows:
        print("|" + "|".join(f" {str(c):<{w-2}} " for c, w in zip(row, widths)) + "|")
    print(sep_line)


def menu_pick_stocks():
    """1. 全市场选股"""
    print("\n" + "=" * 55)
    print("  全市场选股 (信号扫描 + 赔率筛选)")
    print("=" * 55)
    print("扫描策略: MACD金叉 / 均线多头 / 布林突破")
    print(f"赔率筛选: ≥{MIN_ODD_RATIO}:1 | 单笔风险: 2% | 总资金: {TOTAL_CAPITAL:,}")
    print("\n正在扫描全市场...")

    # 调用westock-tool选股
    all_picks = []
    strategies = [
        ("macd_golden", "MACD金叉"),
        ("ma_long", "均线多头"),
        ("boll_bt_upper", "布林突破"),
    ]

    for strat_code, strat_name in strategies:
        print(f"  扫描 {strat_name}...", end=" ")
        output = run_westock_tool("strategy", strat_code, "--limit", "15", "--raw")
        try:
            data = json.loads(output)
            for item in data:
                all_picks.append({
                    "code": item.get("code", ""),
                    "name": item.get("name", ""),
                    "signal": strat_name,
                })
            print(f"{len(data)}只")
        except json.JSONDecodeError:
            print("解析失败")

    # 去重
    seen = set()
    unique_picks = []
    for p in all_picks:
        if p["code"] not in seen:
            seen.add(p["code"])
            unique_picks.append(p)

    print(f"\n去重后 {len(unique_picks)} 只候选，开始赔率筛选...")

    # 赔率筛选
    passed = []
    for i, p in enumerate(unique_picks):
        print(f"  [{i+1}/{len(unique_picks)}] {p['name']}({p['code']})...", end=" ")
        plan = make_trade_plan(p["code"], p["name"], p["signal"])
        if "error" in plan:
            print("数据不足")
            continue
        plan["signal"] = p["signal"]
        if plan["passed"]:
            passed.append(plan)
            print(f"赔率{plan.get('conservative_odd', plan['composite_odd'])}:1 ✓")
        else:
            print(f"赔率{plan.get('conservative_odd', plan['composite_odd'])}:1 ✗")

    # 排序输出
    passed.sort(key=lambda x: x.get("conservative_odd", x["composite_odd"]), reverse=True)

    print(f"\n{'='*55}")
    print(f"  赔率合格标的 ({len(passed)}只)")
    print(f"{'='*55}")
    if not passed:
        print("  今日无合格标的，等下一个交易日")
        return

    rows = []
    for p in passed:
        rows.append([
            p["name"][:6], p["code"], p["signal"][:6],
            str(p["entry_price"]), str(p["stop_loss"]),
            f"{p.get('conservative_odd', p['composite_odd'])}:1", str(p["lots"]),
            f"{p['position_value']:,.0f}"
        ])
    print_table(
        ["名称", "代码", "信号", "买入价", "止损价", "赔率", "手数", "仓位"],
        rows
    )
    print(f"\n详细计划: python main.py plan <代码>")


def menu_trade_plan(code=None, name=None, signal="通用"):
    """2. 买点评估"""
    if not code:
        code = input("\n输入股票代码(如sh601899): ").strip()
        if not code:
            return
        name = input("股票名称(可空): ").strip() or code
        signal = input("信号类型(MACD金叉/均线多头/布林突破/通用): ").strip() or "通用"

    print(f"\n生成交易计划: {name} {code}...")
    plan = make_trade_plan(code, name, signal)
    print(format_plan(plan))


def menu_list_holdings():
    """3. 查看持仓"""
    print("\n" + "=" * 55)
    print("  当前持仓")
    print("=" * 55)
    db.init_db()
    holdings = db.list_holdings('open')
    if not holdings:
        print("  无持仓")
        return

    rows = []
    total_cost = 0
    total_value = 0
    for h in holdings:
        bp = h['buy_price'] or 0
        lots = h['lots'] or 0
        shares = lots * 100
        cost = h['cost'] or 0
        total_cost += cost
        rows.append([
            str(h['id']), h['code'], h['name'][:6],
            f"{bp:.2f}" if bp else "未填",
            h['buy_date'] or "未填",
            str(lots) if lots else "未填",
            f"{cost:,.0f}" if cost else "0",
            h['signal_type'][:8] if h['signal_type'] else "—"
        ])
    print_table(["ID", "代码", "名称", "买入价", "买入日", "手数", "成本", "信号"], rows)
    print(f"\n总投入: {total_cost:,.0f}  |  可用资金: {TOTAL_CAPITAL - total_cost:,.0f}")


def menu_check_holdings():
    """4. 持仓信号检测"""
    print("\n" + "=" * 55)
    print("  持仓信号检测")
    print("=" * 55)
    db.init_db()
    holdings = db.list_holdings('open')
    if not holdings:
        print("  无持仓")
        return

    today = datetime.now().strftime("%Y-%m-%d")
    print(f"检测 {len(holdings)} 只持仓...\n")

    results = []
    for h in holdings:
        print(f"  分析 {h['name']}...", end=" ")
        r = analyze_stock(
            h["code"], h["name"],
            buy_price=h.get("buy_price"),
            signal_type=h.get("signal_type"),
        )
        if "error" not in r:
            print(f"价格={r['price']} 建议={r['action']}")
            db.add_daily_signal(
                check_date=today, holding_id=h.get("id"),
                code=h["code"], name=h["name"],
                price=r["price"], pnl_pct=r.get("pnl_pct"),
                ma_bull=r["ma_bull"], ma_death_cross=r["ma_death_cross"],
                macd_golden=r["macd_golden"], macd_death=r["macd_death"],
                below_boll_mid=r["below_mid"], red_shrink=r["red_shrink"],
                sell_signals=json.dumps(r["sell_signals"], ensure_ascii=False),
                action=r["action"]
            )
        results.append(r)

    # 终端汇总
    print(f"\n{'='*55}")
    print(f"  检测摘要 ({today})")
    print(f"{'='*55}")
    rows = []
    for r in results:
        if "error" in r:
            rows.append([r.get("name", "?"), "—", "—", "—", "—", r["error"]])
            continue
        sig = ", ".join(r["sell_signals"]) if r["sell_signals"] else "正常"
        hold_odd = r.get("hold_odd", 0)
        odd_str = f"{hold_odd}:1" if hold_odd else "—"
        rows.append([
            r["name"][:6], str(r["price"]),
            f"{r['pnl_pct']:+.1f}%" if r["pnl_pct"] is not None else "—",
            r["action"], odd_str, sig[:18]
        ])
    print_table(["股票", "现价", "盈亏", "建议", "持仓赔率", "信号"], rows)

    # 生成HTML报告
    OUTPUT_DIR.mkdir(exist_ok=True)
    html_path = gen_hold_html(results, today)
    print(f"\nHTML报告: {html_path}")


def menu_add_holding():
    """5. 录入新持仓"""
    print("\n" + "=" * 55)
    print("  录入新持仓")
    print("=" * 55)
    code = input("股票代码(如sh601899): ").strip()
    if not code:
        return
    name = input("股票名称: ").strip()
    if not name:
        return
    price_str = input("买入均价: ").strip()
    lots_str = input("手数(100股/手): ").strip()
    date_str = input("买入日期(YYYY-MM-DD，可空): ").strip()
    signal = input("信号类型(MACD金叉/均线多头/布林突破): ").strip() or "通用"

    price = float(price_str) if price_str else None
    lots = int(lots_str) if lots_str else None

    db.init_db()
    hid = db.add_holding(code, name, price, date_str, lots, signal,
                         note="通过系统录入")
    shares = (lots or 0) * 100
    print(f"\n[OK] 已录入 #{hid}: {name}({code})")
    if price and lots:
        print(f"  买入价:{price} 手数:{lots} 成本:{price*shares:,.0f}")
        print(f"  止损参考价(亏5%): {price*0.95:.2f}")
        print(f"  止损参考价(亏8%): {price*0.92:.2f}")


def menu_close_holding():
    """6. 平仓"""
    print("\n" + "=" * 55)
    print("  平仓(卖出)")
    print("=" * 55)
    db.init_db()
    holdings = db.list_holdings('open')
    if not holdings:
        print("  无持仓")
        return

    for h in holdings:
        print(f"  #{h['id']} {h['name']}({h['code']}) 买{h['buy_price']} {h['lots']}手")

    code = input("\n输入要平仓的代码: ").strip()
    price_str = input("卖出价: ").strip()
    if not code or not price_str:
        return

    h = db.get_holding_by_code(code)
    if not h:
        print(f"[!] 未找到持仓: {code}")
        return

    price = float(price_str)
    db.close_holding(h['id'], price)
    shares = h['shares'] or 0
    cost = h['cost'] or 0
    pnl = price * shares - cost
    pnl_pct = (pnl / cost * 100) if cost else 0
    print(f"\n[OK] 已平仓 {h['name']}({code})")
    print(f"  卖出价:{price} 股数:{shares} 盈亏:{pnl:+,.0f}({pnl_pct:+.1f}%)")


def menu_history():
    """7. 交易历史"""
    print("\n" + "=" * 55)
    print("  交易历史(已平仓)")
    print("=" * 55)
    db.init_db()
    holdings = db.list_holdings('closed')
    if not holdings:
        print("  无历史记录")
        return

    rows = []
    total_pnl = 0
    for h in holdings:
        bp = f"{h['buy_price']:.2f}" if h['buy_price'] else "—"
        cp = f"{h['close_price']:.2f}" if h['close_price'] else "—"
        pnl = h['close_pnl'] or 0
        total_pnl += pnl
        rows.append([
            str(h['id']), h['code'], h['name'][:6],
            bp, cp, f"{pnl:+,.0f}",
            h['buy_date'] or "—", h['closed_at'] or "—"
        ])
    print_table(["ID", "代码", "名称", "买入", "卖出", "盈亏", "买入日", "卖出日"], rows)
    print(f"\n累计盈亏: {total_pnl:+,.0f}")


def menu_daily_report():
    """8. 生成今日综合报告"""
    print("\n" + "=" * 55)
    print("  生成今日综合报告")
    print("=" * 55)
    today = datetime.now().strftime("%Y-%m-%d")

    # 1. 持仓检测
    db.init_db()
    holdings = db.list_holdings('open')
    hold_results = []
    if holdings:
        print("检测持仓...")
        for h in holdings:
            r = analyze_stock(h["code"], h["name"],
                              buy_price=h.get("buy_price"),
                              signal_type=h.get("signal_type"))
            hold_results.append(r)

    # 2. 生成综合HTML
    OUTPUT_DIR.mkdir(exist_ok=True)
    html_path = OUTPUT_DIR / f"daily_report_{today}.html"
    html_path.write_text(gen_daily_html(hold_results, today), encoding="utf-8")
    print(f"\n综合报告已生成: {html_path}")


def gen_daily_html(hold_results, today):
    """生成综合HTML报告"""
    hold_rows = ""
    for r in hold_results:
        if "error" in r:
            hold_rows += f'<tr><td>{r.get("name","")}</td><td colspan="6">{r["error"]}</td></tr>'
            continue
        pnl = f'<span style="color:{"#e94560" if r["pnl_pct"]<0 else "#2e7d32"}">{r["pnl_pct"]:+.1f}%</span>' if r.get("pnl_pct") is not None else "—"
        sig = ", ".join(r["sell_signals"]) if r["sell_signals"] else '<span style="color:#2e7d32">正常</span>'
        color = "#e94560" if r["action"]=="卖出" else ("#ff9800" if r["action"]=="观望/减仓" else "#2e7d32")
        hold_rows += f'<tr style="background:{"#fdecea" if r["action"]=="卖出" else ""}"><td>{r["name"]}</td><td>{r["price"]}</td><td>{pnl}</td><td>{"金叉" if r["macd_golden"] else "死叉"}</td><td>{"多头" if r["ma_bull"] else "非多头"}</td><td>{sig}</td><td><b style="color:{color}">{r["action"]}</b></td></tr>'

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>每日报告 {today}</title>
<style>*{{margin:0;padding:0;box-sizing:border-box}}body{{font-family:'Microsoft YaHei',sans-serif;background:#f5f5f5;padding:16px;color:#222}}.c{{max-width:900px;margin:0 auto;background:#fff;border-radius:12px;padding:24px;box-shadow:0 2px 8px rgba(0,0,0,.1)}}h1{{font-size:20px;font-weight:500;border-bottom:3px solid #e94560;padding-bottom:10px;margin-bottom:12px}}h2{{font-size:16px;color:#16213e;margin:20px 0 10px}}table{{width:100%;border-collapse:collapse;margin:10px 0;font-size:13px}}th{{background:#16213e;color:#fff;padding:10px 8px;text-align:left}}td{{padding:10px 8px;border-bottom:1px solid #eee}}tr:nth-child(even){{background:#f9f9f9}}.alert{{background:#fff3cd;border:1px solid #ffc107;border-radius:8px;padding:12px;margin:12px 0;font-size:13px}}.f{{margin-top:20px;padding-top:12px;border-top:1px solid #eee;color:#aaa;font-size:11px}}</style></head>
<body><div class="c"><h1>每日交易报告 {today}</h1>
<h2>持仓检测</h2><table><tr><th>股票</th><th>现价</th><th>盈亏</th><th>MACD</th><th>均线</th><th>卖出信号</th><th>建议</th></tr>{hold_rows}</table>
<div class="alert"><b>操作流程:</b><br>1. 开盘先处理"卖出"建议的票<br>2. "观望/减仓"的票可减半仓<br>3. "持有"的票不动<br>4. 止损线: 亏5%无条件走</div>
<div class="f">系统v2.0 | 数据:腾讯自选股 | 止损:ATR自适应(≤5%) | 赔率筛选:≥2:1</div>
</div></body></html>"""


def show_menu():
    """显示主菜单"""
    print(f"""
{'='*55}
  量化交易系统 v2.0  |  资金 {TOTAL_CAPITAL:,}  |  风险 2%/笔  |  赔率 ≥{MIN_ODD_RATIO}:1
{'='*55}
  1. 全市场选股 (信号扫描+赔率筛选)
  2. 买点评估   (输入代码出交易计划)
  3. 查看持仓
  4. 持仓信号检测 (该不该卖)
  5. 录入新持仓
  6. 平仓(卖出)
  7. 交易历史
  8. 生成今日综合报告
  0. 退出
{'='*55}""")


def main():
    db.init_db()

    # 命令行模式
    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "pick":
            menu_pick_stocks()
        elif cmd == "plan" and len(sys.argv) > 2:
            code = sys.argv[2]
            name = sys.argv[3] if len(sys.argv) > 3 else code
            signal = sys.argv[4] if len(sys.argv) > 4 else "通用"
            menu_trade_plan(code, name, signal)
        elif cmd == "check":
            menu_check_holdings()
        elif cmd == "list":
            menu_list_holdings()
        elif cmd == "report":
            menu_daily_report()
        else:
            print(f"未知命令: {cmd}")
            print("可用: pick / plan <代码> / check / list / report")
        return

    # 交互式菜单
    while True:
        show_menu()
        choice = input("\n选择(0-8): ").strip()
        if choice == "1":
            menu_pick_stocks()
        elif choice == "2":
            menu_trade_plan()
        elif choice == "3":
            menu_list_holdings()
        elif choice == "4":
            menu_check_holdings()
        elif choice == "5":
            menu_add_holding()
        elif choice == "6":
            menu_close_holding()
        elif choice == "7":
            menu_history()
        elif choice == "8":
            menu_daily_report()
        elif choice == "0":
            print("退出系统")
            break
        else:
            print("无效选择")

        input("\n按回车继续...")


if __name__ == "__main__":
    main()
