"""量化交易系统 Web API

启动: python web_server.py
访问: http://localhost:5000
"""
import sys
import os
import json
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, jsonify, request, send_from_directory

import db
from trade_planner import make_trade_plan, format_plan
from hold_check import analyze_stock, generate_html as gen_hold_html
from xianren import detect_xianren, fetch_kline as fetch_kline_xr

app = Flask(__name__, static_folder=None)

OUTPUT_DIR = Path(__file__).parent.parent / "outputs"


# ====== 页面 ======

@app.route("/")
def index():
    return send_from_directory(".", "web/index.html")


@app.route("/<path:filename>")
def static_files(filename):
    f = Path(".") / "web" / filename
    if f.exists():
        return send_from_directory("web", filename)
    return jsonify({"error": "not found"}), 404


# ====== API ======

@app.route("/api/holdings")
def api_holdings():
    """获取当前持仓"""
    db.init_db()
    holdings = db.list_holdings('open')
    return jsonify(holdings)


@app.route("/api/check", methods=["POST"])
def api_check():
    """检测持仓信号"""
    db.init_db()
    holdings = db.list_holdings('open')
    results = []
    for h in holdings:
        r = analyze_stock(
            h["code"], h["name"],
            buy_price=h.get("buy_price"),
            signal_type=h.get("signal_type"),
        )
        results.append(r)
    return jsonify(results)


@app.route("/api/plan/<code>")
def api_plan(code):
    """获取交易计划"""
    name = request.args.get("name", code)
    signal = request.args.get("signal", "通用")
    plan = make_trade_plan(code, name, signal)
    return jsonify(plan)


@app.route("/api/xianren/<code>")
def api_xianren(code):
    """检测仙人指路形态"""
    name = request.args.get("name", code)
    klines = fetch_kline_xr(code, 30)
    result = detect_xianren(klines)
    if result:
        result["code"] = code
        result["name"] = name
    return jsonify(result or {"match": False})


@app.route("/api/holding", methods=["POST"])
def api_add_holding():
    """添加持仓"""
    db.init_db()
    data = request.json
    hid = db.add_holding(
        code=data["code"], name=data["name"],
        buy_price=data.get("buy_price"),
        buy_date=data.get("buy_date"),
        lots=data.get("lots"),
        signal_type=data.get("signal_type", "通用"),
        note=data.get("note")
    )
    return jsonify({"id": hid, "ok": True})


@app.route("/api/holding/<code>/close", methods=["POST"])
def api_close_holding(code):
    """平仓"""
    db.init_db()
    data = request.json
    h = db.get_holding_by_code(code)
    if not h:
        return jsonify({"ok": False, "error": "未找到持仓"}), 404
    db.close_holding(h["id"], data["price"])
    return jsonify({"ok": True})


@app.route("/api/history")
def api_history():
    """交易历史"""
    db.init_db()
    holdings = db.list_holdings('closed')
    return jsonify(holdings)


@app.route("/api/summary")
def api_summary():
    """首页汇总"""
    db.init_db()
    holdings = db.list_holdings('open')
    history = db.list_holdings('closed')

    total_cost = sum(h.get("cost") or 0 for h in holdings)
    total_pnl = sum(h.get("close_pnl") or 0 for h in history)

    return jsonify({
        "holding_count": len(holdings),
        "total_cost": round(total_cost, 0),
        "history_count": len(history),
        "total_pnl": round(total_pnl, 0),
        "capital": 2000000,
        "available": round(2000000 - total_cost, 0),
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })


if __name__ == "__main__":
    db.init_db()
    print("=" * 50)
    print("  量化交易系统 Web 服务")
    print("  访问地址: http://localhost:5000")
    print("=" * 50)
    app.run(host="0.0.0.0", port=5000, debug=False)
