import os, json, re, io, hashlib
from datetime import datetime, timezone
from urllib.parse import urlparse, quote_plus
from html import unescape
import xml.etree.ElementTree as ET
import pandas as pd
import numpy as np
import yfinance as yf
import requests
import exchange_calendars as xc

def get_fx():
    try:
        g=yf.Ticker('USDKRW=X').history(period='5d', interval='5m', timeout=10)
        c=g['Close'].dropna()
        if not c.empty and np.isfinite(c.iloc[-1]) and c.iloc[-1]>0:
            return float(c.iloc[-1]), str(c.index[-1])
    except Exception:
        pass
    return None, None

def universe():
    rows=[]
    for file in ['nasdaqlisted','otherlisted']:
        r=requests.get(f'https://www.nasdaqtrader.com/dynamic/SymDir/{file}.txt',timeout=20)
        r.raise_for_status()
        for _, x in pd.read_csv(io.StringIO(r.text),sep='|').iterrows():
            s=str(x.get('Symbol',x.get('ACT Symbol','')))
            name=str(x.get('Security Name',''))
            if not re.fullmatch('[A-Z]{1,5}',s) or x.get('ETF')!='N' or x.get('Test Issue')!='N': continue
            if file=='otherlisted' and x.get('Exchange') not in ['N','A']: continue
            if re.search(r'warrants?|rights|preferred|units|notes|debenture|acquisition',name,re.I): continue
            rows.append((s,name))
    return pd.DataFrame(rows,columns=['symbol','name']).drop_duplicates('symbol')

def prices(symbols):
    return yf.download(list(symbols),period='3mo',interval='1d',group_by='ticker',auto_adjust=True,threads=True,progress=False,timeout=20)

