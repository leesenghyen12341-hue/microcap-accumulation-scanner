import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import requests, re, io, time
from datetime import datetime, timezone
from html import unescape
from urllib.parse import urlparse
import hashlib
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

st.set_page_config(page_title='V38 US Market EASY', page_icon='📈', layout='centered')
st.title('📈 미국 주식 매집 탐지 V38')
st.caption('미국 전체 시장 매집 후보 · 실제 자동 주문 없음')
page=st.radio('무엇을 할까요?', ['🔍 종목 찾기','🚀 급등 전조','🔔 자동 감시','🧭 상세 분석·모의투자','🤖 자동 모의투자','⚡ 호재 찾기','🛡️ 희석 정밀 확인','💾 저장·서버 설정'], horizontal=False, key='easy_page')
advanced=st.checkbox('전문가 설정 및 지표 표시',value=False)
st.info('종목 찾기 → 후보 확인 → 위험 확인 순서로 이용하세요. 점수는 상승 확률이 아닙니다.')

@st.cache_data(ttl=300, show_spinner=False)
def get_fx():
    try:
        g=yf.Ticker('USDKRW=X').history(period='5d', interval='5m', timeout=10)
        c=g['Close'].dropna()
        if not c.empty and np.isfinite(c.iloc[-1]) and c.iloc[-1]>0:
            return float(c.iloc[-1]), str(c.index[-1])
    except Exception:
        pass
    return None, None

FX, FX_DATE = get_fx()
if FX is None:
    st.warning('환율 조회 실패 · 원화 환산을 위해 환율을 직접 입력할 수 있습니다.')
    manual_fx=st.number_input('1달러당 원화 (0 = 환산 안 함)',min_value=0.0,value=0.0,step=1.0)
    FX=manual_fx or None
    FX_DATE='직접 입력'
if FX:
    st.caption(f'적용 환율: $1 = {FX:,.2f}원 · {FX_DATE} · 참고 환율, 증권사 환율과 다를 수 있음')

def money(v, rate=None):
    if v is None or not np.isfinite(v): return '미확인'
    rate=FX if rate is None else rate
    usd=f'${v:,.4f}'.rstrip('0').rstrip('.') if abs(v)<1 else f'${v:,.2f}'
    return f'{v*rate:,.0f}원 ({usd})' if rate else usd

KOREAN_NAMES={'PDYN':'팰러다인 AI','CAPR':'카프리코 테라퓨틱스','APRE':'아프레아 테라퓨틱스','BTAI':'바이오엑셀 테라퓨틱스','NNOX':'나녹스','ADGM':'아다지오 메디컬 홀딩스','ACNT':'어센트 인더스트리스','AEYE':'오디오아이'}
@st.cache_data(ttl=3600,show_spinner=False)
def float_data(symbol):
    try:
        d=yf.Ticker(symbol).info
        f=d.get('floatShares'); n=d.get('sharesOutstanding')
        return (int(f) if f and f>0 else None,int(n) if n and n>0 else None)
    except Exception: return None,None

@st.cache_data(ttl=86400,show_spinner=False)
def translate_ko(text):
    # Optional external translation; no credentials are sent.
    try:
        r=requests.get('https://api.mymemory.translated.net/get',params={'q':text,'langpair':'en|ko'},timeout=8)
        r.raise_for_status(); d=r.json()
        if str(d.get('responseStatus'))!='200': return None
        t=unescape(d['responseData']['translatedText'])
        return t if t and t!=text else None
    except Exception: return None

# Display only: preserve original English names for news and server logic.
KOREAN_NAMES.update({'TSLA':'테슬라','NVDA':'엔비디아','AAPL':'애플','MSFT':'마이크로소프트','AMZN':'아마존','GOOGL':'알파벳','META':'메타','AMD':'AMD','RBNE':'로빈 에너지','CRMN':'스카이라인 빌더스'})

KOREAN_NAMES.update({'AFCG':'어드밴스드 플라워 캐피털','AAPG':'아센티지 파마','BFRG':'불프로그 AI','BOLD':'바운드리스 바이오','BRCB':'블랙록 커피 바','CGEN':'컴퓨젠','ADTN':'애드트랜 홀딩스','BDAI':'비드댄스 AI 시스템즈','CJMB':'캘런 JMB','BZFD':'버즈피드'})

def company_label(symbol, english):
    english = str(english or symbol or '').strip()
    clean = re.sub(r'\s*[-–]\s*(?:common stock|ordinary shares|class [a-z].*|american depositary.*).*$', '', english, flags=re.I).strip()
    korean = KOREAN_NAMES.get(symbol)
    if not korean:
        translated = translate_ko(clean)
        korean = translated if translated and re.search('[가-힣]', translated) else '한글명 미확인'
    korean = re.sub(r'\([^)]*\)', '', korean).strip()
    return f'{korean} ({str(symbol).lower()})'

def company_table(df):
    df = df.copy()
    if '티커' in df.columns and '회사명' in df.columns:
        df['회사명'] = [company_label(t,n) for t,n in zip(df['티커'],df['회사명'])]
    return df

def verdict(a, news):
    risk=a['SEC']['위험점수']; dist=a['분산점수']
    if a['과열'] or a['분산의심'] or dist>=50 or (risk is not None and risk>=60): return '회피·위험 신호'
    if a['SEC']['상태']!='확인' or risk is None: return '매수 대기 · 희석 원문 확인 필요 (자동 검증 불충분)'
    if a['관찰가'] is None or news is None: return '대기 · 가격 또는 뉴스 검증 필요'
    return '진입 관찰 후보' if a['초기매집'] and a['매집점수']>=75 else '대기 · 추가 수급 확인'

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
            rows.append((s,name, "NASDAQ" if file=="nasdaqlisted" else {"N":"NYSE","A":"NYSE American"}.get(x.get("Exchange"))))
    return pd.DataFrame(rows,columns=['symbol','name','exchange']).drop_duplicates('symbol')

@st.cache_data(ttl=300)
def prices(symbols, period='3mo'):
    return yf.download(list(symbols),period=period,interval='1d',group_by='ticker',auto_adjust=True,threads=True,progress=False,timeout=20)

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

@st.cache_data(ttl=3600,show_spinner=False)
def bt_history(symbol, period):
    g=yf.Ticker(symbol).history(period=period,auto_adjust=True,timeout=20)
    return g.dropna(subset=['Open','High','Low','Close','Volume']).sort_index()

def simulate(g, score, days, stop_pct, target_pct, cost, slip, mode, atr_mode, start, end):
    trades=[]; i=max(25,start); signals=0
    while i+days<end:
        a=analyze(g.iloc[:i+1])
        if not a or a['매집점수']<score or a['과열'] or a['분산의심'] or (mode=='초기 매집만' and not a['초기매집']):
            i+=1; continue
        signals+=1
        entry=float(g.Open.iloc[i+1])*(1+slip/100)
        if entry<=0: i+=1; continue
        distance=1.5*a['ATR'] if atr_mode else entry*stop_pct/100
        stop=entry-distance; target=entry+entry*target_pct/100
        if stop<=0 or distance<=0: i+=1; continue
        j=i+days; exit_price=float(g.Close.iloc[j]); reason='기간 종료'
        for k in range(i+1,i+days+1):
            o,h,l=map(float,[g.Open.iloc[k],g.High.iloc[k],g.Low.iloc[k]])
            if o<=stop: exit_price=o; reason='갭 손절'
            elif o>=target: exit_price=target; reason='익절'
            elif l<=stop: exit_price=stop; reason='손절'
            elif h>=target: exit_price=target; reason='익절'
            else: continue
            j=k; break
        r=100*(exit_price*(1-slip/100)/entry-1)-cost
        trades.append({'신호일':str(g.index[i].date()),'진입일':str(g.index[i+1].date()),'청산일':str(g.index[j].date()),'진입가':round(entry,4),'청산가':round(exit_price*(1-slip/100),4),'청산사유':reason,'수익률(%)':r})
        i=j
    return trades,signals

def bt_stats(trades):
    if not trades: return {'거래수':0,'승률(%)':None,'평균(%)':None,'누적(%)':None,'MDD(%)':None,'최대연속손실':None}
    r=np.array([t['수익률(%)'] for t in trades]); equity=np.r_[1.,np.cumprod(np.maximum(0,1+r/100))]; dd=1-equity/np.maximum.accumulate(equity)
    streak=longest=0
    for x in r:
        streak=streak+1 if x<0 else 0; longest=max(longest,streak)
    return {'거래수':len(r),'승률(%)':round(100*(r>0).mean(),2),'평균(%)':round(r.mean(),2),'누적(%)':round(100*(equity[-1]-1),2),'MDD(%)':round(100*dd.max(),2),'최대연속손실':longest}

