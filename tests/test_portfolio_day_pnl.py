import sqlite3

import pytest


def _insert_tx(db_path, date, code, direction, quantity, price, amount, fee):
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO transactions "
        "(date, code, name, category, account, direction, quantity, price, amount, fee, remark) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (date, code, "测试标的", "A股权益", "华泰证券", direction, quantity, price, amount, fee, ""),
    )
    conn.commit()
    conn.close()


def _today_iso():
    import market as market_mod

    return market_mod.datetime.now(market_mod.LOCAL_TZ).date().isoformat()


def _patch_quotes(monkeypatch, table):
    """table: {code: (price, prev_close)}；未列出的代码给一个中性的指数价。"""

    def fake_quotes(codes, secid_map=None, use_cache=True):
        out = {}
        for c in codes:
            code = str(c).strip()
            if code in table:
                price, prev = table[code]
                out[code] = {
                    "price": price,
                    "change_pct": round((price / prev - 1) * 100, 4) if prev else None,
                    "name": code,
                    "prev_close": prev,
                }
            else:
                out[code] = {"price": 100.0, "change_pct": 0.0, "name": code, "prev_close": 100.0}
        return out

    import market as market_mod

    monkeypatch.setattr(market_mod, "fetch_eastmoney_quotes", fake_quotes)


def test_portfolio_change_pct_counts_traded_shares_in_denominator(app_module):
    """分母 = 现存持仓昨收市值 + 当日卖出份额的昨收价值（买入已在收盘持仓里）。"""
    import market as market_mod

    holding_map = {
        "600000": {"code": "600000", "price": 11.0, "prev_close": 10.0, "quantity": 1000.0},
    }
    # 当日卖出 500 股 @11（费 5，amount 是毛额）：已实现 = 5495 - 500x10 = 495
    out = market_mod._portfolio_day_pnl(holding_map, {"600000": 495.0}, 500.0 * 10.0)

    assert out["amount"] == pytest.approx(1000.0 + 495.0)
    # 分母 15000（持仓 10000 + 卖出份额 5000），不是当前持仓市值 11000 或昨收市值 10000
    assert out["base"] == pytest.approx(15000.0)
    assert out["change_pct"] == pytest.approx(1495.0 / 15000.0 * 100.0)


def test_cleared_position_day_still_has_a_denominator(app_module):
    """清仓日没有持仓，分母靠当日卖出份额的昨收价值，不再退化成 None / 被放大。"""
    import market as market_mod

    out = market_mod._portfolio_day_pnl({}, {"601288": 995.0}, 1000.0 * 10.0)
    assert out["base"] == pytest.approx(10000.0)
    assert out["change_pct"] == pytest.approx(995.0 / 10000.0 * 100.0)


def test_buy_only_day_does_not_double_count_bought_shares(app_module):
    """昨日空仓、今日按昨收 10 买入 1000 股、收盘 11：涨跌幅 10%，不是被腰斩的 5%。

    holding_map 已经是收盘 1000 股（买了就在里面），没有卖出 → base 只有 10000，
    当日买入份额只进分母一次。
    """
    import market as market_mod

    holding_map = {
        "600000": {"code": "600000", "price": 11.0, "prev_close": 10.0, "quantity": 1000.0},
    }
    # 买入已实现 = 数量x昨收 − 含费成本 = 10000 − 10000 = 0
    out = market_mod._portfolio_day_pnl(holding_map, {"600000": 0.0}, 0.0)
    assert out["amount"] == pytest.approx(1000.0)
    assert out["base"] == pytest.approx(10000.0)
    assert out["change_pct"] == pytest.approx(10.0)