def analyze(g):
    g=g.dropna(subset=['Close','High','Low','Volume']).sort_index()
    if len(g)<25: return None
    c,h,l,v=[g[k] for k in ['Close','High','Low','Volume']]
    rv=(v/v.shift(1).rolling(20).mean().replace(0,np.nan)).iloc[-1]
    obv=(np.sign(c.diff()).fillna(0)*v).cumsum()
    cmf=((((2*c-h-l)/(h-l).replace(0,np.nan)).fillna(0)*v).rolling(20).sum()/v.rolling(20).sum().replace(0,np.nan)).iloc[-1]
    vw=(((h+l+c)/3*v).rolling(20).sum()/v.rolling(20).sum().replace(0,np.nan)).iloc[-1]
    ret=c.iloc[-1]/c.iloc[-6]-1
    if not np.isfinite([rv,cmf,vw,ret]).all(): return None
    up=v.where(c.diff()>0,0).tail(10).sum(); down=v.where(c.diff()<0,0).tail(10).sum()
    ob=obv.iloc[-1]>obv.iloc[-6]
    daily=float(c.pct_change().iloc[-1])
    early=bool(ob and -.08<=ret<=.08 and cmf>.05)
    hot=bool(ret>.20 or daily>.15)
    o=g['Open'].iloc[-1]
    wick=(h.iloc[-1]-max(o,c.iloc[-1]))/max(h.iloc[-1]-l.iloc[-1],1e-9)
    dist=bool((not ob and cmf<-.05) or (daily<-.05 and rv>2) or (wick>.5 and rv>2))
    contraction=bool(v.tail(5).mean()<v.iloc[-20:-5].mean() and early)
    rules=[(ob,20,'OBV 상승'),(cmf>.05,20,'CMF 양호'),(c.iloc[-1]>vw,10,'20일 거래량가중평균 상회'),(1.2<=rv<=3,10,'적정 거래량 증가'),(up>down*1.3,10,'상승일 거래량 우세'),(early,25,'가격 횡보 대비 OBV 강세'),(contraction,5,'거래량 수축')]
    points=max(0,sum(w for ok,w,_ in rules if ok)-20*hot-25*dist)
    prev=c.shift(1)
    atr=pd.concat([h-l,(h-prev).abs(),(l-prev).abs()],axis=1).max(axis=1).tail(14).mean()
    top=float(h.iloc[-21:-1].max()); bottom=float(l.iloc[-21:-1].min())
    width=(top/bottom-1) if bottom>0 else np.inf
    divergence=bool(c.iloc[-1]<=c.iloc[-11]*1.03 and obv.iloc[-1]>obv.iloc[-11] and cmf>.05)
    dv=v[c.diff()<0].tail(5); uv=v[c.diff()>0].tail(5)
    pullback=bool(len(dv)>=3 and len(uv)>=3 and dv.mean()<uv.mean()*.7)
    box=bool(width<=.18)
    breakout=bool(c.iloc[-1]>top and rv>=1.5)
    early=bool((early or divergence) and box and not hot and not dist)
    points=max(0,min(100,points+10*divergence+5*pullback+5*box-10*(wick>.5 and rv>1.5)))
    stage='분산 의심' if dist else '과열' if hot else '돌파 후보' if breakout else '초기 매집 후보' if early else '매집 진행 후보' if ob and cmf>.05 else '추세 관찰'
    entry=max(float(c.iloc[-1]),float(h.tail(5).max())); stop=min(float(l.tail(5).min()),entry-1.5*atr); risk=entry-stop
    plan=bool(stop>0 and 0<risk/entry<=.10 and not hot and not dist)
    return {'주가($)':round(float(c.iloc[-1]),4),'매집점수':points,'RVOL':round(float(rv),2),'CMF':round(float(cmf),3),'5일등락률(%)':round(float(ret*100),2),'평균거래대금($)':int((c*v).tail(20).mean()),'분산의심':dist,'분산점수':min(100,30*int(not ob)+25*int(cmf<-.05)+25*int(daily<-.05 and rv>2)+20*int(wick>.5 and rv>1.5)),'초기매집':early,'과열':hot,'분석근거':', '.join(t for ok,_,t in rules if ok)+(' / OBV 괴리' if divergence else '')+(' / 하락일 거래량 약세' if pullback else ''),'데이터날짜':str(g.index[-1].date()),'관찰가':round(entry,4) if plan else None,'손절가':round(stop,4) if plan else None,'목표가':round(entry+2*risk,4) if plan else None,'단계':stage,'박스상단':round(top,4),'박스하단':round(bottom,4),'박스폭(%)':round(width*100,2),'ATR':round(float(atr),4),'윗꼬리비율(%)':round(wick*100,2),'일거래량':int(v.iloc[-1]),'OBV괴리':divergence,'하락거래량약세':pullback}

NEWS_RULES=[('FDA·임상',r'FDA|clinical trial|phase [123]|topline'),('계약·수주',r'contract|award|purchase order'),('실적·가이던스',r'earnings|guidance|revenue'),('인수합병·제휴',r'acquisition|merger|partnership'),('제품·승인',r'launch|approval|clearance'),('자사주',r'buyback|repurchase')]

POS = r'beats? (?:estimates|expectations)|raises? guidance|FDA (?:approves|approval)|receives? (?:FDA )?(?:approval|clearance)|awarded|wins? (?:a |new )?contract|positive (?:topline|results)|successful trial|announces? (?:a )?buyback'

NEG = r'offering|dilution|reverse (?:stock )?split|bankruptcy|delisting|FDA rejection|fails? to meet|misses? estimates|cuts? guidance|clinical hold|terminat|loss widens'

