
import streamlit as st
import pandas as pd
import numpy as np
import requests
import yfinance as yf
import re

st.set_page_config(
    page_title="미국 주식 매집 탐지 V31 EASY",
    page_icon="📈",
    layout="centered"
)

st.title("📈 미국 주식 매집 탐지 V31 EASY")
st.caption("서버 자동 검색 · 급등 전조 · 자동 모의투자")

page = st.radio(
    "무엇을 할까요?",
    [
        "🔍 종목 찾기",
        "🚀 급등 전조",
        "🔔 자동 감시",
        "🧭 상세 분석·모의투자",
        "🤖 자동 모의투자",
        "⚡ 호재 찾기",
        "🛡️ 희석 정밀 확인",
        "💾 저장·서버 설정"
    ]
)

advanced = st.checkbox("전문가 지표 표시")

NAMES = {
    "PDYN": "팰러다인 AI",
    "CAPR": "카프리코 테라퓨틱스",
    "APRE": "아프레아 테라퓨틱스",
    "BTAI": "바이오엑셀 테라퓨틱스",
    "NNOX": "나녹스",
    "AEYE": "오디오아이",
    "ACNT": "어센트 인더스트리스",
    "AERT": "에어로세일",
    "RBNE": "로빈에너지"
}

@st.cache_data(ttl=300)
def get_fx():
    try:
        g = yf.Ticker("USDKRW=X").history(
            period="5d", interval="5m"
        )
        return float(g.Close.dropna().iloc[-1])
    except Exception:
        return None

FX = get_fx()

def money(v):
    try:
        v = float(v)
        if not np.isfinite(v):
            return "미확인"
        usd = f"${v:,.4f}"
        return (
            f"{v*FX:,.0f}원 ({usd})"
            if FX else usd
        )
    except Exception:
        return "미확인"

def ktime(value):
    try:
        t = pd.Timestamp(value)
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
        return t.tz_convert(
            "Asia/Seoul"
        ).strftime("%m/%d %H:%M:%S")
    except Exception:
        return "미확인"

def load_server():
    url = str(st.secrets["SUPABASE_URL"]).rstrip("/")
    key = str(st.secrets["SUPABASE_KEY"])

    headers = {"apikey": key}

    if not key.startswith("sb_secret_"):
        headers["Authorization"] = "Bearer " + key

    r = requests.get(
        url + "/rest/v1/scanner_state",
        headers=headers,
        params={"id": "eq.server_v25"},
        timeout=15
    )
    r.raise_for_status()
    rows = r.json()
    return rows[0]["payload"] if rows else {}

def status(s):
    stamp = s.get("heartbeat")
    try:
        age = (
            pd.Timestamp.now(tz="UTC")
            - pd.Timestamp(stamp)
        ).total_seconds() / 60
    except Exception:
        age = 99999

    if 0 <= age <= 20:
        st.success("🟢 최근 서버 실행 확인")
    else:
        st.warning("🟡 서버 실행 지연 또는 미확인")

    st.caption(
        f"서버 V{s.get('version', '?')} · "
        f"{s.get('session', '미확인')}"
    )
    st.caption("최근 실행: " + ktime(stamp))

    c1, c2 = st.columns(2)
    c1.metric("전체 검색 대상", s.get("universe_size", 0))
    c2.metric("탐지 후보", len(s.get("candidates", {})))
    c1.metric("최근 검사", len(s.get("checks", [])))
    c2.metric("보유 종목", len(s.get("positions", {})))

