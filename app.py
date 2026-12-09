import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import requests, re, io, time
from datetime import datetime, timezone
from html import unescape
from urllib.parse import urlparse
import hashlib

st.set_page_config(page_title='Micro-cap V5.0', page_icon='📈', layout='wide')
st.title('📈 미국 주식 매집 탐지 V5.0')
st.caption('초기 매집 후보 + 장중 VWAP + SEC 공시 위험 신호')

@st.cache_data(ttl=3600)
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

@st.cache_data(ttl=300)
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
    entry=float(h.tail(5).max()); stop=float(l.tail(5).min()); risk=entry-stop
    plan=bool(0<risk/entry<=.10 and not hot and not dist)
    return {'주가($)':round(float(c.iloc[-1]),4),'매집점수':points,'RVOL':round(float(rv),2),'CMF':round(float(cmf),3),'5일등락률(%)':round(float(ret*100),2),'평균거래대금($)':int((c*v).tail(20).mean()),'분산의심':dist,'초기매집':early,'과열':hot,'분석근거':', '.join(t for ok,_,t in rules if ok),'데이터날짜':str(g.index[-1].date()),'관찰가':round(entry,4) if plan else None,'손절가':round(stop,4) if plan else None,'목표가':round(entry+2*risk,4) if plan else None}

@st.cache_data(ttl=120,show_spinner=False)
def intraday(symbol, interval):
    g=yf.Ticker(symbol).history(period='5d',interval=interval,prepost=False,auto_adjust=True,timeout=15)
    if g.empty: return None
    g=g.dropna(subset=['Close','High','Low','Volume'])
    if g.empty: return None
    if g.index.tz is None: return None
    g=g.tz_convert('America/New_York')
    g=g[g.index.date==g.index[-1].date()]
    if g.empty or g.Volume.sum()<=0: return None
    vw=(((g.High+g.Low+g.Close)/3)*g.Volume).cumsum()/g.Volume.cumsum().replace(0,np.nan)
    if not np.isfinite(vw.iloc[-1]): return None
    return {'기준시각(뉴욕)':str(g.index[-1]),'주가':round(float(g.Close.iloc[-1]),4),'VWAP':round(float(vw.iloc[-1]),4),'VWAP상회':bool(g.Close.iloc[-1]>vw.iloc[-1]),'봉수':len(g)}

def api_key():
    try: return str(st.secrets['SEC_API_KEY']).strip()
    except Exception: return ''

@st.cache_data(ttl=21600,show_spinner=False)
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

@st.cache_data(ttl=21600,show_spinner=False)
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
}

def blank_sec():
    return {'위험점수':None,'상태':'미검사','공시':[],'키워드':[],'30일공시':None,'90일공시':None,'오류':[],'SEC주소':'https://www.sec.gov/edgar/search/'}

def sec_scan(symbol,key,body_limit):
    out=blank_sec()
    try:
        today=datetime.now(timezone.utc).date()
        start=(today-pd.Timedelta(days=90)).isoformat()
        data=query_filings(symbol,key,start,key_id=hashlib.sha256(key.encode()).hexdigest())
        forms=('8-K','6-K','10-Q','10-K','20-F','S-1','S-3','F-1','F-3','424B','EFFECT','DEF 14A','PRE 14A','POS AM')
        selected=[]; signals=set(); points=0; bodies=0; hits=set(); eligible=0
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
                        matches=[]
                        for label,(pattern,weight) in PATTERNS.items():
                            m=re.search(pattern,text,re.I)
                            if m:
                                hits.add(label); signals.add(label)
                                matches.append(label+': '+text[max(0,m.start()-90):m.end()+110])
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
        out['오류'].append(f'본문 요청 시도 {bodies}/{eligible}건. 키워드 점수는 확인된 신호의 하한이며 과거·종료 계약도 포함될 수 있습니다. 실제 희석 규모 및 첨부문서 미검증.')
    except Exception as e:
        out['상태']='SEC 조회 실패'; out['오류'].append(str(e))
    return out

@st.cache_data(ttl=3600,show_spinner=False)
def market_cap(s):
    try:
        cap=yf.Ticker(s).fast_info['market_cap']
        if cap and np.isfinite(cap) and cap>0: return float(cap)
    except Exception: pass
    return None

st.subheader('⚙️ 검색 설정')
mode=st.radio('검색 방식',['미국 시장 자동 검색','관심 종목 직접 입력'])
if mode=='미국 시장 자동 검색':
    count=st.selectbox('한 번에 검색할 종목 수',[50,100,200,300],index=1)
    batch=st.number_input('검색 구간 번호',min_value=1,value=1,step=1)
