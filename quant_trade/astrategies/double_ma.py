"""双均线交叉策略（A股多头专用版）

原策略: vnpy_ctastrategy/strategies/double_ma_strategy.py
改造点:
- 金叉时仅开多（删除空头平仓再开多逻辑）
- 死叉时仅平多（删除开空逻辑）
- 继承 AShareTemplate：T+1、禁做空
- 引入 fixed_size 参数统一手数
"""
import numpy as np

from vnpy_ctastrategy import (
    BarGenerator,
    ArrayManager,
    BarData,
)

from .base import AShareTemplate


class DoubleMaAShare(AShareTemplate):
    """双均线交叉（A股多头）"""

    author = "A股适配·双均线"

    fast_window: int = 10
    slow_window: int = 20
    fixed_size: int = 1

    fast_ma0: float = 0.0
    fast_ma1: float = 0.0
    slow_ma0: float = 0.0
    slow_ma1: float = 0.0

    parameters = ["fast_window", "slow_window", "fixed_size"]
    variables = ["fast_ma0", "fast_ma1", "slow_ma0", "slow_ma1"]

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

        fast_ma: np.ndarray = am.sma(self.fast_window, array=True)
        self.fast_ma0 = fast_ma[-1]
        self.fast_ma1 = fast_ma[-2]

        slow_ma: np.ndarray = am.sma(self.slow_window, array=True)
        self.slow_ma0 = slow_ma[-1]
        self.slow_ma1 = slow_ma[-2]

        cross_over = self.fast_ma0 > self.slow_ma0 and self.fast_ma1 < self.slow_ma1
        cross_below = self.fast_ma0 < self.slow_ma0 and self.fast_ma1 > self.slow_ma1

        if cross_over:
            if self.pos == 0:
                self.buy(bar.close_price, self.fixed_size)
        elif cross_below:
            if self.pos > 0:
                self.sell(bar.close_price, abs(self.pos))

        self.put_event()
