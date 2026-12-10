
import os
import io
import re
import json
import pandas as pd
import numpy as np
import requests
import yfinance as yf
import exchange_calendars as xc
from prespike import prespike

VERSION = "32.0"
ID = "server_v25"
BATCH = 300
LIVE_BATCH = 60
ALERT_SCORE = 85
TZ = "America/New_York"

def now_utc():
    return pd.Timestamp.now(tz="UTC")

def db(method, payload=None, row_id=ID):
    key = os.environ["SUPABASE_KEY"]
    url = os.environ["SUPABASE_URL"].rstrip("/")
    headers = {
        "apikey": key,
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal"
    }
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = "Bearer " + key

    r = requests.request(
        method,
        url + "/rest/v1/scanner_state",
        headers=headers,
        params={"id": "eq." + row_id}
        if method == "GET"
        else {"on_conflict": "id"},
        json=payload,
        timeout=30
    )
    r.raise_for_status()
    return r.json() if method == "GET" else None

def clean(x):
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.generic):
        return clean(x.item())
    if isinstance(x, float) and not np.isfinite(x):
        return None
    if isinstance(x, pd.Timestamp):
        return str(x)
    return x

def save(st):
    st["heartbeat"] = str(now_utc())
    db("POST", {
        "id": ID,
        "payload": clean(st)
    })

def telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": message},
            timeout=10
        )
        return r.ok and r.json().get("ok", False)
    except Exception:
        return False

def alert(st, s, kind, message):
    key = f"{s}:{kind}"
    old = st["alerts"].get(key)
    try:
        if (now_utc()-pd.Timestamp(old)).total_seconds() < 1800:
            return
    except Exception:
        pass
    if telegram(message):
        st["alerts"][key] = str(now_utc())

def universe():
    rows = {}
    for file in ("nasdaqlisted", "otherlisted"):
        r = requests.get(
            f"https://www.nasdaqtrader.com/dynamic/SymDir/{file}.txt",
            timeout=20
        )
        r.raise_for_status()
        data = pd.read_csv(io.StringIO(r.text), sep="|")
        for _, x in data.iterrows():
            s = str(x.get("Symbol", x.get("ACT Symbol", "")))
            n = str(x.get("Security Name", ""))
            if not re.fullmatch(r"[A-Z]{1,5}([.-][A-Z])?", s):
                continue
            if x.get("ETF") != "N" or x.get("Test Issue") != "N":
                continue
            if file == "otherlisted" and x.get("Exchange") not in ("N", "A"):
                continue
            if re.search(
                r"\bwarrants?\b|\brights\b|preferred|\bunits\b|debenture",
                n, re.I
            ):
                continue
            rows[s.replace(".", "-")] = n
    return rows

def download(symbols, period, interval):
    if not symbols:
        return pd.DataFrame()
    return yf.download(
        symbols,
        period=period,
        interval=interval,
        group_by="ticker",
        auto_adjust=False,
        prepost=interval != "1d",
        progress=False,
        threads=8,
        timeout=20
    )

def frame(data, s):
    try:
        g = data[s].copy() if isinstance(
            data.columns, pd.MultiIndex
        ) else data.copy()
        return g.dropna(subset=[
            "Open", "High", "Low", "Close", "Volume"
        ])
    except Exception:
        return pd.DataFrame()

def normalize(g, minutes, now):
    if g.empty or g.index.tz is None:
        return pd.DataFrame()

    g = g.tz_convert(TZ).sort_index()
    g = g[~g.index.duplicated(keep="last")]
    g = g.between_time(
        "04:00", "20:00", inclusive="left"
    )
    g = g[
        g.index + pd.Timedelta(minutes=minutes) <= now
    ]
    return g

def aggregate(g, now):
    g = normalize(g, 1, now)
    if g.empty:
        return g

    h = g.resample("5min").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    })
    counts = g["Close"].resample("5min").count()
    h = h[counts >= 5].dropna()
    return normalize(h, 5, now)

def freshness(g, now):
    if g.empty:
        return False, "데이터 없음", None

    t = g.index[-1]
    age = (now-t).total_seconds()/60

    if t.date() != now.tz_convert(TZ).date():
        return False, "이전 거래일 데이터", age

    if age < 5:
        return False, "미완성 봉", age

    if age > 15:
        return False, f"시세 지연 {age:.1f}분", age

    if g.Volume.iloc[-1] <= 0:
        return False, "최신 봉 거래량 없음", age

    return True, "정상", age

