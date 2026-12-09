import streamlit as st
import pandas as pd
import requests
st.set_page_config(page_title='V29 PRE-SPIKE HUNTER',layout='wide')
st.title('V29 PRE-SPIKE HUNTER')
st.caption('독립 서버 모의투자 전용 · 실제 주문 없음')
try:
    url=st.secrets['SUPABASE_URL'].rstrip('/'); key=st.secrets['SUPABASE_KEY']; headers={'apikey':key}
    if not key.startswith('sb_secret_'): headers['Authorization']='Bearer '+key
    r=requests.get(url+'/rest/v1/scanner_state',headers=headers,params={'id':'eq.server_v25'},timeout=15); r.raise_for_status(); rows=r.json(); state=rows[0]['payload'] if rows else {}
except Exception as e:
    st.error('서버 기록 조회 실패: '+type(e).__name__); st.stop()
if st.button('새로고침'): st.rerun()
st.write('서버 상태:',state.get('session','미실행'),' / 마지막 실행:',state.get('heartbeat','없음'))
if state.get('heartbeat'):
    age=(pd.Timestamp.now(tz='UTC')-pd.Timestamp(state['heartbeat'])).total_seconds()/60
    if age>20: st.warning('마지막 서버 실행 후 20분 이상 경과')
a,b,c=st.columns(3); a.metric('가상 현금',f"{state.get('cash',0):,.0f}원"); b.metric('보유 종목',len(state.get('positions',{}))); c.metric('실현손익',f"{sum(x.get('실현손익(원)') or 0 for x in state.get('log',[])):,.0f}원")
page=st.radio('메뉴',['급등 전조','보유 종목','매매 기록','서버 검사'],horizontal=True)
if page=='급등 전조':
    candidates=sorted(state.get('candidates',{}).values(),key=lambda a:a.get('급등전조점수',-1),reverse=True)
    for a in candidates:
        sig=a.get('급등전조',{}); score=a.get('급등전조점수'); label='미검사' if score is None else f'{score}점'
        with st.expander(f"{a.get('티커')} · {a.get('회사명','')} · {label}"):
            st.write('단계:',a.get('단계','일봉 후보'),' / 봉 시각:',sig.get('time','없음'))
            st.write('근거:',', '.join(sig.get('reasons',[]))); st.write('현재가($):',sig.get('price',a.get('주가($)')),'저항선:',sig.get('resistance'),'손절 기준:',sig.get('stop')); st.write('SEC:',a.get('SEC',{}))
    if not candidates: st.info('서버 검색 결과 대기 중')
elif page=='보유 종목': st.dataframe(pd.DataFrame.from_dict(state.get('positions',{}),orient='index')); st.write('최근 평가 시세',state.get('marks',{}))
elif page=='매매 기록': st.dataframe(pd.DataFrame(state.get('log',[])[::-1]))
else: st.dataframe(pd.DataFrame(state.get('checks',[]))); st.write('시장 검색 위치',state.get('cursor'), '/',state.get('universe_size'))
st.caption('점수는 검증되지 않은 휴리스틱이며 상승 확률이 아닙니다. 시세 지연 및 공시 미검증 가능성이 있습니다.')