def candidate_cards(s, prespike=True):
    candidates = list(
        s.get("candidates", {}).values()
    )

    score_key = (
        "급등전조점수" if prespike
        else "매집점수"
    )

    candidates.sort(
        key=lambda a: a.get(score_key) or 0,
        reverse=True
    )

    minimum = st.slider(
        "최소 점수", 0, 100, 0, 5
    )

    limit = st.selectbox(
        "표시 종목 수", [10, 20, 50, 100]
    )

    candidates = [
        a for a in candidates
        if (a.get(score_key) or 0) >= minimum
    ][:limit]

    if not candidates:
        st.info("현재 조건에 맞는 후보 없음")

    for i, a in enumerate(candidates, 1):
        sym = a.get("티커", "")
        sig = a.get("급등전조") or {}
        sec = a.get("SEC") or {}
        score = a.get(score_key)

        with st.container(border=True):
            st.subheader(
                f"{i}. {sym} · "
                f"{score if score is not None else '미검사'}"
                f"{'점' if score is not None else ''}"
            )

            st.caption(
                a.get("회사명", sym) + " · " +
                NAMES.get(sym, "한글명 미등록")
            )

            st.write(
                "**현재 조회가:** " +
                money(sig.get("price", a.get("주가($)")))
            )

            st.write(
                "일봉 매집 점수:",
                a.get("매집점수", "미확인")
            )

            if score is not None:
                st.progress(
                    max(0., min(1., float(score)/100))
                )

            try:
                age = (
                    pd.Timestamp.now(tz="UTC")
                    - pd.Timestamp(sig["time"])
                ).total_seconds()/60
                fresh = (
                    5 <= age <= 15
                    and bool(sig.get("fresh"))
                )
            except Exception:
                fresh = False

            if sec.get("block"):
                st.error("🔴 SEC 위험 또는 검사 오류")
            elif not fresh:
                st.warning("🟡 장중 신호 지연·미확인")
            elif sig.get("ready"):
                st.success("🚀 돌파 조건 충족")
            elif (score or 0) >= 80:
                st.info("🔵 급등 전조 관찰")
            else:
                st.write("🟡 추가 수급 확인 중")

            st.write("단계:", a.get("단계", "관찰"))
            st.write(
                "**돌파 관찰가:**",
                money(sig.get("resistance"))
            )
            st.write(
                "**손절 기준:**",
                money(sig.get("stop"))
            )

            st.caption(
                "신호 기준: " + ktime(sig.get("time"))
            )
            st.caption(
                "SEC: " + str(sec.get("상태", "미검사"))
            )

            with st.expander("상세 분석 근거"):
                st.write(
                    sig.get("reasons") or
                    "장중 신호 미확인"
                )
                if advanced:
                    st.json(a)

def account(s):
    cash = float(s.get("cash", 0))
    positions = s.get("positions", {})
    logs = s.get("log", [])
    marks = s.get("marks", {})

    holdings = []
    values = []

    for sym, p in positions.items():
        mark = marks.get(sym)
        value = None

        try:
            if mark and mark[2]:
                value = (
                    mark[0] * mark[2] *
                    p["qty"] * .997 * .9975
                )
        except Exception:
            pass

        values.append(value)

        holdings.append({
            "종목": sym,
            "수량": p.get("qty"),
            "매수가": money(p.get("entry")),
            "손절가": money(p.get("stop")),
            "목표가": money(p.get("target")),
            "평가손익": (
                f"{value-p['cost']:+,.0f}원"
                if value is not None else "미확인"
            ),
            "시세 기준": (
                ktime(mark[1]) if mark else "미확인"
            )
        })

    total = (
        cash + sum(values)
        if all(v is not None for v in values)
        else None
    )

    closed = [
        x.get("실현손익(원)") or 0
        for x in logs
        if x.get("구분") == "가상 매도"
    ]

    st.subheader("💰 자동 모의투자 계좌")

    st.metric(
        "총 평가금액",
        f"{total:,.0f}원"
        if total is not None else "미확인",
        f"{(total/100000-1)*100:+.2f}%"
        if total is not None else None
    )

    c1, c2 = st.columns(2)
    c1.metric("남은 현금", f"{cash:,.0f}원")
    c2.metric("실현손익", f"{sum(closed):+,.0f}원")
    c1.metric("청산 거래", len(closed))
    c2.metric(
        "승률",
        f"{100*sum(x>0 for x in closed)/len(closed):.1f}%"
        if closed else "거래 없음"
    )

    st.subheader("💼 보유 종목")

    if holdings:
        st.dataframe(
            pd.DataFrame(holdings),
            hide_index=True
        )
    else:
        st.info("현재 보유 종목 없음 · 매수 조건 대기")

    st.subheader("📋 자동 매매 기록")

    if logs:
        df = pd.DataFrame(logs[::-1])
        st.dataframe(df, hide_index=True)
        st.download_button(
            "매매 기록 다운로드",
            df.to_csv(index=False).encode("utf-8-sig"),
            "trades.csv"
        )
    else:
        st.caption("아직 가상 체결 없음")

    if len(closed) < 20:
        st.caption("거래 표본 부족 · 성과 판단 보류")

    st.caption(
        "최근 저장 시세 기준 평가입니다. "
        "실제 주문은 실행하지 않습니다."
    )

def checks_panel(s):
    st.subheader("최근 서버 검사 결과")

    checks = s.get("checks", [])

    if checks:
        st.dataframe(
            pd.DataFrame(checks),
            hide_index=True
        )
    else:
        st.info("서버 검사 기록 대기 중")

    st.caption(
        f"검색 위치: {s.get('cursor', 0)} / "
        f"{s.get('universe_size', 0)}"
    )

