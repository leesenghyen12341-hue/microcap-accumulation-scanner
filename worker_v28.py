import os
import json
import re
import io
import time
import pandas as pd
import numpy as np
import requests
import yfinance as yf
import exchange_calendars as xc
from prespike import prespike

ID = 'server_v25'
VERSION = '30.0'
BATCH = 300
LIVE_BATCH = 60
ALERT_SCORE = 85
ALERT_COOLDOWN = 1800

def db(method, payload=None):
    key = os.environ['SUPABASE_KEY']
    url = os.environ['SUPABASE_URL'].rstrip('/')
    headers = {
        'apikey': key,
        'Content-Type': 'application/json',
        'Prefer': 'resolution=merge-duplicates,return=minimal'
    }
    if not key.startswith('sb_secret_'):
        headers['Authorization'] = 'Bearer ' + key
    r = requests.request(
        method,
        url + '/rest/v1/scanner_state',
        headers=headers,
        params={'id': 'eq.' + ID} if method == 'GET'
        else {'on_conflict': 'id'},
        json=payload,
        timeout=20
    )
    r.raise_for_status()
    return r.json() if method == 'GET' else None

def telegram(message):
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    chat = os.getenv('TELEGRAM_CHAT_ID')
    if not token or not chat:
        print('Telegram settings missing')
        return False
    try:
        r = requests.post(
            f'https://api.telegram.org/bot{token}/sendMessage',
            json={'chat_id': chat, 'text': message},
            timeout=10
        )
        return r.ok and r.json().get('ok', False)
    except Exception:
        print('Telegram request failed')
        return False

def alert(st, s, kind, message):
    key = s + ':' + kind
    now = time.time()
    old = st['alerts'].get(key, 0)
    if now - old < ALERT_COOLDOWN:
        return
    if telegram(message):
        st['alerts'][key] = now

def universe():
    rows = {}
    for file in ('nasdaqlisted', 'otherlisted'):
        r = requests.get(
            f'https://www.nasdaqtrader.com/dynamic/SymDir/{file}.txt',
            timeout=20
        )
        r.raise_for_status()
        for _, x in pd.read_csv(
            io.StringIO(r.text), sep='|'
        ).iterrows():
            s = str(x.get('Symbol', x.get('ACT Symbol', '')))
            n = str(x.get('Security Name', ''))
            if not re.fullmatch(r'[A-Z]{1,5}(?:[.-][A-Z])?', s):
                continue
            if x.get('ETF') != 'N' or x.get('Test Issue') != 'N':
                continue
            if file == 'otherlisted' and x.get('Exchange') not in ('N', 'A'):
                continue
            if re.search(
                r'\bwarrants?\b|\brights\b|\bpreferred\b|\bunits\b|\bnotes\b|\bdebentures?\b',
                n, re.I
            ):
                continue
            rows[s.replace('.', '-')] = n
    return rows

def download(symbols, period, interval):
    return yf.download(
        symbols,
        period=period,
        interval=interval,
        prepost=(interval != '1d'),
        group_by='ticker',
        auto_adjust=False,
        progress=False,
        threads=8,
        timeout=15
    )

def frame(data, s):
    try:
        g = data[s] if isinstance(
            data.columns, pd.MultiIndex
        ) else data
        return g.dropna(subset=['Close', 'Volume']).sort_index()
    except Exception:
        return pd.DataFrame()

def daily_score(g):
    if len(g) < 25:
        return None
    c = g.Close
    v = g.Volume
    if c.iloc[-1] <= 0:
        return None
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    obv_up = obv.iloc[-1] > obv.iloc[-10]
    ret = c.iloc[-1] / c.iloc[-6] - 1
    spread = (g.High - g.Low).replace(0, np.nan)
    mf = (
        (2 * c - g.High - g.Low) / spread
    ).fillna(0) * v
    cmf = mf.tail(20).sum() / max(v.tail(20).sum(), 1)
    up = v[c.diff() > 0].tail(10).mean()
    down = v[c.diff() < 0].tail(10).mean()
    score = (
        25 * int(obv_up)
        + 25 * int(cmf > .10)
        + 20 * int(abs(ret) < .08)
        + 15 * int(c.iloc[-1] > c.tail(20).mean())
        + 15 * int(pd.notna(up) and pd.notna(down) and up > down)
    )
    return int(score)

