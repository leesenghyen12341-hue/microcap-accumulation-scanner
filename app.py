import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import requests, re, io, time
from datetime import datetime, timezone
from html import unescape

st.set_page_config(page_title='Micro-cap V4.2', page_icon='📈', layout='wide')
st.title('📈 미국 주식 매집 탐지 V4.2')
st.caption('일봉 기반 매집 후보 + SEC 공시 위험 신호')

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
    rules=[(ob,25,'OBV 상승'),(cmf>.05,20,'CMF 양호'),(c.iloc[-1]>vw,15,'20일 거래량가중평균 상회'),(rv>=1.5,15,'거래량 증가'),(up>down*1.3,15,'상승일 거래량 우세'),(ob and -.10<=ret<=.05,10,'가격 대비 OBV 강세')]
    return {'주가($)':round(float(c.iloc[-1]),4),'매집점수':sum(w for ok,w,_ in rules if ok),'RVOL':round(float(rv),2),'CMF':round(float(cmf),3),'5일등락률(%)':round(float(ret*100),2),'평균거래대금($)':int((c*v).tail(20).mean()),'분산의심':bool((not ob and cmf<-.05) or (c.pct_change().iloc[-1]<-.05 and rv>2)),'분석근거':', '.join(t for ok,_,t in rules if ok),'데이터날짜':str(g.index[-1].date())}

def sec_get(url,agent):
    time.sleep(.3)
    r=requests.get(url,headers={'User-Agent':agent,'Accept-Encoding':'gzip, deflate','Accept':'*/*'},timeout=15)
    if r.status_code in (403,429):
        raise RuntimeError(f'SEC HTTP {r.status_code}: 접근 제한 또는 요청 한도 ({url})')
    r.raise_for_status()
    return r

@st.cache_data(ttl=86400,show_spinner=False)
def cik_map(agent):
    data=sec_get('https://www.sec.gov/files/company_tickers.json',agent).json()
    return {x['ticker'].upper():str(x['cik_str']).zfill(10) for x in data.values()}

PATTERNS={'ATM':(r'at.the.market offering|at.the.market sales agreement',25),'ELOC':(r'equity line of credit|equity purchase agreement|standby equity purchase',25),'워런트':(r'warrants? to purchase|warrant exercise|warrant inducement',15),'전환증권':(r'convertible notes?|convertible debentures?|convertible preferred',20),'오퍼링':(r'registered direct offering|public offering|private placement|securities purchase agreement',25),'역분할':(r'reverse stock split|reverse share split',10)}

def blank_sec():
    return {'위험점수':None,'상태':'미검사','공시':[],'키워드':[],'30일공시':None,'90일공시':None,'오류':[],'SEC주소':'https://www.sec.gov/edgar/search/'}