else: manual=st.text_area('티커 입력','PDYN,CAPR,APRE,BTAI,NNOX')
score=st.slider('최소 매집 점수',0,100,60,5)
lo=st.number_input('최소 주가($)',min_value=.01,value=.10)
hi=st.number_input('최대 주가($)',min_value=.01,value=20.)
cap_limit=st.selectbox('최대 시가총액(백만 달러)',[50,100,300,1000,2000],index=2)
turnover=st.number_input('최소 평균 일거래대금($)',min_value=0,value=100000,step=50000)
unknown_cap=st.checkbox('시가총액 미확인 종목 포함',value=False)
early_only=st.checkbox('초기 매집 후보만 표시',value=False)
exclude_hot=st.checkbox('급등 과열 종목 제외',value=True)
exclude_dist=st.checkbox('분산 의심 종목 제외',value=True)
st.subheader('🛡️ SEC 설정')
st.caption('무료 호출 절약: 후보별 목록 1회 + 본문 최대 설정 횟수, 6시간 캐시.')
use_sec=st.checkbox('SEC 공시 분석 사용',value=True)
key=api_key()
st.caption('SEC API 키 등록됨' if key else 'SEC API 키 미등록')
limit=st.selectbox('SEC 심층 분석 최대 후보 수',[1,3,5,10],index=1)
body_limit=st.selectbox('후보별 본문 최대 요청 수',[1,2,3,5],index=1)
st.caption(f'검색당 SEC 최대 요청: {limit*(1+body_limit)}회 (캐시 미적중 기준)')
risk_limit=st.slider('제외할 희석 위험 점수',0,100,60,5)
exclude_risk=st.checkbox('희석 위험 점수 이상 종목 제외',value=True)
exclude_unknown=st.checkbox('SEC 미확인·부분 확인 종목 제외 (현재 모든 후보가 부분 확인)',value=False)
if st.button('SEC 연결 테스트'):
    if not key: st.error('Secrets에 SEC_API_KEY를 등록하세요.')
    else:
        try:
            d=query_filings('AAPL',key,(datetime.now(timezone.utc).date()-pd.Timedelta(days=90)).isoformat())
            st.success(f"SEC API 연결 성공: {len(d['filings'])}건 응답")
        except Exception as e: st.error(str(e))
if st.button('🔍 V5.0 매집 종목 검색'):
    st.session_state.pop('report',None)
    if lo>hi or (use_sec and not key): st.error('가격 범위와 SEC API 키을 확인하세요.'); st.stop()
    try:
        if mode=='미국 시장 자동 검색':
            u=universe().iloc[(batch-1)*count:batch*count]; names=dict(zip(u.symbol,u.name))
        else: names={s:s for s in re.split(r'[,\s]+',manual.upper()) if re.fullmatch(r'[A-Z0-9.-]+',s)}
    except Exception as e: st.error(f'종목 목록 실패: {e}'); st.stop()
    symbols=list(names)[:300]
    if not symbols: st.warning('검색할 종목이 없습니다.'); st.stop()
    progress=st.progress(0); candidates=[]; failed=[]; success=0
    for start in range(0,len(symbols),20):
        chunk=symbols[start:start+20]
        try: data=prices(tuple(chunk))
        except Exception: data=pd.DataFrame()
        for s in chunk:
            try:
                if data.empty: raise ValueError('데이터 없음')
                g=data[s] if isinstance(data.columns,pd.MultiIndex) else data
                a=analyze(g)
                if a is None: raise ValueError('데이터 부족')
                success+=1
                if (early_only and not a['초기매집']) or (exclude_hot and a['과열']): continue
                if not lo<=a['주가($)']<=hi or a['매집점수']<score or a['평균거래대금($)']<turnover or (exclude_dist and a['분산의심']): continue
                a.update({'티커':s,'회사명':names[s]}); candidates.append(a)
            except Exception: failed.append(s)
        progress.progress(min(1.,(start+len(chunk))/len(symbols)))
    candidates.sort(key=lambda a:(a['매집점수'],a['RVOL']),reverse=True)
    results=[]; checked=0; diagnostics=[]; cik_blocked=None
    with st.spinner('시가총액 및 SEC 확인 중...'):
        for a in candidates:
            s=a['티커']; cap=market_cap(s)
            if (cap is None and not unknown_cap) or (cap is not None and cap>cap_limit*1e6): continue
            a['시가총액($)']=cap
            sec=blank_sec()
            if use_sec and checked<limit:
                sec=sec_scan(s,key,body_limit); checked+=1
            a['SEC']=sec; risk=sec['위험점수']
            diagnostics.append({'티커':s,'상태':sec['상태'],'오류':' | '.join(sec['오류'])})
            if use_sec and exclude_risk and risk is not None and risk>=risk_limit: continue
            if use_sec and exclude_unknown and (risk is None or sec['상태']=='부분 확인'): continue
            results.append(a)
    st.session_state['report']=(len(symbols),success,failed,results,diagnostics)
