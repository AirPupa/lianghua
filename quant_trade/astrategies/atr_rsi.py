"""ATR-RSI 策略（A股多头专用版）

原策略: vnpy_ctastrategy/strategies/atr_rsi_strategy.py
改造点:
- rsi<sell 开空逻辑删除
- pos<0 空头止损分支删除
- 继承 AShareTemplate：T+1、禁做空
"""
import numpy as np

from vnpy_ctastrategy import (
    BarGenerator,
    ArrayManager,
    BarData,
)

from .base import AShareTemplate


class AtrRsiAShare(AShareTemplate):
    """ATR-RSI（A股多头）"""

    author = "A股适配·ATR-RSI"

    atr_length: int = 22
    atr_ma_length: int = 10
    rsi_length: int = 5
    rsi_entry: int = 16
    trailing_percent: float = 0.8
    fixed_size: int = 1

    atr_value: float = 0
    atr_ma: float = 0
    rsi_value: float = 0
    rsi_buy: float = 0
    rsi_sell: float = 0
    intra_trade_high: float = 0
    intra_trade_low: float = 0

    parameters = [
        "atr_length", "atr_ma_length", "rsi_length",
        "rsi_entry", "trailing_percent", "fixed_size",
    ]
    variables = [
        "atr_value", "atr_ma", "rsi_value",
        "rsi_buy", "intra_trade_high", "intra_trade_low",
    ]

    def on_init(self) -> None:
        self.write_log("策略初始化")
        self.bg = BarGenerator(self.on_bar)
        self.am = ArrayManager()
        self.rsi_buy = 50 + self.rsi_entry
        self.rsi_sell = 50 - self.rsi_entry
        self.load_bar(10)

    def on_start(self) -> None:
        self.write_log("策略启动")
        self.put_event()

    def on_stop(self) -> None:
        self.write_log("策略停止")
        self.put_event()

    def on_bar(self, bar: BarData) -> None:
        super().on_bar(bar)
        self.cancel_all()

        am = self.am
        am.update_bar(bar)
        if not am.inited:
            return

        atr_array: np.ndarray = am.atr(self.atr_length, array=True)
        self.atr_value = atr_array[-1]
        self.atr_ma = atr_array[-self.atr_ma_length:].mean()
        self.rsi_value = am.rsi(self.rsi_length)

        if self.pos == 0:
            self.intra_trade_high = bar.high_price
            self.intra_trade_low = bar.low_price
            if self.atr_value > self.atr_ma:
                if self.rsi_value > self.rsi_buy:
                    self.buy(bar.close_price + 5, self.fixed_size)
        elif self.pos > 0:
            self.intra_trade_high = max(self.intra_trade_high, bar.high_price)
            self.intra_trade_low = bar.low_price
            long_stop = self.intra_trade_high * (1 - self.trailing_percent / 100)
            self.sell(long_stop, abs(self.pos), stop=True)

        self.put_event()