def news_scan(symbol, name):
    rows=[]; statuses={}; seen=set(); now=pd.Timestamp.now(tz='UTC')
    def add(title, date, publisher, url, source):
        if not title or date is None: return
        if re.search(r'stock price today|live chart|stock quote|price history',title,re.I): return
        try:
            dt=pd.to_datetime(date,unit='s',utc=True) if isinstance(date,(int,float)) else pd.to_datetime(date,utc=True)
            age=(now-dt).total_seconds()/3600
            if pd.isna(dt) or not 0<=age<=168: return
        except Exception: return
        norm=re.sub(r'[^a-z0-9]+',' ',title.lower()).strip()
        if norm in seen: return
        seen.add(norm)
        labels=[label for label,pat in NEWS_RULES if re.search(pat,title,re.I)]
        neg=bool(re.search(NEG,title,re.I)); pos=bool(re.search(POS,title,re.I))
        tone='악재 후보' if neg and not pos else '혼재·검토' if neg and pos else '호재 후보' if pos else '중립·미분류'
        rows.append({'제목':title,'날짜':str(dt.tz_convert('Asia/Seoul')),'출처':publisher,'분류':', '.join(labels),'주소':url or '', '수집원':source,'판정':tone,'경과시간':age})
    try:
        items=yf.Ticker(symbol).news
        if not isinstance(items,list): raise ValueError()
        for item in items:
            c=item.get('content') or item
            add(c.get('title',''),c.get('pubDate') or c.get('providerPublishTime'),(c.get('provider') or {}).get('displayName') or c.get('publisher',''),(c.get('canonicalUrl') or {}).get('url') or c.get('link',''),'Yahoo')
        statuses['Yahoo']='응답 성공' if items else '빈 응답 (누락 가능)'
    except Exception: statuses['Yahoo']='조회 실패'
    try:
        company=re.split(r' - |, Inc|, Ltd',name,flags=re.I)[0].strip()
        q=f'"{company}" stock when:7d' if company and company!=symbol else f'"{symbol}" stock when:7d'
        r=requests.get('https://news.google.com/rss/search?q='+quote_plus(q)+'&hl=en-US&gl=US&ceid=US:en',timeout=12)
        r.raise_for_status(); root=ET.fromstring(r.content)
        if root.find('channel') is None: raise ValueError()
        items=root.findall('./channel/item')
        for item in items:
            publisher=item.findtext('source',''); title=item.findtext('title','')
            if publisher and title.endswith(' - '+publisher): title=title[:-len(publisher)-3]
            add(title,item.findtext('pubDate'),publisher,item.findtext('link',''),'Google RSS')
        statuses['Google RSS']='응답 성공' if items else '검색 결과 0건'
    except Exception: statuses['Google RSS']='조회 실패'
    rows.sort(key=lambda r:r['경과시간'])
    usable=bool(rows) or any(v in ('응답 성공','검색 결과 0건') for v in statuses.values())
    return rows,statuses,usable

def query_filings(symbol, _key, start_date, size=50, key_id=""):
    payload={'query': f'ticker:{symbol} AND filedAt:[{start_date} TO *]', 'from':'0','size':str(size),'sort':[{'filedAt':{'order':'desc'}}]}
    try:
        r=requests.post('https://api.sec-api.io',headers={'Authorization':_key},json=payload,timeout=25)
    except requests.RequestException:
        raise RuntimeError('SEC API 네트워크 연결 실패') from None
    if r.status_code != 200: raise RuntimeError(f'SEC API HTTP {r.status_code}: 키 또는 호출 한도 확인')
    data=r.json()
    if not isinstance(data.get('filings'),list): raise RuntimeError('SEC API 응답 형식 오류')
    return data

def filing_text(url, _key, key_id):
    u=urlparse(url)
    if u.scheme!='https' or u.hostname not in ('www.sec.gov','sec.gov') or not u.path.startswith('/Archives/'):
        raise RuntimeError('지원하지 않는 공시 주소')
    try:
        r=requests.get('https://archive.sec-api.io'+u.path,params={'token':_key},timeout=25)
    except requests.RequestException:
        raise RuntimeError('본문 연결 실패') from None
    if r.status_code!=200: raise RuntimeError(f'본문 HTTP {r.status_code}')
    text=re.sub(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)>',' ',r.text,flags=re.I|re.S)
    text=unescape(re.sub(r'<[^>]+>',' ',text))
    text=re.sub(r'\s+',' ',text).strip()
    if len(text)<300 or re.search(r'access denied|request rate threshold exceeded',text[:500],re.I):
        raise RuntimeError('본문 확인 불가')
    return text