if 'report' in st.session_state:
    attempted,success,failed,results,diagnostics=st.session_state['report']
    st.metric('검색 시도',attempted); st.metric('조회 성공',success); st.metric('최종 매집 후보',len(results))
    with st.expander('검색 진단 결과'):
        st.write('주가 조회 실패:',', '.join(failed) or '없음')
        st.dataframe(pd.DataFrame(diagnostics))
    st.subheader('🏆 매집 후보 순위')
    if not results: st.warning('조건에 맞는 후보가 없습니다.')
    export=[]
    for i,a in enumerate(results,1):
        sec=a['SEC']; risk=sec['위험점수']; cap=a['시가총액($)']
        with st.container(border=True):
            st.subheader(f"{i}. {a['티커']} | {a['매집점수']}점")
            st.caption(a['회사명']); st.caption('데이터 기준: '+a['데이터날짜'])
            c1,c2=st.columns(2); c1.metric('주가($)',a['주가($)']); c2.metric('거래량 배율',a['RVOL'])
            st.progress(a['매집점수']/100); st.write('CMF:',a['CMF']); st.write('5일 등락률(%):',a['5일등락률(%)']); st.write('매집 근거:',a['분석근거'])
            st.write('시가총액: '+(f'${cap:,.0f}' if cap is not None else '미확인'))
            if a['분산의심']: st.warning('물량 분산 의심')
            st.write('유형:', '과열' if a['과열'] else '초기 매집 후보' if a['초기매집'] else '추세형 후보')
            if a['관찰가'] is not None:
                st.write('일봉 돌파 관찰가 / 무효화 가격 / 2R 목표($):',a['관찰가'],a['손절가'],a['목표가'])
            else: st.caption('가격 전략 보류: 과열·분산 또는 손절 폭 10% 초과 등')
            with st.expander('장중 분석 (정규장, 지연 가능)'):
                interval=st.radio('봉 간격',['5m','15m'],key='interval_'+a['티커'],horizontal=True)
                if st.button('장중 조회',key='intra_'+a['티커']):
                    try:
                        intr=intraday(a['티커'],interval)
                        if intr: st.write(intr)
                        else: st.warning('장중 데이터 미확인')
                    except Exception: st.warning('장중 조회 실패')
            st.markdown('**SEC 희석 위험**')
            if risk is None: st.warning('희석 위험 미확인')
            elif risk>=60: st.error(f'공시 위험 신호: {risk}점')
            else: st.write(f'탐지된 위험 신호: {risk}점')
            st.caption('SEC 상태: '+sec['상태'])
            for err in sec['오류']: st.warning(err)
            st.write('최근 30일/90일 관련 공시:',*[sec[k] if sec[k] is not None else '미확인' for k in ('30일공시','90일공시')])
            st.write('탐지 키워드:',', '.join(sec['키워드']) or '미탐지 또는 미확인')
            with st.expander('SEC 공시 상세'):
                for f in sec['공시']:
                    st.write(f['날짜'],f['유형'],f['탐지']); st.markdown('[SEC 원문 보기]('+f['주소']+')')
            st.markdown('[SEC 기업 공시 전체 보기]('+sec['SEC주소']+')')
            st.markdown('[SEC 티커로 직접 검색](https://www.sec.gov/edgar/search/#/q='+a['티커']+')')
        export.append({**{k:v for k,v in a.items() if k!='SEC'},'희석위험점수':risk,'SEC상태':sec['상태'],'SEC키워드':', '.join(sec['키워드'])})
    if export: st.download_button('📥 V5.0 결과 다운로드',pd.DataFrame(export).to_csv(index=False).encode('utf-8-sig'),'microcap_v50.csv','text/csv')
st.info('일봉 기반 참고 지표입니다. 장중 조회는 마지막 제공 정규장 봉 기준이며 실시간 보장 없음. 가격 전략은 5일 고저가 기반 예시로 체결·수익을 보장하지 않습니다. SEC는 최근 90일 공시 목록 최대 50건 조회이며 일부 본문 키워드만 검사하며, 실제 희석 가능 물량을 확정하지 않습니다. 미확인 또는 0점은 안전을 의미하지 않습니다.')
