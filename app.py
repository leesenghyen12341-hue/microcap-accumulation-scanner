import streamlit as st
import pandas as pd
import numpy as np

st.set_page_config(page_title="Micro-cap 매집 스캐너", page_icon="📈", layout="wide")
st.title("📈 미국 Micro-cap 매집 탐지 스캐너")
st.caption("CSV 기반 프로토타입 · 실제 투자 신호가 아닌 분석 보조 도구")

st.info("현재 버전은 업로드한 OHLCV 데이터 또는 데모 데이터만 분석합니다. 실시간 전 종목 검색, SEC/뉴스/희석 추적, 증권사 주문 기능은 아직 연결되지 않았습니다.")

uploaded = st.file_uploader("OHLCV CSV 업로드", type=["csv"])
st.markdown("필수 열: `symbol,date,open,high,low,close,volume`")

def demo_data():
    rng = np.random.default_rng(12)
    frames = []
    for sym in ["DEMO1", "DEMO2", "DEMO3"]:
        n = 60
        close = 1 + np.cumsum(rng.normal(0, 0.018, n))
        close = np.maximum(close, 0.15)
        vol = rng.integers(50000, 250000, n).astype(float)
        vol[-5:] *= 2.2
        dates = pd.date_range(end=pd.Timestamp.today().normalize(), periods=n)
        frames.append(pd.DataFrame({
            "symbol": sym, "date": dates, "open": close*(1+rng.normal(0,.005,n)),
            "high": close*1.02, "low": close*.98, "close": close, "volume": vol
        }))
    return pd.concat(frames, ignore_index=True)

if uploaded:
    raw = pd.read_csv(uploaded)
else:
    st.warning("CSV가 없으면 예시 데이터로 화면을 미리 볼 수 있습니다.")
    raw = demo_data()

required = ["symbol","date","open","high","low","close","volume"]
if not set(required).issubset(raw.columns):
    st.error("CSV 열 이름을 확인해 주세요. 필수 열: " + ", ".join(required))
    st.stop()

raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
for c in ["open","high","low","close","volume"]:
    raw[c] = pd.to_numeric(raw[c], errors="coerce")
raw = raw.dropna(subset=required).sort_values(["symbol","date"])

def score_group(g):
    g = g.copy()
    g["dollar_vol"] = g["close"] * g["volume"]
    g["vol_ratio"] = g["volume"] / g["volume"].rolling(20, min_periods=5).mean()
    direction = np.sign(g["close"].diff()).fillna(0)
    g["obv"] = (direction * g["volume"]).cumsum()
    g["obv_up"] = g["obv"].diff(5) > 0
    hl = (g["high"] - g["low"]).replace(0, np.nan)
    mfm = ((g["close"] - g["low"]) - (g["high"] - g["close"])) / hl
    g["cmf"] = (mfm.fillna(0)*g["volume"]).rolling(20, min_periods=5).sum() / g["volume"].rolling(20, min_periods=5).sum()
    tp = (g["high"]+g["low"]+g["close"])/3
    g["vwap"] = (tp*g["volume"]).cumsum()/g["volume"].cumsum()
    g["above_vwap"] = g["close"] > g["vwap"]
    g["vol_expand"] = g["vol_ratio"] >= 1.5
    g["cmf_pos"] = g["cmf"] > 0
    g["score"] = (g["obv_up"].astype(int)+g["above_vwap"].astype(int)+g["vol_expand"].astype(int)+g["cmf_pos"].astype(int))*25
    return g

result = raw.groupby("symbol", group_keys=False).apply(score_group).reset_index(drop=True)
latest = result.groupby("symbol", as_index=False).tail(1).copy()
c1,c2 = st.columns(2)
with c1:
    min_score = st.slider("최소 매집 점수", 0, 100, 50, 5)
with c2:
    max_price = st.number_input("최대 주가(USD)", min_value=0.01, value=20.0, step=1.0)
latest = latest[(latest["score"] >= min_score) & (latest["close"] <= max_price)]
latest = latest.sort_values(["score","vol_ratio"], ascending=False)
st.subheader("탐지 결과")
if latest.empty:
    st.warning("조건에 맞는 종목이 없습니다.")
else:
    show = latest[["symbol","date","close","volume","vol_ratio","cmf","above_vwap","obv_up","score"]].copy()
    show.columns = ["티커","날짜","종가($)","거래량","거래량 비율","CMF","VWAP 위","OBV 상승","매집 점수"]
    st.dataframe(show, use_container_width=True, hide_index=True)
    st.download_button("결과 CSV 다운로드", latest.to_csv(index=False).encode("utf-8-sig"), "scanner_results.csv", "text/csv")
st.caption("점수는 OBV 방향, VWAP 상회, 20일 평균 대비 거래량, CMF 양수 조건을 단순 합산한 참고 지표입니다. 매수 권유가 아닙니다.")
