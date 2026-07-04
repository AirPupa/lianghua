"""A股策略适配包

基于 vnpy_ctastrategy 官方策略改造，适配A股普通账户规则:
- 只做多（禁用 short / cover）
- T+1（买入当日不能卖出）
- 100 股整数倍（通过 fixed_size=1 手 = 100 股 + 引擎 size=100 保证）

策略来源: GitHub vnpy/vnpy_ctastrategy (MIT License)
"""
from .base import AShareTemplate
from .double_ma import DoubleMaAShare
from .boll_channel import BollChannelAShare
from .atr_rsi import AtrRsiAShare
from .king_keltner import KingKeltnerAShare
from .turtle_signal import TurtleSignalAShare

__all__ = [
    "AShareTemplate",
    "DoubleMaAShare",
    "BollChannelAShare",
    "AtrRsiAShare",
    "KingKeltnerAShare",
    "TurtleSignalAShare",
]