PATTERNS={
    'ATM':(r'at.the.market (?:offering|sales|equity)|at.the.market program',35),
    'ELOC':(r'equity line of credit|committed equity facility|standby equity purchase agreement',35),
    'Offering':(r'registered direct offering|public offering|private placement',30),
    'Warrant':(r'\bwarrants?\b',20),
    'Convertible':(r'convertible (?:notes?|debt|debentures?|preferred|securities)',25),
    'Reverse Split':(r'reverse (?:stock|share) split',15),
    'Resale':(r'resale of (?:up to |the )?shares|selling stockholders',20),
    'Dilution':(r'substantial dilution|immediate dilution',15),
}

def blank_sec():
    return {'위험점수':None,'상태':'미검사','수치후보':[],'공시':[],'키워드':[],'30일공시':None,'90일공시':None,'오류':[],'SEC주소':'https://www.sec.gov/edgar/search/'}

def sec_scan(symbol,key,body_limit):
    out=blank_sec()
    try:
        today=datetime.now(timezone.utc).date()
        start=(today-pd.Timedelta(days=90)).isoformat()
        data=query_filings(symbol,key,start,key_id=hashlib.sha256(key.encode()).hexdigest())
        forms=('8-K','6-K','10-Q','10-K','20-F','S-1','S-3','F-1','F-3','424B','EFFECT','DEF 14A','PRE 14A','POS AM')
        selected=[]; signals=set(); points=0; bodies=0; read_ok=0; hits=set(); eligible=0
        for f in data['filings']:
            form=str(f.get('formType','')); date=str(f.get('filedAt',''))[:10]
            if not form.startswith(forms): continue
            age=(today-datetime.strptime(date,'%Y-%m-%d').date()).days
            if not 0<=age<=90: continue
            found=[]
            if form.startswith(('S-1','S-3','F-1','F-3','POS AM')): found.append('증권 등록'); signals.add('증권 등록')
            if form.startswith('424B'): found.append('투자설명서'); signals.add('투자설명서')
            if form=='EFFECT': found.append('등록 효력 발생'); signals.add('등록 효력 발생')
            selected.append(age)
            url=f.get('linkToFilingDetails') or out['SEC주소']
            detail={'날짜':date,'유형':form,'탐지':', '.join(found) or '본문 미검사','주소':url}
            if form!='EFFECT':
                eligible+=1
                if bodies<body_limit:
                    bodies+=1
                    try:
                        text=filing_text(url,key,hashlib.sha256(key.encode()).hexdigest())
                        read_ok+=1
                        matches=[]
                        for label,(pattern,weight) in PATTERNS.items():
                            m=re.search(pattern,text,re.I)
                            if m:
                                hits.add(label); signals.add(label)
                                matches.append(label+': '+text[max(0,m.start()-180):m.end()+220])
                        amounts=re.findall(r'(?i)(?:\$[\d,.]+\s*(?:million|billion)?|[\d,]+\s+shares|\d+(?:\.\d+)?\s*%)', ' '.join(matches))
                        if amounts: out['수치후보'].append({'공시':form,'날짜':date,'수치':', '.join(dict.fromkeys(amounts)),'주소':url})
                        if amounts: matches.append('주변 수치 후보(의미 미검증): '+', '.join(dict.fromkeys(amounts)))
                        detail['탐지']=' | '.join(found+matches) or '본문 키워드 미탐지'
                    except Exception as e:
                        detail['탐지']='본문 조회 실패'; out['오류'].append(str(e))
            out['공시'].append(detail)
        total=data.get('total',{}); total=total.get('value',0) if isinstance(total,dict) else total
        if len(data['filings'])<50 and int(total)<=len(data['filings']):
            out['30일공시']=sum(x<=30 for x in selected); out['90일공시']=len(selected)
        out['키워드']=sorted(signals)
        out['상태']='부분 확인'
        out['위험점수']=min(100,sum(PATTERNS[x][1] for x in hits)) if hits else None
        out['오류'].append(f'본문 성공 {read_ok}건 / 요청 {bodies}건 / 대상 {eligible}건. 키워드 점수는 탐지된 문구의 점수이며 과거·종료 계약도 포함될 수 있습니다. 실제 희석 규모 및 첨부문서 미검증.')
    except Exception as e:
        out['상태']='SEC 조회 실패'; out['오류'].append(str(e))
    return out

