"""
参数优化脚本（网格搜索穷举版）

对5个A股策略 × 6只股票做参数网格搜索，每组合找最优参数（按夏普比率）。
输出:
  - outputs/optimal_params.json   供 backtest_runner.py 读取
  - outputs/optimization_detail.csv  全部优化明细

运行: python optimize_runner.py
说明: 单进程穷举（避免GA多进程在Windows下的坑），约5-10分钟。
      每个参数组合×股票只回测一次，结果矩阵复用。
"""
import sys
import os
import csv
import json
from datetime import datetime
from itertools import product
from pathlib import Path

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.setting import SETTINGS
from vnpy_ctastrategy.backtesting import BacktestingEngine

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from astrategies import (
    DoubleMaAShare, BollChannelAShare, AtrRsiAShare,
    KingKeltnerAShare, TurtleSignalAShare,
)

# ---------- 配置 ----------
SETTINGS["database.name"] = "sqlite"
SETTINGS["database.database"] = str(Path(__file__).parent / "quant_trade.db")

INITIAL_CAPITAL = 100_000
POSITION_RATIO = 0.5
A_SHARE_RATE = 0.0005
A_SHARE_SLIPPAGE = 0.01
A_SHARE_SIZE = 100
A_SHARE_PRICETICK = 0.01

STOCK_POOL = [
    ("000001", Exchange.SZSE, 11.0),
    ("000858", Exchange.SZSE, 150.0),
    ("600519", Exchange.SSE, 1700.0),
    ("600036", Exchange.SSE, 35.0),
    ("300750", Exchange.SZSE, 200.0),
    ("002415", Exchange.SZSE, 30.0),
]

# 每个策略的参数网格（紧凑，控制总组合数）
PARAM_GRIDS = {
    "双均线交叉": {
        "class": DoubleMaAShare,
        "params": {
            "fast_window": [5, 10, 15],
            "slow_window": [15, 20, 30],
        },
    },
    "布林带通道": {
        "class": BollChannelAShare,
        "params": {
            "boll_window": [15, 18, 20],
            "boll_dev": [2.0, 3.0, 3.4],
        },
    },
    "ATR-RSI": {
        "class": AtrRsiAShare,
        "params": {
            "atr_length": [15, 22],
            "rsi_length": [5, 7],
            "rsi_entry": [10, 16],
        },
    },
    "金肯特纳": {
        "class": KingKeltnerAShare,
        "params": {
            "kk_length": [7, 11],
            "kk_dev": [1.6, 2.0, 2.2],
        },
    },
    "海龟信号": {
        "class": TurtleSignalAShare,
        "params": {
            "entry_window": [15, 20, 25],
            "exit_window": [5, 10],
        },
    },
}

OPTIMAL_PARAM_FILE = Path(__file__).parent.parent / "outputs" / "optimal_params.json"
DETAIL_CSV = Path(__file__).parent.parent / "outputs" / "optimization_detail.csv"


def calc_fixed_size(capital: float, price: float, ratio: float = POSITION_RATIO) -> int:
    if price <= 0:
        return 1
    lots = int(capital * ratio / (price * 100))
    return max(1, lots)


def generate_combinations(grid: dict) -> list[dict]:
    keys = list(grid.keys())
    values = list(grid.values())
    return [dict(zip(keys, combo)) for combo in product(*values)]


def evaluate_params(
    strategy_class, setting: dict, symbol: str, exchange: Exchange,
    base_price: float, start_date: datetime, end_date: datetime,
) -> dict:
    """跑单次回测，返回统计指标。"""
    engine = BacktestingEngine()
    vt_symbol = f"{symbol}.{exchange.value}"
    fixed_size = calc_fixed_size(INITIAL_CAPITAL, base_price)
    full_setting = {**setting, "fixed_size": fixed_size}

    engine.set_parameters(
        vt_symbol=vt_symbol, interval=Interval.DAILY,
        start=start_date, end=end_date,
        rate=A_SHARE_RATE, slippage=A_SHARE_SLIPPAGE,
        size=A_SHARE_SIZE, pricetick=A_SHARE_PRICETICK,
        capital=INITIAL_CAPITAL,
    )
    engine.add_strategy(strategy_class, full_setting)
    engine.load_data()

    if len(engine.history_data) < 30:
        return {"trades": 0, "sharpe": -999, "return": -999, "dd": 999, "rgr": -999}

    engine.run_backtesting()
    engine.calculate_result()
    stats = engine.calculate_statistics(output=False)

    if not stats or stats.get("total_trade_count", 0) == 0:
        return {"trades": 0, "sharpe": -999, "return": -999, "dd": 999, "rgr": -999}

    return {
        "trades": stats.get("total_trade_count", 0),
        "sharpe": round(stats.get("sharpe_ratio", 0) or 0, 3),
        "return": round(stats.get("total_return", 0) or 0, 2),
        "dd": round(stats.get("max_ddpercent", 0) or 0, 2),
        "rgr": round(stats.get("return_drawdown_ratio", 0) or 0, 2),
    }


