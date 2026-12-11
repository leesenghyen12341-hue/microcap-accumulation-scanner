import pandas as pd
import numpy as np
VERSION = '39.0'
TZ = 'America/New_York'

def prespike(g):
    if g is None or g.empty or not isinstance(g.index,pd.DatetimeIndex) or g.index.tz is None:
        return None
    cols=['Open','High','Low','Close','Volume']
    if not all(k in g.columns for k in cols): return None
    g=g[cols].apply(pd.to_numeric,errors='coerce').replace([np.inf,-np.inf],np.nan).dropna().tz_convert(TZ).sort_index()
    g=g[~g.index.duplicated(keep='last')]
    now=pd.Timestamp.now(tz=TZ)
    g=g[(g.index+pd.Timedelta(minutes=5)<=now)&(g.Low>0)&(g.High>=g[['Open','Close','Low']].max(axis=1))&(g.Low<=g[['Open','Close']].min(axis=1))&(g.Volume>=0)]
    if g.empty: return None
    t=g.index[-1]; p=float(g.Close.iloc[-1]); age=(now-t).total_seconds()/60
    fresh=bool(t.date()==now.date() and 5<=age<=15 and g.Volume.iloc[-1]>0)
    today=g[g.index.date==t.date()]; regular=today.between_time('09:30','16:00',inclusive='left'); reg=570<=t.hour*60+t.minute<960
    session=regular if reg else today
    r=dict(version=VERSION,score=0,ready=False,fresh=fresh,price=p,time=str(t),resistance=None,stop=None,target=None,reasons=[],bars=len(g),age_minutes=round(age,1),vwap=None,rvol=None,cmf=None,obv=None,session_bars=len(session),regular_bars=len(regular),sec_status='미확인',chaikin=None,ob=None,fvg=None,ce=None,breakout=False,distribution=False,overheated=False,obv_up=False,vwap_ok=False,risk_ok=False,atr=None)
    if len(g)<25 or not fresh:
        r['reasons']=['최신 시세 또는 분석 봉 부족']; return r
    w=g.tail(120); o,h,l,c,v=[w[k] for k in cols]
    obv=(np.sign(c.diff()).fillna(0)*v).cumsum(); obv_up=bool(obv.iloc[-1]>obv.iloc[-6]); mf=((2*c-h-l)/(h-l).replace(0,np.nan)).fillna(0)*v; ad=mf.cumsum(); ch=ad.ewm(span=3,adjust=False).mean()-ad.ewm(span=10,adjust=False).mean(); ch_up=bool(ch.iloc[-1]>0 and ch.iloc[-1]>ch.iloc[-6]); cmf=float(mf.tail(20).sum()/v.tail(20).sum()) if v.tail(20).sum()>0 else 0.
    vwap=float((((session.High+session.Low+session.Close)/3)*session.Volume).sum()/session.Volume.sum()) if session.Volume.sum()>0 else None
    baseline=v.iloc[-21:-1].mean(); rv=float(v.iloc[-1]/baseline) if baseline>0 else 0.
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1); atr=float(tr.tail(14).mean()); resistance=float(h.iloc[-21:-1].max()); breakout=bool(p>resistance and p>o.iloc[-1]); change=float(p/c.iloc[-6]-1)
    # Bullish sweep -> displacement -> three-candle gap. Heuristic, not proof of accumulation.
    setup=None
    for i in range(max(12,len(w)-35),len(w)-2):
        if l.iloc[i]<l.iloc[i-10:i].min() and c.iloc[i]>l.iloc[i-10:i].min() and c.iloc[i]<o.iloc[i]:
            j=i+1
            if c.iloc[j]-o.iloc[j]>tr.iloc[max(0,j-14):j].mean() and l.iloc[j+1]>h.iloc[j-1]:
                lo=float(h.iloc[j-1]); hi=float(l.iloc[j+1]); ce=(lo+hi)/2; later=l.iloc[j+2:]; tested=bool(len(later) and later.min()<=ce); valid=bool(not len(later) or later.min()>=l.iloc[i]);
                if valid: setup=dict(ob=[float(l.iloc[i]),float(h.iloc[i])],fvg=[lo,hi],ce=ce,ce_tested=tested)
    score=0; reasons=[]
    for ok,pts,label in [(obv_up,15,'OBV 상승'),(ch_up,20,'체이킨 상승'),(obv_up and abs(change)<=.025,10,'가격·OBV 괴리'),(cmf>.05,10,'CMF 유입'),(vwap is not None and p>=vwap,10,'VWAP 상회'),(rv>=1.5,10,'상대 거래량'),(breakout,10,'돌파'),(setup is not None,10,'스윕·OB·FVG 후보'),(bool(setup and setup['ce_tested']),5,'CE 테스트')]:
        if ok: score+=pts; reasons.append(f'{label} +{pts}')
    span=float(h.iloc[-1]-l.iloc[-1]); distribution=bool(span>0 and (h.iloc[-1]-max(p,o.iloc[-1]))/span>.45 and rv>=2); hot=bool(change>.12 or (vwap is not None and p>vwap*1.10)); score=max(0,score-25*distribution-20*hot)
    stop=min(float(l.iloc[-11:-1].min()),p-1.2*atr); risk_ok=bool(0<stop<p and .005<=(p-stop)/p<=.10); vwap_ok=bool(vwap is not None and p>=vwap)
    technical_ready=bool(reg and len(regular)>=3 and score>=85 and breakout and obv_up and ch_up and vwap_ok and rv>=1.5 and risk_ok and not distribution and not hot)
    # No SEC evidence is passed by the legacy interface. Fail closed until server integration.
    reasons.append('SEC 계약·희석 검증 미확인: 신규 자동 모의매수 보류')
    r.update(score=int(score),technical_ready=technical_ready,ready=False,reasons=reasons,resistance=resistance,stop=stop if risk_ok else None,target=p+2*(p-stop) if risk_ok else None,vwap=vwap,rvol=rv,cmf=cmf,obv=float(obv.iloc[-1]),chaikin=float(ch.iloc[-1]),atr=atr,breakout=breakout,distribution=distribution,overheated=hot,obv_up=obv_up,vwap_ok=vwap_ok,risk_ok=risk_ok)
    if setup:r.update(setup)
    return r