def market_cap(s):
    try:
        cap=yf.Ticker(s).fast_info['market_cap']
        if cap and np.isfinite(cap) and cap>0: return float(cap)
    except Exception: pass
    return None


BAR_INFO = {}

def live_bars(symbol):
    frames = []
    messages = []
    now = pd.Timestamp.now(tz="America/New_York")

    for interval, period in [("5m", "10d"), ("1m", "5d")]:
        try:
            g = yf.Ticker(symbol).history(
                period=period,
                interval=interval,
                prepost=True,
                auto_adjust=False,
                timeout=15,
                raise_errors=True
            )

            if g.empty or g.index.tz is None:
                messages.append(interval + ": 빈 응답")
                continue

            g = g.tz_convert("America/New_York")
            g = g.sort_index().dropna(
                subset=["Open","High","Low","Close","Volume"]
            )
            g = g.between_time(
                "04:00","20:00",inclusive="left"
            )

            if interval == "1m":
                g = g.resample("5min").agg({
                    "Open":"first",
                    "High":"max",
                    "Low":"min",
                    "Close":"last",
                    "Volume":"sum"
                }).dropna(subset=["Close"])

            g = g[g.index + pd.Timedelta(minutes=5) <= now]
            frames.append(g)

            today = g[
                (g.index.date == now.date()) &
                (g.index.map(session_label) == session_label(now))
            ]

            messages.append(
                interval + ": " + str(len(today)) +
                "봉 / 거래량 " + str(int(today.Volume.sum()))
            )

            if interval == "5m":
                if len(today) >= 6 and today.Volume.sum() > 0:
                    age = (now-today.index[-1]).total_seconds()/60
                    if 5 <= age <= 15 and today.Volume.iloc[-1] > 0:
                        BAR_INFO[symbol] = " | ".join(messages)
                        return g

        except Exception as e:
            messages.append(interval + ": " + type(e).__name__)

    BAR_INFO[symbol] = " | ".join(messages)

    if not frames:
        return pd.DataFrame()

    g = pd.concat(frames).sort_index(kind="stable")
    return g[~g.index.duplicated(keep="first")]

def session_label(t):
    m=t.hour*60+t.minute
    return '프리마켓' if 240<=m<570 else '정규장' if 570<=m<960 else '애프터마켓' if 960<=m<1200 else '장외'

def live_signal(g):
    if g.empty: return None
    last=g.index[-1]; session=session_label(last); now=pd.Timestamp.now(tz='America/New_York')
    d=g[(g.index.date==last.date()) & (g.index.map(session_label)==session)]; c=d.Close; v=d.Volume
    if len(d)<6 or v.sum()<=0: return None
    vw=float((((d.High+d.Low+c)/3)*v).sum()/v.sum())
    prev=g[(g.index.date<last.date()) & (g.index.time==last.time())].Volume
    rv=float(v.iloc[-1]/prev.mean()) if len(prev)>=2 and prev.mean()>0 else None
    ob=float((np.sign(c.diff()).fillna(0)*v).tail(5).sum())
    age=(now-last).total_seconds()/60
    fresh=bool(5<=age<=15 and last.date()==now.date() and now.weekday()<5 and session==session_label(now) and session!='장외' and v.iloc[-1]>0)
    threshold=1.5 if session=='정규장' else 2.0
    return {'price':float(c.iloc[-1]),'vwap':vw,'rv':rv,'fresh':fresh,'time':str(last),'session':session,'threshold':threshold,'strong':bool(fresh and rv is not None and rv>=threshold and c.iloc[-1]>vw and ob>0),'ob':ob}

