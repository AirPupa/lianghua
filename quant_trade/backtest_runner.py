"""
vnpy A股回测脚本（多头专用版）

改进点:
1. 使用 astrategies 包（5个A股多头专用策略：T+1、禁做空）
2. A股真实费率: rate=0.0005（佣金万2.5+过户万0.1+印花税万5/2 近似）
3. fixed_size 按资金50%÷股价动态计算（每只股票仓位约50%）
4. 修正统计字段（原版 start_money/end_money/win_rate 不存在）
5. 支持读取 optimize_runner 生成的最优参数

运行:
  python backtest_runner.py              # 用最优参数(若有)或默认参数
  python backtest_runner.py --default    # 强制用默认参数
"""
import sys
import os
import json
from datetime import datetime
from pathlib import Path

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.setting import SETTINGS
from vnpy_ctastrategy.backtesting import BacktestingEngine

# 本地A股策略包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from astrategies import (
    DoubleMaAShare,
    BollChannelAShare,
    AtrRsiAShare,
    KingKeltnerAShare,
    TurtleSignalAShare,
)

# ---------- 配置 ----------
SETTINGS["database.name"] = "sqlite"
SETTINGS["database.database"] = str(Path(__file__).parent / "quant_trade.db")

INITIAL_CAPITAL = 100_000  # 10万验证策略（实盘1万见信号生成器）
POSITION_RATIO = 0.5       # 单票仓位上限50%
A_SHARE_RATE = 0.0005      # A股综合费率（佣金+印花税+过户近似）
A_SHARE_SLIPPAGE = 0.01    # 滑点1分
A_SHARE_SIZE = 100         # 1手=100股
A_SHARE_PRICETICK = 0.01   # 最小变动价位

STOCK_POOL = [
    ("000001", Exchange.SZSE, 11.0),    # 平安银行
    ("000858", Exchange.SZSE, 150.0),   # 五粮液
    ("600519", Exchange.SSE, 1700.0),   # 贵州茅台
    ("600036", Exchange.SSE, 35.0),     # 招商银行
    ("300750", Exchange.SZSE, 200.0),   # 宁德时代
    ("002415", Exchange.SZSE, 30.0),    # 海康威视
]

# 默认策略参数（优化前基线）
DEFAULT_STRATEGIES = [
    ("双均线交叉", DoubleMaAShare, {"fast_window": 10, "slow_window": 20}),
    ("布林带通道", BollChannelAShare, {
        "boll_window": 18, "boll_dev": 3.4,
        "cci_window": 10, "atr_window": 30, "sl_multiplier": 5.2,
    }),
    ("ATR-RSI", AtrRsiAShare, {
        "atr_length": 22, "atr_ma_length": 10,
        "rsi_length": 5, "rsi_entry": 16, "trailing_percent": 0.8,
    }),
    ("金肯特纳", KingKeltnerAShare, {
        "kk_length": 11, "kk_dev": 1.6, "trailing_percent": 0.8,
    }),
    ("海龟信号", TurtleSignalAShare, {
        "entry_window": 20, "exit_window": 10, "atr_window": 20,
    }),
]

OPTIMAL_PARAM_FILE = Path(__file__).parent.parent / "outputs" / "optimal_params.json"


def calc_fixed_size(capital: float, price: float, ratio: float = POSITION_RATIO) -> int:
    """按资金比例计算可买手数（1手=100股），向下取整，至少1手。"""
    if price <= 0:
        return 1
    lots = int(capital * ratio / (price * 100))
    return max(1, lots)


