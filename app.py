
import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import re

st.set_page_config(
    page_title="Micro-cap Scanner V3",
    layout="wide"
)

st.title("📈 미국 주식 매집 탐지 V3")
st.caption("NYSE · Nasdaq · NYSE American")

@st.cache_data(ttl=86400)
def get_universe():
    base = (
        "https://www.nasdaqtrader.com/"
        "dynamic/SymDir/"
    )

    a = pd.read_csv(
        base + "nasdaqlisted.txt",
        sep="|"
    )

    a = a[
        (a["ETF"] == "N") &
        (a["Test Issue"] == "N")
    ]

    a = a.rename(columns={
        "Symbol": "ticker",
        "Security Name": "name"
    })

    a["exchange"] = "NASDAQ"

    b = pd.read_csv(
        base + "otherlisted.txt",
        sep="|"
    )

    b = b[
        (b["ETF"] == "N") &
        (b["Test Issue"] == "N") &
        (b["Exchange"].isin(["N", "A"]))
    ]

    b = b.rename(columns={
        "ACT Symbol": "ticker",
        "Security Name": "name"
    })

    b["exchange"] = b["Exchange"].map({
        "N": "NYSE",
        "A": "NYSE American"
    })

    cols = ["ticker", "name", "exchange"]

    df = pd.concat(
        [a[cols], b[cols]],
        ignore_index=True
    ).dropna()

    pattern = (
        r"warrants?|preferred|"
        r"\bunits?\b|rights|"
        r"\bnotes?\b|debentures?|"
        r"\bbonds?\b|"
        r"acquisition corp|"
        r"acquisition corporation"
    )

    df = df[
        ~df["name"].str.contains(
            pattern,
            case=False,
            regex=True,
            na=False
        )
    ]

    df = df[
        df["ticker"].str.match(
            r"^[A-Z]{1,5}$"
        )
    ]

    return df.drop_duplicates(
        "ticker"
    ).sort_values("ticker")


st.subheader("⚙️ 검색 설정")

mode = st.radio(
    "검색 방식",
    ["자동 종목 발굴", "직접 입력"]
)

market = st.selectbox(
    "검색 시장",
    ["전체", "NASDAQ",
     "NYSE", "NYSE American"]
)

if mode == "자동 종목 발굴":
    count = st.selectbox(
        "한 번에 검색할 종목",
        [30, 50, 100, 200, 300],
        index=1
    )

    batch = st.number_input(
        "검색 구간 번호",
        min_value=1,
        value=1,
        step=1
    )
else:
    manual = st.text_area(
        "종목 티커",
        "PDYN,CAPR,APRE,BTAI,NNOX"
    )

price_mode = st.selectbox(
    "주가 범위",
    ["전체 저가주 ($0.1~20)",
     "동전주 ($0.1~1)",
     "저가주 ($1~5)",
     "소형주 ($5~20)"]
)

ranges = {
    "전체 저가주 ($0.1~20)": (0.1, 20),
    "동전주 ($0.1~1)": (0.1, 1),
    "저가주 ($1~5)": (1, 5),
    "소형주 ($5~20)": (5, 20)
}

min_price, max_price = ranges[price_mode]

max_cap = st.selectbox(
    "최대 시가총액(백만 달러)",
    [50, 100, 300, 500, 2000],
    index=2
)

strict = st.checkbox(
    "시가총액 미확인 종목 제외",
    value=False
)

min_dollar = st.number_input(
    "20일 평균 거래대금 최소($)",
    min_value=0,
    value=100000,
    step=50000
)

min_score = st.slider(
    "최소 매집 점수",
    0, 100, 50, 5
)

@st.cache_data(ttl=1800, show_spinner=False)
def get_history(symbol):
    return yf.Ticker(symbol).history(
        period="3mo",
        interval="1d",
        auto_adjust=True,
        timeout=10
    )

@st.cache_data(ttl=3600, show_spinner=False)
def get_cap(symbol, price):
    ticker = yf.Ticker(symbol)

    try:
        cap = ticker.fast_info["market_cap"]
        if cap and np.isfinite(cap) and cap > 0:
            return float(cap), "fast_info"
    except Exception:
        pass

    try:
        shares = ticker.fast_info["shares"]
        if shares and np.isfinite(shares) and shares > 0:
            return float(shares * price), "주식수 추정"
    except Exception:
        pass

    try:
        info = ticker.info
        cap = info.get("marketCap")
        if cap and np.isfinite(cap) and cap > 0:
            return float(cap), "Yahoo info"
    except Exception:
        pass

    return None, "확인 불가"


