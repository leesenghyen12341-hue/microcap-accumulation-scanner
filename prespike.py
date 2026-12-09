
import pandas as pd
import numpy as np


def prespike(g):
    if g is None or g.empty:
        return None

    g = g.sort_index().dropna(
        subset=["Open", "High", "Low", "Close", "Volume"]
    )

    last = g.index[-1]
    now = pd.Timestamp.now(tz="America/New_York")

    def session(t):
        m = t.hour * 60 + t.minute
        if 240 <= m < 570:
            return "PRE"
        if 570 <= m < 960:
            return "REG"
        if 960 <= m < 1200:
            return "POST"
        return "CLOSED"

    d = g[
        (g.index.date == last.date()) &
        (g.index.map(session) == session(last))
    ].tail(60)

    if len(d) < 25:
        return None

    c, h, l, v, o = [
        d[k] for k in
        ["Close", "High", "Low", "Volume", "Open"]
    ]

    price = float(c.iloc[-1])
    if price <= 0 or v.sum() <= 0:
        return None

    age = (now - last).total_seconds() / 60

    fresh = bool(
        5 <= age <= 15
        and last.date() == now.date()
        and session(last) == session(now)
        and session(now) != "CLOSED"
        and now.weekday() < 5
        and v.iloc[-1] > 0
    )

    delta = c.diff()
    obv = (np.sign(delta).fillna(0) * v).cumsum()

    ret30 = float(c.iloc[-1] / c.iloc[-7] - 1)

    divergence = bool(
        obv.iloc[-1] > obv.iloc[-7]
        and abs(ret30) <= .03
    )

    mf = ((2*c-h-l) / (h-l).replace(0, np.nan))
    vol20 = v.tail(20).sum()

    if vol20 <= 0:
        return None

    cmf = float(
        (mf.fillna(0)*v).tail(20).sum() / vol20
    )

    baseline = g[
        (g.index.date < last.date()) &
        (g.index.time == last.time())
    ].Volume

    rv = (
        float(v.iloc[-1] / baseline.mean())
        if len(baseline) >= 2 and baseline.mean() > 0
        else None
    )

    full = g[
        (g.index.date == last.date()) &
        (g.index.map(session) == session(last))
    ]

    vwap = float(
        (((full.High + full.Low + full.Close)/3)
         * full.Volume).sum() / full.Volume.sum()
    )

    ma = c.rolling(20).mean()
    width = 4*c.rolling(20).std() / ma

    old_width = width.iloc[-6:-1].median()

    squeeze = bool(
        pd.notna(old_width)
        and width.iloc[-1] <= old_width*.85
    )

    up = float(v.where(delta > 0, 0).tail(10).sum())
    down = float(v.where(delta < 0, 0).tail(10).sum())

    resistance = float(h.iloc[-13:-1].max())

    near = bool(
        resistance*.98 <= price <= resistance*1.02
    )

    breakout = bool(
        resistance < price <= resistance*1.02
        and rv is not None and rv >= 2
    )

    gain = delta.clip(lower=0).tail(14).mean()
    loss = (-delta.clip(upper=0)).tail(14).mean()

    rsi = (
        100 - 100/(1+gain/loss)
        if loss > 0
        else 100 if gain > 0 else 50
    )

    wick = float(
        (h.iloc[-1]-max(o.iloc[-1], price))
        / max(h.iloc[-1]-l.iloc[-1], 1e-9)
    )

    rules = [
        (divergence, 20, "OBV 매집 괴리"),
        (cmf > .10, 15, "CMF 자금 유입"),
        (rv is not None and rv >= 2, 15, "거래량 증가"),
        (price > vwap, 15, "VWAP 상회"),
        (squeeze, 10, "변동성 수축"),
        (up > down*1.5 and up > 0, 10, "상승 거래량 우세"),
        (near, 10, "저항선 접근"),
        (45 <= rsi <= 70, 5, "RSI 적정")
    ]

    score = sum(w for ok, w, _ in rules if ok)

    hot = bool(
        ret30 > .08 or price > resistance*1.02
    )

    distribution = bool(
        cmf < -.10
        or (wick > .5 and rv is not None and rv >= 2)
    )

    if hot:
        score -= 30

    if distribution:
        score -= 30

    score = int(max(0, min(100, score)))

    acceleration = {}
    for n in (1, 3, 6):
        acceleration[str(n*5)+"m"] = float(
            (np.sign(delta).fillna(0)*v).tail(n).sum()
        )

    stop = float(l.iloc[-7:-1].min())

    ready = bool(
        fresh
        and score >= 90
        and breakout
        and not hot
        and not distribution
        and 0 < (price-stop)/price <= .10
    )

    return {
        "score": score,
        "price": price,
        "vwap": vwap,
        "rv": rv,
        "cmf": cmf,
        "rsi": float(rsi),
        "fresh": fresh,
        "breakout": breakout,
        "hot": hot,
        "distribution": distribution,
        "resistance": resistance,
        "stop": stop,
        "ready": ready,
        "acceleration": acceleration,
        "time": str(last),
        "reasons": [
            label for ok, _, label in rules if ok
        ]
    }