def live_data(symbols):
    result = {}
    source = {}
    now = now_utc()

    try:
        raw = download(symbols, "5d", "5m")
    except Exception:
        raw = pd.DataFrame()

    retry = []

    for s in symbols:
        g = normalize(frame(raw, s), 5, now)
        result[s] = g
        source[s] = "5분봉"

        fresh, _, _ = freshness(g, now)
        if not fresh or len(g) < 25:
            retry.append(s)

    for i in range(0, len(retry), 20):
        group = retry[i:i+20]

        try:
            raw1 = download(group, "5d", "1m")
        except Exception:
            continue

        now = now_utc()

        for s in group:
            h = aggregate(frame(raw1, s), now)
            old = result[s]

            if h.empty:
                continue

            if old.empty:
                result[s] = h
                source[s] = "1분봉→5분봉"
                continue

            if h.index[-1] >= old.index[-1]:
                merged = pd.concat([old, h]).sort_index()
                merged = merged[
                    ~merged.index.duplicated(keep="last")
                ]
                result[s] = merged
                source[s] = "5분봉+1분봉 보완"

    return result, source

def daily_score(g):
    if len(g) < 25:
        return None

    c = g.Close
    v = g.Volume
    h = g.High
    l = g.Low

    if c.iloc[-1] <= 0:
        return None

    turnover = float((c*v).tail(20).mean())
    if not np.isfinite(turnover) or turnover <= 0:
        return None

    obv = (np.sign(c.diff()).fillna(0)*v).cumsum()
    cmf = (
        ((2*c-h-l)/(h-l).replace(0, np.nan))
        .fillna(0)*v
    ).tail(20).sum()/max(v.tail(20).sum(), 1)

    ret = c.iloc[-1]/c.iloc[-6]-1

    score = (
        20
        + 25*(obv.iloc[-1] > obv.iloc[-6])
        + 20*(cmf > .05)
        + 15*(abs(ret) < .08)
        + 10*(c.iloc[-1] > c.tail(20).mean())
        + 10*(v.tail(5).mean() > v.tail(20).mean())
    )

    return {
        "주가($)": float(c.iloc[-1]),
        "매집점수": int(score),
        "평균거래대금($)": turnover
    }

def fx_rate():
    try:
        g = yf.Ticker("USDKRW=X").history(
            period="5d", interval="5m", timeout=10
        )
        c = g.Close.dropna()
        if len(c) and 0 < c.iloc[-1] < 10000:
            return float(c.iloc[-1])
    except Exception:
        pass
    return None

def sec(s):
    key = os.getenv("SEC_API_KEY")

    if not key:
        return {"상태": "SEC 키 없음", "block": True}

    start = (
        now_utc()-pd.Timedelta(days=90)
    ).date().isoformat()

    r = requests.post(
        "https://api.sec-api.io",
        headers={"Authorization": key},
        json={
            "query": f"ticker:{s} AND filedAt:[{start} TO *]",
            "from": "0",
            "size": "50",
            "sort": [{"filedAt": {"order": "desc"}}]
        },
        timeout=15
    )
    r.raise_for_status()

    filings = r.json()["filings"]
    flags = [
        {
            "유형": f.get("formType"),
            "날짜": f.get("filedAt"),
            "주소": f.get("linkToFilingDetails")
        }
        for f in filings
        if str(f.get("formType", "")).startswith((
            "S-1", "S-3", "F-1", "F-3",
            "424B", "EFFECT", "POS AM"
        ))
    ]

    return {
        "상태": "등록 공시 유형 부분 확인",
        "위험점수": None,
        "공시": flags,
        "block": bool(flags)
    }