def analyze(symbol, name, exchange):

    df = get_history(symbol)

    if df is None or len(df) < 25:
        return None, "데이터 부족"

    df = df.dropna(
        subset=["Close", "High", "Low", "Volume"]
    )

    if len(df) < 25:
        return None, "데이터 부족"

    c = df["Close"]
    h = df["High"]
    l = df["Low"]
    v = df["Volume"]

    price = float(c.iloc[-1])

    if not min_price <= price <= max_price:
        return None, "주가 범위 제외"

    dollar = float(
        (c * v).tail(20).mean()
    )

    if dollar < min_dollar:
        return None, "유동성 부족"

    avg = float(v.iloc[-21:-1].mean())

    if avg <= 0:
        return None, "거래량 부족"

    rvol = float(v.iloc[-1] / avg)

    obv = (
        np.sign(c.diff()).fillna(0) * v
    ).cumsum()

    obv_up = obv.iloc[-1] > obv.iloc[-6]

    spread = (h-l).replace(0, np.nan)

    mfm = (
        ((c-l)-(h-c)) / spread
    ).fillna(0)

    vol20 = float(v.tail(20).sum())

    if vol20 <= 0:
        return None, "거래량 부족"

    cmf = float(
        (mfm*v).tail(20).sum() / vol20
    )

    tp = (h+l+c)/3

    vwma = float(
        (tp*v).tail(20).sum() / vol20
    )

    above = price > vwma

    change = c.diff()

    up_vol = float(
        v.where(change > 0, 0).tail(10).sum()
    )

    down_vol = float(
        v.where(change < 0, 0).tail(10).sum()
    )

    balance = up_vol > down_vol

    ret5 = float(
        (price/c.iloc[-6]-1)*100
    )

    ret20 = float(
        (price/c.iloc[-21]-1)*100
    )

    low10 = float(l.tail(10).min())

    box_range = (
        float(h.tail(10).max())/low10-1
        if low10 > 0 else np.inf
    )

    box = box_range <= 0.15

    divergence = obv_up and ret5 <= 3

    down_days = v[change < 0].tail(5)
    up_days = v[change > 0].tail(5)

    contraction = (
        len(down_days) >= 3 and
        len(up_days) >= 3 and
        down_days.mean() < up_days.mean()*0.7
    )

    score = 0

    score += 20 if obv_up else 0
    score += 20 if cmf > 0.05 else 0
    score += 15 if rvol >= 1.5 and change.iloc[-1] > 0 else 0
    score += 10 if above else 0
    score += 10 if balance else 0
    score += 10 if divergence else 0
    score += 10 if contraction else 0
    score += 5 if box else 0

    distribution = (
        (not obv_up and cmf < -0.05) or
        (rvol >= 2 and change.iloc[-1] < 0)
    )

    if distribution:
        score = max(0, score-25)

    cap, cap_source = get_cap(symbol, price)

    if cap is None and strict:
        return None, "시가총액 미확인"

    if cap is not None and cap > max_cap*1000000:
        return None, "시가총액 초과"

    if distribution:
        status = "분산 의심"
    elif score >= 80:
        status = "강한 매집 후보"
    elif score >= 60:
        status = "매집 의심"
    elif score >= 40:
        status = "관찰"
    else:
        status = "신호 부족"

    return {
        "티커": symbol,
        "회사명": name,
        "시장": exchange,
        "매집 점수": score,
        "판정": status,
        "주가($)": round(price, 4),
        "시가총액(백만$)": (
            round(cap/1000000, 2)
            if cap is not None else None
        ),
        "시총 출처": cap_source,
        "거래량 배율": round(rvol, 2),
        "CMF": round(cmf, 3),
        "OBV": "상승" if obv_up else "약세",
        "VWMA": "상회" if above else "하회",
        "박스권": "YES" if box else "NO",
        "OBV 괴리": "YES" if divergence else "NO",
        "조정 거래량 감소": "YES" if contraction else "NO",
        "5일 등락률(%)": round(ret5, 2),
        "20일 등락률(%)": round(ret20, 2),
        "평균 거래대금($)": round(dollar),
        "데이터 날짜": str(df.index[-1].date())
    }, "분석 성공"


