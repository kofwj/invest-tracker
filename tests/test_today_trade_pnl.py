import sqlite3

TODAY = "2026-05-11"


def _insert_trade(conn, code, direction, quantity, price, amount, fee):
    conn.execute(
        "INSERT INTO transactions "
        "(date, code, name, category, account, direction, quantity, price, amount, fee, remark) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (TODAY, code, "测试标的", "A股权益", "华泰证券", direction, quantity, price, amount, fee, ""),
    )
    conn.commit()


def _today_trade_pnl(app_module, monkeypatch, trades, prev_close):
    """trades: list of (code, direction, quantity, price, amount, fee)"""
    import market as market_mod

    # 坚决不打真网络：holding_map 已带昨收，走不到 fetch_eastmoney_quotes。
    monkeypatch.setattr(market_mod, "fetch_eastmoney_quotes", lambda codes, *a, **k: {})
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        for code, direction, qty, px, amount, fee in trades:
            _insert_trade(conn, code, direction, qty, px, amount, fee)
        holding_map = {
            code: {"code": code, "prev_close": prev, "price": prev, "quantity": 100.0}
            for code, prev in prev_close.items()
        }
        return market_mod._today_trade_pnl(conn, holding_map, TODAY)
    finally:
        conn.close()


def test_buy_amount_includes_fee_is_not_double_counted(app_module, monkeypatch):
    """5/11 那类记录：amount = gross + fee（44679 / 44643.29 + 35.71）。

    今日盈亏应是 数量x昨收 − (gross + fee)，手续费只算一次。
    """
    pnl = _today_trade_pnl(
        app_module,
        monkeypatch,
        [("600000", "买入", 1000.0, 10.05, 10055.0, 5.0)],
        {"600000": 10.0},
    )
    # 1000x10.00 − (10050 + 5) = −55
    assert pnl["600000"] == -55.0


def test_buy_amount_is_gross_still_charges_fee_once(app_module, monkeypatch):
    """另一种写法：amount = gross（513530 那类），成本仍需补上手续费。"""
    pnl = _today_trade_pnl(
        app_module,
        monkeypatch,
        [("513530", "买入", 1000.0, 10.05, 10050.0, 5.0)],
        {"513530": 10.0},
    )
    assert pnl["513530"] == -55.0


def test_sell_amount_is_net_of_fee_is_not_double_counted(app_module, monkeypatch):
    """卖出净额写法：amount = gross − fee（2025-10-22 601288 那类）。"""
    pnl = _today_trade_pnl(
        app_module,
        monkeypatch,
        [("601288", "卖出", 1000.0, 10.5, 10495.0, 5.0)],
        {"601288": 10.0},
    )
    # (10500 − 5) − 1000x10.00 = 495
    assert pnl["601288"] == 495.0


def test_sell_amount_is_gross_deducts_fee_once(app_module, monkeypatch):
    """卖出毛额写法：amount = gross（159352 那类），费仍要扣。"""
    pnl = _today_trade_pnl(
        app_module,
        monkeypatch,
        [("159352", "卖出", 1000.0, 10.5, 10500.0, 5.0)],
        {"159352": 10.0},
    )
    assert pnl["159352"] == 495.0


def test_same_day_buy_and_sell_accumulate(app_module, monkeypatch):
    """同一标的当日既买又卖：两条都按各自口径归一后相加。"""
    pnl = _today_trade_pnl(
        app_module,
        monkeypatch,
        [
            ("600000", "买入", 1000.0, 10.05, 10055.0, 5.0),
            ("600000", "卖出", 500.0, 10.6, 5295.0, 5.0),
        ],
        {"600000": 10.0},
    )
    # 买：−55；卖：5295 − 500x10 = 295 → 合计 240
    assert pnl["600000"] == 240.0


def test_trade_stats_reports_sold_notional_at_prev_close(app_module, monkeypatch):
    """_today_trade_stats 的 base 只含卖出份额的昨收价值。

    收盘持仓（holding_map.quantity=500，昨日 0 股、今日买 1000 卖 500）已经含了
    当日买入，若再把买入份额加进 base 就是算两遍。
    """
    import market as market_mod

    monkeypatch.setattr(market_mod, "fetch_eastmoney_quotes", lambda codes, *a, **k: {})
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        _insert_trade(conn, "600000", "买入", 1000.0, 10.05, 10055.0, 5.0)
        _insert_trade(conn, "600000", "卖出", 500.0, 10.6, 5295.0, 5.0)
        holding_map = {"600000": {"prev_close": 10.0, "price": 10.6, "quantity": 500.0}}
        stats = market_mod._today_trade_stats(conn, holding_map, TODAY)
    finally:
        conn.close()
    assert stats["pnl"]["600000"] == 240.0
    # 只有卖出的 500 股进 base：持仓 500x10 + 卖出 500x10 = 10000，正好 = 买入 1000 股 x 昨收
    assert stats["base"] == 500.0 * 10.0