def trade(st, s, sig, a, rate):
    if not sig or not sig.get("fresh"):
        return "최신 시세 부족"

    if not rate:
        return "환율 부족"

    stamp = sig["time"]
    p = float(sig["price"])
    pos = st["positions"].get(s)

    if st["seen"].get(s) == stamp:
        return "이미 처리한 봉"

    if pos:
        if pos["stop"] < p < pos["target"]:
            return "보유 중"

        fill = p*.997
        proceeds = fill*rate*pos["qty"]*.9975
        pnl = round(proceeds-pos["cost"])

        st["cash"] += proceeds
        st["log"].append({
            "티커": s,
            "구분": "가상 매도",
            "시각": stamp,
            "수량": pos["qty"],
            "가격($)": fill,
            "실현손익(원)": pnl,
            "이유": "손절" if p <= pos["stop"] else "익절"
        })

        del st["positions"][s]
        st["seen"][s] = stamp
        return "가상 매도"

    if not db("GET", row_id="paper_control"):
        return "자동 모의매매 시작 대기"
    control = db("GET", row_id="paper_control")
    if not control[0]["payload"].get("enabled", False):
        return "자동 모의매매 중지"

    if st["session"] != "정규장":
        return "정규장 신규 매수 대기"

    if not sig.get("ready"):
        return "돌파 조건 미충족"

    if not a:
        return "후보 없음"

    if len(st["positions"]) >= 3:
        return "최대 보유 종목 도달"

    day = now_utc().tz_convert(TZ).date()
    pnl = 0

    for x in st["log"]:
        try:
            t = pd.Timestamp(x["시각"])
            if t.tzinfo is None:
                t = t.tz_localize(TZ)
            if t.tz_convert(TZ).date() == day:
                pnl += x.get("실현손익(원)") or 0
        except Exception:
            continue

    if pnl <= -2000:
        return "일일 손실 한도"

    risk = a.get("SEC") or {}

    if not risk or risk.get("block"):
        return "SEC 위험 또는 미검사"

    if os.getenv("ALLOW_UNVERIFIED_PAPER") != "true":
        return "SEC 미검증 모의매수 비활성"

    fill = p*1.003
    stop = float(sig.get("stop") or 0)

    if not 0 < (fill-stop)/fill <= .10:
        return "손절 폭 부적합"

    unit = (fill*1.0025-stop*.997*.9975)*rate
    if unit <= 0:
        return "위험 계산 오류"

    qty = int(min(
        st["cash"]/(fill*rate*1.0025),
        1000/unit
    ))

    if qty < 1:
        return "예산 부족"

    cost = qty*fill*rate*1.0025
    st["cash"] -= cost

    st["positions"][s] = {
        "qty": qty,
        "cost": cost,
        "entry": fill,
        "stop": stop,
        "target": fill+2*(fill-stop)
    }

    st["seen"][s] = stamp
    st["log"].append({
        "티커": s,
        "구분": "가상 매수",
        "시각": stamp,
        "수량": qty,
        "가격($)": fill,
        "실현손익(원)": None,
        "이유": "급등 전조 돌파 · SEC 부분 확인"
    })
    return "가상 매수"

