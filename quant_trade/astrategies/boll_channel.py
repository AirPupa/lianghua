"""布林带通道策略（A股多头专用版）

原策略: vnpy_ctastrategy/strategies/boll_channel_strategy.py
改造点:
- 删除 BarGenerator 15 分钟合成（日 K 下不触发），逻辑直接放 on_bar
- cci<0 开空逻辑删除
- pos<0 空头止损分支删除
- 继承 AShareTemplate：T+1、禁做空
"""
from vnpy_ctastrategy import (
    BarGenerator,
    ArrayManager,
    BarData,
)

from .base import AShareTemplate


class BollChannelAShare(AShareTemplate):
    """布林带通道（A股多头）"""

    author = "A股适配·布林带"

    boll_window: int = 18
    boll_dev: float = 3.4
    cci_window: int = 10
    atr_window: int = 30
    sl_multiplier: float = 5.2
    fixed_size: int = 1

    boll_up: float = 0
    boll_down: float = 0
    cci_value: float = 0
    atr_value: float = 0
    intra_trade_high: float = 0
    intra_trade_low: float = 0
    long_stop: float = 0

    parameters = [
        "boll_window", "boll_dev", "cci_window",
        "atr_window", "sl_multiplier", "fixed_size",
    ]
    variables = [
        "boll_up", "boll_down", "cci_value",
        "atr_value", "long_stop",
    ]

    def on_init(self) -> None:
        self.write_log("策略初始化")
        self.bg = BarGenerator(self.on_bar)
        self.am = ArrayManager()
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

        self.boll_up, self.boll_down = am.boll(self.boll_window, self.boll_dev)
        self.cci_value = am.cci(self.cci_window)
        self.atr_value = am.atr(self.atr_window)

        if self.pos == 0:
            self.intra_trade_high = bar.high_price
            self.intra_trade_low = bar.low_price
            if self.cci_value > 0:
                self.buy(self.boll_up, self.fixed_size, True)
        elif self.pos > 0:
            self.intra_trade_high = max(self.intra_trade_high, bar.high_price)
            self.intra_trade_low = bar.low_price
            self.long_stop = self.intra_trade_high - self.atr_value * self.sl_multiplier
            self.sell(self.long_stop, abs(self.pos), True)

        self.put_event()
