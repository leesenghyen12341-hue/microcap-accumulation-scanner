import os, io, re
import pandas as pd
import numpy as np
import requests
import yfinance as yf
import exchange_calendars as xc
from prespike import prespike
VERSION='39.0'; ID='server_v25'; TZ='America/New_York'
def now(): return pd.Timestamp.now(tz='UTC')
def db(method,payload=None,row_id=ID):
    key=os.environ['SUPABASE_KEY']; headers={'apikey':key,'Content-Type':'application/json','Prefer':'resolution=merge-duplicates,return=minimal'}
    if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
    r=requests.request(method,os.environ['SUPABASE_URL'].rstrip('/')+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.'+row_id} if method=='GET' else {'on_conflict':'id'},json=payload,timeout=30); r.raise_for_status()
    return r.json() if method=='GET' else None
def clean(x):
    if isinstance(x,dict): return {str(k):clean(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)): return [clean(v) for v in x]
    if isinstance(x,np.generic): return clean(x.item())
    if isinstance(x,float) and not np.isfinite(x): return None
    if isinstance(x,pd.Timestamp): return str(x)
    return x
def save(st):
    st['heartbeat']=str(now()); db('POST',{'id':ID,'payload':clean(st)})
def telegram(msg):
    try:
        token=os.getenv('TELEGRAM_BOT_TOKEN'); chat=os.getenv('TELEGRAM_CHAT_ID')
        if token and chat: return requests.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':msg},timeout=10).json().get('ok',False)
    except Exception: pass
    return False
def universe():
    out={}
    for f in ('nasdaqlisted','otherlisted'):
        r=requests.get(f'https://www.nasdaqtrader.com/dynamic/SymDir/{f}.txt',timeout=20); r.raise_for_status()
        for _,x in pd.read_csv(io.StringIO(r.text),sep='|').iterrows():
            s=str(x.get('Symbol',x.get('ACT Symbol',''))); n=str(x.get('Security Name',''))
            if re.fullmatch(r'[A-Z]{1,5}([.-][A-Z])?',s) and x.get('ETF')=='N' and x.get('Test Issue')=='N' and (f=='nasdaqlisted' or x.get('Exchange') in ('N','A')) and not re.search(r'\bwarrants?\b|\brights\b|preferred|\bunits\b|debenture',n,re.I): out[s.replace('.','-')]=n
    return out
def download(ss,period,interval):
    return yf.download(ss,period=period,interval=interval,group_by='ticker',auto_adjust=False,prepost=interval!='1d',progress=False,threads=8,timeout=20) if ss else pd.DataFrame()
def frame(raw,s):
    try: return (raw[s] if isinstance(raw.columns,pd.MultiIndex) else raw).dropna(subset=['Open','High','Low','Close','Volume']).copy()
    except Exception: return pd.DataFrame()
def daily_score(g):
    if len(g)<25:return None
    c=g.Close; v=g.Volume; h=g.High; l=g.Low
    if c.iloc[-1]<=0 or v.tail(20).sum()<=0:return None
    obv=(np.sign(c.diff()).fillna(0)*v).cumsum(); mf=((2*c-h-l)/(h-l).replace(0,np.nan)).fillna(0)*v; ad=mf.cumsum(); ch=ad.ewm(span=3,adjust=False).mean()-ad.ewm(span=10,adjust=False).mean(); cmf=mf.tail(20).sum()/v.tail(20).sum()
    score=25*int(obv.iloc[-1]>obv.iloc[-6])+25*int(ch.iloc[-1]>0 and ch.iloc[-1]>ch.iloc[-6])+20*int(cmf>.05)+15*int(abs(c.iloc[-1]/c.iloc[-6]-1)<.08)+15*int(c.iloc[-1]>c.tail(20).mean())
    return {'주가($)':float(c.iloc[-1]),'매집점수':score,'평균거래대금($)':float((c*v).tail(20).mean())}
def sec(s):
    # Metadata discovery only. No legal or quantitative clearance inferred.
    out={'상태':'계약·희석 미확인','block':True,'위험점수':None,'신뢰도':'D','공시':[],'기준일':str(now()),'즉시공급':None,'조건부공급':None,'확인요청':['최신 10-Q/10-K 또는 20-F 및 활성 financing 원계약·Exhibit','S-1/S-3/F-1/F-3, EFFECT, 424B 및 후속 사용내역']}
    key=os.getenv('SEC_API_KEY')
    if not key:return out
    try:
        start=(now()-pd.Timedelta(days=90)).date().isoformat()
        r=requests.post('https://api.sec-api.io',headers={'Authorization':key},json={'query':f'ticker:{s} AND filedAt:[{start} TO *]','from':'0','size':'50','sort':[{'filedAt':{'order':'desc'}}]},timeout=15);r.raise_for_status()
        out['공시']=[{'유형':f.get('formType'),'날짜':f.get('filedAt'),'주소':f.get('linkToFilingDetails')} for f in r.json()['filings']];out['상태']='공시 목록 확인 · 계약 미검증'
    except Exception:out['상태']='SEC 조회 실패 · 미확인'
    return out
def fx():
    try:
        g=yf.Ticker('USDKRW=X').history(period='5d',interval='5m',timeout=10); p=float(g.Close.dropna().iloc[-1]);return p if 0<p<10000 else None
    except Exception:return None
def run():
    rows=db('GET');st=rows[0]['payload'] if rows else {}
    for k,v in {'cash':100000.,'positions':{},'log':[],'seen':{},'cursor':0,'candidates':{},'live_cursor':0,'alerts':{},'marks':{}}.items():st.setdefault(k,v)
    t=now();local=t.tz_convert(TZ);cal=xc.get_calendar('XNYS');day=pd.Timestamp(local.date());m=local.hour*60+local.minute;opened=bool(cal.is_open_on_minute(t.floor('min')));session='장외'
    if cal.is_session(day):
        if opened:session='정규장'
        elif 240<=m<570:session='프리마켓'
        elif 960<=m<1200:session='애프터마켓'
    st.update(version=VERSION,market_open=opened,session=session);save(st)
    if session=='장외':return
    pool=st['candidates'];checks=[];rate=fx();held=list(st['positions'])
    def inspect(ss):
        if not ss:return
        raw=download(ss,'5d','5m')
        for s in ss:
            try:
                g=frame(raw,s)
                if g.empty or g.index.tz is None:raise ValueError('시세 없음')
                g=g.tz_convert(TZ).sort_index();g=g[g.index+pd.Timedelta(minutes=5)<=now()];g=g[~g.index.duplicated(keep='last')]
                if g.empty:raise ValueError('완성 봉 없음')
                stamp=g.index[-1];age=(now()-stamp).total_seconds()/60;p=float(g.Close.iloc[-1]);fresh=stamp.date()==now().tz_convert(TZ).date() and 5<=age<=15 and g.Volume.iloc[-1]>0
                sig=prespike(g) or {};a=pool.get(s);decision='시세 지연' if not fresh else '관찰'
                if fresh:st['marks'][s]=[p,str(stamp),rate]
                if a is not None:
                    a.update({'급등전조점수':sig.get('score'),'급등전조':sig,'단계':'시세 지연' if not fresh else '급등 전조' if sig.get('technical_ready') else '관찰'})
                pos=st['positions'].get(s)
                if fresh and pos and rate and st['seen'].get(s)!=str(stamp) and (p<=pos['stop'] or p>=pos['target']):
                    fill=p*.997;proceeds=fill*rate*pos['qty']*.9975;st['cash']+=proceeds;st['log'].append({'티커':s,'구분':'가상 매도','시각':str(stamp),'수량':pos['qty'],'가격($)':fill,'실현손익(원)':round(proceeds-pos['cost']),'이유':'손절' if p<=pos['stop'] else '익절'});del st['positions'][s];st['seen'][s]=str(stamp);decision='가상 매도';save(st);telegram(f'{s} 가상 매도 · 실제 주문 없음')
                elif fresh and pos:decision='보유 중'
                elif fresh and a is not None and sig.get('technical_ready'):
                    a['SEC']=sec(s);a['sec_checked']=str(now());decision='SEC 계약 미검증 · 신규 모의매수 보류'
                    old=st['alerts'].get(s+':prespike');due=not old or (now()-pd.Timestamp(old)).total_seconds()>=1800
                    if due and telegram(f"{s} 기술점수 {sig.get('score')} · {decision}"):st['alerts'][s+':prespike']=str(now())
                checks.append({'종목':s,'판단':decision,'시세조회':'5분봉','봉개수':len(g),'마지막봉':str(stamp),'지연(분)':round(age,1),'급등전조점수':sig.get('score')})
            except Exception as e:checks.append({'종목':s,'판단':'검사 오류','시세조회':type(e).__name__})
    inspect(held)
    try:
        u=universe();names=list(u);st['universe_size']=len(names)
        if names:
            i=int(st['cursor'])%len(names);batch=(names[i:]+names[:i])[:300];raw=download(batch,'3mo','1d')
            for s in batch:
                g=frame(raw,s)
                if g.empty:continue
                result=daily_score(g[g.index.date<local.date()])
                if result:pool[s]={**pool.get(s,{}),**result,'티커':s,'회사명':u[s],'scan_at':str(now())}
            st['cursor']=(i+len(batch))%len(names)
    except Exception as e:checks.append({'종목':'시장검색','판단':type(e).__name__})
    for s in list(pool):
        if s not in st['positions']:
            try:
                if (now()-pd.Timestamp(pool[s]['scan_at'])).total_seconds()>86400:del pool[s]
            except Exception:pass
    ranked=sorted((s for s in pool if s not in held),key=lambda s:pool[s].get('매집점수') or 0,reverse=True);cap=max(0,60-len(held));top=ranked[:min(20,cap)];rest=ranked[len(top):];selected=list(top)
    if rest and len(selected)<cap:
        i=int(st['live_cursor'])%len(rest);n=min(cap-len(selected),len(rest));selected+=(rest[i:]+rest[:i])[:n];st['live_cursor']=(i+n)%len(rest)
    inspect(selected);st['checks']=checks;save(st);print('V39 heartbeat saved',session)
if __name__=='__main__':run()