def paper_step(state, symbol, signal, candidate, rate):
    if not signal: return '장중 데이터 부족'
    if not signal['fresh']: return '최신 거래시간 데이터 부족 · 대기'
    if not rate: return '환율 미확인'
    stamp=signal['time']; price=signal['price']; pos=state['positions'].get(symbol)
    if state['seen'].get(symbol)==stamp: return '이미 검사한 5분봉'
    state['seen'][symbol]=stamp
    if pos:
        if price<=pos['stop'] or price>=pos['target']:
            reason='손절 기준 도달' if price<=pos['stop'] else '목표가 도달'
            fill=price*.997; proceeds=fill*rate*pos['qty']*.9975
            state['cash']+=proceeds
            state['log'].append({'티커':symbol,'구분':'가상 매도','시각':stamp,'수량':pos['qty'],'가격($)':fill,'실현손익(원)':round(proceeds-pos['cost']),'이유':reason})
            del state['positions'][symbol]
            return reason+' · 가상 매도'
        return '보유 중 · 손절/목표 미도달'
    day=pd.Timestamp(stamp).date()
    pnl=sum(x.get('실현손익(원)') or 0 for x in state['log'] if pd.Timestamp(x['시각']).date()==day)
    if pnl<=-2000: return '오늘 실현손실 한도 도달 · 신규 매수 중지'
    if not candidate: return '검색 후보 없음'
    if candidate['매집점수']<75: return '매집 점수 75점 미만'
    if candidate['과열'] or candidate['분산의심']: return '과열 또는 분산 위험'
    risk=candidate.get('SEC',{}).get('위험점수')
    if risk is not None and risk>=60: return '희석 위험 신호 높음'
    if signal['rv'] is None: return '비교 거래량 부족'
    if signal['rv']<signal.get('threshold',1.5): return '거래량 기준 미달'
    if price<=signal['vwap']: return '거래량 가중평균 가격 아래'
    if not signal['strong']: return '장중 매수 우세 조건 미충족'
    entry=candidate.get('관찰가'); stop=candidate.get('손절가')
    if not entry or not stop: return '가격 전략 없음'
    if price<entry: return '관찰 가격 미도달'
    if price>entry*1.02: return '관찰 가격 2% 초과 · 추격 금지'
    fill=price*1.003
    if not 0<(fill-stop)/fill<=.10: return '손절 폭 부적합'
    unit_risk=(fill*1.0025-stop*.997*.9975)*rate
    qty=int(min(state['cash']/(fill*rate*1.0025),1000/unit_risk))
    if qty<1: return '가상 현금 또는 위험 예산 부족'
    if len(state['positions'])>=3: return '최대 3종목 보유 중'
    cost=qty*fill*rate*1.0025; state['cash']-=cost
    state['positions'][symbol]={'qty':qty,'cost':cost,'stop':stop,'target':fill+2*(fill-stop),'entry':fill}
    state['log'].append({'티커':symbol,'구분':'가상 매수','시각':stamp,'수량':qty,'가격($)':fill,'실현손익(원)':None,'이유':'매집 점수·장중 거래량·VWAP·관찰 가격 충족 (SEC 안전 미확정)'})
    return '조건 충족 · 가상 매수'

