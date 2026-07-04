"""
A-share 数据导入脚本 —— 桥接 akshare 和 vnpy 数据库
数据来源: akshare (GitHub: akshare/akshare)
交易引擎: vnpy (GitHub: vnpy/vnpy)

使用方法:
  1. 本机运行: python data_importer.py          (自动从akshare下载真实数据)
  2. 无网络时: python data_importer.py --mock    (生成模拟数据用于测试)
"""
import sys
import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData
from vnpy.trader.database import get_database
from vnpy.trader.setting import SETTINGS

# ---------- 配置 ----------
SETTINGS["database.name"] = "sqlite"
SETTINGS["database.database"] = str(Path(__file__).parent / "quant_trade.db")

STOCK_POOL = [
    ("000001", Exchange.SZSE, 11.0),    # 平安银行
    ("000858", Exchange.SZSE, 150.0),   # 五粮液
    ("600519", Exchange.SSE, 1700.0),   # 贵州茅台
    ("600036", Exchange.SSE, 35.0),     # 招商银行
    ("300750", Exchange.SZSE, 200.0),   # 宁德时代
    ("002415", Exchange.SZSE, 30.0),    # 海康威视
]


def determine_exchange(code: str) -> Exchange:
    if code.startswith(("6", "9")):
        return Exchange.SSE
    return Exchange.SZSE


def download_real_data(
    symbol: str, exchange: Exchange,
    start: str = "20240101", end: str = "20260701",
) -> list[BarData]:
    """从 akshare 下载真实A股数据"""
    import akshare as ak

    print(f"  [akshare] 下载 {symbol} ...")
    df = ak.stock_zh_a_hist(
        symbol=symbol, period="daily",
        start_date=start, end_date=end, adjust="qfq",
    )
    if df is None or df.empty:
        return []

    df = df.rename(columns={
        "日期": "datetime", "开盘": "open_price", "收盘": "close_price",
        "最高": "high_price", "最低": "low_price",
        "成交量": "volume", "成交额": "turnover",
    })

    bars = []
    for _, row in df.iterrows():
        dt = pd.to_datetime(row["datetime"])
        if pd.isna(dt):
            continue
        bars.append(BarData(
            symbol=symbol, exchange=exchange,
            datetime=dt.to_pydatetime(),
            interval=Interval.DAILY,
            open_price=float(row["open_price"]),
            high_price=float(row["high_price"]),
            low_price=float(row["low_price"]),
            close_price=float(row["close_price"]),
            volume=float(row["volume"]),
            turnover=float(row.get("turnover", 0)),
            gateway_name="AKSHARE",
        ))
    return bars


def generate_mock_data(
    symbol: str, exchange: Exchange, base_price: float,
    start: str = "2024-01-01", end: str = "2026-07-01",
) -> list[BarData]:
    """生成模拟数据（几何布朗运动，带A股涨跌停限制）"""
    random.seed(hash(symbol) % 2**32)
    np.random.seed(hash(symbol) % 2**32)

    start_dt = datetime.strptime(start, "%Y-%m-%d")
    end_dt = datetime.strptime(end, "%Y-%m-%d")

    # 模拟参数
    mu = np.random.uniform(-0.0002, 0.0008)  # 日均收益率
    sigma = np.random.uniform(0.015, 0.028)   # 日波动率

    bars = []
    price = base_price
    current = start_dt

    while current <= end_dt:
        # 跳过周末
        if current.weekday() >= 5:
            current += timedelta(days=1)
            continue

        # 几何布朗运动
        ret = np.random.normal(mu, sigma)
        new_price = price * (1 + ret)

        # A股涨跌停 ±10%
        new_price = max(min(new_price, price * 1.1), price * 0.9)

        open_price = price * (1 + np.random.normal(0, 0.005))
        close_price = new_price
        high_price = max(open_price, close_price) * (1 + abs(np.random.normal(0, 0.003)))
        low_price = min(open_price, close_price) * (1 - abs(np.random.normal(0, 0.003)))

        volume = int(np.random.uniform(5e6, 5e7) / (base_price / price))
        turnover = volume * (open_price + close_price) / 2

        bars.append(BarData(
            symbol=symbol, exchange=exchange,
            datetime=current,
            interval=Interval.DAILY,
            open_price=round(open_price, 2),
            high_price=round(high_price, 2),
            low_price=round(low_price, 2),
            close_price=round(close_price, 2),
            volume=float(volume),
            turnover=float(turnover),
            gateway_name="MOCK",
        ))

        price = close_price
        current += timedelta(days=1)

    return bars


if __name__ == "__main__":
    use_mock = "--mock" in sys.argv

    db = get_database()
    total = 0

    for symbol, exchange, base_price in STOCK_POOL:
        print(f"\n[{symbol}] ", end="")

        if use_mock:
            print(f"生成模拟数据 (基准价 {base_price}) ...")
            bars = generate_mock_data(symbol, exchange, base_price)
        else:
            try:
                bars = download_real_data(symbol, exchange)
                if not bars:
                    print("  真实数据为空，回退到模拟数据")
                    bars = generate_mock_data(symbol, exchange, base_price)
            except Exception as e:
                print(f"  下载失败: {e}")
                print("  回退到模拟数据")
                bars = generate_mock_data(symbol, exchange, base_price)

        if bars:
            db.save_bar_data(bars)
            print(f"  [完成] 导入 {len(bars)} 条数据 ({bars[0].datetime.date()} ~ {bars[-1].datetime.date()})")
            total += len(bars)
        else:
            print("  [失败] 无数据")

    print(f"\n总计导入: {total} 条数据")
    print(f"数据库: {SETTINGS['database.database']}")