def sec(s):
    key = os.getenv('SEC_API_KEY')
    if not key:
        return {'상태': '미검사', '위험점수': None}
    start = (
        pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=90)
    ).date().isoformat()
    r = requests.post(
        'https://api.sec-api.io',
        headers={'Authorization': key},
        json={
            'query': f'ticker:{s} AND filedAt:[{start} TO *]',
            'from': '0',
            'size': '50',
            'sort': [{'filedAt': {'order': 'desc'}}]
        },
        timeout=15
    )
    r.raise_for_status()
    fs = r.json()['filings']
    flags = [
        {
            '유형': f.get('formType'),
            '날짜': f.get('filedAt'),
            '주소': f.get('linkToFilingDetails')
        }
        for f in fs
        if str(f.get('formType', '')).startswith(
            ('S-1', 'S-3', 'F-1', 'F-3', '424B', 'EFFECT', 'POS AM')
        )
    ]
    return {
        '상태': '등록 공시 유형만 부분 확인',
        '위험점수': None,
        '공시': flags,
        'block': bool(flags)
    }

def trade(st, s, sig, a, rate):
    if not sig or not sig.get('fresh'):
        return '최신 봉 부족'
    if not rate:
        return '환율 부족'
    stamp = sig['time']
    p = float(sig['price'])
    pos = st['positions'].get(s)
    if st['seen'].get(s) == stamp:
        return '이미 검사한 봉'

    if pos:
        if pos['stop'] < p < pos['target']:
            return '보유 중'
        fill = p * .997
        proceeds = fill * rate * pos['qty'] * .9975
        st['cash'] += proceeds
        st['log'].append({
            '티커': s,
            '구분': '가상 매도',
            '시각': stamp,
            '수량': pos['qty'],
            '가격($)': fill,
            '실현손익(원)': round(proceeds - pos['cost']),
            '이유': '손절' if p <= pos['stop'] else '익절'
        })
        del st['positions'][s]
        st['seen'][s] = stamp
        return '가상 매도'

    if not sig.get('ready'):
        return '돌파 대기'
    if not a:
        return '후보 없음'

    pnl = sum(
        x.get('실현손익(원)') or 0
        for x in st['log']
        if pd.Timestamp(x['시각']).date() == pd.Timestamp(stamp).date()
    )
    if pnl <= -2000 or len(st['positions']) >= 3:
        return '위험 한도'

    risk = a.get('SEC', {})
    if risk.get('block') or (risk.get('위험점수') or 0) >= 60:
        return '희석 관련 공시 보류'
    if os.getenv('ALLOW_UNVERIFIED_PAPER') != 'true':
        return 'SEC 미검증: 모의매수 비활성'

    fill = p * 1.003
    stop = float(sig['stop'])
    unit = (fill * 1.0025 - stop * .997 * .9975) * rate

    if not 0 < (fill - stop) / fill <= .10 or unit <= 0:
        return '손절 폭 부적합'

    qty = int(min(st['cash'] / (fill * rate * 1.0025), 1000 / unit))
    if qty < 1:
        return '예산 부족'

    cost = qty * fill * rate * 1.0025
    st['cash'] -= cost
    st['positions'][s] = {
        'qty': qty,
        'cost': cost,
        'entry': fill,
        'stop': stop,
        'target': fill + 2 * (fill - stop)
    }
    st['seen'][s] = stamp
    st['log'].append({
        '티커': s,
        '구분': '가상 매수',
        '시각': stamp,
        '수량': qty,
        '가격($)': fill,
        '실현손익(원)': None,
        '이유': '급등 전조 및 돌파 (SEC 미확정)'
    })
    return '가상 매수'

def save(st):
    payload = json.loads(json.dumps(
        st,
        allow_nan=False,
        default=lambda x: x.item()
        if isinstance(x, np.generic) else str(x)
    ))
    db('POST', {'id': ID, 'payload': payload})