if st.button(
    "🔍 매집 종목 검색",
    use_container_width=True
):

    try:
        universe = get_universe()
    except Exception:
        universe = pd.DataFrame(
            columns=["ticker", "name", "exchange"]
        )

    if mode == "자동 종목 발굴":

        if universe.empty:
            st.error("상장 종목 목록 조회 실패")
            st.stop()

        if market != "전체":
            universe = universe[
                universe["exchange"] == market
            ]

        start = (int(batch)-1)*count

        targets = universe.iloc[
            start:start+count
        ]

        st.write(
            f"전체 검색 대상: {len(universe)}개"
        )

    else:
        tickers = list(dict.fromkeys(
            x.strip().upper()
            for x in re.split(r"[,\s]+", manual)
            if x.strip()
        ))

        rows = []

        for symbol in tickers:
            match = universe[
                universe["ticker"] == symbol
            ]

            if match.empty:
                rows.append({
                    "ticker": symbol,
                    "name": symbol,
                    "exchange": "미확인"
                })
            else:
                rows.append(
                    match.iloc[0].to_dict()
                )

        targets = pd.DataFrame(rows)

    if targets.empty:
        st.warning("검색 대상이 없습니다.")
        st.stop()

    results = []
    diagnostics = {}

    progress = st.progress(0)
    msg = st.empty()

    for i, row in enumerate(
        targets.to_dict("records")
    ):

        symbol = row["ticker"]

        msg.write(
            f"검색 중: {symbol} "
            f"({i+1}/{len(targets)})"
        )

        try:
            result, reason = analyze(
                symbol,
                row["name"],
                row["exchange"]
            )

            if result is not None:
                results.append(result)

        except Exception:
            reason = "조회 오류"

        diagnostics[reason] = (
            diagnostics.get(reason, 0)+1
        )

        progress.progress(
            (i+1)/len(targets)
        )

    msg.success("검색 완료")

    st.session_state["v3_results"] = results
    st.session_state["v3_diag"] = diagnostics
    st.session_state["v3_count"] = len(targets)


if "v3_results" in st.session_state:

    result = pd.DataFrame(
        st.session_state["v3_results"]
    )

    st.metric(
        "검색 시도 종목",
        st.session_state["v3_count"]
    )

    with st.expander("검색 진단 결과"):
        st.json(st.session_state["v3_diag"])

    if not result.empty:

        result = result[
            result["매집 점수"] >= min_score
        ].sort_values(
            ["매집 점수", "거래량 배율"],
            ascending=False
        )

        st.metric("매집 후보", len(result))

        if result.empty:
            st.warning("점수 조건 충족 종목 없음")

        else:
            st.subheader("🏆 매집 후보 순위")

            view = st.radio(
                "결과 표시 방식",
                ["모바일 카드", "전체 표"]
            )

            if view == "모바일 카드":

                for _, r in result.head(30).iterrows():

                    with st.container(border=True):

                        st.subheader(
                            f'{r["티커"]} | '
                            f'{r["매집 점수"]}점'
                        )

                        st.caption(r["회사명"])

                        a, b = st.columns(2)

                        a.metric(
                            "주가($)",
                            r["주가($)"]
                        )

                        b.metric(
                            "거래량 배율",
                            f'{r["거래량 배율"]}x'
                        )

                        st.progress(
                            int(r["매집 점수"])
                        )

                        st.write(
                            "판정:", r["판정"]
                        )

                        st.write(
                            "OBV:", r["OBV"],
                            "| CMF:", r["CMF"]
                        )

                        st.write(
                            "시장:", r["시장"]
                        )

                        cap = r["시가총액(백만$)"]

                        if pd.isna(cap):
                            st.warning("시가총액 미확인")
                        else:
                            st.write(
                                f"시가총액: ${cap}M"
                            )

                        st.caption(
                            "시총 출처: " + r["시총 출처"]
                        )

                        st.caption(
                            "기준일: " + r["데이터 날짜"]
                        )

                        with st.expander("상세 분석"):
                            st.write(r.to_dict())

            else:
                st.dataframe(
                    result,
                    hide_index=True,
                    use_container_width=True
                )

            st.download_button(
                "검색 결과 다운로드",
                result.to_csv(index=False).encode(
                    "utf-8-sig"
                ),
                "scanner_v3.csv",
                "text/csv"
            )

    else:
        st.warning("검색 조건을 충족한 종목 없음")

st.info(
    "일봉 기반 참고 분석입니다. "
    "매집 점수는 실제 매집 확률이 아닙니다. "
    "SEC 공시, 희석 위험, 실시간 체결은 "
    "아직 연결되지 않았습니다."
)