def sec_scan(symbol,agent,manual_ciks):
    out=blank_sec(); stage='CIK 목록'
    try:
        cik=manual_ciks.get(symbol) or cik_map(agent).get(symbol)
        if not cik:
            out['상태']='CIK 미확인'; return out
        out['SEC주소']='https://www.sec.gov/edgar/browse/?CIK='+str(int(cik))
        stage='공시 목록'
        data=sec_get('https://data.sec.gov/submissions/CIK'+cik+'.json',agent).json()
        filings=pd.DataFrame(data['filings']['recent'])
        forms=('8-K','6-K','10-Q','10-K','20-F','S-1','S-3','F-1','F-3','424B','EFFECT','DEF 14A','PRE 14A','POS AM')
        today=datetime.now(timezone.utc).date(); selected=[]
        for _,f in filings.sort_values('filingDate',ascending=False).iterrows():
            age=(today-datetime.strptime(f['filingDate'],'%Y-%m-%d').date()).days
            if 0<=age<=90 and str(f['form']).startswith(forms): selected.append((f,age))
        out['90일공시']=len(selected); out['30일공시']=sum(age<=30 for _,age in selected)
        hits={}; structural=0; read=0
        for f,age in selected[:8]:
            form=str(f['form']); url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{f['accessionNumber'].replace('-','')}/{f['primaryDocument']}"
            found=[]
            if form.startswith(('S-1','S-3','F-1','F-3')): structural=max(structural,15); found.append('증권 등록 관련')
            if form.startswith('424B'): structural=max(structural,20); found.append('투자설명서 관련')
            try:
                body=unescape(re.sub(r'<[^>]+>',' ',sec_get(url,agent).text)); body=re.sub(r'\s+',' ',body)
                read+=1
                for label,(pattern,weight) in PATTERNS.items():
                    if re.search(pattern,body,re.I):
                        found.append(label); hits[label]=max(hits.get(label,0),weight if age<=30 else int(weight*.6))
            except Exception as e:
                out['오류'].append(f'본문 {form}: {e}'); found.append('본문 조회 실패')
            out['공시'].append({'날짜':f['filingDate'],'유형':form,'탐지':', '.join(found) or '키워드 미탐지','주소':url})
        out['키워드']=list(hits)
        if read or structural or not selected: out['위험점수']=min(100,sum(hits.values())+structural)
        out['상태']='부분 확인' if out['오류'] or len(selected)>8 else ('키워드 검사 완료' if selected else '최근 관련 공시 미발견')
    except Exception as e:
        out['상태']='SEC 조회 실패'; out['오류'].append(f'{stage}: {e}')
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
unknown_cap=st.checkbox('시가총액 미확인 종목 포함',value=True)
exclude_dist=st.checkbox('분산 의심 종목 제외',value=True)
st.subheader('🛡️ SEC 설정')
use_sec=st.checkbox('SEC 공시 분석 사용',value=True)
email=st.text_input('SEC 요청용 이메일',type='password').strip()
agent='PersonalStockResearch '+email
manual_cik_text=st.text_area('CIK 직접 입력 (선택, 티커=CIK, 한 줄에 하나)',help='SEC 기업 페이지에서 확인한 CIK를 입력하면 기업 목록 조회 없이 공시 목록을 요청합니다.')
manual_ciks={}
for line in manual_cik_text.splitlines():
    m=re.fullmatch(r'\s*([A-Za-z0-9.-]+)\s*=\s*(\d{1,10})\s*',line)
    if m: manual_ciks[m[1].upper()]=m[2].zfill(10)
    elif line.strip(): st.warning('CIK 입력 형식 확인: 티커=숫자')
limit=st.selectbox('SEC 심층 분석 최대 후보 수',[3,5,10],index=1)
risk_limit=st.slider('제외할 희석 위험 점수',0,100,60,5)
exclude_risk=st.checkbox('희석 위험 점수 이상 종목 제외',value=True)
exclude_unknown=st.checkbox('SEC 미확인·부분 확인 종목 제외',value=False)
valid_email=bool(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email))
if st.button('SEC 연결 테스트'):
    if not valid_email: st.error('이메일을 입력하세요.')
    else:
        for url in ['https://www.sec.gov/files/company_tickers.json','https://data.sec.gov/submissions/CIK0000320193.json']:
            try: st.success(f'{url}: HTTP {sec_get(url,agent).status_code}')
            except Exception as e: st.error(str(e))
if st.button('🔍 V4.2 매집 종목 검색'):
    st.session_state.pop('report',None)
    if lo>hi or (use_sec and not valid_email): st.error('가격 범위와 SEC 이메일을 확인하세요.'); st.stop()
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
                if cik_blocked and s not in manual_ciks:
                    sec['상태']='SEC 조회 실패'; sec['오류']=[cik_blocked]
                else:
                    sec=sec_scan(s,agent,manual_ciks); checked+=1
                    for err in sec['오류']:
                        if err.startswith('CIK 목록:') and ('HTTP 403' in err or 'HTTP 429' in err): cik_blocked=err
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
    if export: st.download_button('📥 V4.2 결과 다운로드',pd.DataFrame(export).to_csv(index=False).encode('utf-8-sig'),'microcap_v42.csv','text/csv')
st.info('일봉 기반 참고 지표입니다. SEC는 최근 90일 관련 공시 중 최대 8건 본문 키워드 검사이며, 실제 희석 가능 물량을 확정하지 않습니다. 미확인 또는 0점은 안전을 의미하지 않습니다.')
