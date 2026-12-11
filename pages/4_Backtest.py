import pandas as pd
import numpy as np
VERSION = '39.0'
TZ = 'America/New_York'

def historical_signal(g, now, threshold):
    if g is None or g.empty or not isinstance(g.index,pd.DatetimeIndex) or g.index.tz is None:
        return None
    cols=['Open','High','Low','Close','Volume']
    if not all(k in g.columns for k in cols): return None
    g=g[cols].apply(pd.to_numeric,errors='coerce').replace([np.inf,-np.inf],np.nan).dropna().tz_convert(TZ).sort_index()
    g=g[~g.index.duplicated(keep='last')]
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
    technical_ready=bool(reg and len(regular)>=3 and score>=threshold and breakout and obv_up and ch_up and vwap_ok and rv>=1.5 and risk_ok and not distribution and not hot)
    # No SEC evidence is passed by the legacy interface. Fail closed until server integration.
    reasons.append('SEC 계약·희석 검증 미확인: 신규 자동 모의매수 보류')
    r.update(score=int(score),technical_ready=technical_ready,ready=False,reasons=reasons,resistance=resistance,stop=stop if risk_ok else None,target=p+2*(p-stop) if risk_ok else None,vwap=vwap,rvol=rv,cmf=cmf,obv=float(obv.iloc[-1]),chaikin=float(ch.iloc[-1]),atr=atr,breakout=breakout,distribution=distribution,overheated=hot,obv_up=obv_up,vwap_ok=vwap_ok,risk_ok=risk_ok)
    if setup:r.update(setup)
    return r

import streamlit as st
import yfinance as yf

def simulate(g, threshold, start, end):
    cash=100000.; peak=cash; dd=0.; pos=None; pending=None; trades=[]
    for i in range(start,end):
        t=g.index[i]; b=g.iloc[i]; o,h,l,c=map(float,[b.Open,b.High,b.Low,b.Close]); reg=570<=t.hour*60+t.minute<960
        if pending is not None:
            stop, signal_time=pending; pending=None
            if reg and t-signal_time==pd.Timedelta(minutes=5):
                fill=o*1.003; unit=fill*1.0025-stop*.997*.9975
                if 0<fill-stop<=fill*.10 and unit>0:
                    qty=int(min(cash/(fill*1.0025),1000/unit)); cost=qty*fill*1.0025
                    if qty>0: cash-=cost; pos=(qty,cost,stop,fill+2*(fill-stop))
        if pos:
            qty,cost,stop,target=pos
            last=i==end-1 or (i+1<len(g) and g.index[i+1].date()!=t.date()) or (reg and t.hour==15 and t.minute==55)
            exit_price=min(o,stop) if l<=stop else target if h>=target else c if last else None
            if exit_price is not None:
                proceeds=qty*exit_price*.997*.9975; cash+=proceeds; trades.append(proceeds-cost); pos=None
        equity=cash+(pos[0]*c*.997*.9975 if pos else 0); peak=max(peak,equity); dd=max(dd,1-equity/peak)
        if not pos and reg and t.hour*60+t.minute<955 and i+1<end:
            sig=historical_signal(g.iloc[max(0,i-250):i+1],t+pd.Timedelta(minutes=5),threshold)
            if sig and sig.get('technical_ready'): pending=(sig['stop'],t)
    return {'기준점수':threshold,'거래수':len(trades),'승률(%)':round(100*sum(x>0 for x in trades)/len(trades),2) if trades else None,'순수익률(%)':round(cash/1000-100,2),'최대낙폭(%)':round(dd*100,2)}

st.title('V40 백테스트')
st.caption('V39 기술 신호만 검증 · SEC 과거 검증 제외 · 실제 주문 없음')
symbol=st.text_input('미국 종목 티커','AAPL').strip().upper()
if st.button('백테스트 시작',type='primary'):
    try:
        with st.spinner('과거 5분봉 분석 중'):
            g=yf.Ticker(symbol).history(period='30d',interval='5m',auto_adjust=False,prepost=False)
            if g.empty or g.index.tz is None: raise ValueError('시세 없음')
            g=g.tz_convert(TZ).sort_index(); g=g[~g.index.duplicated()]; g=g.dropna(subset=['Open','High','Low','Close','Volume']); g=g[g.index+pd.Timedelta(minutes=5)<=pd.Timestamp.now(tz=TZ)]; g=g.between_time('09:30','16:00',inclusive='left'); g=g[g.index.date<pd.Timestamp.now(tz=TZ).date()]
            days=sorted(set(g.index.date)); split=int(len(days)*.7)
            if split<3 or len(days)-split<2: raise ValueError('거래일 부족')
            cut=int(np.searchsorted(g.index.date,days[split])); results=[simulate(g,k,25,cut) for k in [70,75,80,85,90]]
            st.subheader('학습 구간 70%'); st.dataframe(pd.DataFrame(results),hide_index=True)
            eligible=[r for r in results if r['거래수']>=5]
            if eligible:
                best=max(eligible,key=lambda r:r['순수익률(%)']-r['최대낙폭(%)']); st.subheader('선택 기준의 미사용 검증 구간 30%'); st.dataframe(pd.DataFrame([simulate(g,best['기준점수'],cut,len(g))]),hide_index=True)
            else: st.warning('최소 5회 거래 기준 미달: 최적화 보류')
            st.caption('당일 청산, 다음 봉 시가 진입, 동시 손절·익절 시 손절 우선. 편도 수수료 0.25%, 슬리피지 0.3%. 가상 달러 단위 고정 자본 100,000 및 거래 위험 1,000. 환율·SEC·실제 호가 미반영. 최대낙폭은 봉 종가 기준. 자동매매 설정은 변경하지 않습니다.')
    except Exception as e: st.error(str(e))
