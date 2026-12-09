# 미국 Micro-cap 매집 탐지 스캐너

## 현재 기능
- OHLCV CSV 업로드
- OBV 방향, CMF, VWAP, 거래량 비율 계산
- 조건별 단순 점수(0~100)와 결과 CSV 다운로드
- 모바일 브라우저에서 보기 쉬운 Streamlit 화면

## CSV 형식
필수 열: `symbol,date,open,high,low,close,volume`

## 실행
```bash
pip install -r requirements.txt
streamlit run app.py
```

## 배포
GitHub 저장소에 `app.py`, `requirements.txt`, `README_KO.md`를 올린 뒤 Streamlit Community Cloud에서 저장소와 `app.py`를 선택합니다.

## 중요 제한
이 버전은 업로드 CSV 또는 데모 데이터만 분석하는 프로토타입입니다. 실시간 미국 전체 종목 자동 스캔, SEC 공시/뉴스/희석 데이터, Toss증권 API, 자동 주문은 구현되어 있지 않습니다. 실제 매매에 사용하기 전에 데이터 정확성과 전략을 별도로 검증해야 합니다.