def bt_panel(symbols, prefix):
    with st.form(prefix+'_form'):
        period=st.selectbox('검증 기간',['6mo','1y','2y'],index=1)
        score=st.slider('최소 매집 점수',50,95,70,5)
        mode=st.radio('매집 유형',['초기 매집만','전체 점수 충족 후보'],index=1)
        days=st.selectbox('최대 보유 거래일',[1,3,5],index=1)
        atr_mode=st.checkbox('ATR 1.5배 손절 사용')
        stop=st.slider('고정 손절 (%)',2,15,5)
        target=st.slider('익절 (%)',4,30,10)
        cost=st.number_input('왕복 거래비용 (%)',0.,5.,0.5,0.1)
        slip=st.number_input('편도 슬리피지 (%)',0.,5.,0.3,0.1)
        compare=st.checkbox('60·70·80점 비교 (앞 70% 구간)')
        run=st.form_submit_button('백테스트 실행')
    if run:
        output=[]; details=[]; comparisons=[]; errors=[]
        for symbol in symbols:
            try:
                g=bt_history(symbol,period)
                if len(g)<50: raise ValueError('일봉 데이터 부족')
                split=int(len(g)*.7)
                for label,start,end in [('앞 70% 검증',25,split),('뒤 30% 평가',split,len(g))]:
                    t,n=simulate(g,score,days,stop,target,cost,slip,mode,atr_mode,start,end)
                    output.append({'티커':symbol,'구간':label,'신호수':n,**bt_stats(t)})
                    details.extend({'티커':symbol,'구간':label,**x} for x in t)
                if compare:
                    for threshold in [60,70,80]:
                        t,n=simulate(g,threshold,days,stop,target,cost,slip,mode,atr_mode,25,split)
                        comparisons.append({'티커':symbol,'점수기준':threshold,**bt_stats(t)})
            except Exception as e: errors.append(symbol+': '+type(e).__name__+' '+str(e)[:100])
        st.session_state[prefix+'_result']=(output,details,comparisons,errors)
    if prefix+'_result' in st.session_state:
        output,details,comparisons,errors=st.session_state[prefix+'_result']
        if output:
            st.dataframe(pd.DataFrame(output),hide_index=True)
            if any(x['거래수']<20 for x in output): st.warning('일부 구간 거래 20건 미만: 승률 신뢰도 부족. 0건은 성과 미확인.')
        if comparisons: st.write('앞 70% 점수 비교'); st.dataframe(pd.DataFrame(comparisons),hide_index=True)
        if details:
            df=pd.DataFrame(details); st.dataframe(df,hide_index=True)
            st.download_button('백테스트 거래 CSV',df.to_csv(index=False).encode('utf-8-sig'),prefix+'.csv','text/csv',key=prefix+'_csv')
        for e in errors: st.warning(e)
    st.caption('다음 거래일 시가 진입, 같은 봉 손절·익절 동시 도달 시 손절 우선. MDD는 청산 기준, 누적은 종목별 전액 재투자 가정. SEC·뉴스·유동성 체결 미반영. 현재 상장 종목 선택에 따른 생존편향 및 반복 설정에 따른 과최적화 가능. ATR은 고정 손절 대신 적용.')

@st.cache_data(ttl=120,show_spinner=False)
def intraday(symbol, interval, session):
    g=yf.Ticker(symbol).history(period='5d',interval=interval,prepost=True,auto_adjust=True,timeout=15)
    if g.empty or g.index.tz is None: return None
    g=g.dropna(subset=['Close','High','Low','Volume']).sort_index().tz_convert('America/New_York')
    g=g.between_time('04:00','09:30',inclusive='left') if session=='프리마켓' else g.between_time('16:00','20:00',inclusive='left') if session=='애프터마켓' else g.between_time('09:30','16:00',inclusive='left')
    if g.empty: return None
    g=g[g.index+pd.Timedelta(minutes=int(interval[:-1]))<=pd.Timestamp.now(tz='UTC')]
    if g.empty: return None
    g=g[g.index.date==g.index[-1].date()]
    if g.Volume.sum()<=0: return None
    vw=(((g.High+g.Low+g.Close)/3)*g.Volume).sum()/g.Volume.sum()
    last=g.index[-1]; step=int(interval[:-1]); start=last.normalize()+pd.Timedelta(hours=4 if session=='프리마켓' else 16 if session=='애프터마켓' else 9,minutes=30 if session=='정규장' else 0)
    expected=max(1,int((last-start).total_seconds()/60/step)+1)
    prev=g.Volume.iloc[:-1].tail(10).mean()
    return {'기준':str(last),'한국시간':str(last.tz_convert('Asia/Seoul')),'주가':float(g.Close.iloc[-1]),'VWAP':float(vw),'봉수':len(g),'예상봉수':expected,'거래량배율':float(g.Volume.iloc[-1]/prev) if pd.notna(prev) and prev>0 else None,'구간등락률':float((g.Close.iloc[-1]/g.Open.iloc[0]-1)*100),'구간거래량':int(g.Volume.sum()),'경과분':max(0,int((pd.Timestamp.now(tz='UTC')-last).total_seconds()/60))}

NEWS_RULES=[('FDA·임상',r'FDA|clinical trial|phase [123]|topline'),('계약·수주',r'contract|award|purchase order'),('실적·가이던스',r'earnings|guidance|revenue'),('인수합병·제휴',r'acquisition|merger|partnership'),('제품·승인',r'launch|approval|clearance'),('자사주',r'buyback|repurchase')]
POS = r'beats? (?:estimates|expectations)|raises? guidance|FDA (?:approves|approval)|receives? (?:FDA )?(?:approval|clearance)|awarded|wins? (?:a |new )?contract|positive (?:topline|results)|successful trial|announces? (?:a )?buyback'
NEG = r'offering|dilution|reverse (?:stock )?split|bankruptcy|delisting|FDA rejection|fails? to meet|misses? estimates|cuts? guidance|clinical hold|terminat|loss widens'
@st.cache_data(ttl=900,show_spinner=False)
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

def news_score(rows):
    return max(0,min(100, sum((20 if r['경과시간']<=24 else 10 if r['경과시간']<=72 else 5) * (1 if r['판정']=='호재 후보' else -1 if r['판정']=='악재 후보' else 0) for r in rows)))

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

@st.cache_data(ttl=3600,show_spinner=False)
def market_cap(s):
    try:
        cap=yf.Ticker(s).fast_info['market_cap']
        if cap and np.isfinite(cap) and cap>0: return float(cap)
    except Exception: pass
    return None


@st.cache_data(ttl=1800,show_spinner=False)
def elite_fin(symbol):
    t=yf.Ticker(symbol); out={}
    for name,attr in [('재무상태','quarterly_balance_sheet'),('현금흐름','quarterly_cashflow')]:
        try:
            df=getattr(t,attr)
            if not df.empty: out[name]=df
        except Exception: pass
    try: out['내부자']=t.insider_transactions
    except Exception: pass
    try: out['기관']=t.institutional_holders
    except Exception: pass
    return out

def elite_technical(g):
    g=g.dropna(subset=['Open','High','Low','Close','Volume']).sort_index()
    if len(g)<25: return None
    c,h,l,v,o=[g[k] for k in ['Close','High','Low','Volume','Open']]
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,adjust=False,min_periods=14).mean(); loss=(-delta.clip(upper=0)).ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    rsi=100-100/(1+gain/loss.replace(0,np.nan)); rsi=rsi.mask((loss==0)&(gain>0),100).mask((loss==0)&(gain==0),50)
    ad=(((2*c-h-l)/(h-l).replace(0,np.nan)).fillna(0)*v).cumsum()
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1); atr=tr.ewm(alpha=1/10,adjust=False,min_periods=10).mean()
    upper=(h+l)/2+3*atr; lower=(h+l)/2-3*atr; trend=pd.Series(np.nan,index=g.index); direction=1
    for i in range(10,len(g)):
        if pd.notna(upper.iloc[i-1]):
            if not (upper.iloc[i]<upper.iloc[i-1] or c.iloc[i-1]>upper.iloc[i-1]): upper.iloc[i]=upper.iloc[i-1]
            if not (lower.iloc[i]>lower.iloc[i-1] or c.iloc[i-1]<lower.iloc[i-1]): lower.iloc[i]=lower.iloc[i-1]
            if direction==1 and c.iloc[i]<lower.iloc[i]: direction=-1
            elif direction==-1 and c.iloc[i]>upper.iloc[i]: direction=1
        trend.iloc[i]=lower.iloc[i] if direction==1 else upper.iloc[i]
    hi=float(h.tail(20).max()); lo=float(l.tail(20).min()); gaps=[]; blocks=[]
    for i in range(max(2,len(g)-20),len(g)):
        if l.iloc[i]>h.iloc[i-2]: gaps.append({'날짜':str(g.index[i].date()),'유형':'상승 FVG','하단':float(h.iloc[i-2]),'상단':float(l.iloc[i]),'이후 완전 메움':bool((l.iloc[i+1:]<=h.iloc[i-2]).any())})
        if h.iloc[i]<l.iloc[i-2]: gaps.append({'날짜':str(g.index[i].date()),'유형':'하락 FVG','하단':float(h.iloc[i]),'상단':float(l.iloc[i-2]),'이후 완전 메움':bool((h.iloc[i+1:]>=l.iloc[i-2]).any())})
        if c.iloc[i-1]<o.iloc[i-1] and c.iloc[i]>h.iloc[i-1] and c.iloc[i]-o.iloc[i]>atr.iloc[i]: blocks.append({'날짜':str(g.index[i-1].date()),'유형':'상승 OB 후보','하단':float(l.iloc[i-1]),'상단':float(h.iloc[i-1])})
    return {'RSI':float(rsi.iloc[-1]),'AD상승':bool(ad.iloc[-1]>ad.iloc[-6]),'슈퍼트렌드':direction,'선':float(trend.iloc[-1]),'피보나치':{str(x):round(hi-(hi-lo)*x,4) for x in [.236,.382,.5,.618,.786]},'FVG':gaps,'OB':blocks,'차트':pd.DataFrame({'종가':c,'슈퍼트렌드':trend})}

