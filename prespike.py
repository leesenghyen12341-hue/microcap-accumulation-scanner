
import pandas as pd
import numpy as np

VERSION = "33.0"
TZ = "America/New_York"

def prespike(g):
    if g is None or g.empty:
        return None

    g = g.copy()

    required = [
        "Open", "High", "Low", "Close", "Volume"
    ]

    if not all(k in g.columns for k in required):
        return None

    if not isinstance(g.index, pd.DatetimeIndex):
        return None

    if g.index.tz is None:
        return None

    g = g.tz_convert(TZ).sort_index()
    g = g[~g.index.duplicated(keep="last")]

    for k in required:
        g[k] = pd.to_numeric(g[k], errors="coerce")

    g = g.replace([np.inf, -np.inf], np.nan)
    g = g.dropna(subset=required)

    g = g[
        (g.Close > 0)
        & (g.Open > 0)
        & (g.High >= g.Low)
        & (g.Low > 0)
        & (g.Volume >= 0)
    ]

    now = pd.Timestamp.now(tz=TZ)

    g = g[
        g.index + pd.Timedelta(minutes=5) <= now
    ]

    if g.empty:
        return None

    t = g.index[-1]
    p = float(g.Close.iloc[-1])
    age = (now-t).total_seconds()/60

    fresh = bool(
        t.date() == now.date()
        and 5 <= age <= 15
        and g.Volume.iloc[-1] > 0
    )

    result = {
        "version": VERSION,
        "score": 0,
        "ready": False,
        "fresh": fresh,
        "price": p,
        "time": str(t),
        "resistance": None,
        "stop": None,
        "target": None,
        "reasons": [],
        "bars": int(len(g)),
        "age_minutes": round(age, 1),
        "vwap": None,
        "rvol": None,
        "cmf": None,
        "obv": None,
        "session_bars": 0,
        "regular_bars": 0
    }

    if not fresh:
        result["reasons"].append(
            "최신 시세 검증 실패"
        )
        return result

    # 당일 데이터와 과거 분석 데이터를 분리
    today = g[g.index.date == t.date()]

    regular = today.between_time(
        "09:30", "16:00", inclusive="left"
    )

    is_regular = (
        570 <= t.hour*60+t.minute < 960
    )

    session = regular if is_regular else today

    result["session_bars"] = int(len(session))
    result["regular_bars"] = int(len(regular))

    # VWAP은 당일 해당 세션에서만 계산
    vwap = None

    if len(session) and session.Volume.sum() > 0:
        typical = (
            session.High
            + session.Low
            + session.Close
        )/3

        vwap = float(
            (typical*session.Volume).sum()
            /session.Volume.sum()
        )

        result["vwap"] = round(vwap, 6)

    # 지표는 이전 거래일 봉도 활용
    if len(g) < 25:
        result["reasons"].append(
            f"전체 분석 봉 부족: {len(g)}/25"
        )
        return result

    w = g.tail(80)

    c = w.Close
    o = w.Open
    h = w.High
    l = w.Low
    v = w.Volume

    score = 0
    reasons = []

    def add(condition, points, label):
        nonlocal score

        if bool(condition):
            score += points
            reasons.append(
                f"{label} +{points}점"
            )

    # 1. OBV 매집
    obv = (
        np.sign(c.diff()).fillna(0)*v
    ).cumsum()

    obv_up = bool(
        obv.iloc[-1] > obv.iloc[-6]
    )

    result["obv"] = round(
        float(obv.iloc[-1]), 2
    )

    add(obv_up, 15, "OBV 상승")

    # 2. 가격과 OBV 괴리
    price_change = (
        c.iloc[-1]/c.iloc[-6]-1
    )

    divergence = bool(
        obv_up and abs(price_change) <= .025
    )

    add(
        divergence,
        10,
        "가격 정체 중 OBV 상승"
    )

    # 3. 체이킨 머니 플로우
    spread = (h-l).replace(0, np.nan)

    mf = (
        (2*c-h-l)/spread
    ).fillna(0)*v

    vol20 = float(v.tail(20).sum())

    cmf = (
        float(mf.tail(20).sum()/vol20)
        if vol20 > 0 else 0.
    )

    result["cmf"] = round(cmf, 4)

    add(cmf > .05, 15, "CMF 자금 유입")

    # 4. 상승·하락 거래량 비교
    delta = c.diff()
    up = v[delta > 0].tail(10)
    down = v[delta < 0].tail(10)

    asymmetry = bool(
        len(up) >= 3
        and len(down) >= 3
        and up.mean() > down.mean()*1.3
    )

    add(
        asymmetry,
        10,
        "상승 거래량 우세"
    )

    # 5. VWAP 지지
    vwap_ok = bool(
        vwap is not None and p >= vwap
    )

    add(vwap_ok, 10, "VWAP 상회")

    # 6. 거래량 압축
    recent_vol = float(
        v.iloc[-6:-1].mean()
    )

    prior_vol = float(
        v.iloc[-21:-6].mean()
    )

    compressed = bool(
        prior_vol > 0
        and recent_vol < prior_vol*.75
    )

    add(
        compressed,
        10,
        "돌파 전 거래량 압축"
    )

    # 7. 상대 거래량
    baseline = float(
        v.iloc[-21:-1].mean()
    )

    rvol = (
        float(v.iloc[-1]/baseline)
        if baseline > 0 else 0.
    )

    result["rvol"] = round(rvol, 3)

    add(rvol >= 1.5, 10, "거래량 증가")

    # 8. 박스권 돌파
    resistance = float(
        h.iloc[-21:-1].max()
    )

    support = float(
        l.iloc[-11:-1].min()
    )

    breakout = bool(
        resistance > 0
        and p > resistance
        and c.iloc[-1] > o.iloc[-1]
    )

    near_breakout = bool(
        resistance > 0
        and resistance*.985 <= p <= resistance
    )

    add(
        breakout or near_breakout,
        10,
        "박스권 돌파 또는 접근"
    )

    # 9. 종가 위치
    last_range = float(
        h.iloc[-1]-l.iloc[-1]
    )

    close_strength = (
        float((p-l.iloc[-1])/last_range)
        if last_range > 0 else 0.
    )

    add(
        close_strength >= .7,
        10,
        "봉 상단에서 종가 형성"
    )

    # 과열 및 물량 분산 의심
    upper_wick = (
        float(
            (h.iloc[-1]-max(
                o.iloc[-1], c.iloc[-1]
            ))/last_range
        )
        if last_range > 0 else 0.
    )

    distribution = bool(
        upper_wick > .45
        and rvol >= 2
    )

    overheated = bool(
        price_change > .12
        or (
            vwap is not None
            and p > vwap*1.10
        )
    )

    if distribution:
        score -= 25
        reasons.append(
            "긴 윗꼬리·대량거래 분산 의심 -25점"
        )

    if overheated:
        score -= 20
        reasons.append(
            "단기 과열 -20점"
        )

    score = int(max(0, min(100, score)))

    # ATR 손절 기준
    previous = c.shift(1)

    tr = pd.concat([
        h-l,
        (h-previous).abs(),
        (l-previous).abs()
    ], axis=1).max(axis=1)

    atr = float(tr.tail(14).mean())

    stop = min(
        support,
        p-atr*1.2
    )

    risk = (
        (p-stop)/p
        if p > 0 else 1.
    )

    risk_ok = bool(
        np.isfinite(stop)
        and 0 < stop < p
        and .005 <= risk <= .10
    )

    target = (
        p+2*(p-stop)
        if risk_ok else None
    )

    # 신규 모의매수 조건
    ready = bool(
        fresh
        and is_regular
        and len(regular) >= 3
        and score >= 85
        and breakout
        and rvol >= 1.5
        and vwap_ok
        and obv_up
        and cmf > .05
        and risk_ok
        and not distribution
        and not overheated
    )

    if not is_regular:
        reasons.append(
            "정규장 신규 매수 대기"
        )

    if len(regular) < 3:
        reasons.append(
            "정규장 5분봉 3개 확보 대기"
        )

    if score < 85:
        reasons.append(
            f"매수 기준 미달: {score}/85점"
        )

    if not breakout:
        reasons.append(
            "박스권 돌파 대기"
        )

    if rvol < 1.5:
        reasons.append(
            "돌파 거래량 부족"
        )

    if not vwap_ok:
        reasons.append(
            "VWAP 지지 미확인"
        )

    if not risk_ok:
        reasons.append(
            "손절 위험 범위 부적합"
        )

    if ready:
        reasons.append(
            "급등 전조 모의매수 조건 충족"
        )

    result.update({
        "score": score,
        "ready": ready,
        "resistance": round(resistance, 6),
        "stop": round(stop, 6)
        if risk_ok else None,
        "target": round(target, 6)
        if target is not None else None,
        "reasons": reasons,
        "atr": round(atr, 6),
        "breakout": breakout,
        "distribution": distribution,
        "overheated": overheated,
        "obv_up": obv_up,
        "vwap_ok": vwap_ok,
        "risk_ok": risk_ok
    })

    return result
