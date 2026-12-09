
import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf

st.set_page_config(
    page_title="Micro-cap Scanner V2.1",
    layout="wide"
)

st.title("📈 미국 주식 매집 탐지 V2.1")
st.caption("Micro-cap 자동 발굴 시스템")

@st.cache_data(ttl=86400)
def get_symbols():
    url = (
        "https://www.nasdaqtrader.com/"
        "dynamic/SymDir/nasdaqlisted.txt"
    )
    df = pd.read_csv(url, sep="|")
    df = df[
        (df["ETF"] == "N") &
        (df["Test Issue"] == "N")
    ]
    return df["Symbol"].dropna().tolist()

mode = st.radio(
    "검색 방식",
    ["자동 종목 발굴", "직접 종목 입력"]
)

if mode == "자동 종목 발굴":
    count = st.selectbox(
        "최대 검색 종목 수",
        [30, 50, 100, 200],
        index=1
    )
else:
    text = st.text_area(
        "검색할 종목",
        "PDYN,CAPR,APRE,BTAI,NNOX"
    )

min_price = st.number_input(
    "최소 주가($)", value=0.10
)

max_price = st.number_input(
    "최대 주가($)", value=20.0
)

max_cap = st.number_input(
    "최대 시가총액(백만 달러)",
    value=300
)

min_score = st.slider(
    "최소 매집 점수",
    0, 100, 60, 5
)

strict_cap = st.checkbox(
    "시가총액 확인 불가 종목 제외",
    value=True
)

def analyze(symbol):
    ticker = yf.Ticker(symbol)

    df = ticker.history(
        period="3mo",
        interval="1d",
        auto_adjust=True
    )

    if len(df) < 25:
        return None

    c = df["Close"]
    h = df["High"]
    l = df["Low"]
    v = df["Volume"]

    price = float(c.iloc[-1])

    if not min_price <= price <= max_price:
        return None

    avg_vol = v.shift(1).rolling(20).mean()
    rvol = float(v.iloc[-1] / avg_vol.iloc[-1])

    if not np.isfinite(rvol):
        return None

    obv = (
        np.sign(c.diff()).fillna(0) * v
    ).cumsum()

    obv_up = obv.iloc[-1] > obv.iloc[-6]

    spread = (h-l).replace(0, np.nan)

    mfm = (
        ((c-l)-(h-c)) / spread
    ).fillna(0)

    cmf = (
        (mfm*v).rolling(20).sum() /
        v.rolling(20).sum()
    )

    cmf_now = float(cmf.iloc[-1])

    if not np.isfinite(cmf_now):
        return None

    tp = (h+l+c)/3

    vwma = (
        (tp*v).rolling(20).sum() /
        v.rolling(20).sum()
    )

    above_vwma = price > vwma.iloc[-1]

    change = c.diff()

    up_volume = v.where(
        change > 0, 0
    ).tail(10).sum()

    down_volume = v.where(
        change < 0, 0
    ).tail(10).sum()

    volume_balance = up_volume > down_volume

    box_range = (
        h.tail(10).max() /
        l.tail(10).min() - 1
    )

    box = box_range <= 0.15

    score = 0

    if obv_up:
        score += 25
    if cmf_now > 0.05:
        score += 20
    if rvol >= 1.5:
        score += 20
    if above_vwma:
        score += 15
    if volume_balance:
        score += 10
    if box:
        score += 10

    cap = None
    name = symbol

    try:
        info = ticker.info
        cap = info.get("marketCap")
        name = info.get("shortName") or symbol
    except Exception:
        pass

    if cap is None:
        if strict_cap:
            return None
    elif cap > max_cap * 1000000:
        return None

    if score >= 80:
        status = "강한 매집 후보"
    elif score >= 60:
        status = "매집 의심"
    elif score >= 40:
        status = "관찰 필요"
    else:
        status = "신호 부족"

    return {
        "티커": symbol,
        "회사명": name,
        "데이터 날짜": str(df.index[-1].date()),
        "주가($)": round(price, 4),
        "시가총액(백만$)": (
            round(cap/1000000, 2)
            if cap is not None else None
        ),
        "매집 점수": score,
        "거래량 배율": round(rvol, 2),
        "CMF": round(cmf_now, 3),
        "OBV": "상승" if obv_up else "약세",
        "VWMA": "상회" if above_vwma else "하회",
        "박스권": "YES" if box else "NO",
        "판정": status
    }

if st.button("🔍 매집 종목 검색", use_container_width=True):

    if mode == "자동 종목 발굴":
        try:
            universe = get_symbols()
            rng = np.random.default_rng()
            symbols = rng.choice(
                universe,
                size=min(count, len(universe)),
                replace=False
            ).tolist()
        except Exception:
            st.error("종목 목록 조회 실패")
            st.stop()
    else:
        symbols = list(dict.fromkeys(
            s.strip().upper()
            for s in text.replace("\n", ",").split(",")
            if s.strip()
        ))

    if not symbols:
        st.warning("검색할 종목이 없습니다.")
        st.stop()

    results = []
    failed = []

    progress = st.progress(0)
    message = st.empty()

    for i, symbol in enumerate(symbols):

        message.write(
            f"검색 중: {symbol} "
            f"({i+1}/{len(symbols)})"
        )

        try:
            row = analyze(symbol)
            if row is not None:
                results.append(row)
        except Exception:
            failed.append(symbol)

        progress.progress(
            (i+1)/len(symbols)
        )

    message.success("검색 완료")

    st.session_state["results"] = results
    st.session_state["failed"] = failed
    st.session_state["searched"] = len(symbols)

if "results" in st.session_state:

    result = pd.DataFrame(
        st.session_state["results"]
    )

    st.metric(
        "검색 시도 종목",
        st.session_state["searched"]
    )

    if not result.empty:

        result = result[
            result["매집 점수"] >= min_score
        ]

        result = result.sort_values(
            ["매집 점수", "거래량 배율"],
            ascending=False
        )

        st.metric("매집 후보", len(result))

        if result.empty:
            st.warning("점수 조건에 맞는 종목 없음")
        else:
            st.subheader("🏆 매집 후보 순위")

            st.dataframe(
                result,
                hide_index=True,
                use_container_width=True
            )

            st.download_button(
                "결과 다운로드",
                result.to_csv(index=False).encode(
                    "utf-8-sig"
                ),
                "scanner_v21.csv",
                "text/csv"
            )
    else:
        st.warning(
            "조건에 맞거나 조회 가능한 종목이 없습니다."
        )

    failed = st.session_state["failed"]

    if failed:
        st.warning(
            "조회 오류: " + ", ".join(failed)
        )

st.info(
    "일봉 기반 분석입니다. 실시간 매집 확인이나 "
    "매수 신호가 아닙니다. SEC 공시와 희석 위험은 "
    "별도로 확인해야 합니다."
)
