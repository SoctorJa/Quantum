import pandas as pd
import pytest

from analysis import data as D


def write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_yahoo_format_and_synthetic_flag(tmp_path):
    write(tmp_path / "stocks" / "AAPL.csv",
          "Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-03,1,2,0.5,1.5,1.4,100\n2024-01-02,1,2,0.5,1.2,1.1,90\n")
    write(tmp_path / "stocks" / "SYN-X.csv", "# SYNTHETIC: true\n# NAME: demo\ndate,close\n2024-01-02,5\n2024-01-03,6\n")
    assets = {a.id: a for a in D.list_assets(tmp_path)}
    assert assets["AAPL"].synthetic is False and assets["SYN-X"].synthetic is True
    df = D.load_ohlcv(tmp_path / "stocks" / "AAPL.csv")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing and df["close"].tolist() == [1.2, 1.5]
    close_only = D.load_ohlcv(tmp_path / "stocks" / "SYN-X.csv")
    assert (close_only["open"] == close_only["close"]).all() and (close_only["volume"] == 0).all()


def test_epoch_ms_and_crypto_timeframes(tmp_path):
    write(tmp_path / "crypto" / "EX-BTC-USDT_1h.csv", "date,open,high,low,close,volume\n1767225600000,1,1,1,1,1\n1767229200000,2,2,2,2,2\n")
    a = D.list_assets(tmp_path)[0]
    assert a.kind == "crypto" and a.base_timeframe == "1h" and a.timeframes == ["1h", "4h", "1d", "1w"]
    df = D.load_ohlcv(tmp_path / "crypto" / "EX-BTC-USDT_1h.csv")
    assert str(df.index[0]) == "2026-01-01 00:00:00"


def test_missing_close_raises(tmp_path):
    write(tmp_path / "bad.csv", "date,price\n2024-01-01,1\n")
    with pytest.raises(ValueError):
        D.load_ohlcv(tmp_path / "bad.csv")


class FakeEx:
    def __init__(self, fail=False):
        self.fail = fail

    def fetch_ohlcv(self, symbol, tf, limit=None):
        if self.fail:
            raise ConnectionError("network down")
        return [[1767225600000 + i * 3600000, 1 + i, 2 + i, 0.5 + i, 1.5 + i, 10.0] for i in range(5)]


def test_fetch_crypto_caches_then_falls_back(tmp_path):
    df, st = D.fetch_crypto("binance", "BTC/USDT", "1h", cache_dir=tmp_path, exchange_obj=FakeEx())
    assert st["ok"] and len(df) == 5 and (tmp_path / "BINANCE-BTC-USDT_1h.csv").exists()
    assert "SYNTHETIC: false" in (tmp_path / "BINANCE-BTC-USDT_1h.csv").read_text()
    df2, st2 = D.fetch_crypto("binance", "BTC/USDT", "1h", cache_dir=tmp_path, exchange_obj=FakeEx(fail=True), retries=0)
    assert not st2["ok"] and st2["from_cache"] and len(df2) == 5 and "network down" in st2["error"]


def test_fetch_crypto_no_cache_returns_none(tmp_path):
    df, st = D.fetch_crypto("binance", "ETH/USDT", "1h", cache_dir=tmp_path, exchange_obj=FakeEx(fail=True), retries=0)
    assert df is None and not st["ok"] and not st["from_cache"]