def run_optimization():
    start_date = datetime(2024, 1, 1)
    end_date = datetime(2026, 7, 1)
    stock_symbols = [s[0] for s in STOCK_POOL]

    optimal_params = {}
    detail_rows = []

    for strategy_name, config in PARAM_GRIDS.items():
        strategy_class = config["class"]
        combos = generate_combinations(config["params"])
        total_runs = len(combos) * len(STOCK_POOL)
        print(f"\n{'='*60}")
        print(f"优化 {strategy_name}: {len(combos)} 组参数 × {len(STOCK_POOL)} 股 = {total_runs} 次回测")
        print(f"{'='*60}")

        # 单次遍历：每个 combo × 每只股票 跑一次，结果存矩阵复用
        # results_matrix[(combo_key, symbol)] = metrics
        results_matrix = {}
        done = 0
        for combo in combos:
            combo_key = json.dumps(combo, ensure_ascii=False)
            for symbol, exchange, base_price in STOCK_POOL:
                try:
                    metrics = evaluate_params(
                        strategy_class, combo, symbol, exchange,
                        base_price, start_date, end_date,
                    )
                except Exception as e:
                    print(f"  [错误] {strategy_name}/{symbol} {combo}: {e}")
                    continue

                results_matrix[(combo_key, symbol)] = metrics
                detail_rows.append({
                    "策略": strategy_name, "标的": symbol, "参数": combo_key,
                    "交易次数": metrics["trades"], "夏普": metrics["sharpe"],
                    "收益率": metrics["return"], "最大回撤": metrics["dd"],
                    "收益回撤比": metrics["rgr"],
                })
                done += 1
                if done % 10 == 0:
                    print(f"  进度 {done}/{total_runs}")

        # 每只股票的最优参数
        for symbol in stock_symbols:
            best = None
            for combo in combos:
                combo_key = json.dumps(combo, ensure_ascii=False)
                m = results_matrix.get((combo_key, symbol))
                if m and m["trades"] > 0:
                    if best is None or m["sharpe"] > best[1]["sharpe"]:
                        best = (combo, m)
            if best:
                print(f"  [{symbol}] 最优夏普={best[1]['sharpe']} 参数={best[0]}")
            else:
                print(f"  [{symbol}] 无有效回测")

        # 跨股票综合最优：平均夏普最高 + 覆盖股票数最多
        combo_stats = []
        for combo in combos:
            combo_key = json.dumps(combo, ensure_ascii=False)
            sharpes = [
                results_matrix[(combo_key, s)]["sharpe"]
                for s in stock_symbols
                if (combo_key, s) in results_matrix
                and results_matrix[(combo_key, s)]["trades"] > 0
            ]
            if sharpes:
                combo_stats.append((combo, sum(sharpes) / len(sharpes), len(sharpes)))

        if combo_stats:
            best = max(combo_stats, key=lambda x: (x[2], x[0]))
            optimal_params[strategy_name] = best[0]
            print(f"  >> {strategy_name} 综合最优: {best[0]} (平均夏普={best[1]:.3f}, 覆盖{best[2]}/6只)")

    # 保存最优参数
    OPTIMAL_PARAM_FILE.parent.mkdir(exist_ok=True)
    OPTIMAL_PARAM_FILE.write_text(
        json.dumps(optimal_params, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n[最优参数] 已保存: {OPTIMAL_PARAM_FILE}")

    # 保存明细CSV
    with open(DETAIL_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "策略", "标的", "参数", "交易次数", "夏普", "收益率", "最大回撤", "收益回撤比"
        ])
        writer.writeheader()
        writer.writerows(detail_rows)
    print(f"[优化明细] 已保存: {DETAIL_CSV}")

    return optimal_params, detail_rows


if __name__ == "__main__":
    print("开始参数优化（单进程穷举，预计5-10分钟）...\n")
    t0 = datetime.now()
    optimal, detail = run_optimization()
    t1 = datetime.now()
    print(f"\n优化完成，耗时 {(t1-t0).total_seconds():.0f} 秒")
    print(f"最优参数: {json.dumps(optimal, ensure_ascii=False, indent=2)}")