def test_buy_only_day_end_to_end_with_trade_stats(app_module, monkeypatch):
    """_today_trade_stats + 收盘持仓 拼起来：当日买入份额只进分母一次。"""
    import market as market_mod

    holding_map = {
        "600000": {"code": "600000", "price": 11.0, "prev_close": 10.0, "quantity": 1000.0},
    }
    monkeypatch.setattr(market_mod, "fetch_eastmoney_quotes", lambda codes, *a, **k: {})
    today = _today_iso()
    _insert_tx(app_module.DB_PATH, today, "600000", "买入", 1000.0, 10.0, 10000.0, 0.0)
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        stats = market_mod._today_trade_stats(conn, holding_map, today)
        out = market_mod._portfolio_day_pnl(holding_map, stats["pnl"], stats["base"])
    finally:
        conn.close()
    assert stats["base"] == 0.0  # 当日无卖出，卖出基数不累加
    assert out["amount"] == pytest.approx(1000.0)
    assert out["change_pct"] == pytest.approx(10.0)

def test_no_prev_and_no_change_pct_is_skipped(app_module):
    """没有昨收、也没有涨跌幅可反推的持仓跳过（不猜）。"""
    import market as market_mod

    holding_map = {
        "600000": {"code": "600000", "price": 20.0, "prev_close": None, "change_pct": None, "quantity": 100.0},
    }
    out = market_mod._portfolio_day_pnl(holding_map)
    assert out["amount"] == 0.0
    assert out["base"] == 0.0
    assert out["change_pct"] is None


def test_change_pct_fallback_matches_contribution_formula(app_module):
    """缺昨收但有涨跌幅时与总览逐项贡献同一算法：mv*chg/(100+chg)，基数同步反推。"""
    import market as market_mod

    holding_map = {
        "600000": {"code": "600000", "price": 11.0, "prev_close": None, "change_pct": 10.0, "quantity": 1000.0},
    }
    out = market_mod._portfolio_day_pnl(holding_map)
    assert out["amount"] == pytest.approx(11000.0 * 10.0 / 110.0)
    assert out["base"] == pytest.approx(11000.0 * 100.0 / 110.0)
    assert out["change_pct"] == pytest.approx(10.0)


def test_market_summary_pct_uses_the_same_denominator(client, app_module, monkeypatch):
    """总览页的组合涨跌幅与 _portfolio_day_pnl 同一口径。

    场景：持有一只 600000（1000 股，昨收 10 → 现价 11），当日另把 600001 清仓
    （1000 股 @10，费 5，price 与昨收都是 10）。
    分子 = 1000 + (-5) = 995；分母 = 1000x10 + 1000x10 = 20000 → 4.975%。
    旧口径 today_contrib / 当前持仓市值 = 995 / 11000 = 9.045%，差了将近一倍。
    """
    client.post(
        "/transactions",
        json={
            "date": "2026-01-02",
            "code": "600000",
            "name": "浦发银行",
            "category": "A股权益",
            "account": "华泰证券",
            "direction": "买入",
            "quantity": 1000,
            "price": 10,
            "amount": 10000,
            "fee": 0,
            "remark": "",
        },
    )
    _insert_tx(app_module.DB_PATH, _today_iso(), "600001", "卖出", 1000.0, 10.0, 10000.0, 5.0)

    _patch_quotes(monkeypatch, {"600000": (11.0, 10.0), "600001": (10.0, 10.0)})

    import market as market_mod

    conn = sqlite3.connect(app_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        summary = market_mod.build_market_summary(conn)
        holding_map = market_mod._holding_price_map(conn)
        trade_stats = market_mod._today_trade_stats(conn, holding_map, _today_iso())
        expected = market_mod._portfolio_day_pnl(
            holding_map,
            trade_stats["pnl"],
            trade_stats["base"],
        )
    finally:
        conn.close()

    signals = summary["signals"]
    assert signals["today_contrib_estimate"] == pytest.approx(995.0)
    assert signals["portfolio_change_pct_estimate"] == pytest.approx(4.975)
    assert expected["change_pct"] == pytest.approx(signals["portfolio_change_pct_estimate"])
    # 逐项贡献之和 = 组合当日盈亏（清仓标的也在贡献表里）
    rows = summary["holdings_day"]
    assert any(r["code"] == "600001" and r["source"] == "trade" for r in rows)
    assert sum(r["day_contrib"] or 0 for r in rows) == pytest.approx(995.0, abs=0.01)