def elite_panel():
    st.header('🧭 ELITE 심층 분석 · 모의투자')
    st.caption('기존 검색과 별도로 원하는 종목을 심층 검사합니다. 데이터는 지연될 수 있습니다.')
    pool=st.session_state.get('rot_pool',{})
    if pool:
        ranked=sorted(pool.values(),key=lambda a:(a['초기매집'],a['매집점수']),reverse=True)[:20]
        st.dataframe(company_table(pd.DataFrame([{k:a.get(k) for k in ['티커','회사명','매집점수','단계','SEC상태','데이터날짜']} for a in ranked])),hide_index=True)
    symbol=st.text_input('심층 분석 티커',value='ACNT',key='elite_symbol').strip().upper()
    if st.button('차트·재무·수급 조회',key='elite_run'):
        if not re.fullmatch(r'[A-Z0-9.-]{1,12}',symbol): st.warning('티커 확인'); return
        try: st.session_state['elite_result']=(symbol,elite_technical(bt_history(symbol,'1y')),elite_fin(symbol))
        except Exception: st.warning('데이터 조회 실패')
    result=st.session_state.get('elite_result')
    if result and result[0]==symbol:
        _,a,f=result
        if a:
            st.metric('RSI(14)',round(a['RSI'],2)); st.write('A/D 5일 상승:',a['AD상승'],'슈퍼트렌드:', '상승' if a['슈퍼트렌드']==1 else '하락'); st.line_chart(a['차트'].tail(60)); st.write('20일 범위 피보나치',a['피보나치'])
            for k in ['FVG','OB']:
                st.write(k+' 후보 (규칙 기반)'); st.dataframe(pd.DataFrame(a[k]),hide_index=True) if a[k] else st.caption('탐지 없음')
        else: st.warning('차트 미확인')
        b=f.get('재무상태',pd.DataFrame()); cf=f.get('현금흐름',pd.DataFrame())
        def val(df,keys):
            for k in keys:
                if k in df.index and not df.empty and pd.notna(df.loc[k].iloc[0]): return float(df.loc[k].iloc[0])
            return None
        cash=val(b,['Cash And Cash Equivalents']); debt=val(b,['Total Debt']); ocf=val(cf,['Operating Cash Flow'])
        st.write('현금',money(cash),'총부채',money(debt),'최근 분기 영업현금흐름',money(ocf))
        st.write('단순 현금 소진 기간(개월)',round(cash/(-ocf)*3,1) if cash is not None and ocf is not None and ocf<0 else '산정 불가')
        st.caption('최근 제공 분기 기준. 현금흐름과 현금의 기준일이 다를 수 있으며 자금조달·투자·부채 만기 미반영.')
        for k in ['재무상태','현금흐름','내부자','기관']:
            with st.expander(k+' 원자료 (Yahoo, 지연 가능)'):
                d=f.get(k); st.dataframe(d) if isinstance(d,pd.DataFrame) and not d.empty else st.caption('미확인')
    st.subheader('가상 거래 기록 · 실제 주문 없음')
    with st.form('elite_paper'):
        side=st.radio('방향',['매수','매도'],horizontal=True); qty=st.number_input('수량',min_value=1,step=1); price=st.number_input('가상 체결가($)',min_value=.0001,value=1.,format='%.4f'); submit=st.form_submit_button('가상 체결 기록')
    ledger=st.session_state.setdefault('elite_ledger',[])
    if submit and re.fullmatch(r'[A-Z0-9.-]{1,12}',symbol):
        held=sum(x['수량']*(1 if x['방향']=='매수' else -1) for x in ledger if x['티커']==symbol)
        if side=='매도' and qty>held: st.warning('보유 수량 부족')
        else: ledger.append({'티커':symbol,'방향':side,'수량':qty,'가격':price,'현금변동':qty*price*(-1 if side=='매수' else 1),'시각':str(pd.Timestamp.now(tz='Asia/Seoul'))})
    if ledger:
        df=pd.DataFrame(ledger); display=df.copy(); display['가격']=display['가격'].map(money); display['현금변동']=display['현금변동'].map(money); st.dataframe(display,hide_index=True); st.download_button('가상 거래 CSV',df.to_csv(index=False).encode('utf-8-sig'),'paper.csv')
        st.caption('세션 기록만 저장. 수수료·미실현 손익·자동 체결 미반영.')
    st.subheader('포지션 위험 계산')
    capital=st.number_input('투입 가능 금액(원)',min_value=0,value=100000,step=10000); fx=st.number_input('적용 환율(원/$) 직접 입력',min_value=1.,value=float(FX or 1450.)); risk=st.slider('허용 손실 비율(%)',.5,5.,1.,.5); entry=st.number_input('진입가($)',min_value=.0001,value=1.,format='%.4f'); stop=st.number_input('손절가($)',min_value=.0001,value=.95,format='%.4f')
    if stop<entry:
        n=int(min(capital/fx/entry,capital*risk/100/fx/(entry-stop))); st.write('최대 수량:',n,'예상 손실(원):',round(n*(entry-stop)*fx),'2R 목표:',money(entry+2*(entry-stop),fx)); st.caption('수수료·갭·슬리피지 제외. 환율은 직접 확인 필요.')
    else: st.warning('손절가는 진입가보다 낮아야 합니다.')



@st.cache_data(ttl=60,show_spinner=False)
def live_bars(symbol):
    g=yf.Ticker(symbol).history(period='10d',interval='5m',prepost=True,auto_adjust=False,timeout=15)
    if g.empty or g.index.tz is None: return pd.DataFrame()
    g=g.tz_convert('America/New_York').sort_index().dropna(subset=['Open','High','Low','Close','Volume'])
    return g.between_time('04:00','20:00',inclusive='left').loc[lambda x:x.index+pd.Timedelta(minutes=5)<=pd.Timestamp.now(tz='UTC')]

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

def auto_paper_panel():
    st.header('🤖 자동 모의투자')
    st.caption('가상 투자금 10만원 · 실제 주문 없음 · SEC 미확인 후보도 실험에 포함')
    state=st.session_state.setdefault('v22_paper',{'cash':100000.,'positions':{},'log':[],'seen':{}})
    if 'v251_loaded' not in st.session_state:
        try:
            if storage_config():
                rows=cloud_state('GET')
                if rows: state=rows[0]['payload']; st.session_state['v22_paper']=state
            st.session_state['v251_loaded']=True
        except Exception: st.warning('자동 복구 실패 · 자동 저장 중지')
    report=st.session_state.get('report'); candidates={a['티커']:a for a in report[3]} if report else {}
    sessions=['프리마켓','정규장','애프터마켓']
    scan_n=300
    scope='전체 시장'
    low=0.0
    high=0.0
    batch_live=30
    auto=st.session_state.get('v37_auto_running',False)
    if st.button('■ 자동 모의매매 중지' if auto else '▶ 자동 모의매매 시작',type='primary',use_container_width=True,key='v37_toggle'):
        st.session_state['v37_auto_running']=not auto
        st.rerun()
    if auto: st.success('자동 모의매매 작동 중 · 10분마다 검사')
    else: st.info('자동 모의매매 대기 중')
    st.caption('전체 시장 자동 검색 · 앱 연결 및 해당 화면 유지 중에만 실행 · 독립 서버와 별도 계좌')
    @st.fragment(run_every=600 if auto else None)
    def panel():
        if auto:
            config=(scope,low,high)
            if st.session_state.get('v36_config')!=config:
                st.session_state['v251_pool']={}; state['scan_cursor']=0; st.session_state['v36_config']=config
            pool=st.session_state.setdefault('v251_pool',{})
            try:
                u=universe().sort_values('symbol').reset_index(drop=True); cursor=state.get('scan_cursor',0)%len(u); batch=u.iloc[cursor:cursor+scan_n]; now=pd.Timestamp.now(tz='America/New_York')
                parts=[]
                for j in range(0,len(batch),50):
                    parts.append(prices(tuple(batch.symbol.iloc[j:j+50])))
                data=pd.concat(parts,axis=1)
                state['v36_total']=len(u)
                for sym in batch.symbol:
                    try:
                        g=data[sym] if isinstance(data.columns,pd.MultiIndex) else data
                        a=analyze(g[g.index.date<now.date()]); pool.pop(sym,None)
                        if a and a['주가($)']>=low and (not high or a['주가($)']<=high) and a['평균거래대금($)']>=100000 and a['매집점수']>=60:
                            cap=market_cap(sym) if scope=='소형주' else None
                            if scope=='전체 시장' or (cap and cap<=300e6): pool[sym]=dict(a,티커=sym,회사명=str(batch.loc[batch.symbol==sym,'name'].iloc[0]),scan_at=time.time())
                    except Exception: continue
                state['scan_cursor']=(cursor+len(batch))%len(u)
                st.caption(f'자동 검색 {cursor+1}~{cursor+len(batch)} / {len(u)}')
            except Exception: st.warning('자동 검색 실패 · 기존 후보 사용')
            pool={k:v for k,v in pool.items() if time.time()-v['scan_at']<86400}
            pool=dict(sorted(pool.items(),key=lambda kv:kv[1]['매집점수'],reverse=True)[:500]); st.session_state['v251_pool']=pool
            candidates.clear(); candidates.update(pool)
            current=st.session_state.get('report')
            if current and scope=='전체 시장': candidates.update({a['티커']:a for a in current[3] if a['주가($)']>=low and (not high or a['주가($)']<=high)})
            ranked=sorted(candidates,key=lambda k:(not candidates[k].get('과열',False) and not candidates[k].get('분산의심',False),candidates[k]['매집점수']),reverse=True)[:100]
            held=list(state['positions']); priority=[k for k in ranked[:20] if k not in held]; rest=[k for k in ranked[20:] if k not in held]
            def rotate(items,key,n):
                if not items or n<=0: return []
                start=int(state.get(key,0))%len(items); n=min(n,len(items)); state[key]=(start+n)%len(items)
                return (items+items)[start:start+n]
            first=rotate(priority,'v35_priority_cursor',min(20,batch_live-1) if rest else batch_live)
            second=rotate(rest,'v35_rest_cursor',batch_live-len(first))
            symbols=list(dict.fromkeys(held+first+second))
            state['v35_counts']={'후보':min(len(candidates),500),'정밀 감시':len(ranked),'이번 검사':len(symbols)}
            now=pd.Timestamp.now(tz='America/New_York')
            name_map={k:v.get('회사명',k) for k,v in candidates.items()}
            state.setdefault('v35_names',{}).update({k:name_map.get(k,k) for k in symbols})
            rows=[]; marks=state.setdefault('marks',{})
            for sym in symbols:
                if session_label(now)=='장외' or now.weekday()>=5:
                    rows.append({'종목':sym,'판단 이유':'장외 시간 · 일봉 후보 갱신','조회가':'미확인'}); continue
                try:
                    g=live_bars(sym); sig=live_signal(g); reason=paper_step(state,sym,sig,candidates.get(sym),FX) if not sig or sig['session'] in sessions or sym in state['positions'] else '선택하지 않은 거래시간 · 대기'
                    if not sig:
                        reason='장외 시간 · 대기' if session_label(now)=='장외' or now.weekday()>=5 else '시세 없음' if g.empty else '거래량 또는 완료된 5분봉 부족'
                    if sig: marks[sym]=(sig['price'],sig['time'],FX)
                    rows.append({'종목':sym,'판단 이유':reason,'조회가':money(sig['price']) if sig else '미확인'})
                except Exception: rows.append({'종목':sym,'판단 이유':'조회 또는 계산 실패'})
            history=state.setdefault('v35_checks',{})
            for row in rows: history[row['종목']]=dict(row,검사시각=str(now))
            state['v35_checks']={k:v for k,v in history.items() if k in ranked or k in held}
            state['checks']=rows; state['checked_at']=str(pd.Timestamp.now(tz='Asia/Seoul'))
            if storage_config() and st.session_state.get('v251_loaded'):
                try: cloud_state('POST',{'id':'paper','payload':state}); st.success('자동 저장 성공')
                except Exception: st.warning('자동 저장 실패')
        marks=state.get('marks',{}); holdings=[]; values=[]
        for sym,pos in state['positions'].items():
            mark=marks.get(sym); value=mark[0]*.997*mark[2]*pos['qty']*.9975 if mark and mark[2] else None
            values.append(value)
            holdings.append({'종목':sym,'수량':pos['qty'],'매수가':money(pos['entry']),'손절':money(pos['stop']),'목표':money(pos['target']),'평가손익':f"{value-pos['cost']:+,.0f}원" if value is not None else '미확인','가격 기준':mark[1] if mark else '미확인'})
        total=state['cash']+sum(values) if all(v is not None for v in values) else None
        closed=[x['실현손익(원)'] for x in state['log'] if x['구분']=='가상 매도']
        st.metric('총 평가금액 (예상 청산 기준)',f'{total:,.0f}원' if total is not None else '미확인',f'{(total/100000-1)*100:+.2f}%' if total is not None else None)
        st.write(f"남은 현금: {state['cash']:,.0f}원 · 보유 {len(holdings)}종목")
        st.write(f'실현 손익: {sum(closed):+,.0f}원 · 청산 {len(closed)}건')
        st.write(f'승률: {100*sum(x>0 for x in closed)/len(closed):.1f}%' if closed else '승률: 아직 청산 거래 없음')
        if len(closed)<20: st.caption('표본 부족: 승률로 전략 성능을 판단하기 어렵습니다.')
        if state.get('checked_at'): st.caption('최근 검사: '+state['checked_at'])
        if state.get('v36_total'): st.caption(f"전체 시장 {state['v36_total']}종목 · 다음 검색 위치 {state.get('scan_cursor',0)+1}")
        if state.get('v35_counts'): st.write(' · '.join(f'{k} {v}개' for k,v in state['v35_counts'].items()))
        if state.get('checks'):
            view=st.radio('검사 결과',['이번 검사','누적 감시 결과'],horizontal=True,key='v35_view')
            rows=state['checks'] if view=='이번 검사' else list(state.get('v35_checks',{}).values())
            df=pd.DataFrame(rows)
            if not df.empty:
                df['종목']=[company_label(k,state.get('v35_names',{}).get(k,k)) for k in df['종목']]
                st.dataframe(df,hide_index=True)
        elif state.get("checked_at"): st.info("검색 완료 · 조건에 맞는 후보 없음")
        else: st.info("자동 모의매매 시작 버튼을 누르세요.")
        if holdings: st.dataframe(pd.DataFrame(holdings),hide_index=True)
        if state['log']:
            df=pd.DataFrame(state['log']); st.dataframe(df,hide_index=True); st.download_button('가상 거래 기록 저장',df.to_csv(index=False).encode('utf-8-sig'),'v23_paper.csv',key='v22_csv')
        st.caption('최근 조회 가격으로 평가하며 오래된 가격일 수 있습니다. 편도 슬리피지 0.3%, 비용 0.25% 가정. 일일 실현손실 2천원 도달 시 신규 매수 중지(미실현 손실 제외). 거래당 1천원은 목표 위험 예산이며 갭·지연으로 초과 가능. 실제 호가 및 봉 사이 체결 미반영.')
    panel()


