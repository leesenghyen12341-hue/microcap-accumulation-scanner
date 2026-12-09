
import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import requests
import re
import io
import time
from datetime import datetime, timedelta, timezone

st.set_page_config(
    page_title="Micro-cap Scanner V4",
    page_icon="📈",
    layout="wide"
)

st.title("📈 미국 주식 매집 탐지 V4")
st.caption("매집 분석 + SEC 희석 위험 탐지")

@st.cache_data(ttl=3600)
def universe():
    urls = [
        "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
        "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
    ]
    rows = []
    for url in urls:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), sep="|")
        for _, x in df.iterrows():
            symbol = str(x.get("Symbol", x.get("ACT Symbol", "")))
            name = str(x.get("Security Name", ""))
            if not re.fullmatch(r"[A-Z]{1,5}", symbol):
                continue
            if x.get("ETF") != "N":
                continue
            if x.get("Test Issue") != "N":
                continue
            if re.search(
                r"warrant|rights|preferred|units|notes|debenture|acquisition",
                name, re.I
            ):
                continue
            if "otherlisted" in url and x.get("Exchange") not in ["N", "A"]:
                continue
            rows.append({"symbol": symbol, "name": name})
    return pd.DataFrame(rows).drop_duplicates("symbol")

@st.cache_data(ttl=300)
def prices(symbols):
    return yf.download(
        list(symbols),
        period="3mo",
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        threads=True,
        progress=False,
        timeout=20
    )

def analyze(g):
    g = g.copy().dropna(
        subset=["Close", "High", "Low", "Volume"]
    ).sort_index()

    if len(g) < 25:
        return None

    c = g["Close"]
    h = g["High"]
    l = g["Low"]
    v = g["Volume"]

    avg_vol = v.shift(1).rolling(20).mean()
    rvol = v / avg_vol.replace(0, np.nan)

    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()

    mfm = ((c-l)-(h-c)) / (h-l).replace(0, np.nan)
    cmf = (
        (mfm.fillna(0)*v).rolling(20).sum()
        / v.rolling(20).sum().replace(0, np.nan)
    )

    tp = (h+l+c)/3
    vw20 = (
        (tp*v).rolling(20).sum()
        / v.rolling(20).sum().replace(0, np.nan)
    )

    up = v.where(c.diff()>0, 0).tail(10).sum()
    down = v.where(c.diff()<0, 0).tail(10).sum()

    ret5 = c.pct_change(5).iloc[-1]
    obv_up = obv.iloc[-1] > obv.iloc[-6]
    cmf_now = cmf.iloc[-1]
    rv = rvol.iloc[-1]

    if not np.isfinite([ret5, cmf_now, rv, vw20.iloc[-1]]).all():
        return None

    score = 0
    reasons = []

    if obv_up:
        score += 25
        reasons.append("OBV 상승")

    if cmf_now > 0.05:
        score += 20
        reasons.append("CMF 양호")

    if c.iloc[-1] > vw20.iloc[-1]:
        score += 15
        reasons.append("20일 거래량가중평균 상회")

    if rv >= 1.5:
        score += 15
        reasons.append("거래량 증가")

    if up > down * 1.3:
        score += 15
        reasons.append("상승일 거래량 우세")

    if obv_up and -0.10 <= ret5 <= 0.05:
        score += 10
        reasons.append("가격 대비 OBV 강세")

    distribution = (
        (not obv_up and cmf_now < -0.05)
        or (c.pct_change().iloc[-1] < -0.05 and rv > 2)
    )

    return {
        "주가($)": round(float(c.iloc[-1]), 4),
        "매집점수": score,
        "RVOL": round(float(rv), 2),
        "CMF": round(float(cmf_now), 3),
        "5일등락률(%)": round(float(ret5*100), 2),
        "평균거래대금($)": int((c*v).tail(20).mean()),
        "분산의심": bool(distribution),
        "분석근거": ", ".join(reasons),
        "데이터날짜": str(g.index[-1].date())
    }

def sec_get(url, agent):
    time.sleep(0.25)
    r = requests.get(
        url,
        headers={
            "User-Agent": agent,
            "Accept-Encoding": "gzip, deflate"
        },
        timeout=15
    )
    r.raise_for_status()
    return r

@st.cache_data(ttl=86400, show_spinner=False)
def cik_map(agent):
    data = sec_get(
        "https://www.sec.gov/files/company_tickers.json",
        agent
    ).json()

    return {
        x["ticker"].upper(): str(x["cik_str"]).zfill(10)
        for x in data.values()
    }