@st.fragment(run_every=60)
def server_dashboard():
    st.button("🔄 새로고침")

    try:
        s = load_server()
    except Exception:
        st.error("서버 연결 실패 · Supabase 설정 확인")
        return

    if not s:
        st.info("서버 실행 기록 없음")
        return

    if page == "🤖 자동 모의투자":
        account(s)
        status(s)
        checks_panel(s)

    elif page == "🔍 종목 찾기":
        status(s)
        st.subheader("🏆 매집 후보 순위")
        candidate_cards(s, False)

    elif page == "🚀 급등 전조":
        status(s)
        st.subheader("🚀 급등 전조 순위")
        candidate_cards(s, True)

    elif page == "🔔 자동 감시":
        status(s)
        st.info(
            "앱을 닫아도 GitHub Actions 예약 검사는 "
            "별도로 실행됩니다."
        )
        checks_panel(s)

        with st.expander("최근 서버 알림 기록"):
            st.write(s.get("alerts", {}))

    elif page == "💾 저장·서버 설정":
        status(s)
        st.success("Supabase 서버 연결 성공")
        st.write("서버 계좌: server_v25")
        st.write("앱은 서버 기록을 읽기만 합니다.")
        st.write(
            "서버 잔액:",
            f"{s.get('cash', 0):,.0f}원"
        )
        st.caption(
            "텔레그램 설정과 매매 실행은 "
            "기존 GitHub 서버 설정을 사용합니다."
        )

    st.caption(
        "화면 60초마다 갱신 · 서버 예약 실행 지연 가능. "
        "전 시장 동시 실시간 검색은 아닙니다."
    )

def symbol_input():
    return st.text_input(
        "종목 티커", "PDYN"
    ).strip().upper()

@st.cache_data(ttl=300)
def history(sym, period="1y"):
    return yf.Ticker(sym).history(
        period=period, auto_adjust=True
    ).dropna()

def indicators(g):
    c = g.Close
    v = g.Volume
    h = g.High
    l = g.Low

    obv = (np.sign(c.diff()).fillna(0)*v).cumsum()

    cmf = (
        ((2*c-h-l)/(h-l).replace(0, np.nan))
        .fillna(0)*v
    ).rolling(20).sum()/v.rolling(20).sum()

    rv = v/v.shift(1).rolling(20).mean()

    return obv, cmf, rv

def detail_panel():
    st.header("🧭 상세 분석·모의투자")
    sym = symbol_input()

    if not re.fullmatch(r"[A-Z0-9.-]{1,12}", sym):
        st.warning("티커를 확인하세요.")
        return

    if st.button("상세 분석 실행"):
        try:
            g = history(sym)
            if len(g) < 25:
                raise ValueError()
            st.session_state["detail"] = (sym, g)
        except Exception:
            st.warning("시세 조회 실패")

    result = st.session_state.get("detail")

    if result and result[0] == sym:
        g = result[1]
        obv, cmf, rv = indicators(g)

        st.metric("조회 주가", money(g.Close.iloc[-1]))
        st.caption("데이터 기준: " + str(g.index[-1]))

        st.line_chart(g.Close.tail(60))
        st.write("OBV 추세")
        st.line_chart(obv.tail(60))

        st.write("CMF:", round(cmf.iloc[-1], 3))
        st.write("RVOL:", round(rv.iloc[-1], 2))

        st.write(
            "20일 박스 상단:",
            money(g.High.tail(20).max())
        )
        st.write(
            "20일 박스 하단:",
            money(g.Low.tail(20).min())
        )

        with st.expander("간단 백테스트"):
            trades = []
            i = 25

            while i+3 < len(g):
                if (
                    obv.iloc[i] > obv.iloc[i-5]
                    and cmf.iloc[i] > .05
                ):
                    entry = g.Open.iloc[i+1]*1.003
                    exit_price = g.Close.iloc[i+3]
                    stop = entry*.95
                    target = entry*1.10
                    end = i+3

                    for j in range(i+1, i+4):
                        if g.Open.iloc[j] <= stop:
                            exit_price = g.Open.iloc[j]
                        elif g.Low.iloc[j] <= stop:
                            exit_price = stop
                        elif g.High.iloc[j] >= target:
                            exit_price = target
                        else:
                            continue

                        end = j
                        break

                    trades.append(
                        (exit_price*.997/entry-1)*100-.5
                    )
                    i = end+1
                else:
                    i += 1

            st.write("거래 수:", len(trades))

            if trades:
                st.write(
                    "승률:",
                    f"{100*np.mean(np.array(trades)>0):.1f}%"
                )
                st.write(
                    "평균 수익률:",
                    f"{np.mean(trades):.2f}%"
                )

            st.caption(
                "OBV·CMF 단순 전략 검증입니다. "
                "서버 전략 전체와 동일하지 않습니다."
            )

    st.subheader("가상 진입 위험 계산")

    capital = st.number_input(
        "투자금(원)", min_value=0, value=100000
    )
    entry = st.number_input(
        "진입가($)", min_value=.0001,
        value=1., format="%.4f"
    )
    stop = st.number_input(
        "손절가($)", min_value=.0001,
        value=.95, format="%.4f"
    )

    if FX and stop < entry:
        qty = int(min(
            capital/(entry*FX),
            1000/((entry-stop)*FX)
        ))

        st.write("예상 수량:", qty)
        st.write("2R 목표:", money(entry+2*(entry-stop)))
        st.write(
            "예상 손실:",
            f"{qty*(entry-stop)*FX:,.0f}원"
        )

    st.caption("수수료·갭 손실 제외 계산입니다.")