def db(method, payload=None):
    key=os.environ['SUPABASE_KEY']; url=os.environ['SUPABASE_URL'].rstrip('/')
    headers={'apikey':key,'Content-Type':'application/json','Prefer':'resolution=merge-duplicates,return=minimal'}
    if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
    r=requests.request(method,url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.server_v25'} if method=='GET' else {'on_conflict':'id'},json=payload,timeout=20)
    if not r.ok: raise RuntimeError('Database HTTP '+str(r.status_code))
    return r.json() if method=='GET' else None

def run():
    rows=db('GET'); state=rows[0]['payload'] if rows else {'cash':100000.,'positions':{},'log':[],'seen':{},'cursor':0,'candidates':{}}
    now=pd.Timestamp.now(tz='UTC'); cal=xc.get_calendar('XNYS'); opened=cal.is_open_on_minute(now.floor('min'))
    state['heartbeat']=str(now); state['market_open']=bool(opened)
    local=now.tz_convert('America/New_York'); day=pd.Timestamp(local.date()); session= session_label(local)
    active=cal.is_session(day) and session!='장외'
    if active and session=='정규장': active=opened
    state['session']=session if active else '장외'
    if active:
        u=universe(); cursor=int(state['cursor'])%len(u); batch=u.iloc[cursor:cursor+100]; data=prices(tuple(batch.symbol)); found={}; errors=[]
        for s,name in zip(batch.symbol,batch.name):
            try:
                g=data[s] if isinstance(data.columns,pd.MultiIndex) else data
                g=g[g.index.date<now.tz_convert('America/New_York').date()]; a=analyze(g)
                if not a: raise ValueError('data')
                if not (.1<=a['주가($)']<=20 and a['매집점수']>=60 and a['평균거래대금($)']>=100000 and not a['과열'] and not a['분산의심']): continue
                cap=market_cap(s)
                if cap is None or cap>300e6: continue
                a.update({'티커':s,'회사명':name,'시가총액($)':cap,'SEC':blank_sec(),'scan_at':str(now)}); found[s]=a
            except Exception: errors.append(s)
        state['cursor']=(cursor+len(batch))%len(u); state['universe_size']=len(u); state['errors']=errors
        candidates=state['candidates']
        for s,a in found.items():
            old=candidates.get(s,{})
            if old.get('sec_at'): a.update(SEC=old['SEC'],sec_at=old['sec_at'])
        for s in batch.symbol: candidates.pop(s,None)
        candidates.update(found)
        candidates={s:a for s,a in candidates.items() if (now-pd.Timestamp(a['scan_at'])).total_seconds()<86400}
        state['candidates']=dict(sorted(candidates.items(),key=lambda x:x[1]['매집점수'],reverse=True)[:30]); rate,_=get_fx(); checks=[]
        for s in dict.fromkeys(list(state['positions'])+list(state['candidates'])[:5]):
            try:
                sig=live_signal(live_bars(s)); a=state['candidates'].get(s)
                key = os.getenv('SEC_API_KEY')
                if key and a and s in list(state['candidates'])[:2]:
                    cached = a.get('sec_at')
                    if not cached or (now-pd.Timestamp(cached)).total_seconds()>86400:
                        a['SEC'] = sec_scan(s,key,1)
                        a['sec_at'] = str(now)
                # SEC unverified: no new server buys unless explicitly enabled for simulation.
                if s not in state['positions'] and sig and sig['strong'] and a and a['매집점수']>=75:
                    key=os.getenv('SEC_API_KEY'); cached=a.get('sec_at')
                    if key and (not cached or (now-pd.Timestamp(cached)).total_seconds()>86400):
                        a['SEC']=sec_scan(s,key,2); a['sec_at']=str(now)
                    if a.get('SEC',{}).get('위험점수') is not None and a['SEC']['위험점수']>=60: reason='희석 위험 문구 높음 · 보류'
                    elif os.getenv('ALLOW_UNVERIFIED_PAPER')!='true': reason='SEC 부분 확인 또는 미검증 · 신규 모의매수 보류'
                    else: reason=paper_step(state,s,sig,a,rate)
                else:
                    if s in state['positions']:
                        reason = paper_step(state,s,sig,a,rate)
                    elif not sig:
                        reason = '데이터 부족 | ' + BAR_INFO.get(s, '조회 불가')
                    elif not sig.get('fresh'):
                        reason = '최신 시세 부족'
                    elif not a:
                        reason = '검색 후보 없음'
                    else:
                        reason = '진입 조건 미충족 | ' + str({k: sig.get(k) for k in ('price','vwap','rv','threshold','ob','session')})
                if sig: state.setdefault('marks',{})[s]=[sig['price'],sig['time'],rate]
                checks.append({'종목':s,'판단':reason,'시세조회':BAR_INFO.get(s,'미조회')})
            except Exception: checks.append({'종목':s,'판단':'조회 실패'})
        state['checks']=checks
    db('POST',{'id':'server_v25','payload':json.loads(json.dumps(state,allow_nan=False,default=lambda x:x.item() if isinstance(x,np.generic) else str(x)))})
    print('Server heartbeat saved; market open:',opened)

if __name__=='__main__': run()