PATTERNS = {
    "ATM": r"at.the.market offering|at.the.market sales agreement",
    "ELOC": r"equity line of credit|equity purchase agreement|standby equity purchase",
    "워런트": r"warrants? to purchase|warrant exercise|warrant inducement",
    "전환증권": r"convertible notes?|convertible debentures?|convertible preferred",
    "오퍼링": r"registered direct offering|public offering|private placement|securities purchase agreement",
    "역분할": r"reverse stock split|reverse share split"
}

WEIGHTS = {
    "ATM": 25,
    "ELOC": 25,
    "워런트": 15,
    "전환증권": 20,
    "오퍼링": 25,
    "역분할": 10
}

@st.cache_data(ttl=1800, show_spinner=False)
def sec_scan(symbol, agent):
    result = {
        "위험점수": None,
        "상태": "미확인",
        "공시": [],
        "키워드": [],
        "30일공시": 0,
        "90일공시": 0,
        "실패": 0,
        "SEC주소": "https://www.sec.gov/edgar/search/"
    }

    try:
        cik = cik_map(agent).get(symbol)

        if not cik:
            result["상태"] = "CIK 미확인"
            return result

        result["SEC주소"] = (
            "https://www.sec.gov/edgar/browse/?CIK="
            + str(int(cik))
        )

        data = sec_get(
            "https://data.sec.gov/submissions/CIK"
            + cik + ".json", agent
        ).json()

        filings = pd.DataFrame(
            data["filings"]["recent"]
        )

        today = datetime.now(timezone.utc).date()

        forms = [
            "8-K", "6-K", "10-Q", "10-K",
            "20-F", "S-1", "S-3", "F-1", "F-3",
            "424B", "EFFECT", "DEF 14A",
            "PRE 14A", "POS AM"
        ]

        selected = []

        for _, f in filings.iterrows():
            date = datetime.strptime(
                f["filingDate"], "%Y-%m-%d"
            ).date()

            age = (today-date).days
            form = str(f["form"])

            if age < 0 or age > 90:
                continue

            if not any(form.startswith(x) for x in forms):
                continue

            result["90일공시"] += 1

            if age <= 30:
                result["30일공시"] += 1

            selected.append((f, age))

        hits = {}
        structural = 0

        # 서버 부하를 줄이기 위해 최근 8건만 본문 분석
        for f, age in selected[:8]:
            form = str(f["form"])
            acc = f["accessionNumber"].replace("-", "")
            doc = f["primaryDocument"]

            url = (
                "https://www.sec.gov/Archives/edgar/data/"
                + str(int(cik)) + "/" + acc + "/" + doc
            )

            found = []

            if form.startswith(("S-1", "S-3", "F-1", "F-3")):
                structural = max(structural, 15)
                found.append("증권 등록 관련")

            if form.startswith("424B"):
                structural = max(structural, 20)
                found.append("투자설명서 관련")

            try:
                html = sec_get(url, agent).text
                body = re.sub(r"<[^>]+>", " ", html)
                body = re.sub(r"\s+", " ", body)

                for label, pattern in PATTERNS.items():
                    if re.search(pattern, body, re.I):
                        found.append(label)
                        weight = WEIGHTS[label]
                        if age > 30:
                            weight = int(weight * 0.6)
                        hits[label] = max(
                            hits.get(label, 0), weight
                        )

            except Exception:
                result["실패"] += 1
                found.append("본문 조회 실패")

            result["공시"].append({
                "날짜": f["filingDate"],
                "유형": form,
                "탐지": ", ".join(found) or "키워드 미탐지",
                "주소": url
            })

        result["키워드"] = list(hits.keys())
        result["위험점수"] = min(
            100, sum(hits.values()) + structural
        )

        if result["실패"] or len(selected) > 8:
            result["상태"] = "부분 확인"
        elif not selected:
            result["상태"] = "최근 관련 공시 미발견"
        else:
            result["상태"] = "키워드 검사 완료"

    except Exception as e:
        result["상태"] = "SEC 조회 실패"
        result["오류"] = str(e)[:200]

    return result

@st.cache_data(ttl=3600, show_spinner=False)
def market_cap(symbol):
    try:
        cap = yf.Ticker(symbol).fast_info["market_cap"]
        if cap and np.isfinite(cap) and cap > 0:
            return float(cap)
    except Exception:
        pass
    return None

st.subheader("⚙️ 검색 설정")

mode = st.radio(
    "검색 방식",
    ["미국 시장 자동 검색", "관심 종목 직접 입력"]
)