def news_panel():
    st.header("⚡ 호재 찾기")
    sym = symbol_input()

    if st.button("뉴스 검색"):
        try:
            items = yf.Ticker(sym).news
            if not items:
                st.info("조회된 뉴스 없음")

            for item in items:
                c = item.get("content") or item
                title = c.get("title", "")
                url = (
                    (c.get("canonicalUrl") or {}).get("url")
                    or c.get("link", "")
                )

                with st.container(border=True):
                    st.write(title)
                    st.caption(
                        str(c.get("pubDate", "시각 미확인"))
                    )
                    if url.startswith("https://"):
                        st.link_button("뉴스 원문", url)

        except Exception:
            st.warning("뉴스 조회 실패")

    st.caption("뉴스 제목만으로 호재를 확정하지 않습니다.")

def sec_panel():
    st.header("🛡️ 희석 위험 확인")
    sym = symbol_input()

    if st.button("SEC 공시 검사"):
        try:
            key = st.secrets["SEC_API_KEY"]

            start = (
                pd.Timestamp.now(tz="UTC")
                - pd.Timedelta(days=90)
            ).strftime("%Y-%m-%d")

            r = requests.post(
                "https://api.sec-api.io",
                headers={"Authorization": key},
                json={
                    "query": (
                        f"ticker:{sym} AND "
                        f"filedAt:[{start} TO *]"
                    ),
                    "from": "0",
                    "size": "50",
                    "sort": [
                        {"filedAt": {"order": "desc"}}
                    ]
                },
                timeout=25
            )

            r.raise_for_status()
            filings = r.json()["filings"]
            found = 0

            for f in filings:
                form = f.get("formType", "")

                if form.startswith((
                    "S-1", "S-3", "F-1", "F-3",
                    "424B", "EFFECT", "POS AM"
                )):
                    found += 1
                    st.warning(
                        f"{form} · {f.get('filedAt', '')}"
                    )
                else:
                    st.write(
                        form, f.get("filedAt", "")
                    )

                url = f.get("linkToFilingDetails", "")

                if url.startswith("https://"):
                    st.link_button(
                        "SEC 원문", url,
                        key=f.get("id", url)
                    )

            st.write("증권 등록 관련 탐지:", found)

            if not found:
                st.info("조회 범위에서 등록 유형 미탐지")

        except Exception:
            st.warning("SEC 조회 실패 · 키 또는 한도 확인")

    st.subheader("추가 발행 희석률 계산")

    n = st.number_input(
        "현재 발행주식 수", min_value=0, step=1
    )
    extra = st.number_input(
        "추가 발행 가능 주식 수", min_value=0, step=1
    )

    if n > 0:
        st.metric(
            "기존 지분 희석률",
            f"{100*extra/(n+extra):.2f}%"
        )

    st.caption(
        "공시 목록 기반 검사입니다. "
        "ATM·ELOC·워런트 잔여 한도는 "
        "원문에서 별도로 확인해야 합니다."
    )

if page == "🧭 상세 분석·모의투자":
    detail_panel()

elif page == "⚡ 호재 찾기":
    news_panel()

elif page == "🛡️ 희석 정밀 확인":
    sec_panel()

else:
    server_dashboard()

st.divider()
st.caption(
    "V31 EASY · 실제 자동 주문 없음 · "
    "점수는 상승 확률이 아닙니다. "
    "시세 지연 및 희석 위험 미확인 가능."
)