def run():
    started = time.monotonic()
    rows = db('GET')
    st = rows[0]['payload'] if rows else {}

    defaults = {
        'cash': 100000.,
        'positions': {},
        'log': [],
        'seen': {},
        'cursor': 0,
        'candidates': {},
        'live_cursor': 0,
        'alerts': {},
        'marks': {}
    }
    for k, v in defaults.items():
        st.setdefault(k, v)

    now = pd.Timestamp.now(tz='UTC')
    local = now.tz_convert('America/New_York')
    cal = xc.get_calendar('XNYS')
    day = pd.Timestamp(local.date())
    m = local.hour * 60 + local.minute

    session = (
        '프리마켓' if 240 <= m < 570
        else '정규장' if 570 <= m < 960
        else '애프터마켓' if 960 <= m < 1200
        else '장외'
    )
    opened = bool(cal.is_open_on_minute(now.floor('min')))
    active = (
        cal.is_session(day)
        and session != '장외'
        and (session != '정규장' or opened)
    )

    st.update(
        heartbeat=str(now),
        market_open=opened,
        session=session if active else '장외',
        version=VERSION
    )

    if not active:
        save(st)
        return

    checks = []
    pool = st['candidates']
    rate = None

    try:
        fx = yf.Ticker('USDKRW=X').history(
            period='5d', interval='5m', timeout=10
        ).Close.dropna()
        if len(fx) and np.isfinite(fx.iloc[-1]) and fx.iloc[-1] > 0:
            rate = float(fx.iloc[-1])
    except Exception:
        pass

    def inspect(s, g):
        try:
            if g.empty or g.index.tz is None:
                checks.append({
                    '종목': s,
                    '판단': '시세 데이터 없음',
                    '시세조회': '실패'
                })
                return

            g = g.tz_convert('America/New_York')
            g = g.between_time('04:00', '20:00', inclusive='left')
            current = pd.Timestamp.now(tz='America/New_York')
            g = g[g.index + pd.Timedelta(minutes=5) <= current]

            if g.empty:
                return

            t = g.index[-1]
            age = (current - t).total_seconds() / 60
            fresh = (
                5 <= age <= 15
                and t.date() == current.date()
                and g.Volume.iloc[-1] > 0
            )

            sig = prespike(g)
            a = pool.get(s)
            p = float(g.Close.iloc[-1])

            if not np.isfinite(p) or p <= 0:
                return

            st['marks'][s] = [p, str(t), rate]

            if sig:
                sig['fresh'] = bool(sig.get('fresh') and fresh)

            if sig and a is not None:
                score = int(sig['score'])
                ready = bool(sig.get('ready'))

                a.update({
                    '주가($)': p,
                    '급등전조점수': score,
                    '급등전조': sig,
                    '단계': '돌파' if ready else
                    '급등 전조' if score >= 80 else '관찰'
                })

                if fresh and sig['fresh'] and (ready or score >= ALERT_SCORE):
                    try:
                        cached = a.get('sec_checked', 0)
                        if time.time() - cached > 1800:
                            a['SEC'] = sec(s)
                            a['sec_checked'] = time.time()
                    except Exception:
                        a['SEC'] = {
                            '상태': '조회 실패',
                            '위험점수': None,
                            'block': True
                        }

                    risk = a.get('SEC', {})
                    risk_text = (
                        '등록 관련 공시 발견 또는 조회 실패'
                        if risk.get('block')
                        else '희석 여부 미확정'
                    )

                    kind = '급등 돌파 신호' if ready else '급등 전조 신호'
                    krw = f'{p * rate:,.0f}원' if rate else '환율 미확인'

                    alert(
                        st, s, kind,
                        f'🚀 {kind}\n'
                        f'{s} ({a.get("회사명", s)})\n'
                        f'현재가: ${p:.4f} / {krw}\n'
                        f'매집 점수: {a.get("매집점수", 0)}점\n'
                        f'급등 전조 점수: {score}점\n'
                        f'SEC: {risk_text}\n'
                        f'시세 기준: {t.tz_convert("Asia/Seoul"):%m/%d %H:%M} KST\n'
                        '※ 탐지 점수는 상승 확률이 아닙니다.'
                    )

                    if risk.get('공시'):
                        alert(
                            st, s, '희석주의',
                            f'⚠️ 등록 공시 주의\n{s}\n'
                            + '\n'.join(
                                str(f.get('유형')) + ' ' + str(f.get('날짜'))
                                for f in risk['공시'][:3]
                            )
                            + '\n실제 희석 여부는 추가 검증 필요'
                        )

            if fresh and a is not None:
                if a.get('매집점수', 0) >= 85:
                    alert(
                        st, s, '매집의심',
                        f'🟢 매집 의심 신호\n'
                        f'{s} ({a.get("회사명", s)})\n'
                        f'매집 점수: {a["매집점수"]}점\n'
                        f'현재가: ${p:.4f}\n'
                        '※ 일봉 수급 지표 기반, 실제 매집 미확정'
                    )

                today = g[g.index.date == current.date()]
                regular = today.between_time(
                    '09:30', '16:00', inclusive='left'
                )
                if len(regular) >= 2:
                    base = float(regular.Open.iloc[0])
                    change = (p / base - 1) * 100 if base > 0 else 0
                    avgvol = g.Volume.iloc[:-1].tail(20).mean()
                    rvol = g.Volume.iloc[-1] / avgvol if avgvol > 0 else 0

                    if change >= 5 and rvol >= 2:
                        alert(
                            st, s, '급등',
                            f'🔥 급등 신호\n'
                            f'{s} ({a.get("회사명", s)})\n'
                            f'정규장 시가 대비: {change:+.2f}%\n'
                            f'현재가: ${p:.4f}\n'
                            f'최근 20봉 대비 거래량: {rvol:.1f}배\n'
                            '※ 추격매수 주의'
                        )

            if s in st['positions'] and not sig:
                sig = {
                    'fresh': fresh,
                    'price': p,
                    'time': str(t)
                }

            reason = trade(st, s, sig, a, rate)

            if reason in ('가상 매수', '가상 매도'):
                save(st)
                event = st['log'][-1]
                alert(
                    st, s, reason + ':' + event['시각'],
                    f'💰 {reason}\n{s}\n'
                    f'수량: {event["수량"]}주\n'
                    f'가격: ${event["가격($)"]:.4f}\n'
                    f'실현손익: {event.get("실현손익(원)")}\n'
                    f'가상 잔액: {st["cash"]:,.0f}원'
                )

            checks.append({
                '종목': s,
                '판단': reason,
                '시세조회': str(sig.get('score', '보유')) if sig else '봉 부족'
            })

        except Exception as e:
            checks.append({'종목': s, '판단': type(e).__name__})

    held = list(st['positions'])

    if held:
        try:
            data = download(held, '5d', '5m')
            for s in held:
                inspect(s, frame(data, s))
        except Exception as e:
            checks.append({'종목': '보유종목', '판단': type(e).__name__})

    try:
        u = universe()
        names = sorted(u)
        st['universe_size'] = len(names)

        if names:
            i = int(st['cursor']) % len(names)
            batch = (names[i:] + names[:i])[:BATCH]
            data = download(batch, '3mo', '1d')

            for s in batch:
                try:
                    g = frame(data, s)
                    if g.empty:
                        continue

                    g = g[g.index.date < local.date()]
                    score = daily_score(g)

                    if score is None:
                        continue

                    c = g.Close
                    v = g.Volume
                    liquidity = float((c * v).tail(20).mean())

                    if not np.isfinite(liquidity):
                        continue

                    old = pool.get(s, {})
                    pool[s] = {
                        **old,
                        '티커': s,
                        '회사명': u[s],
                        '주가($)': float(c.iloc[-1]),
                        '매집점수': score,
                        '평균거래대금($)': liquidity,
                        '시가총액($)': old.get('시가총액($)'),
                        'scan_at': str(now)
                    }

                except Exception:
                    continue

            st['cursor'] = (i + len(batch)) % len(names)

    except Exception as e:
        checks.append({'종목': '시장검색', '판단': type(e).__name__})

    pool = {
        s: a for s, a in pool.items()
        if s in st['positions']
        or (
            now - pd.Timestamp(a.get('scan_at', str(now)))
        ).total_seconds() < 604800
    }
    st['candidates'] = pool

    ranked = sorted(
        (s for s in pool if s not in held),
        key=lambda s: (
            pool[s].get('매집점수', 0),
            pool[s].get('평균거래대금($)', 0)
        ),
        reverse=True
    )

    if ranked:
        priority = ranked[:20]
        rest = ranked[20:]
        rotation = []

        if rest:
            i = int(st['live_cursor']) % len(rest)
            rotation = (rest[i:] + rest[:i])[:LIVE_BATCH - 20]
            st['live_cursor'] = (i + len(rotation)) % len(rest)

        selected = list(dict.fromkeys(priority + rotation))

        for offset in range(0, len(selected), 20):
            if time.monotonic() - started > 420:
                break
            group = selected[offset:offset + 20]

            try:
                live = download(group, '5d', '5m')
                for s in group:
                    if time.monotonic() - started > 480:
                        break
                    inspect(s, frame(live, s))
            except Exception as e:
                checks.append({
                    '종목': '실시간검사',
                    '판단': type(e).__name__
                })

    st['checks'] = checks
    st['alerts'] = {
        k: v for k, v in st['alerts'].items()
        if time.time() - v < 86400 * 7
    }
    st['heartbeat'] = str(pd.Timestamp.now(tz='UTC'))

    save(st)
    print('V30 heartbeat saved', st['session'])
    print('Universe:', st.get('universe_size', 0))
    print('Candidates:', len(pool))
    print('Live checks:', len(checks))

if __name__ == '__main__':
    run()
