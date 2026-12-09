import os, json, re, io
import pandas as pd
import numpy as np
import requests
import yfinance as yf
import exchange_calendars as xc
from prespike import prespike

ID='server_v25'
def db(method, payload=None):
    key=os.environ['SUPABASE_KEY']; url=os.environ['SUPABASE_URL'].rstrip('/')
    headers={'apikey':key,'Content-Type':'application/json','Prefer':'resolution=merge-duplicates,return=minimal'}
    if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
    r=requests.request(method,url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.'+ID} if method=='GET' else {'on_conflict':'id'},json=payload,timeout=20)
    r.raise_for_status(); return r.json() if method=='GET' else None

def universe():
    rows=[]
    for file in ('nasdaqlisted','otherlisted'):
        r=requests.get(f'https://www.nasdaqtrader.com/dynamic/SymDir/{file}.txt',timeout=20); r.raise_for_status()
        for _,x in pd.read_csv(io.StringIO(r.text),sep='|').iterrows():
            s=str(x.get('Symbol',x.get('ACT Symbol',''))); n=str(x.get('Security Name',''))
            if not re.fullmatch('[A-Z]{1,5}',s) or x.get('ETF')!='N' or x.get('Test Issue')!='N': continue
            if file=='otherlisted' and x.get('Exchange') not in ('N','A'): continue
            if re.search(r'warrants?|rights|preferred|units|notes|debenture|acquisition',n,re.I): continue
            rows.append((s,n))
    return dict(rows)

def bars(s, now):
    g=yf.Ticker(s).history(period='10d',interval='5m',prepost=True,auto_adjust=False,timeout=15)
    if g.empty or g.index.tz is None: return pd.DataFrame()
    g=g.tz_convert('America/New_York').sort_index().between_time('04:00','20:00',inclusive='left')
    return g[g.index+pd.Timedelta(minutes=5)<=now]

def sec(s):
    key=os.getenv('SEC_API_KEY')
    if not key: return {'상태':'미검사','위험점수':None}
    start=(pd.Timestamp.now(tz='UTC')-pd.Timedelta(days=90)).date().isoformat()
    r=requests.post('https://api.sec-api.io',headers={'Authorization':key},json={'query':f'ticker:{s} AND filedAt:[{start} TO *]','from':'0','size':'50','sort':[{'filedAt':{'order':'desc'}}]},timeout=20); r.raise_for_status()
    fs=r.json()['filings']; flags=[{'유형':f.get('formType'),'날짜':f.get('filedAt'),'주소':f.get('linkToFilingDetails')} for f in fs if str(f.get('formType','')).startswith(('S-1','S-3','F-1','F-3','424B','EFFECT','POS AM'))]
    return {'상태':'등록 공시 유형만 부분 확인','위험점수':None,'공시':flags,'block':bool(flags)}

def trade(st,s,sig,a,rate):
    if not sig or not sig['fresh']: return '최신 봉 부족'
    if not rate: return '환율 부족'
    stamp=sig['time']; p=sig['price']; pos=st['positions'].get(s)
    if st['seen'].get(s)==stamp: return '이미 검사한 봉'
    if pos:
        if p>pos['stop'] and p<pos['target']: return '보유 중'
        fill=p*.997; proceeds=fill*rate*pos['qty']*.9975; st['cash']+=proceeds
        st['log'].append({'티커':s,'구분':'가상 매도','시각':stamp,'수량':pos['qty'],'가격($)':fill,'실현손익(원)':round(proceeds-pos['cost']),'이유':'손절' if p<=pos['stop'] else '익절'})
        del st['positions'][s]; st['seen'][s]=stamp; return '가상 매도'
    if not sig['ready']: return '돌파 대기'
    if not a: return '후보 없음'
    pnl=sum(x.get('실현손익(원)') or 0 for x in st['log'] if pd.Timestamp(x['시각']).date()==pd.Timestamp(stamp).date())
    if pnl<=-2000 or len(st['positions'])>=3: return '위험 한도'
    risk=a.get('SEC',{})
    if risk.get('block') or (risk.get('위험점수') or 0)>=60: return '희석 관련 공시 보류'
    if os.getenv('ALLOW_UNVERIFIED_PAPER')!='true': return 'SEC 미검증: 모의매수 비활성'
    fill=p*1.003; stop=sig['stop']; unit=(fill*1.0025-stop*.997*.9975)*rate
    if not 0<(fill-stop)/fill<=.10 or unit<=0: return '손절 폭 부적합'
    qty=int(min(st['cash']/(fill*rate*1.0025),1000/unit))
    if qty<1: return '예산 부족'
    cost=qty*fill*rate*1.0025; st['cash']-=cost
    st['positions'][s]={'qty':qty,'cost':cost,'entry':fill,'stop':stop,'target':fill+2*(fill-stop)}
    st['seen'][s]=stamp; st['log'].append({'티커':s,'구분':'가상 매수','시각':stamp,'수량':qty,'가격($)':fill,'실현손익(원)':None,'이유':'급등 전조 90점 이상 및 돌파 (SEC 미확정)'})
    return '가상 매수'

def run():
    rows=db('GET'); st=rows[0]['payload'] if rows else {}
    for k,v in {'cash':100000.,'positions':{},'log':[],'seen':{},'cursor':0,'candidates':{},'live_cursor':0}.items(): st.setdefault(k,v)
    now=pd.Timestamp.now(tz='UTC'); local=now.tz_convert('America/New_York'); cal=xc.get_calendar('XNYS'); day=pd.Timestamp(local.date()); m=local.hour*60+local.minute
    session='프리마켓' if 240<=m<570 else '정규장' if 570<=m<960 else '애프터마켓' if 960<=m<1200 else '장외'
    opened=bool(cal.is_open_on_minute(now.floor('min'))); active=cal.is_session(day) and session!='장외' and (session!='정규장' or opened)
    st.update(heartbeat=str(now),market_open=opened,session=session if active else '장외',version='29.0')
    if active:
        checks=[]; pool=st['candidates']; rate=None
        try:
            fx=yf.Ticker('USDKRW=X').history(period='5d',interval='5m',timeout=10).Close.dropna(); rate=float(fx.iloc[-1]) if len(fx) and fx.iloc[-1]>0 else None
        except Exception: pass
        # Holdings first, even if discovery fails.
        def inspect(s):
            try:
                sig=prespike(bars(s,local)); a=pool.get(s)
                if sig:
                    st.setdefault('marks',{})[s]=[sig['price'],sig['time'],rate]
                    if a is not None:
                        a.update({'급등전조점수':sig['score'],'급등전조':sig,'단계':'돌파' if sig['ready'] else '급등 전조' if sig['score']>=80 else '관찰'})
                        if sig['ready'] and s not in st['positions']:
                            try: a['SEC']=sec(s)
                            except Exception: a['SEC']={'상태':'조회 실패','위험점수':None,'block':True}
                # Existing positions can exit before the 25-bar detector warms up.
                if s in st['positions'] and not sig:
                    g=bars(s,local)
                    if not g.empty:
                        t=g.index[-1]; age=(local-t).total_seconds()/60
                        sig={'fresh':5<=age<=15 and t.date()==local.date() and g.Volume.iloc[-1]>0,'price':float(g.Close.iloc[-1]),'time':str(t)}
                reason=trade(st,s,sig,a,rate); checks.append({'종목':s,'판단':reason,'시세조회':str(sig.get('score','보유') if sig else '없음')})
            except Exception as e: checks.append({'종목':s,'판단':type(e).__name__})
        held=list(st['positions']); [inspect(s) for s in held]
        try:
            u=universe(); names=list(u); cursor=int(st['cursor'])%len(names); batch=names[cursor:cursor+100]; st['cursor']=(cursor+len(batch))%len(names); st['universe_size']=len(names)
            data=yf.download(batch,period='3mo',interval='1d',group_by='ticker',auto_adjust=True,progress=False,threads=True,timeout=20)
            for s in batch:
                try:
                    g=data[s] if isinstance(data.columns,pd.MultiIndex) else data; g=g[g.index.date<local.date()].dropna(subset=['Close','Volume']); c=g.Close; v=g.Volume
                    if len(g)<25 or not .1<=c.iloc[-1]<=20 or (c*v).tail(20).mean()<100000: pool.pop(s,None); continue
                    cap=float(yf.Ticker(s).fast_info['market_cap']);
                    if not 0<cap<=300e6: pool.pop(s,None); continue
                    ob=(np.sign(c.diff()).fillna(0)*v).tail(10).sum(); ret=c.iloc[-1]/c.iloc[-6]-1
                    score=int(40+30*(ob>0)+20*(abs(ret)<.08)+10*(c.iloc[-1]>c.tail(20).mean()))
                    old=pool.get(s,{}); pool[s]={**old,'티커':s,'회사명':u[s],'주가($)':float(c.iloc[-1]),'매집점수':score,'시가총액($)':cap,'scan_at':str(now)}
                except Exception: continue
        except Exception as e: checks.append({'종목':'시장검색','판단':type(e).__name__})
        pool={s:a for s,a in pool.items() if s in st['positions'] or (now-pd.Timestamp(a.get('scan_at',str(now)))).total_seconds()<86400}; st['candidates']=pool
        ranked=sorted((s for s in pool if s not in held),key=lambda s:pool[s].get('매집점수',0),reverse=True)
        if ranked:
            i=int(st['live_cursor'])%len(ranked); selected=(ranked[i:]+ranked[:i])[:12]; st['live_cursor']=(i+len(selected))%len(ranked)
            for s in selected: inspect(s)
        st['checks']=checks
    db('POST',{'id':ID,'payload':json.loads(json.dumps(st,allow_nan=False,default=lambda x:x.item() if isinstance(x,np.generic) else str(x)))})
    print('V29 heartbeat saved',st['session'])

if __name__=='__main__': run()