def run():
    rows = db("GET")
    st = rows[0]["payload"] if rows else {}

    defaults = {
        "cash": 100000.,
        "positions": {},
        "log": [],
        "seen": {},
        "cursor": 0,
        "candidates": {},
        "live_cursor": 0,
        "alerts": {},
        "marks": {}
    }

    for k, v in defaults.items():
        st.setdefault(k, v)

    now = now_utc()
    local = now.tz_convert(TZ)
    cal = xc.get_calendar("XNYS")
    day = pd.Timestamp(local.date())
    m = local.hour*60+local.minute

    opened = bool(cal.is_open_on_minute(now.floor("min")))
    session = "장외"

    if cal.is_session(day):
        if opened:
            session = "정규장"
        elif 240 <= m < 570:
            session = "프리마켓"
        elif 960 <= m < 1200:
            session = "애프터마켓"

    st.update(
        version=VERSION,
        market_open=opened,
        session=session
    )

    if session == "장외":
        save(st)
        print("V32 장외 저장 완료")
        return

    checks = []
    pool = st["candidates"]
    rate = fx_rate()
    held = list(st["positions"])

    def inspect(symbols):
        if not symbols:
            return

        data, sources = live_data(symbols)

        for s in symbols:
            try:
                g = data.get(s, pd.DataFrame())
                current = now_utc()
                fresh, reason, age = freshness(g, current)
                a = pool.get(s)
                sig = None
                detector_error = None

                if len(g) >= 25:
                    try:
                        sig = prespike(g)
                    except Exception as e:
                        detector_error = type(e).__name__

                if sig:
                    sig = dict(sig)
                    sig["fresh"] = fresh
                    sig["time"] = str(g.index[-1])
                    sig["price"] = float(g.Close.iloc[-1])

                if not g.empty and fresh:
                    st["marks"][s] = [
                        float(g.Close.iloc[-1]),
                        str(g.index[-1]),
                        rate
                    ]

                if a is not None:
                    a["급등전조점수"] = (
                        sig.get("score") if sig else None
                    )
                    a["급등전조"] = sig or {}
                    a["단계"] = (
                        "시세 지연" if not fresh
                        else "돌파" if sig and sig.get("ready")
                        else "급등 전조"
                        if sig and sig.get("score", 0) >= ALERT_SCORE
                        else "관찰"
                    )

                if s in st["positions"] and fresh:
                    if not sig:
                        sig = {
                            "fresh": True,
                            "price": float(g.Close.iloc[-1]),
                            "time": str(g.index[-1])
                        }

                if not fresh:
                    decision = reason
                elif not sig:
                    decision = (
                        f"지표 오류: {detector_error}"
                        if detector_error
                        else f"지표 계산 대기 ({len(g)}봉)"
                    )
                else:
                    if (
                        a is not None
                        and s not in st["positions"]
                        and sig.get("ready")
                        and session == "정규장"
                    ):
                        try:
                            a["SEC"] = sec(s)
                        except Exception:
                            a["SEC"] = {
                                "상태": "SEC 조회 실패",
                                "block": True
                            }
                        a["sec_checked"] = str(now_utc())

                    decision = trade(st, s, sig, a, rate)

                if fresh and sig and a is not None:
                    score = sig.get("score", 0) or 0

                    if score >= ALERT_SCORE:
                        alert(
                            st, s, "prespike",
                            f"🚀 급등 전조 {score}점\n"
                            f"{s} {a.get('회사명', '')}\n"
                            f"조회가 ${sig['price']:.4f}\n"
                            f"판단: {decision}\n"
                            f"모의투자 · 상승 보장 없음"
                        )

                    regular = g[
                        g.index.date == local.date()
                    ].between_time(
                        "09:30", "16:00", inclusive="left"
                    )

                    if len(regular) >= 2 and len(g) >= 21:
                        change = (
                            g.Close.iloc[-1] /
                            regular.Open.iloc[0]-1
                        )*100

                        base = g.Volume.iloc[-21:-1].mean()

                        if (
                            change >= 5 and base > 0
                            and g.Volume.iloc[-1] >= 2*base
                        ):
                            alert(
                                st, s, "spike",
                                f"⚡ 장중 급등 감지\n{s}\n"
                                f"시가 대비 {change:+.2f}%"
                            )

                if decision in ("가상 매수", "가상 매도"):
                    save(st)
                    telegram(
                        f"🤖 {decision}\n{s}\n"
                        f"조회가 ${sig['price']:.4f}\n"
                        f"현금 {st['cash']:,.0f}원\n"
                        "실제 주문 없음"
                    )

                checks.append({
                    "종목": s,
                    "판단": decision,
                    "시세조회": sources.get(s, "미확인"),
                    "봉개수": len(g),
                    "마지막봉": (
                        str(g.index[-1])
                        if not g.empty else "없음"
                    ),
                    "지연(분)": round(age, 1)
                    if age is not None else None,
                    "급등전조점수": (
                        sig.get("score") if sig else None
                    )
                })

            except Exception as e:
                checks.append({
                    "종목": s,
                    "판단": "검사 오류",
                    "시세조회": type(e).__name__
                })

    inspect(held)

    try:
        u = universe()
        names = list(u)
        st["universe_size"] = len(names)

        if names:
            cursor = int(st["cursor"]) % len(names)
            batch = (names[cursor:]+names[:cursor])[:BATCH]

            raw = download(batch, "3mo", "1d")

            for s in batch:
                g = frame(raw, s)

                if g.empty:
                    continue

                g = g[g.index.date < local.date()]
                result = daily_score(g)

                if result is None:
                    continue

                old = pool.get(s, {})
                pool[s] = {
                    **old,
                    **result,
                    "티커": s,
                    "회사명": u[s],
                    "시가총액($)": old.get("시가총액($)"),
                    "scan_at": str(now_utc())
                }

            st["cursor"] = (cursor+len(batch)) % len(names)

    except Exception as e:
        checks.append({
            "종목": "시장검색",
            "판단": type(e).__name__
        })

    for s in list(pool):
        if s in st["positions"]:
            continue
        try:
            age = (
                now_utc()-pd.Timestamp(pool[s]["scan_at"])
            ).total_seconds()
            if age > 86400:
                del pool[s]
        except Exception:
            continue

    ranked = sorted(
        (s for s in pool if s not in held),
        key=lambda s: pool[s].get("매집점수") or 0,
        reverse=True
    )

    capacity = max(0, LIVE_BATCH-len(held))
    top = ranked[:min(20, capacity)]
    rest = ranked[len(top):]

    selected = list(top)

    if rest and len(selected) < capacity:
        i = int(st["live_cursor"]) % len(rest)
        count = min(capacity-len(selected), len(rest))
        selected += (rest[i:]+rest[:i])[:count]
        st["live_cursor"] = (i+count) % len(rest)

    inspect(selected)

    st["checks"] = checks
    save(st)

    print("V32 heartbeat saved", session)
    print("Universe:", st.get("universe_size", 0))
    print("Candidates:", len(pool))
    print("Live checks:", len(checks))

if __name__ == "__main__":
    run()