if mode == "미국 시장 자동 검색":
    count = st.selectbox(
        "한 번에 검색할 종목 수",
        [50, 100, 200, 300],
        index=1
    )
    batch_no = st.number_input(
        "검색 구간 번호",
        min_value=1, value=1, step=1
    )
else:
    manual = st.text_area(
        "티커 입력",
        "PDYN,CAPR,APRE,BTAI,NNOX"
    )

min_score = st.slider(
    "최소 매집 점수", 0, 100, 60, 5
)

min_price = st.number_input(
    "최소 주가($)", min_value=0.01, value=0.10
)

max_price = st.number_input(
    "최대 주가($)", min_value=0.01, value=20.0
)

max_cap = st.selectbox(
    "최대 시가총액(백만 달러)",
    [50, 100, 300, 1000, 2000],
    index=2
)

min_turnover = st.number_input(
    "최소 평균 일거래대금($)",
    min_value=0, value=100000, step=50000
)

allow_unknown_cap = st.checkbox(
    "시가총액 미확인 종목 포함",
    value=True
)

exclude_distribution = st.checkbox(
    "분산 의심 종목 제외",
    value=True
)

st.subheader("🛡️ SEC 희석 위험 설정")

use_sec = st.checkbox(
    "SEC 공시 분석 사용",
    value=True
)

agent = st.text_input(
    "SEC 요청용 이메일",
    placeholder="본인 이메일 입력",
    type="password"
)

sec_limit = st.selectbox(
    "SEC 심층 분석 최대 후보 수",
    [3, 5, 10],
    index=1
)

risk_limit = st.slider(
    "제외할 희석 위험 점수",
    0, 100, 60, 5
)

exclude_risk = st.checkbox(
    "희석 위험 점수 이상 종목 제외",
    value=True
)

exclude_unknown = st.checkbox(
    "SEC 미확인·부분 확인 종목 제외",
    value=False
)

if st.button("🔍 V4 매집 종목 검색", use_container_width=True):

    st.session_state.pop("v4_result", None)

    if min_price > max_price:
        st.error("최소 주가가 최대 주가보다 높습니다.")
        st.stop()

    if use_sec and not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+", agent.strip()
    ):
        st.error("SEC 요청용 이메일을 입력하세요.")
        st.stop()

    sec_agent = "PersonalStockResearch " + agent.strip()

    try:
        if mode == "미국 시장 자동 검색":
            u = universe()
            start = (int(batch_no)-1)*count
            u = u.iloc[start:start+count]
            names = dict(zip(u["symbol"], u["name"]))
            symbols = list(names.keys())
        else:
            symbols = list(dict.fromkeys(
                x.strip().upper()
                for x in re.split(r"[,\s]+", manual)
                if re.fullmatch(r"[A-Za-z0-9.-]+", x.strip())
            ))[:300]
            names = {s: s for s in symbols}

    except Exception as e:
        st.error("종목 목록 조회 실패: " + str(e))
        st.stop()

    if not symbols:
        st.warning("검색할 종목이 없습니다.")
        st.stop()

    progress = st.progress(0)
    candidates = []
    failed = []
    success = 0

    for start in range(0, len(symbols), 20):
        chunk = symbols[start:start+20]

        try:
            data = prices(tuple(chunk))
        except Exception:
            data = pd.DataFrame()

        for s in chunk:
            try:
                if data.empty:
                    raise ValueError("데이터 없음")

                if isinstance(data.columns, pd.MultiIndex):
                    g = data[s].copy()
                else:
                    g = data.copy()

                a = analyze(g)

                if a is None:
                    raise ValueError("데이터 부족")

                success += 1

                if not min_price <= a["주가($)"] <= max_price:
                    continue

                if a["매집점수"] < min_score:
                    continue

                if a["평균거래대금($)"] < min_turnover:
                    continue

                if exclude_distribution and a["분산의심"]:
                    continue

                a["티커"] = s
                a["회사명"] = names[s]
                candidates.append(a)

            except Exception:
                failed.append(s)

        progress.progress(
            min(1.0, (start+len(chunk))/len(symbols))
        )

    candidates.sort(
        key=lambda x: (x["매집점수"], x["RVOL"]),
        reverse=True
    )

    results = []
    checked = 0

    with st.spinner("시가총액 및 SEC 공시 확인 중..."):
        for a in candidates:
            s = a["티커"]
            cap = market_cap(s)

            if cap is not None and cap > max_cap*1000000:
                continue

            if cap is None and not allow_unknown_cap:
                continue

            a["시가총액($)"] = cap

            if use_sec and checked < sec_limit:
                sec = sec_scan(s, sec_agent)
                checked += 1
            else:
                sec = {
                    "위험점수": None,
                    "상태": "미검사",
                    "공시": [],
                    "키워드": [],
                    "30일공시": 0,
                    "90일공시": 0,
                    "SEC주소": "https://www.sec.gov/edgar/search/"
                }

            a["SEC"] = sec
            risk = sec["위험점수"]

            if exclude_risk and risk is not None and risk >= risk_limit:
                continue

            if exclude_unknown and (
                risk is None or sec["상태"] == "부분 확인"
            ):
                continue

            results.append(a)

    st.session_state["v4_result"] = {
        "attempted": len(symbols),
        "success": success,
        "failed": failed,
        "results": results
    }