def storage_config():
    try:
        return str(st.secrets['SUPABASE_URL']).rstrip('/'), str(st.secrets['SUPABASE_KEY'])
    except Exception: return None

def cloud_state(method, payload=None):
    cfg=storage_config()
    if not cfg: raise RuntimeError('저장소 설정 필요')
    url,key=cfg
    headers={'apikey':key,'Authorization':'Bearer '+key,'Content-Type':'application/json','Prefer':'resolution=merge-duplicates,return=minimal'}
    if key.startswith('sb_secret_'): headers.pop('Authorization',None)
    r=requests.request(method,url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.paper'} if method=='GET' else {'on_conflict':'id'},json=payload,timeout=15)
    if not r.ok: raise RuntimeError('저장소 HTTP '+str(r.status_code))
    return r.json() if method=='GET' else None

def extra_panel():
    if page=='⚡ 호재 찾기':
        st.header('급등 호재 후보')
        report=st.session_state.get('report'); names={a['티커']:a['회사명'] for a in report[3]} if report else {}
        raw=st.text_area('검사 티커 (최대 10개)',','.join(list(names)[:10]) or 'ACNT,AEYE')
        if st.button('호재 검색'):
            rows=[]; failures=[]
            for sym in list(dict.fromkeys(re.findall(r'[A-Z0-9.-]+',raw.upper())))[:10]:
                try:
                    news,status,ok=news_scan(sym,names.get(sym,sym))
                    if not ok: failures.append(sym)
                    rows.extend(dict(x,티커=sym) for x in news)
                except Exception: failures.append(sym)
            st.session_state['v24_news']=(rows,failures)
        rows,failures=st.session_state.get('v24_news',([],[]))
        for x in sorted(rows,key=lambda x:(x['판정']!='호재 후보',x['경과시간'])):
            st.write(x['티커']+' · '+x['판정']+' · '+x['제목']); st.caption(x['날짜']+' · '+x['출처'])
            if x['주소'].startswith('https://'): st.markdown('[기사 원문]('+x['주소']+')')
        if failures: st.warning('조회 미확인: '+', '.join(failures))
        st.caption('검색 후보 및 직접 입력 종목 대상. 제목 기반이며 공식 발표 검증이나 전 시장 실시간 뉴스 검색은 아님.')
    elif page=='🛡️ 희석 정밀 확인':
        st.header('희석 위험 확인')
        sym=st.text_input('티커','ACNT').strip().upper()
        if st.button('공시 검사'):
            if not api_key(): st.warning('SEC_API_KEY 설정 필요')
            elif re.fullmatch(r'[A-Z0-9.-]{1,12}',sym):
                with st.spinner('공시 조회 중'):
                    st.session_state['v24_sec']=(sym,sec_scan(sym,api_key(),3),float_data(sym))
        result=st.session_state.get('v24_sec')
        if result and result[0]==sym:
            _,sec,(f,n)=result
            st.write('상태:',sec['상태'],'위험 문구 점수:',sec['위험점수']); st.write('발행주식 수:',n,'유통주식 수:',f)
            for e in sec['오류']: st.warning(e)
            for x in sec['공시']:
                st.write(x['날짜'],x['유형'],x['탐지']); st.markdown('[공시 원문]('+x['주소']+')')
        st.subheader('공시에서 확인한 추가 발행 수량 계산')
        n=st.number_input('현재 발행주식 수',min_value=0,step=1); extra=st.number_input('추가 발행 가능 주식 수 (직접 확인)',min_value=0,step=1)
        if n>0: st.write(f'발행주식 증가율: {100*extra/n:.2f}% · 기존 지분 희석률: {100*extra/(n+extra):.2f}%')
        st.caption('실제 발행 가능 수량은 자동 확정하지 않습니다. 중복 등록·행사 조건·잔여 한도는 원문 확인 필요.')
    else:
        st.header('저장 및 서버 설정')
        st.write('외부 저장소:', '설정 있음' if storage_config() else '미설정')
        st.caption('개인 전용 비공개 앱에서만 사용. 여러 세션 동시 저장 금지. 서버 감시는 별도 배포 필요.')
        if st.button('저장소 연결 확인'):
            try: cloud_state('GET'); st.success('읽기 연결 성공')
            except Exception as e: st.error(str(e))
        if st.button('현재 모의투자 기록 저장'):
            try:
                state=st.session_state.get('v22_paper')
                if state is None: st.warning('먼저 모의투자 화면을 여세요.')
                else: cloud_state('POST',{'id':'paper','payload':state}); st.success('저장 성공')
            except Exception as e: st.error(str(e))
        if st.button('저장 기록 불러오기 (현재 기록 교체)'):
            try:
                rows=cloud_state('GET')
                if rows: st.session_state['v22_paper']=rows[0]['payload']; st.success('불러오기 성공')
                else: st.info('저장 기록 없음')
            except Exception as e: st.error(str(e))
        st.code('create table public.scanner_state (id text primary key, payload jsonb not null);\nalter table public.scanner_state enable row level security;',language='sql')
        st.caption('Supabase SQL Editor에서 1회 실행. 서버 전용 service_role 키는 Secrets에만 저장. 공개 앱에는 연결하지 마세요.')
        st.code('SUPABASE_URL = "https://YOUR_PROJECT.supabase.co"\nSUPABASE_KEY = "YOUR_SERVER_KEY"',language='toml')
        st.subheader('독립 서버 상태 (읽기 전용)')
        if st.button('서버 기록 조회'):
            try:
                url,key=storage_config()
                headers={'apikey':key}
                if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
                r=requests.get(url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.server_v25'},timeout=15)
                r.raise_for_status(); rows=r.json()
                if not rows: st.info('서버 실행 기록 없음')
                else:
                    s=rows[0]['payload']; st.write('최근 서버 실행:',s.get('heartbeat')); st.write('거래시간:',s.get('session', '미확인')); st.write('검색 위치:',s.get('cursor')); st.write('가상 현금:',s.get('cash'))
                    st.dataframe(company_table(pd.DataFrame(list(s.get('candidates',{}).values()))))
                    st.dataframe(pd.DataFrame(s.get('checks',[])))
                    st.dataframe(pd.DataFrame(s.get('log',[])))
            except Exception: st.error('서버 기록 조회 실패')
        st.caption('독립 서버는 GitHub Actions 별도 설정 필요. 실행 간격은 보장되지 않으며 기존 모의계좌와 분리됩니다.')

if page=='🚀 급등 전조':
    st.subheader('🚀 급등 전조 · 서버 모의투자')
    st.caption('독립 서버 계좌 · 실제 주문 없음')
    if st.button('새로고침',key='v29_refresh'): st.rerun()
    try:
        url,key=storage_config()
        headers={'apikey':key}
        if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
        r=requests.get(url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.server_v25'},timeout=15)
        r.raise_for_status(); rows=r.json(); state=rows[0]['payload'] if rows else {}
    except Exception:
        st.error('서버 기록 조회 실패 · 저장 설정 확인'); st.stop()
    stamp=state.get('heartbeat')
    st.caption(f"{state.get('session','미확인')} · 최근 실행: {pd.Timestamp(stamp).tz_convert('Asia/Seoul').strftime('%m/%d %H:%M:%S') if stamp else '없음'} (한국시간)")
    if stamp and (pd.Timestamp.now(tz='UTC')-pd.Timestamp(stamp)).total_seconds()>1200: st.warning('최근 실행 후 20분 이상 경과')
    pnl=sum(x.get('실현손익(원)') or 0 for x in state.get('log',[]))
    st.write(f"**현금 {state.get('cash',0):,.0f}원 · 보유 {len(state.get('positions',{}))}종목 · 실현손익 {pnl:+,.0f}원**")
    tab=st.radio('보기',['탐지 후보','보유·매매 기록','검사 결과'],horizontal=True,key='v29_view')
    if tab=='탐지 후보':
        candidates=sorted(state.get('candidates',{}).values(),key=lambda a:a.get('급등전조점수') if a.get('급등전조점수') is not None else -1,reverse=True)
        if not candidates: st.info('서버 검색 결과 대기 중')
        for a in candidates:
            sig=a.get('급등전조') or {}; score=a.get('급등전조점수'); label=f'{score}점' if score is not None else '미검사'
            with st.expander(f"{a.get('티커')} · {company_label(a.get('티커'),a.get('회사명'))} · {label}"):
                st.write(a.get('단계','관찰'), '·', money(sig.get('price',a.get('주가($)'))))
                st.caption('신호 시각: '+str(sig.get('time','없음')))
                st.write(', '.join(sig.get('reasons',[])) or '장중 신호 미확인')
                st.write('돌파 기준:',money(sig.get('resistance')),'손절 기준:',money(sig.get('stop')))
                st.caption('SEC: '+str((a.get('SEC') or {}).get('상태','미검사')))
                if advanced: st.json(sig)
    elif tab=='보유·매매 기록':
        st.dataframe(pd.DataFrame.from_dict(state.get('positions',{}),orient='index'))
        st.dataframe(pd.DataFrame(state.get('log',[])[::-1]))
    else:
        st.dataframe(pd.DataFrame(state.get('checks',[])))
        st.caption(f"검색 위치: {state.get('cursor',0)} / {state.get('universe_size','미확인')}")
    st.caption('점수는 상승 확률이 아닙니다. 시세 지연 및 SEC 미검증 가능성이 있습니다. 기존 앱 모의계좌와 별도입니다.')
    st.stop()

if page in ('⚡ 호재 찾기','🛡️ 희석 정밀 확인','💾 저장·서버 설정'):
    extra_panel()
    st.stop()

if page=='🤖 자동 모의투자':
    auto_paper_panel()
    st.stop()
if page=='🧭 상세 분석·모의투자':
    elite_panel()
    st.stop()
if page=='🔔 자동 감시':



    # V9: session-scoped watch, no automatic orders.
    st.subheader('🔔 자동 매집 감시 V29 EASY')
    st.caption('앱이 열린 연결에서만 작동합니다. 일봉 점수는 장중 실시간 신호가 아닙니다. 감시 이력은 현재 세션에만 보관됩니다.')
    prior_report=st.session_state.get('report')
    if st.button('최근 검색 후보를 감시 목록에 추가'):
        old=st.session_state.get('watch_symbols','')
        extra=','.join(a['티커'] for a in prior_report[3]) if prior_report else ''
        st.session_state['watch_symbols']=','.join(dict.fromkeys(x for x in (old+','+extra).split(',') if x))
    watch_text=st.text_area('감시 티커 (최대 10개)',value='PDYN,CAPR,APRE,BTAI,NNOX',key='watch_symbols')
    watch_symbols=tuple(dict.fromkeys(x for x in re.split(r'[,\s]+',watch_text.upper()) if re.fullmatch(r'[A-Z0-9.-]+',x)))[:10]
    watch_minutes=st.radio('자동 감시 간격 (분)',[5,15,30],horizontal=True)
    watch_session=st.radio('감시 시장',['정규장','프리마켓','애프터마켓'],horizontal=True,key='watch_market')
    watch_auto=st.checkbox('자동 감시 시작',value=False)
    watch_telegram=st.checkbox('텔레그램 신호 전송 (Secrets 설정 필요)',value=False)

    @st.fragment(run_every=watch_minutes*60 if watch_auto else None)
    def watch_panel():
        manual_run=st.button('지금 감시 실행',key='watch_now')
        cfg=(watch_symbols,watch_session,watch_minutes)
        if st.session_state.get('watch_cfg')!=cfg:
            st.session_state['watch_cfg']=cfg
            st.session_state['watch_prev']={}
            st.session_state['watch_last']=0
            st.session_state['watch_rows']=[]
        due=time.time()-st.session_state.get('watch_last',0)>=watch_minutes*60
        if (manual_run or (watch_auto and due)) and watch_symbols:
            st.session_state['watch_last']=time.time()
            previous=st.session_state.setdefault('watch_prev',{})
            history=st.session_state.setdefault('watch_history',[])
            rows=[]; alerts=[]
            try: data=prices(watch_symbols)
            except Exception: data=pd.DataFrame()
            for sym in watch_symbols:
                try:
                    g=data[sym] if isinstance(data.columns,pd.MultiIndex) else data
                    g=g[g.index.date<pd.Timestamp.now(tz='America/New_York').date()] if pd.Timestamp.now(tz='America/New_York').hour<16 else g
                    a=analyze(g)
                    if a is None: raise ValueError('일봉 부족')
                    intr=intraday(sym,'5m',watch_session)
                    fresh=bool(intr and intr['경과분']<=20 and intr['봉수']>=2)
                    above=bool(fresh and intr['주가']>intr['VWAP']) if fresh else None
                    breakout=bool(fresh and intr['주가']>a['박스상단']) if fresh else None
                    old=previous.get(sym); signals=[]
                    if old:
                        if a['매집점수']>=75 and old['score']<75: signals.append('매집 75점 신규 진입')
                        if a['매집점수']-old['score']>=10: signals.append('매집 점수 10점 이상 상승')
                        if a['분산의심'] and not old['dist']: signals.append('분산 위험 증가')
                        if above is True and old['above'] is False: signals.append('VWAP 상향 돌파 관찰')
                        if breakout is True and old['breakout'] is False: signals.append('박스 상단 돌파 관찰')
                    previous[sym]={'score':a['매집점수'],'dist':a['분산의심'],'above':above,'breakout':breakout}
                    row={'티커':sym,'매집점수':a['매집점수'],'일봉기준':a['데이터날짜'],'장중주가':round(intr['주가'],4) if fresh else None,'VWAP상회':above,'신호':', '.join(signals) or ('기준 저장' if not old else '변화 없음'),'장중상태':'최근 봉' if fresh else '지연·미확인'}
                    rows.append(row)
                    if signals:
                        event={'한국시간':str(pd.Timestamp.now(tz='Asia/Seoul')),**row}; history.append(event); alerts.append(sym+': '+row['신호'])
                except Exception: rows.append({'티커':sym,'신호':'조회 실패'})
            st.session_state['watch_rows']=rows
            st.session_state['watch_history']=history[-500:]
            if alerts and watch_telegram:
                try:
                    token=st.secrets['TELEGRAM_BOT_TOKEN']; chat=st.secrets['TELEGRAM_CHAT_ID']
                    response=requests.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':'V10 감시 신호 (매수 지시 아님)\n'+'\n'.join(alerts)},timeout=10)
                    st.session_state['watch_delivery']='전송 성공' if response.ok and response.json().get('ok') else '전송 실패'
                except Exception: st.session_state['watch_delivery']='전송 실패 · Secrets 확인'
        last=st.session_state.get('watch_last',0)
        if last: st.caption('최근 감시 시각: '+str(pd.Timestamp(last,unit='s',tz='UTC').tz_convert('Asia/Seoul')))
        if st.session_state.get('watch_rows'): st.dataframe(pd.DataFrame(st.session_state['watch_rows']),hide_index=True)
        if st.session_state.get('watch_delivery'): st.caption(st.session_state['watch_delivery'])
        history=st.session_state.get('watch_history',[])
        if history:
            st.write('최근 변화 신호'); st.dataframe(pd.DataFrame(history[-30:]),hide_index=True)
            st.download_button('감시 이력 CSV',pd.DataFrame(history).to_csv(index=False).encode('utf-8-sig'),'watch_history.csv','text/csv')
        st.caption('최초 조회는 비교 기준만 저장합니다. 감시 중 SEC·뉴스 자동 재검사는 하지 않습니다. 지연 봉은 돌파 판단에서 제외합니다.')
    watch_panel()
    st.divider()

    # V10: bounded rotating universe scanner; separate from personal watch.
    st.subheader('🌐 미국 소형주 순환 자동 검색 V29 EASY')
    st.caption('한 번에 일부 종목을 검사하고 다음 구간으로 이동합니다. 앱 연결 중에만 실행됩니다. 일봉은 최근 완료 거래일 기준으로 제한합니다.')
    rot_n=st.selectbox('회차별 검색 종목 수',[20,50,100,200,300],index=1,key='rot_n')
    rot_min=st.radio('순환 간격(분)',[5,15,30],index=1,horizontal=True,key='rot_min')
    rot_auto=st.checkbox('시장 순환 자동 감시 시작',key='rot_auto')
    rot_news=st.checkbox('상위 3개 뉴스 자동 조회',value=True,key='rot_news')
    rot_sec=st.checkbox('상위 1개 SEC 자동 조회 (무료 한도 주의)',key='rot_sec')
    rot_tg=st.checkbox('신규 후보 텔레그램 알림',key='rot_tg')

    @st.fragment(run_every=rot_min*60 if rot_auto else None)
    def rotation_panel():
        run=st.button('지금 다음 구간 검색',key='rot_run')
        if st.button('순환 기록 초기화',key='rot_reset'):
            for k in ['rot_cursor','rot_pool','rot_last','rot_stats','rot_seen','rot_log']:
                st.session_state.pop(k,None)
            return
        if run or (rot_auto and time.time()-st.session_state.get('rot_last',0)>=rot_min*60):
            st.session_state['rot_last']=time.time()
            try:
                u=universe().sort_values('symbol').reset_index(drop=True)
                if u.empty: raise ValueError('종목 목록 없음')
                cursor=st.session_state.get('rot_cursor',0)%len(u)
                chunk=u.iloc[cursor:cursor+rot_n]
                names=dict(zip(chunk.symbol,chunk.name)); syms=tuple(names)
                data=prices(syms)
                pool=st.session_state.setdefault('rot_pool',{})
                now=pd.Timestamp.now(tz='America/New_York')
                ok=0; failures=[]; fresh_candidates=[]
                for s in syms:
                    try:
                        g=data[s] if isinstance(data.columns,pd.MultiIndex) else data
                        if now.hour<16: g=g[g.index.date<now.date()]
                        a=analyze(g)
                        if a is None: raise ValueError('일봉 부족')
                        ok+=1; pool.pop(s,None)
                        if not (.1<=a['주가($)']<=20 and a['평균거래대금($)']>=100000 and a['매집점수']>=60 and not a['과열'] and not a['분산의심']): continue
                        cap=market_cap(s)
                        if cap is None or cap>300e6: continue
                        a.update({'티커':s,'회사명':names[s],'시가총액($)':cap,'검색시각':time.time()})
                        fresh_candidates.append(a)
                    except Exception: failures.append(s)
                fresh_candidates.sort(key=lambda a:(a['초기매집'],a['매집점수']),reverse=True)
                alerts=[]; seen=st.session_state.setdefault('rot_seen',{})
                for i,a in enumerate(fresh_candidates):
                    s=a['티커']; risk=None; ns=None; intr=None; status='미검사'
                    if i<3:
                        try: intr=intraday(s,'5m','프리마켓')
                        except Exception: pass
                        if rot_news:
                            try:
                                d=news_scan(s,a['회사명']); ns=news_score(d[0]) if d[2] else None
                            except Exception: pass
                    if i==0 and rot_sec and api_key():
                        sec=sec_scan(s,api_key(),1); risk=sec['위험점수']; status=sec['상태']
                    a.update({'뉴스점수':ns,'SEC상태':status,'희석신호':risk,'프리마켓등락률':intr['구간등락률'] if intr and intr['경과분']<=20 else None,'프리마켓거래량':intr['구간거래량'] if intr and intr['경과분']<=20 else None})
                    pool[s]=a
                    if a['초기매집'] and a['매집점수']>=75 and seen.get(s)!=a['데이터날짜']:
                        seen[s]=a['데이터날짜']; alerts.append(f"{s} {a['회사명']}: {a['매집점수']}점 / SEC {status}")
                st.session_state['rot_pool']={s:a for s,a in pool.items() if time.time()-a['검색시각']<86400}
                st.session_state['rot_cursor']=(cursor+len(chunk))%len(u)
                st.session_state['rot_stats']=f'이번 구간 {cursor+1}~{cursor+len(chunk)} / {len(u)}종목 · 성공 {ok} · 실패 {len(failures)} · 다음 {st.session_state["rot_cursor"]+1}번'
                if alerts:
                    st.session_state['rot_log']=(st.session_state.get('rot_log',[])+alerts)[-100:]
                    if rot_tg:
                        try:
                            r=requests.post(f'https://api.telegram.org/bot{st.secrets["TELEGRAM_BOT_TOKEN"]}/sendMessage',json={'chat_id':st.secrets['TELEGRAM_CHAT_ID'],'text':'V20 신규 관찰 후보 (매수 지시 아님)\n'+'\n'.join(alerts)},timeout=10)
                            st.caption('텔레그램 전송 성공' if r.ok and r.json().get('ok') else '텔레그램 전송 실패')
                        except Exception: st.warning('텔레그램 설정 또는 연결 확인 필요')
            except Exception: st.error('순환 검색 실패: 종목 목록 또는 시세 연결 확인 필요')
        st.caption(st.session_state.get('rot_stats','아직 검색하지 않았습니다.'))
        pool=st.session_state.get('rot_pool',{})
        rows=sorted(pool.values(),key=lambda a:(not (a['희석신호'] is not None and a['희석신호']>=60),a['초기매집'],a['매집점수']),reverse=True)
        if rows:
            cols=['티커','회사명','매집점수','단계','주가($)','데이터날짜','시가총액($)','뉴스점수','SEC상태','희석신호','프리마켓등락률','프리마켓거래량']
            table=pd.DataFrame(rows)[cols]
            display=company_table(table)
            for col in ['주가($)','시가총액($)']:
                display[col]=display[col].map(money)
            st.dataframe(display.rename(columns={'주가($)':'주가','시가총액($)':'시가총액'}),hide_index=True)
            st.download_button('순환 후보 CSV',table.to_csv(index=False).encode('utf-8-sig'),'rotation.csv','text/csv')
        if st.session_state.get('rot_log'): st.write(st.session_state['rot_log'][-10:])
        st.caption('기본 필터: $0.10~20, 시총 3억 달러 이하(미확인 제외), 평균 거래대금 $10만 이상, 60점 이상. SEC 미검사는 안전 판정이 아닙니다. 프리마켓 거래량은 누적량이며 동시간대 상대거래량이 아닙니다.')
    rotation_panel()
    st.divider()
    st.stop()

st.subheader('🔍 매집 종목 찾기')
price_band=st.selectbox('원화 주가 구간',['전체','직접 입력($)','100원 미만','100~500원','500~1,000원','1,000~3,000원','3,000~5,000원','5,000~10,000원','10,000원 이상'])
kind=st.selectbox('매집 유형',['전체','초기 매집','장기 매집','조용한 매집','강력한 매집','급등 직전','돌파 초기','재매집','분산 의심'])
st.caption('급등 직전은 박스권 상단 접근 신호이며 실제 급등을 보장하지 않습니다.')
with st.expander('세부 검색 설정 (선택 사항)', expanded=False):
    st.subheader('⚙️ 검색 설정')
    mode=st.radio('검색 방식',['미국 시장 자동 검색','관심 종목 직접 입력'])
    if mode=='미국 시장 자동 검색':
        count=st.selectbox('한 번에 검색할 종목 수',[50,100,200,300,500],index=3)
        st.caption('검색할 때마다 다음 구간으로 자동 이동합니다.')
    else: manual=st.text_area('티커 입력','PDYN,CAPR,APRE,BTAI,NNOX')
    exchange=st.selectbox('거래소',['전체','NASDAQ','NYSE','NYSE American'])
    cap_band=st.selectbox('시가총액 구간 (달러)',['전체','5천만 미만','5천만~3억','3억~20억','20억~100억','100억 이상'],index=0)
    float_band=st.selectbox('유통주식 수',['전체','100만 미만','100만~500만','500만~1,000만','1,000만~5,000만','5,000만 이상'])
    sector=st.selectbox('업종',['전체','Technology','Healthcare','Industrials','Energy','Financial Services','Consumer Cyclical','Consumer Defensive','Basic Materials','Communication Services','Utilities','Real Estate'])
    days=st.selectbox('수급 확인 기간 (거래일)',['전체',3,5,10,20,60])
    min_rvol=st.selectbox('최소 상대 거래량',[0.,1.5,2.,3.,5.,10.])
    st.caption('기간은 해당 거래일 동안 OBV 증가 및 순자금 유입 여부를 검사합니다. 유형은 가격·거래량 기반 추정입니다.')
    score=st.slider('최소 매집 점수',0,100,60,5)
    lo=st.number_input('최소 주가($)',min_value=.01,value=.10)
    hi=st.number_input('최대 주가($)',min_value=.01,value=20.)
    turnover=st.number_input('최소 평균 일거래대금($)',min_value=0,value=100000,step=50000)
    unknown_cap=st.checkbox('시가총액 미확인 종목 포함',value=True)
    early_only=st.checkbox('초기 매집 후보만 표시',value=False)
    exclude_hot=st.checkbox('급등 과열 종목 제외',value=True)
    exclude_dist=st.checkbox('분산 의심 종목 제외',value=kind!='분산 의심',key='v34_dist_'+kind)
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
                d=query_filings('AAPL',key,(datetime.now(timezone.utc).date()-pd.Timedelta(days=90)).isoformat(),key_id=hashlib.sha256(key.encode()).hexdigest())
                st.success(f"SEC API 연결 성공: {len(d['filings'])}건 응답")
            except Exception as e: st.error(str(e))
if st.button('🔍 종목 찾기', type='primary', use_container_width=True):
    st.session_state.pop('report',None)
    for k in list(st.session_state):
        if k.startswith('news_') and k.endswith('_data'): del st.session_state[k]
    if price_band not in ['직접 입력($)','전체'] and not FX: st.error('원화 검색에는 환율이 필요합니다.'); st.stop()
    if price_band=='전체': lo,hi=0,float('inf')
    elif price_band!='직접 입력($)':
        lo,hi=[(0,100),(100,500),(500,1000),(1000,3000),(3000,5000),(5000,10000),(10000,float('inf'))][['100원 미만','100~500원','500~1,000원','1,000~3,000원','3,000~5,000원','5,000~10,000원','10,000원 이상'].index(price_band)]
        lo,hi=lo/FX,hi/FX
    if lo>hi: st.error('최소 가격이 최대 가격보다 높습니다.'); st.stop()
    if use_sec and not key: st.warning('SEC 키 미등록: 시세 검색만 진행하며 희석 위험은 미확인입니다.'); use_sec=False
    try:
        if mode=='미국 시장 자동 검색':
            u=universe(); u=u if exchange=='전체' else u[u.exchange==exchange]
            cursor_key='v38_cursor_'+exchange
            total=len(u)
            offset=int(st.session_state.get(cursor_key,0)) % max(1,total)
            u=u.iloc[offset:offset+count]; names=dict(zip(u.symbol,u.name))
            st.session_state[cursor_key]=(offset+len(u)) % max(1,total)
            st.session_state['v38_range']=f'전체 {total:,}개 중 {offset+1:,}~{offset+len(u):,}번째 검색 · 다음 검색은 다음 구간' if total else '종목 없음'
        else: names={s:s for s in re.split(r'[,\s]+',manual.upper()) if re.fullmatch(r'[A-Z0-9.-]+',s)}
    except Exception as e: st.error(f'종목 목록 실패: {e}'); st.stop()
    if mode!='미국 시장 자동 검색' and exchange!='전체':
        u=universe(); allowed=set(u.loc[u.exchange==exchange,'symbol']); names={k:v for k,v in names.items() if k in allowed}
    symbols=list(names)[:500]
    if not symbols: st.warning('검색할 종목이 없습니다.'); st.stop()
    progress=st.progress(0); candidates=[]; failed=[]; success=0
    for start in range(0,len(symbols),20):
        chunk=symbols[start:start+20]
        try: data=prices(tuple(chunk), '6mo' if days==60 or kind in ['전체','장기 매집'] else '3mo')
        except Exception: data=pd.DataFrame()
        for s in chunk:
            try:
                if data.empty: raise ValueError('데이터 없음')
                g=data[s] if isinstance(data.columns,pd.MultiIndex) else data
                g=g[g.index.date<pd.Timestamp.now(tz='America/New_York').date()] if pd.Timestamp.now(tz='America/New_York').hour<16 else g
                a=analyze(g)
                if a is None: raise ValueError('데이터 부족')
                success+=1
                if (early_only and not a['초기매집']) or (exclude_hot and a['과열']): continue
                if not lo<=a['주가($)']<=hi or a['매집점수']<score or a['평균거래대금($)']<turnover or (exclude_dist and a['분산의심']): continue
                if a['RVOL']<min_rvol: continue
                g=g.dropna(subset=['Close','High','Low','Volume']).sort_index()
                c,h,l,v=[g[k] for k in ['Close','High','Low','Volume']]
                def flow(n):
                    if len(g)<n+1: return False
                    ob=(np.sign(c.diff())*v).tail(n).sum()
                    mf=(((2*c-h-l)/(h-l).replace(0,np.nan)).fillna(0)*v).tail(n).sum()
                    return ob>0 and mf>0
                if days!='전체' and not flow(days): continue
                tags={'초기 매집':a['초기매집'],'장기 매집':flow(60),'조용한 매집':a['초기매집'] and a['RVOL']<1.5,'강력한 매집':a['매집점수']>=85 and a['CMF']>.1,'급등 직전':a['초기매집'] and .95*a['박스상단']<=c.iloc[-1]<=a['박스상단'],'돌파 초기':a['단계']=='돌파 후보','재매집':len(c)>=21 and c.iloc[-6]>c.iloc[-21]*1.1 and -.1<=a['5일등락률(%)']/100<=0 and a['하락거래량약세'] and flow(5),'분산 의심':a['분산의심']}
                if kind!='전체' and not tags[kind]: continue
                a['매집 유형']=', '.join(k for k,vv in tags.items() if vv) or '추세 관찰'
                a.update({'티커':s,'회사명':names[s]}); candidates.append(a)
            except Exception: failed.append(s)
        progress.progress(min(1.,(start+len(chunk))/len(symbols)))
    candidates.sort(key=lambda a:(a['매집점수'],a['RVOL']),reverse=True)
    results=[]; checked=0; diagnostics=[]; cik_blocked=None
    with st.spinner('시가총액 및 SEC 확인 중...'):
        for a in candidates:
            s=a['티커']; cap=market_cap(s)
            bands={'5천만 미만':(0,50e6),'5천만~3억':(50e6,300e6),'3억~20억':(300e6,2e9),'20억~100억':(2e9,10e9),'100억 이상':(10e9,float('inf'))}
            if cap_band!='전체':
                low,high=bands[cap_band]
                if cap is None or not low<=cap<high: continue
            elif cap is None and not unknown_cap: continue
            if float_band!='전체':
                f,_=float_data(s)
                low,high=[(0,1e6),(1e6,5e6),(5e6,10e6),(10e6,50e6),(50e6,float('inf'))][['100만 미만','100만~500만','500만~1,000만','1,000만~5,000만','5,000만 이상'].index(float_band)]
                if not f or not low<=f<high: continue
            if sector!='전체':
                try:
                    if yf.Ticker(s).info.get('sector')!=sector: continue
                except Exception: continue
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
    st.caption(st.session_state.get('v38_range','직접 입력 종목 검색') if mode=='미국 시장 자동 검색' else '직접 입력 종목 검색')
    st.caption(f'{attempted}개 검색 · {success}개 조회 성공')
    st.metric('발견한 매집 후보',len(results))
    with st.expander('검색 진단 결과'):
        st.write('주가 조회 실패:',', '.join(failed) or '없음')
        st.dataframe(pd.DataFrame(diagnostics))
    st.subheader('🏆 매집 후보 순위')
    if not results: st.warning('조건에 맞는 후보가 없습니다.')
    if advanced: st.caption('뉴스 통합 점수: 매집 80% + 제목 기반 뉴스 20%. 미조회 종목은 별도 표시. 뉴스 진위 및 종목 관련성은 원문 확인 필요.')
    if st.button('전체 후보 뉴스 조회 및 통합 순위'):
        with st.spinner('후보별 뉴스 수집 중...'):
            for a in results:
                st.session_state['news_'+a['티커']+'_data']=news_scan(a['티커'],a['회사명'])
    def combined(a):
        d=st.session_state.get('news_'+a['티커']+'_data')
        return round(.8*a['매집점수']+.2*news_score(d[0]),1) if d and d[2] else None
    order=st.radio('정렬 기준',['매집 점수','뉴스 통합 점수'],horizontal=True)
    if order=='뉴스 통합 점수':
        results=sorted(results,key=lambda a:(combined(a) is not None,combined(a) or 0,a['매집점수']),reverse=True)
    with st.expander('여러 종목 백테스트 (최대 10개)'):
        choices=st.multiselect('검증 종목',[a['티커'] for a in results],max_selections=10)
        if choices: bt_panel(choices,'multi_bt_'+ '_'.join(choices))
    export=[]
    for i,a in enumerate(results,1):
        sec=a['SEC']; risk=sec['위험점수']; cap=a['시가총액($)']
        with st.container(border=True):
            st.subheader(f"{i}. {a['티커']} | {a['매집점수']}점")
            st.caption(company_label(a['티커'],a['회사명']))
            st.write('매집 유형:',a.get('매집 유형',a['단계']))
            st.markdown(f"**조회 주가: {money(a['주가($)'])}**")
            if a['과열'] or a['분산의심'] or (risk is not None and risk>=60): st.error('🔴 진입 주의 · 위험 신호')
            elif a['초기매집'] and a['매집점수']>=75: st.info('🔵 초기 매집 관찰 · 매수 확정 아님')
            else: st.warning('🟡 매수 대기 · 추가 확인 필요')
            st.write('**희석 검증:**', '미확인 · 원문 확인 필요' if risk is None else f'키워드 위험 신호 {risk}점 · 원문 확인 필요')
            if a['관찰가'] is not None:
                st.write('**매수 관찰가:** '+money(a['관찰가']))
                st.write('**손절 기준:** '+money(a['손절가']))
                st.write('**목표가:** '+money(a['목표가']))
                st.caption('계산 예시이며 실제 주문 가격이 아닙니다.')
            st.write('**쉽게 보는 수급:**', '매수 우세 신호' if a['CMF']>.05 else '자금 유입 신호 약함 또는 혼재')
            st.caption('데이터 기준: '+a['데이터날짜'])
            st.write(f"거래량: 평소보다 {abs(a['RVOL']-1)*100:.0f}% {'많음' if a['RVOL']>=1 else '적음'}")
            st.progress(a['매집점수']/100)
            if st.button('장중 매집 확인',key='v22_live_'+a['티커']):
                try: st.session_state['v22_sig_'+a['티커']]=live_signal(live_bars(a['티커']))
                except Exception: st.session_state['v22_sig_'+a['티커']]=None
            sig=st.session_state.get('v22_sig_'+a['티커'])
            if sig:
                st.write('장중 신호:', '매수 우세 관찰' if sig['strong'] else '대기 또는 지연')
                st.caption(sig['time']+' · 저장된 조회 결과')
                st.write('조회가:',money(sig['price']),' / VWAP:',money(sig['vwap']))
                st.write('과거 같은 시각 대비 5분 거래량:',f"{sig['rv']:.2f}배" if sig['rv'] is not None else '미확인')
            elif 'v22_sig_'+a['티커'] in st.session_state: st.caption('장중 데이터 부족 또는 조회 실패')
            if st.button('희석 공시 다시 확인',key='v22_sec_'+a['티커']):
                if api_key():
                    with st.spinner('SEC 공시 검사 중... 최대 수 분 소요될 수 있습니다.'):
                        a['SEC']=sec_scan(a['티커'],api_key(),body_limit)
                        st.session_state['sec_checked_'+a['티커']]=str(pd.Timestamp.now(tz='Asia/Seoul').strftime('%Y-%m-%d %H:%M:%S'))
                    st.rerun()
                else: st.warning('SEC API 키 미등록 · Secrets 설정 확인')
            checked_at=st.session_state.get('sec_checked_'+a['티커'])
            if checked_at:
                st.caption('최근 검사 실행: '+checked_at+' (한국시간 · 캐시 응답 가능)')
                if sec['상태']=='SEC 조회 실패':
                    st.error('SEC 조회 실패 · 아래 오류 확인')
                else:
                    st.info(f"공시 목록 검사 완료: 관련 공시 {len(sec['공시'])}건 표시 · 일부 본문만 검사")
                    st.write('위험 키워드:', ', '.join(sec['키워드']) or '검사 범위에서 미탐지 · 안전 확정 아님')
                for msg in sec['오류']:
                    st.warning(msg)
            with st.expander('상세 분석 · 뉴스 · SEC · 백테스트', expanded=advanced):
                st.progress(a['매집점수']/100); st.write('CMF:',a['CMF']); st.write('5일 등락률(%):',a['5일등락률(%)']); st.write('매집 근거:',a['분석근거'])
                st.write('시가총액: '+money(cap))
                st.metric('물량 분산 위험 신호 (휴리스틱)',a['분산점수'])
                st.write('종합 판단:',verdict(a,combined(a)))
                st.caption('분산 점수는 실제 매도 주체나 확률을 의미하지 않습니다.')
                st.markdown("---")
                st.write('유통주식 수 · 주식 구조')
                with st.container():
                    if st.button('주식 구조 조회',key='float_'+a['티커']):
                        st.session_state['floatdata_'+a['티커']]=float_data(a['티커'])
                    if 'floatdata_'+a['티커'] in st.session_state:
                        f,n=st.session_state['floatdata_'+a['티커']]
                        st.write('유통주식 수:',f'{f:,}' if f else '미확인')
                        st.write('발행주식 수:',f'{n:,}' if n else '미확인')
                        st.write('일 거래량 / 유통주식 수(%):',round(100*a['일거래량']/f,2) if f else '미확인')
                        st.caption('Yahoo 제공 값, 기준일 미확인. 회전율은 동일 주식 반복 거래 포함. SEC 원문과 대조 필요.')
                if a['분산의심']: st.warning('물량 분산 의심')
                st.write('유형:',a.get('매집 유형',a['단계']))
                st.write('20일 박스 하단 / 상단:',money(a['박스하단']),money(a['박스상단']))
                st.write('박스 폭(%):',a['박스폭(%)'],'ATR(14):',a['ATR'])
                st.write('최근 봉 윗꼬리(%):',a['윗꼬리비율(%)'])
                st.markdown("---")
                st.write('과거 신호 검증 (V29 EASY)')
                with st.container():
                    bt_panel([a['티커']], 'bt_'+a['티커'])
                if a['관찰가'] is not None:
                    st.write('일봉 돌파 관찰가 / 무효화 가격 / 2R 목표:',money(a['관찰가']),money(a['손절가']),money(a['목표가']))
                else: st.caption('가격 전략 보류: 과열·분산 또는 손절 폭 10% 초과 등')
                st.markdown("---")
                st.write('장중 분석 (지연 가능)')
                with st.container():
                    interval=st.radio('봉 간격',['5m','15m','60m'],key='interval_'+a['티커'],horizontal=True)
                    session=st.radio('시장 구간',['정규장','프리마켓','애프터마켓'],key='session_'+a['티커'],horizontal=True)
                    if st.button('장중 조회',key='intra_'+a['티커']):
                        try:
                            intr=intraday(a['티커'],interval,session)
                            if intr:
                                st.caption('한국시간 '+intr['한국시간'])
                                st.write('**조회 주가:** '+money(intr['주가']))
                                st.write('구간 VWAP:',money(intr['VWAP']),f"({(intr['주가']/intr['VWAP']-1)*100:+.2f}%)")
                                st.write('구간 누적 거래량:',intr['구간거래량'])
                                st.write('구간 등락률:',round(intr['구간등락률'],2),'%')
                                st.write('직전 최대 10봉 대비 거래량 배율:',round(intr['거래량배율'],2) if intr['거래량배율'] is not None else '미확인')
                                st.write(f"조회 봉수 {intr['봉수']} / 예상 {intr['예상봉수']}")
                                if intr['봉수']<intr['예상봉수']: st.warning('무거래 구간 또는 데이터 누락 가능: VWAP 신뢰도 주의')
                                if intr['경과분']>int(interval[:-1])+15: st.warning('과거 봉 또는 지연 데이터입니다. 마지막 봉 시각을 확인하세요.')
                            else: st.warning('장중 데이터 미확인')
                        except Exception: st.warning('장중 조회 실패')
                st.markdown("---")
                st.write('최근 7일 뉴스 · 호재 후보')
                with st.container():
                    nk='news_'+a['티커']+'_data'
                    if st.button('뉴스 조회',key='news_'+a['티커']):
                        st.session_state[nk]=news_scan(a['티커'],a['회사명'])
                    if nk in st.session_state:
                        rows,statuses,usable=st.session_state[nk]
                        for source,status in statuses.items(): st.caption(source+': '+status)
                        if not usable: st.warning('뉴스 미확인: 수집 실패 또는 빈 응답')
                        else:
                            st.metric('뉴스 후보 점수',news_score(rows))
                            st.metric('통합 점수',combined(a))
                            if not rows: st.info('조회된 최근 7일 기사 0건 (뉴스 부재 확정 아님)')
                        window=st.radio('기간',['24시간','3일','7일'],index=2,key='window_'+a['티커'],horizontal=True)
                        hours={'24시간':24,'3일':72,'7일':168}[window]
                        translate=st.checkbox('뉴스 제목 한글 번역 (외부 번역 서비스)',key='translate_'+a['티커'])
                        for r in rows:
                            if r['경과시간']>hours: continue
                            st.write(r['판정']+' | '+r['제목']); st.caption(r['날짜']+' | '+r['출처']+' | '+r['수집원']+' | '+(r['분류'] or '기타'))
                            if translate:
                                t=translate_ko(r['제목'])
                                st.write(t or '번역 미확인 · 영어 원문 참고')
                            if r['주소'].startswith('https://'): st.link_button('기사 원문',r['주소'])
                        st.caption('제목 규칙 기반 분류이며 실제 호재 확정 아님. 동일 제목만 중복 제거. 점수는 최근 7일 전체 기준.')
                st.markdown('**SEC 희석 위험**')
                if risk is None: st.warning('희석 위험 미확인')
                elif risk>=60: st.error(f'공시 위험 신호: {risk}점')
                else: st.write(f'탐지된 위험 신호: {risk}점')
                st.caption('SEC 상태: '+sec['상태'])
                for err in sec['오류']: st.warning(err)
                st.write('최근 30일/90일 관련 공시:',*[sec[k] if sec[k] is not None else '미확인' for k in ('30일공시','90일공시')])
                st.write('탐지 키워드:',', '.join(sec['키워드']) or '미탐지 또는 미확인')
                st.markdown("---")
                st.write('SEC 공시 상세')
                with st.container():
                    for f in sec['공시']:
                        st.write(f['날짜'],f['유형'],f['탐지']); st.markdown('[SEC 원문 보기]('+f['주소']+')')
                st.markdown('[SEC 기업 공시 전체 보기]('+sec['SEC주소']+')')
                st.markdown('[SEC 티커로 직접 검색](https://www.sec.gov/edgar/search/#/q='+a['티커']+')')
        export.append({**{k:v for k,v in a.items() if k!='SEC'},'뉴스통합점수':combined(a),'종합판단':verdict(a,combined(a)),'희석위험점수':risk,'SEC상태':sec['상태'],'SEC키워드':', '.join(sec['키워드'])})
    if export: st.download_button('📥 V29 EASY 결과 다운로드',pd.DataFrame(export).to_csv(index=False).encode('utf-8-sig'),'microcap_v200.csv','text/csv')
st.info('일봉 기반 참고 지표입니다. 장중 조회는 마지막 제공 정규장 봉 기준이며 실시간 보장 없음. 가격 전략은 5일 고저가 및 ATR 기반 예시로 체결·수익을 보장하지 않습니다. SEC는 최근 90일 공시 목록 최대 50건 조회이며 일부 본문 키워드만 검사하며, 실제 희석 가능 물량을 확정하지 않습니다. 미확인 또는 0점은 안전을 의미하지 않습니다.')
