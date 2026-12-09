import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf

st.set_page_config(page_title="Micro-cap Scanner V2", layout="wide")
st.title("📈 미국 주식 매집 탐지 V2")
st.caption("Yahoo Finance 데이터 기반 · 실시간 보장 없음")

symbols = st.text_area(
    "검색할 미국 주식 티커",
    "PDYN,CAPR,APRE,BTAI,NNOX"
)

min_score = st.slider("최소 매집 점수", 0, 100, 50)
max_price = st.number_input("최대 주가($)", 0.1, 100.0, 20.0)

@st.cache_data(ttl=300)
def scan(symbol):
    ticker = yf.Ticker(symbol)
    df = ticker.history(period="3mo", interval="1d")

    if len(df) < 21:
        return None

    c = df["Close"]
    v = df["Volume"]
    h = df["High"]
    l = df["Low"]

    price = float(c.iloc[-1])
    if not np.isfinite(price):
        return None

    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    rvol = v.iloc[-1] / v.shift(1).rolling(20).mean().iloc[-1]

    spread = (h-l).replace(0, np.nan)
    mfm = ((c-l)-(h-c))/spread
    cmf = (mfm.fillna(0)*v).rolling(20).sum()/v.rolling(20).sum()

    obv_up = obv.iloc[-1] > obv.iloc[-6]
    divergence = obv_up and c.iloc[-1] <= c.iloc[-6]
    cmf_up = cmf.iloc[-1] > 0.05

    down = v[c.diff() < 0].tail(5)
    up = v[c.diff() > 0].tail(5)
    contraction = len(down)>0 and len(up)>0 and down.mean()<up.mean()

    box = c.tail(10).max()/c.tail(10).min() <= 1.15

    score = 0
    score += 25 if divergence else (15 if obv_up else 0)
    score += 20 if cmf_up else 0
    score += 15 if rvol >= 1.5 else 0
    score += 10 if contraction else 0
    score += 10 if box else 0

    vwap_ok = None
    intraday = ticker.history(period="1d", interval="5m", prepost=False)

    if not intraday.empty and intraday["Volume"].sum()>0:
        tp = (intraday["High"]+intraday["Low"]+intraday["Close"])/3
        vwap = (tp*intraday["Volume"]).sum()/intraday["Volume"].sum()
        vwap_ok = bool(intraday["Close"].iloc[-1] > vwap)
        score += 20 if vwap_ok else 0

    try:
        info = ticker.info
        name = info.get("shortName", symbol)
        cap = info.get("marketCap")
    except Exception:
        name = symbol
        cap = None

    return {
        "티커": symbol,
        "회사명": name,
        "주가($)": round(price, 3),
        "시가총액($)": cap,
        "매집 점수": score,
        "OBV 상승": bool(obv_up),
        "OBV 괴리": bool(divergence),
        "CMF": round(float(cmf.iloc[-1]), 3),
        "RVOL": round(float(rvol), 2),
        "VWAP 상회": vwap_ok,
        "데이터 기준": str(df.index[-1]),
        "희석 위험": "미확인"
    }

if st.button("🔍 실제 주식 검색", use_container_width=True):
    tickers = list(dict.fromkeys(
        s.strip().upper() for s in symbols.split(",") if s.strip()
    ))[:30]

    results = []
    failed = []
    progress = st.progress(0)

    for i, symbol in enumerate(tickers):
        try:
            row = scan(symbol)
            if row is not None:
                results.append(row)
            else:
                failed.append(symbol)
        except Exception:
            failed.append(symbol)

        progress.progress((i+1)/len(tickers))

    if results:
        data = pd.DataFrame(results)
        data = data[
            (data["주가($)"] >= 0.1) &
            (data["주가($)"] <= max_price) &
            (data["매집 점수"] >= min_score)
        ]
        data = data.sort_values("매집 점수", ascending=False)

        st.subheader("매집 탐지 결과")
        st.dataframe(data, hide_index=True)
        st.download_button(
            "검색 결과 다운로드",
            data.to_csv(index=False).encode("utf-8-sig"),
            "scanner_v2.csv"
        )
        if data.empty:
            st.warning("필터 조건에 맞는 종목이 없습니다.")
    else:
        st.warning("조회된 데이터가 없습니다.")

    if failed:
        st.warning("조회 실패: " + ", ".join(failed))

st.info("매집 점수는 참고 지표이며 실제 매집 확률이 아닙니다. 시가총액과 희석 위험을 별도로 확인하세요.")