def load_optimal_params() -> dict | None:
    """读取优化后的最优参数（由 optimize_runner.py 生成）。"""
    if "--default" in sys.argv:
        return None
    if OPTIMAL_PARAM_FILE.exists():
        try:
            return json.loads(OPTIMAL_PARAM_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def run_single_backtest(
    strategy_name: str,
    strategy_class,
    setting: dict,
    symbol: str,
    exchange: Exchange,
    base_price: float,
    start_date: datetime,
    end_date: datetime,
) -> dict:
    """运行单只股票单个策略的回测。"""
    engine = BacktestingEngine()
    vt_symbol = f"{symbol}.{exchange.value}"

    # 按股价动态算手数（仓位约50%）
    fixed_size = calc_fixed_size(INITIAL_CAPITAL, base_price)
    full_setting = {**setting, "fixed_size": fixed_size}

    engine.set_parameters(
        vt_symbol=vt_symbol,
        interval=Interval.DAILY,
        start=start_date,
        rate=A_SHARE_RATE,
        slippage=A_SHARE_SLIPPAGE,
        size=A_SHARE_SIZE,
        pricetick=A_SHARE_PRICETICK,
        capital=INITIAL_CAPITAL,
        end=end_date,
    )
    engine.add_strategy(strategy_class, full_setting)

    print(f"\n{'='*60}")
    print(f"策略: {strategy_name} | 标的: {symbol} | 手数: {fixed_size}")
    print(f"{'='*60}")

    engine.load_data()
    if len(engine.history_data) < 30:
        print(f"  [跳过] 数据不足 ({len(engine.history_data)} < 30)")
        return {"策略": strategy_name, "标的": symbol, "状态": "数据不足"}

    engine.run_backtesting()
    engine.calculate_result()
    stats = engine.calculate_statistics(output=False)

    if not stats or stats.get("total_trade_count", 0) == 0:
        return {"策略": strategy_name, "标的": symbol, "状态": "无交易"}

    return {
        "策略": strategy_name,
        "标的": symbol,
        "手数": fixed_size,
        "起始资金": f"{stats.get('capital', 0):,.0f}",
        "期末资产": f"{stats.get('end_balance', 0):,.0f}",
        "总收益率": f"{stats.get('total_return', 0):.2f}%",
        "年化收益": f"{stats.get('annual_return', 0):.2f}%",
        "夏普比率": round(stats.get("sharpe_ratio", 0), 3),
        "最大回撤": f"{stats.get('max_ddpercent', 0):.2f}%",
        "收益回撤比": round(stats.get("return_drawdown_ratio", 0), 2),
        "总交易次数": stats.get("total_trade_count", 0),
        "总手续费": f"{stats.get('total_commission', 0):,.0f}",
    }


def generate_html_report(results: list, use_optimal: bool) -> Path:
    """生成HTML回测报告。"""
    valid = [r for r in results if "总收益率" in r]
    skipped = [r for r in results if "总收益率" not in r]

    rows_html = ""
    for r in sorted(valid, key=lambda x: float(x["总收益率"].replace("%", "")), reverse=True):
        ret_val = float(r["总收益率"].replace("%", ""))
        color = "red" if ret_val > 0 else "green" if ret_val < 0 else "#666"
        rows_html += f"""
        <tr>
            <td>{r['策略']}</td>
            <td>{r['标的']}</td>
            <td>{r['手数']}</td>
            <td style="color:{color};font-weight:bold">{r['总收益率']}</td>
            <td>{r['年化收益']}</td>
            <td>{r['夏普比率']}</td>
            <td>{r['最大回撤']}</td>
            <td>{r['收益回撤比']}</td>
            <td>{r['总交易次数']}</td>
            <td>{r['期末资产']}</td>
        </tr>"""

    skipped_html = "".join(
        f"<li>{s.get('策略','?')} / {s.get('标的','?')} — {s.get('状态','未知')}</li>"
        for s in skipped
    )

    param_tag = "最优参数(优化后)" if use_optimal else "默认参数(未优化)"
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>A股量化回测报告(多头专用版) - vnpy</title>
<style>
body {{ font-family: 'Microsoft YaHei', Arial, sans-serif; margin:0; padding:20px; background:#f5f5f5; }}
.container {{ max-width:1280px; margin:0 auto; background:#fff; padding:30px; border-radius:8px; box-shadow:0 2px 8px rgba(0,0,0,0.1); }}
h1 {{ color:#1a1a2e; border-bottom:3px solid #e94560; padding-bottom:10px; }}
h2 {{ color:#16213e; margin-top:30px; }}
.info-bar {{ display:flex; gap:12px; margin:15px 0; flex-wrap:wrap; }}
.info-item {{ background:#f0f4ff; padding:8px 16px; border-radius:6px; font-size:14px; }}
.note {{ background:#fff3cd; padding:10px 15px; border-radius:6px; margin:15px 0; font-size:13px; color:#856404; }}
table {{ width:100%; border-collapse:collapse; margin-top:15px; }}
th {{ background:#16213e; color:#fff; padding:12px; text-align:left; font-size:14px; }}
td {{ padding:10px 12px; border-bottom:1px solid #eee; font-size:14px; }}
tr:nth-child(even) {{ background:#f9f9f9; }}
tr:hover {{ background:#f0f4ff; }}
.footer {{ margin-top:30px; padding-top:15px; border-top:1px solid #eee; color:#888; font-size:12px; }}
.skipped {{ background:#fff3cd; padding:10px 15px; border-radius:6px; margin-top:10px; }}
.skipped li {{ margin:4px 0; color:#856404; }}
</style>
</head>
<body>
<div class="container">
    <h1>A股量化回测报告（多头专用版）</h1>
    <div class="info-bar">
        <div class="info-item">引擎: <strong>vnpy 4.4.0</strong></div>
        <div class="info-item">策略: <strong>A股多头专用5策略</strong></div>
        <div class="info-item">数据源: <strong>akshare 真实日K</strong></div>
        <div class="info-item">参数: <strong>{param_tag}</strong></div>
        <div class="info-item">回测资金: <strong>¥100,000</strong></div>
        <div class="info-item">单票仓位: <strong>50%</strong></div>
    </div>
    <div class="note">
        <strong>A股规则已内置：</strong> T+1（买入次日才能卖）· 只做多（禁融券）· 100股整数倍 ·
        费率万5（佣金万2.5+印花税万5卖出+过户费近似）· 滑点1分 · 1手=100股<br>
        <strong>资金说明：</strong> 回测用10万验证策略普适性（让多数股票可交易）；
        实盘信号生成器用1万真实资金（买不起的股票自动跳过）。
    </div>
    <h2>回测结果总览（按收益率排序）</h2>
    <table>
    <thead><tr>
        <th>策略</th><th>标的</th><th>手数</th><th>总收益率</th><th>年化收益</th>
        <th>夏普比率</th><th>最大回撤</th><th>收益回撤比</th><th>交易次数</th><th>期末资产</th>
    </tr></thead>
    <tbody>{rows_html}</tbody>
    </table>
    {f'<div class="skipped"><strong>跳过的回测:</strong><ul>{skipped_html}</ul></div>' if skipped_html else ''}
    <div class="footer">
        <p>策略来源: GitHub vnpy/vnpy_ctastrategy (MIT) 改造为A股多头专用 · 数据来源: akshare</p>
        <p>⚠️ 回测结果不代表实盘表现。实盘交易前请在模拟环境充分验证。</p>
        <p>生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
    </div>
</div>
</body>
</html>"""

    report_path = Path(__file__).parent.parent / "outputs" / "vnpy_backtest_report.html"
    report_path.parent.mkdir(exist_ok=True)
    report_path.write_text(html, encoding="utf-8")
    print(f"\n[报告] 已生成: {report_path}")
    return report_path


if __name__ == "__main__":
    start_date = datetime(2024, 1, 1)
    end_date = datetime(2026, 7, 1)

    optimal = load_optimal_params()
    if optimal:
        print(f"[参数] 使用优化后最优参数: {OPTIMAL_PARAM_FILE}")
        strategies = []
        for name, cls, _ in DEFAULT_STRATEGIES:
            strategies.append((name, cls, optimal.get(name, {})))
    else:
        print("[参数] 使用默认参数（先跑 optimize_runner.py 可生成最优参数）")
        strategies = DEFAULT_STRATEGIES

    all_results = []
    for strategy_name, strategy_class, setting in strategies:
        for symbol, exchange, base_price in STOCK_POOL:
            try:
                result = run_single_backtest(
                    strategy_name, strategy_class, setting,
                    symbol, exchange, base_price, start_date, end_date,
                )
                all_results.append(result)
            except Exception as e:
                print(f"\n[错误] {strategy_name} / {symbol}: {e}")
                import traceback
                traceback.print_exc()
                all_results.append({
                    "策略": strategy_name, "标的": symbol, "状态": f"错误: {e}",
                })

    report_path = generate_html_report(all_results, use_optimal=bool(optimal))
    print(f"\n{'='*60}")
    print(f"回测完成! 共 {len(all_results)} 组结果")
    print(f"报告: {report_path}")