if "v4_result" in st.session_state:
    report = st.session_state["v4_result"]
    results = report["results"]

    st.success("검색 완료")

    c1, c2 = st.columns(2)
    c1.metric("검색 시도", report["attempted"])
    c2.metric("조회 성공", report["success"])

    st.metric("최종 매집 후보", len(results))

    with st.expander("검색 진단 결과"):
        st.write("조회 실패:", len(report["failed"]))
        st.write(", ".join(report["failed"]))

    st.subheader("🏆 매집 후보 순위")

    if not results:
        st.warning("조건을 충족하는 후보가 없습니다.")

    for i, a in enumerate(results, 1):
        sec = a["SEC"]
        risk = sec["위험점수"]

        with st.container(border=True):
            st.subheader(
                f'{i}. {a["티커"]} | {a["매집점수"]}점'
            )
            st.caption(a["회사명"])
            st.caption("데이터 기준: " + a["데이터날짜"])

            c1, c2 = st.columns(2)
            c1.metric("주가($)", a["주가($)"])
            c2.metric("거래량 배율", a["RVOL"])

            st.progress(a["매집점수"]/100)

            st.write("CMF:", a["CMF"])
            st.write("5일 등락률(%):", a["5일등락률(%)"])
            st.write("매집 근거:", a["분석근거"])

            cap = a["시가총액($)"]

            if cap is None:
                st.warning("시가총액 미확인")
            else:
                st.write(f"시가총액: ${cap:,.0f}")

            if a["분산의심"]:
                st.warning("물량 분산 의심 조건 충족")

            st.markdown("**SEC 희석 위험**")

            if risk is None:
                st.warning("희석 위험 미확인")
            elif risk >= 60:
                st.error(f"공시 위험 신호: {risk}점")
            elif risk >= 30:
                st.warning(f"공시 위험 신호: {risk}점")
            else:
                st.info(f"탐지된 위험 신호: {risk}점")

            st.caption("SEC 상태: " + sec["상태"])
if sec.get("오류"):
    st.error(sec["오류"])

            if risk is not None:
                st.write("최근 30일 관련 공시:", sec["30일공시"])
                st.write("최근 90일 관련 공시:", sec["90일공시"])

            st.write(
                "탐지 키워드:",
                ", ".join(sec["키워드"]) or "탐지 없음 또는 미확인"
            )

            with st.expander("SEC 공시 상세"):
                for f in sec["공시"]:
                    st.write(f["날짜"], f["유형"])
                    st.caption(f["탐지"])
                    st.markdown(
                        "[SEC 원문 보기](" + f["주소"] + ")"
                    )

            st.markdown(
                "[SEC 기업 공시 전체 보기]("
                + sec["SEC주소"] + ")"
            )

    if results:
        export = []
        for a in results:
            row = {k:v for k,v in a.items() if k != "SEC"}
            row["희석위험점수"] = a["SEC"]["위험점수"]
            row["SEC상태"] = a["SEC"]["상태"]
            row["SEC키워드"] = ", ".join(a["SEC"]["키워드"])
            export.append(row)

        csv = pd.DataFrame(export).to_csv(
            index=False
        ).encode("utf-8-sig")

        st.download_button(
            "📥 V4 결과 다운로드",
            csv,
            "microcap_v4.csv",
            "text/csv"
        )

st.info(
    "일봉 기반 분석입니다. 매집 점수는 확률이 아니며 "
    "SEC 점수는 공시 키워드 기반 참고 지표입니다. "
    "실제 발행 여부와 남은 희석 가능 물량은 원문 확인이 필요합니다. "
    "미확인 또는 0점은 안전하다는 의미가 아닙니다."
)
